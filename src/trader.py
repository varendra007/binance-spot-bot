from __future__ import annotations
import os
import time
import logging
import pandas as pd

from .csv_store import append_row_csv, ensure_dir
from .strategy_trend_atr import compute
from .filters import parse_symbol_filters, floor_to_step

logger = logging.getLogger(__name__)

CANDLE_FIELDS = [
    "ts_close",
    "symbol",
    "open","high","low","close","volume",
    "ema_fast","ema_slow","atr","atr_pct",
    "signal",
    "pos_state","entry","stop","tp",
    "equity","unrealized_pnl"
]

TRADE_FIELDS = [
    "ts",
    "symbol",
    "action",
    "qty_base",
    "price",
    "notional_usdt",
    "reason",
    "entry","stop","tp",
    "equity_after"
]

STATUS_FIELDS = [
    "ts",
    "symbol",
    "pos_state",
    "entry","stop","tp",
    "last_price",
    "equity",
    "trades_today"
]

class Trader:
    def __init__(self, rest, cfg: dict):
        self.rest = rest
        self.cfg = cfg
        self.data_dir = cfg["data_dir"]
        ensure_dir(self.data_dir)

        self.frames: dict[str, pd.DataFrame] = {
            s: pd.DataFrame(columns=["open","high","low","close","volume"])
            for s in cfg["symbols"]
        }

        # Internal bankroll (even if testnet has more)
        self.equity = float(cfg["starting_bankroll_usdt"])
        self.daily_start_equity = self.equity
        self.trades_today = 0

        self.pos = {
            s: {"state": "FLAT", "qty": 0.0, "entry": None, "stop": None, "tp": None}
            for s in cfg["symbols"]
        }
        self.cooldown = {s: 0 for s in cfg["symbols"]}
        self.filters: dict[str, dict] = {}

    async def init_filters(self):
        for sym in self.cfg["symbols"]:
            logger.info(f"Fetching filters for {sym}...")
            info = await self.rest.exchange_info(symbol=sym)
            symbol_info = info["symbols"][0]
            self.filters[sym] = parse_symbol_filters(symbol_info)
            f = self.filters[sym]
            logger.info(f"  {sym}: step_size={f.get('step_size')}, min_qty={f.get('min_qty')}, min_notional={f.get('min_notional')}")

    def _can_trade(self, sym: str) -> bool:
        r = self.cfg["risk"]
        if self.trades_today >= r["max_trades_per_day"]:
            logger.warning(f"❌ {sym}: Max trades per day reached ({self.trades_today}/{r['max_trades_per_day']})")
            return False
        if self.cooldown[sym] > 0:
            logger.debug(f"⏸️  {sym}: In cooldown ({self.cooldown[sym]} candles remaining)")
            return False
        dd = (self.equity - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            logger.warning(f"❌ {sym}: Daily loss limit hit ({dd*100:.2f}% <= {-r['daily_loss_limit_pct']*100:.2f}%)")
            return False
        return True

    def _paths(self, sym: str):
        interval = self.cfg["interval"]
        candles_path = os.path.join(self.data_dir, f"candles_{sym}_{interval}.csv")
        trades_path = os.path.join(self.data_dir, f"trades.csv")
        status_path = os.path.join(self.data_dir, f"status.csv")
        return candles_path, trades_path, status_path

    def _mark_to_market_unrealized(self, sym: str, last_price: float) -> float:
        p = self.pos[sym]
        if p["state"] != "LONG" or not p["entry"] or p["qty"] <= 0:
            return 0.0
        return (last_price - p["entry"]) * p["qty"]

    async def on_closed_candle(self, candle: dict):
        sym = candle["symbol"]
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        logger.info(f"📈 Processing {sym}: {len(df)} candles in buffer")

        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
            logger.debug(f"⏸️  {sym}: Cooldown active, {self.cooldown[sym]} candles remaining")

        s_cfg = self.cfg["strategy"]
        out = compute(df, s_cfg["ema_fast"], s_cfg["ema_slow"], s_cfg["atr_len"])
        if out is None:
            logger.debug(f"⏳ {sym}: Not enough data for indicators (need {max(s_cfg['ema_slow'], s_cfg['atr_len']) + 3} candles)")
            return

        price = float(candle["close"])
        sig = out["signal"]
        a = out["atr"]
        atr_pct = out["atr_pct"]

        # Volatility filter
        original_sig = sig
        if a is None or atr_pct is None or atr_pct < s_cfg["atr_pct_filter"]:
            sig = "HOLD"
            if original_sig != "HOLD":
                logger.info(f"🔇 {sym}: Signal {original_sig} filtered out (ATR%={atr_pct*100 if atr_pct else 0:.3f}% < {s_cfg['atr_pct_filter']*100:.3f}%)")

        p = self.pos[sym]
        unreal = self._mark_to_market_unrealized(sym, price)

        # Log current state
        logger.info(
            f"📊 {sym} | Price: ${price:.2f} | Signal: {sig} | "
            f"EMA: {out['ema_fast']:.2f}/{out['ema_slow']:.2f} | "
            f"ATR%: {atr_pct*100 if atr_pct else 0:.3f}% | "
            f"Position: {p['state']} | Equity: ${self.equity:.2f} | uPnL: ${unreal:.2f}"
        )

        # Exit checks (stop/TP + cross-down)
        if p["state"] == "LONG":
            stop_hit = price <= float(p["stop"])
            tp_hit = price >= float(p["tp"])
            cross_exit = (sig == "SELL")

            if stop_hit or tp_hit or cross_exit:
                reason = "STOP" if stop_hit else ("TAKE_PROFIT" if tp_hit else "CROSS_EXIT")
                logger.info(f"🚪 {sym}: Exit condition triggered - {reason}")
                await self._exit(sym, price, reason)
                self.cooldown[sym] = self.cfg["risk"]["cooldown_candles"]
                logger.info(f"⏸️  {sym}: Cooldown activated for {self.cooldown[sym]} candles")
                unreal = 0.0

        # Entry check
        if p["state"] == "FLAT" and sig == "BUY":
            if self._can_trade(sym):
                logger.info(f"🎯 {sym}: Entry signal detected - attempting to enter")
                await self._enter(sym, price, a, atr_pct)
            else:
                logger.debug(f"⛔ {sym}: Entry signal but cannot trade (risk limits)")

        # Write candle row (for visualization)
        candles_path, _, status_path = self._paths(sym)
        append_row_csv(candles_path, {
            "ts_close": candle["close_time"],
            "symbol": sym,
            "open": candle["open"], "high": candle["high"], "low": candle["low"], "close": candle["close"], "volume": candle["volume"],
            "ema_fast": out["ema_fast"], "ema_slow": out["ema_slow"], "atr": a, "atr_pct": atr_pct,
            "signal": sig,
            "pos_state": self.pos[sym]["state"],
            "entry": self.pos[sym]["entry"], "stop": self.pos[sym]["stop"], "tp": self.pos[sym]["tp"],
            "equity": self.equity,
            "unrealized_pnl": unreal,
        }, CANDLE_FIELDS)

        # Write status row (dashboard reads this)
        append_row_csv(status_path, {
            "ts": candle["close_time"],
            "symbol": sym,
            "pos_state": self.pos[sym]["state"],
            "entry": self.pos[sym]["entry"], "stop": self.pos[sym]["stop"], "tp": self.pos[sym]["tp"],
            "last_price": price,
            "equity": self.equity,
            "trades_today": self.trades_today,
        }, STATUS_FIELDS)

        # CSV written successfully
        logger.debug(f"💾 {sym}: Data written to CSV files")

    async def _enter(self, sym: str, price: float, atr_val: float, atr_pct: float):
        r = self.cfg["risk"]
        s = self.cfg["strategy"]
        ex = self.cfg["execution"]

        stop = price - s["atr_stop_mult"] * atr_val
        tp   = price + s["atr_tp_mult"] * atr_val

        risk_usdt = self.equity * r["risk_pct_per_trade"]
        stop_dist = max(price - stop, 1e-9)
        
        logger.info(f"💰 {sym}: Calculating position size...")
        logger.info(f"  Risk: ${risk_usdt:.2f} ({r['risk_pct_per_trade']*100:.2f}% of ${self.equity:.2f})")
        logger.info(f"  Stop: ${stop:.2f} (distance: ${stop_dist:.2f})")
        logger.info(f"  Take Profit: ${tp:.2f}")
        
        # Notional heuristic: risk/stopDist gives base qty, then convert to notional.
        qty_base_raw = risk_usdt / stop_dist
        notional = qty_base_raw * price

        # Respect exchange filters
        f = self.filters.get(sym, {})
        step = f.get("step_size") or 0.0
        min_qty = f.get("min_qty") or 0.0
        min_notional = f.get("min_notional") or 0.0
        target_notional = max(notional, min_notional * ex["min_notional_buffer"])

        qty_base = target_notional / price
        if step:
            qty_base = floor_to_step(qty_base, step)
        if qty_base < min_qty:
            qty_base = min_qty

        # Recompute actual notional after rounding
        actual_notional = qty_base * price
        if min_notional and actual_notional < min_notional:
            logger.warning(f"⛔ {sym}: Order size too small (${actual_notional:.2f} < min ${min_notional:.2f})")
            return

        reason = f"EMA_CROSS_UP + ATR_FILTER({atr_pct:.4f}) stop={stop:.2f} tp={tp:.2f}"
        logger.info(f"  Quantity: {qty_base:.6f} {sym.replace('USDT', '')} (${actual_notional:.2f})")

        if ex["dry_run"]:
            logger.info(f"🔵 DRY RUN BUY: {sym} | Qty: {qty_base:.6f} @ ${price:.2f} | Notional: ${actual_notional:.2f}")
            logger.info(f"  Reason: {reason}")
        else:
            logger.info(f"🟢 LIVE BUY: {sym} | Qty: {qty_base:.6f} @ ${price:.2f}")
            params = {"symbol": sym, "side": "BUY", "type": "MARKET", "quantity": f"{qty_base:.6f}"}
            await self.rest.order_test(**params)
            res = await self.rest.create_order(**params)
            logger.info(f"✅ Order executed: {res}")

        self.pos[sym] = {"state": "LONG", "qty": float(qty_base), "entry": float(price), "stop": float(stop), "tp": float(tp)}
        self.trades_today += 1
        logger.info(f"✅ {sym}: Position opened | Trades today: {self.trades_today}")

        # Trade log
        _, trades_path, _ = self._paths(sym)
        append_row_csv(trades_path, {
            "ts": int(time.time() * 1000),
            "symbol": sym,
            "action": "BUY",
            "qty_base": qty_base,
            "price": price,
            "notional_usdt": actual_notional,
            "reason": reason,
            "entry": price, "stop": stop, "tp": tp,
            "equity_after": self.equity,
        }, TRADE_FIELDS)

    async def _exit(self, sym: str, price: float, reason: str):
        ex = self.cfg["execution"]
        p = self.pos[sym]
        if p["state"] != "LONG":
            return

        qty = float(p["qty"])
        entry = float(p["entry"])
        pnl = (price - entry) * qty
        pnl_pct = (pnl / (entry * qty)) * 100 if entry * qty > 0 else 0
        self.equity += pnl

        logger.info(f"💸 {sym}: Closing position...")
        logger.info(f"  Entry: ${entry:.2f} | Exit: ${price:.2f}")
        logger.info(f"  PnL: ${pnl:.2f} ({'+' if pnl >= 0 else ''}{pnl_pct:.2f}%)")
        logger.info(f"  Reason: {reason}")
        logger.info(f"  New Equity: ${self.equity:.2f}")

        if ex["dry_run"]:
            logger.info(f"🔵 DRY RUN SELL: {sym} | Qty: {qty:.6f} @ ${price:.2f} | PnL: ${pnl:.2f}")
        else:
            logger.info(f"🔴 LIVE SELL: {sym} | Qty: {qty:.6f} @ ${price:.2f}")
            params = {"symbol": sym, "side": "SELL", "type": "MARKET", "quantity": f"{qty:.6f}"}
            await self.rest.order_test(**params)
            res = await self.rest.create_order(**params)
            logger.info(f"✅ Order executed: {res}")

        # Trade log
        _, trades_path, _ = self._paths(sym)
        append_row_csv(trades_path, {
            "ts": int(time.time() * 1000),
            "symbol": sym,
            "action": "SELL",
            "qty_base": qty,
            "price": price,
            "notional_usdt": qty * price,
            "reason": reason,
            "entry": entry, "stop": p["stop"], "tp": p["tp"],
            "equity_after": self.equity,
        }, TRADE_FIELDS)

        self.pos[sym] = {"state": "FLAT", "qty": 0.0, "entry": None, "stop": None, "tp": None}
