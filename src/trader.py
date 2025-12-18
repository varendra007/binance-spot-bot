from __future__ import annotations
import os
import time
import json
import logging
import pandas as pd
from dataclasses import dataclass
from typing import Optional

from .csv_store import append_row_csv, ensure_dir
from .strategy_trend_atr import compute
from .filters import parse_symbol_filters, floor_to_step

logger = logging.getLogger(__name__)

CANDLE_FIELDS = [
    "ts_close",
    "symbol",
    "open","high","low","close","volume",
    "ema_fast","ema_slow","atr","atr_pct",
    "signal","trend",
    "pos_state","entry","stop","tp",
    "equity","unrealized_pnl","cash_usdt"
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
    "equity_after","cash_after"
]

STATUS_FIELDS = [
    "ts",
    "symbol",
    "pos_state",
    "entry","stop","tp",
    "last_price",
    "equity",
    "cash_usdt",
    "trades_today"
]


@dataclass
class EntryCandidate:
    """Represents a potential entry signal with ranking metrics."""
    symbol: str
    price: float
    atr: float
    atr_pct: float
    ema_diff: float  # EMA fast - EMA slow (momentum strength)
    entry_type: str  # "CROSS_UP" or "REGIME_ENTRY"
    regime_id: int
    score: float = 0.0  # Computed ranking score
    
    def compute_score(self, weights: dict) -> float:
        """
        Compute ranking score for this entry candidate.
        Higher score = higher priority for execution.
        
        Scoring factors:
        - atr_pct: Higher volatility = more opportunity (weight: 40%)
        - ema_diff_pct: Stronger momentum = better signal (weight: 30%)
        - entry_type: Crossover > Regime entry (weight: 20%)
        - regime_freshness: Lower regime_id = fresher (weight: 10%)
        """
        # Normalize ATR% (typical range 0.05% - 0.5%)
        atr_score = min(self.atr_pct / 0.005, 1.0) if self.atr_pct else 0
        
        # Normalize EMA diff as % of price (momentum strength)
        ema_diff_pct = abs(self.ema_diff) / self.price if self.price > 0 else 0
        ema_score = min(ema_diff_pct / 0.002, 1.0)  # Cap at 0.2% diff
        
        # Entry type bonus: crossover signals are fresher
        type_score = 1.0 if self.entry_type == "CROSS_UP" else 0.5
        
        # Regime freshness (lower = fresher, invert for scoring)
        # Assume regime_id typically < 10
        regime_score = max(0, 1 - (self.regime_id / 10))
        
        # Weighted combination
        w = weights
        self.score = (
            w.get("atr_pct", 0.40) * atr_score +
            w.get("ema_momentum", 0.30) * ema_score +
            w.get("entry_type", 0.20) * type_score +
            w.get("regime_freshness", 0.10) * regime_score
        )
        
        return self.score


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

        # Cash tracking (separate from equity for proper allocation)
        self.cash_usdt = float(cfg["starting_bankroll_usdt"])
        self.daily_start_equity = self.cash_usdt
        self.trades_today = 0

        # Track last known price for each symbol (for equity calculation)
        self.last_price: dict[str, float] = {s: 0.0 for s in cfg["symbols"]}

        self.pos = {
            s: {"state": "FLAT", "qty": 0.0, "entry": None, "stop": None, "tp": None}
            for s in cfg["symbols"]
        }
        self.cooldown = {s: 0 for s in cfg["symbols"]}
        self.filters: dict[str, dict] = {}
        
        # === REGIME TRACKING ===
        # regime_id increments each time trend flips (BULL->BEAR or BEAR->BULL)
        # last_traded_regime_id tracks which regime we last entered a trade in
        self.regime_id: dict[str, int] = {s: 0 for s in cfg["symbols"]}
        self.last_traded_regime_id: dict[str, int] = {s: -1 for s in cfg["symbols"]}
        self.current_trend: dict[str, str] = {s: "UNKNOWN" for s in cfg["symbols"]}
        
        # === ENTRY QUEUE (for sorting/prioritization) ===
        self.pending_entries: list[EntryCandidate] = []
        self.last_candle_ts: dict[str, int] = {s: 0 for s in cfg["symbols"]}
        
        # Sorting weights (configurable)
        self.sort_weights = cfg.get("sorting", {
            "atr_pct": 0.40,        # Higher volatility = more opportunity
            "ema_momentum": 0.30,   # Stronger momentum = better signal
            "entry_type": 0.20,     # Crossover > Regime entry
            "regime_freshness": 0.10  # Fresher regimes preferred
        })
        
        # State persistence path
        self.state_path = os.path.join(self.data_dir, "state.json")
        
        # Try to load existing state
        self._load_state()

    def _state_path(self) -> str:
        return os.path.join(self.data_dir, "state.json")

    def _save_state(self):
        """Save current state to JSON for restart recovery."""
        state = {
            "cash_usdt": self.cash_usdt,
            "daily_start_equity": self.daily_start_equity,
            "trades_today": self.trades_today,
            "last_price": self.last_price,
            "positions": self.pos,
            "cooldown": self.cooldown,
            # Regime tracking
            "regime_id": self.regime_id,
            "last_traded_regime_id": self.last_traded_regime_id,
            "current_trend": self.current_trend,
            "last_save_ts": int(time.time() * 1000),
        }
        try:
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            logger.debug("💾 State saved to state.json")
        except Exception as e:
            logger.error(f"Failed to save state: {e}")

    def _load_state(self):
        """Load state from JSON if exists (for restart recovery)."""
        if not os.path.exists(self.state_path):
            logger.info("📭 No existing state found, starting fresh")
            return False
        
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            
            self.cash_usdt = float(state.get("cash_usdt", self.cash_usdt))
            self.daily_start_equity = float(state.get("daily_start_equity", self.daily_start_equity))
            self.trades_today = int(state.get("trades_today", 0))
            self.last_price = state.get("last_price", self.last_price)
            self.cooldown = state.get("cooldown", self.cooldown)
            
            # Restore regime tracking
            self.regime_id = state.get("regime_id", self.regime_id)
            self.last_traded_regime_id = state.get("last_traded_regime_id", self.last_traded_regime_id)
            self.current_trend = state.get("current_trend", self.current_trend)
            
            # Restore positions
            saved_pos = state.get("positions", {})
            for sym in self.cfg["symbols"]:
                if sym in saved_pos:
                    self.pos[sym] = saved_pos[sym]
            
            last_save = state.get("last_save_ts", 0)
            age_minutes = (time.time() * 1000 - last_save) / 60000
            
            logger.info(f"📥 State restored from state.json (age: {age_minutes:.1f} minutes)")
            logger.info(f"  Cash: ${self.cash_usdt:.2f} | Trades today: {self.trades_today}")
            for sym in self.cfg["symbols"]:
                p = self.pos[sym]
                trend = self.current_trend.get(sym, "UNKNOWN")
                regime = self.regime_id.get(sym, 0)
                last_traded = self.last_traded_regime_id.get(sym, -1)
                if p["state"] == "LONG":
                    logger.info(f"  {sym}: LONG qty={p['qty']:.6f} entry=${p['entry']:.2f} | Trend={trend} Regime={regime}")
                else:
                    logger.info(f"  {sym}: FLAT | Trend={trend} Regime={regime} LastTraded={last_traded}")
            
            return True
        except Exception as e:
            logger.warning(f"Failed to load state: {e}, starting fresh")
            return False

    def _compute_equity(self) -> float:
        """Compute total equity = cash + sum of open position values (mark-to-market)."""
        equity = self.cash_usdt
        for sym in self.cfg["symbols"]:
            p = self.pos[sym]
            if p["state"] == "LONG" and p["qty"] > 0:
                price = self.last_price.get(sym, p["entry"]) or p["entry"]
                equity += p["qty"] * price
        return equity

    def _compute_total_exposure(self) -> float:
        """Compute total notional exposure across all open positions."""
        exposure = 0.0
        for sym in self.cfg["symbols"]:
            p = self.pos[sym]
            if p["state"] == "LONG" and p["qty"] > 0:
                price = self.last_price.get(sym, p["entry"]) or p["entry"]
                exposure += p["qty"] * price
        return exposure

    def _compute_symbol_exposure(self, sym: str) -> float:
        """Compute notional exposure for a single symbol."""
        p = self.pos[sym]
        if p["state"] == "LONG" and p["qty"] > 0:
            price = self.last_price.get(sym, p["entry"]) or p["entry"]
            return p["qty"] * price
        return 0.0

    def _count_open_positions(self) -> int:
        """Count number of open positions."""
        return sum(1 for p in self.pos.values() if p["state"] == "LONG")

    async def init_filters(self):
        for sym in self.cfg["symbols"]:
            logger.info(f"Fetching filters for {sym}...")
            info = await self.rest.exchange_info(symbol=sym)
            symbol_info = info["symbols"][0]
            self.filters[sym] = parse_symbol_filters(symbol_info)
            f = self.filters[sym]
            logger.info(f"  {sym}: step_size={f.get('step_size')}, min_qty={f.get('min_qty')}, min_notional={f.get('min_notional')}")

    async def backfill_candles(self, limit: int = 200):
        """Fetch historical candles via REST to seed indicator buffers."""
        interval = self.cfg["interval"]
        for sym in self.cfg["symbols"]:
            try:
                candles = await self.rest.klines(sym, interval, limit=limit)
                
                # Add to dataframe (exclude the last candle if it's not closed)
                for c in candles[:-1]:  # Skip last (potentially open) candle
                    df = self.frames[sym]
                    df.loc[len(df)] = [c["open"], c["high"], c["low"], c["close"], c["volume"]]
                    self.frames[sym] = df
                    # Update last price
                    self.last_price[sym] = c["close"]
                
                logger.info(f"📊 {sym}: Backfilled {len(self.frames[sym])} candles")
                
                # Initialize trend from backfilled data
                s_cfg = self.cfg["strategy"]
                out = compute(self.frames[sym], s_cfg["ema_fast"], s_cfg["ema_slow"], s_cfg["atr_len"])
                if out:
                    old_trend = self.current_trend.get(sym, "UNKNOWN")
                    new_trend = out["trend"]
                    self.current_trend[sym] = new_trend
                    logger.info(f"  {sym}: Initial trend after backfill = {new_trend} (EMA diff: {out['ema_diff']:.4f})")
                    
            except Exception as e:
                logger.error(f"Failed to backfill {sym}: {e}")

    def _can_trade(self, sym: str) -> tuple[bool, str]:
        """Check if trading is allowed. Returns (allowed, reason)."""
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        # Check max trades per day
        if self.trades_today >= r["max_trades_per_day"]:
            return False, f"max_trades_per_day ({self.trades_today}/{r['max_trades_per_day']})"
        
        # Check cooldown
        if self.cooldown[sym] > 0:
            return False, f"cooldown ({self.cooldown[sym]} candles remaining)"
        
        # Check daily loss limit
        equity = self._compute_equity()
        dd = (equity - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            return False, f"daily_loss_limit ({dd*100:.2f}%)"
        
        # Check max open positions
        max_positions = port.get("max_open_positions", len(self.cfg["symbols"]))
        if self._count_open_positions() >= max_positions:
            return False, f"max_open_positions ({self._count_open_positions()}/{max_positions})"
        
        return True, "OK"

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

    def _queue_entry(self, candidate: EntryCandidate):
        """Add an entry candidate to the pending queue."""
        # Remove any existing entry for this symbol (shouldn't happen but safety)
        self.pending_entries = [e for e in self.pending_entries if e.symbol != candidate.symbol]
        
        # Compute score and add
        candidate.compute_score(self.sort_weights)
        self.pending_entries.append(candidate)
        
        logger.info(f"📋 {candidate.symbol}: Queued entry ({candidate.entry_type}) | Score: {candidate.score:.3f}")
        logger.info(f"   ATR%: {candidate.atr_pct*100:.3f}% | EMA diff: {candidate.ema_diff:.6f} | Regime: {candidate.regime_id}")

    async def _process_entry_queue(self):
        """Process pending entries in priority order (sorted by score)."""
        if not self.pending_entries:
            return
        
        # Sort by score (descending - highest priority first)
        self.pending_entries.sort(key=lambda x: x.score, reverse=True)
        
        logger.info(f"🔄 Processing entry queue: {len(self.pending_entries)} candidates")
        for i, c in enumerate(self.pending_entries):
            logger.info(f"   #{i+1}: {c.symbol} (score: {c.score:.3f}, type: {c.entry_type})")
        
        # Process entries in order
        executed = []
        for candidate in self.pending_entries:
            sym = candidate.symbol
            
            # Re-check if we can still trade (conditions may have changed)
            can_trade, reason = self._can_trade(sym)
            if not can_trade:
                logger.info(f"⏭️  {sym}: Skipped (priority #{self.pending_entries.index(candidate)+1}) - {reason}")
                continue
            
            # Check if position is still flat (may have filled from earlier in queue)
            if self.pos[sym]["state"] != "FLAT":
                logger.info(f"⏭️  {sym}: Skipped - position no longer FLAT")
                continue
            
            # Execute entry
            logger.info(f"🎯 {sym}: Executing entry (priority #{self.pending_entries.index(candidate)+1}, score: {candidate.score:.3f})")
            await self._enter(
                sym, 
                candidate.price, 
                candidate.atr, 
                candidate.atr_pct, 
                candidate.entry_type
            )
            
            # Mark this regime as traded
            self.last_traded_regime_id[sym] = candidate.regime_id
            executed.append(sym)
        
        # Clear the queue
        self.pending_entries = []
        
        if executed:
            logger.info(f"✅ Executed {len(executed)} entries: {', '.join(executed)}")

    async def on_closed_candle(self, candle: dict):
        sym = candle["symbol"]
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        # Update last price for equity calculation
        price = float(candle["close"])
        self.last_price[sym] = price
        
        # Track candle timestamp for queue processing
        candle_ts = candle.get("close_time", int(time.time() * 1000))
        self.last_candle_ts[sym] = candle_ts
        
        logger.info(f"📈 Processing {sym}: {len(df)} candles in buffer")

        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
            logger.debug(f"⏸️  {sym}: Cooldown active, {self.cooldown[sym]} candles remaining")

        s_cfg = self.cfg["strategy"]
        out = compute(df, s_cfg["ema_fast"], s_cfg["ema_slow"], s_cfg["atr_len"])
        if out is None:
            logger.debug(f"⏳ {sym}: Not enough data for indicators (need {max(s_cfg['ema_slow'], s_cfg['atr_len']) + 3} candles)")
            self._save_state()
            return

        # Extract strategy outputs
        sig = out["signal"]
        trend = out["trend"]
        cross_up = out["cross_up"]
        cross_down = out["cross_down"]
        a = out["atr"]
        atr_pct = out["atr_pct"]
        ema_diff = out["ema_diff"]

        # === REGIME TRACKING ===
        old_trend = self.current_trend.get(sym, "UNKNOWN")
        if old_trend != "UNKNOWN" and old_trend != trend:
            # Trend flipped - increment regime_id
            self.regime_id[sym] = self.regime_id.get(sym, 0) + 1
            logger.info(f"🔄 {sym}: Trend flipped {old_trend} → {trend} | New regime_id = {self.regime_id[sym]}")
        self.current_trend[sym] = trend

        current_regime = self.regime_id.get(sym, 0)
        last_traded_regime = self.last_traded_regime_id.get(sym, -1)

        p = self.pos[sym]
        equity = self._compute_equity()
        unreal = self._mark_to_market_unrealized(sym, price)
        
        # Check if we can trade
        can_trade, cant_trade_reason = self._can_trade(sym)
        
        # ATR filter check
        atr_filter = s_cfg["atr_pct_filter"]
        atr_filter_pass = (a is not None and atr_pct is not None and atr_pct >= atr_filter)

        # === DETAILED DEBUG LOG (why no trade) ===
        logger.info(
            f"📊 {sym} | Price: ${price:.2f} | Trend: {trend} | Signal: {sig} | "
            f"EMA: {out['ema_fast']:.4f}/{out['ema_slow']:.4f} (diff: {ema_diff:.4f})"
        )
        logger.info(
            f"   ATR%: {atr_pct*100 if atr_pct else 0:.3f}% (filter: {atr_filter*100:.3f}%, pass: {atr_filter_pass}) | "
            f"Position: {p['state']} | Regime: {current_regime} (last_traded: {last_traded_regime})"
        )
        logger.info(
            f"   Equity: ${equity:.2f} | Cash: ${self.cash_usdt:.2f} | uPnL: ${unreal:.2f} | "
            f"can_trade: {can_trade} ({cant_trade_reason})"
        )

        # === EXIT LOGIC ===
        # IMPORTANT: Do NOT apply ATR% filter to exits - we always want to exit when signaled
        if p["state"] == "LONG":
            stop_hit = price <= float(p["stop"])
            tp_hit = price >= float(p["tp"])
            # Use cross_down for exits (not filtered by ATR)
            cross_exit = cross_down

            if stop_hit or tp_hit or cross_exit:
                reason = "STOP" if stop_hit else ("TAKE_PROFIT" if tp_hit else "CROSS_EXIT")
                logger.info(f"🚪 {sym}: Exit condition triggered - {reason}")
                await self._exit(sym, price, reason)
                self.cooldown[sym] = self.cfg["risk"]["cooldown_candles"]
                logger.info(f"⏸️  {sym}: Cooldown activated for {self.cooldown[sym]} candles")
                unreal = 0.0
                # Reset last_traded_regime so we can trade again in this regime if it continues
                # Actually no - we want to wait for next regime or crossover
                # self.last_traded_regime_id[sym] = current_regime  # Don't reset

        # === ENTRY LOGIC with REGIME ENTRY + QUEUE ===
        if p["state"] == "FLAT":
            # Determine if entry is allowed
            # Entry allowed if:
            #   1. Cross up happened (traditional crossover entry)
            #   OR
            #   2. We're in BULL regime AND haven't traded this regime yet (regime entry)
            
            regime_entry_allowed = (trend == "BULL" and current_regime != last_traded_regime)
            crossover_entry = cross_up
            
            entry_signal = crossover_entry or regime_entry_allowed
            
            if entry_signal:
                entry_type = "CROSS_UP" if crossover_entry else "REGIME_ENTRY"
                
                # Apply ATR filter only to entries
                if not atr_filter_pass:
                    logger.info(f"🔇 {sym}: {entry_type} filtered by ATR% ({atr_pct*100 if atr_pct else 0:.3f}% < {atr_filter*100:.3f}%)")
                elif not can_trade:
                    logger.info(f"⛔ {sym}: {entry_type} blocked - {cant_trade_reason}")
                else:
                    # Queue this entry for sorted processing
                    candidate = EntryCandidate(
                        symbol=sym,
                        price=price,
                        atr=a,
                        atr_pct=atr_pct,
                        ema_diff=ema_diff,
                        entry_type=entry_type,
                        regime_id=current_regime
                    )
                    self._queue_entry(candidate)
            else:
                # Log why no entry
                if trend == "BEAR":
                    logger.debug(f"   {sym}: No entry - BEAR trend")
                elif current_regime == last_traded_regime:
                    logger.debug(f"   {sym}: No entry - already traded regime {current_regime}")
                else:
                    logger.debug(f"   {sym}: No entry signal")

        # Write candle row (for visualization)
        candles_path, _, status_path = self._paths(sym)
        equity = self._compute_equity()
        append_row_csv(candles_path, {
            "ts_close": candle["close_time"],
            "symbol": sym,
            "open": candle["open"], "high": candle["high"], "low": candle["low"], "close": candle["close"], "volume": candle["volume"],
            "ema_fast": out["ema_fast"], "ema_slow": out["ema_slow"], "atr": a, "atr_pct": atr_pct,
            "signal": sig,
            "trend": trend,
            "pos_state": self.pos[sym]["state"],
            "entry": self.pos[sym]["entry"], "stop": self.pos[sym]["stop"], "tp": self.pos[sym]["tp"],
            "equity": equity,
            "unrealized_pnl": unreal,
            "cash_usdt": self.cash_usdt,
        }, CANDLE_FIELDS)

        # Write status row (dashboard reads this)
        append_row_csv(status_path, {
            "ts": candle["close_time"],
            "symbol": sym,
            "pos_state": self.pos[sym]["state"],
            "entry": self.pos[sym]["entry"], "stop": self.pos[sym]["stop"], "tp": self.pos[sym]["tp"],
            "last_price": price,
            "equity": equity,
            "cash_usdt": self.cash_usdt,
            "trades_today": self.trades_today,
        }, STATUS_FIELDS)

        # === Process entry queue after all symbols updated ===
        # Check if all symbols have received candles for this interval
        # (Simple heuristic: process queue after each candle, entries will be re-queued if needed)
        await self._process_entry_queue()

        # Save state after each candle
        self._save_state()
        logger.debug(f"💾 {sym}: Data written to CSV files")

    async def _enter(self, sym: str, price: float, atr_val: float, atr_pct: float, entry_reason: str = ""):
        r = self.cfg["risk"]
        s = self.cfg["strategy"]
        ex = self.cfg["execution"]
        port = self.cfg.get("portfolio", {})

        # Calculate stop with minimum stop distance safety
        min_stop_pct = port.get("min_stop_pct", 0.0025)  # 0.25% default
        atr_stop = s["atr_stop_mult"] * atr_val
        min_stop_dist = price * min_stop_pct
        stop_dist = max(atr_stop, min_stop_dist)
        
        stop = price - stop_dist
        tp = price + s["atr_tp_mult"] * atr_val

        equity = self._compute_equity()
        risk_usdt = equity * r["risk_pct_per_trade"]
        
        logger.info(f"💰 {sym}: Calculating position size...")
        logger.info(f"  Equity: ${equity:.2f} | Cash: ${self.cash_usdt:.2f}")
        logger.info(f"  Risk: ${risk_usdt:.2f} ({r['risk_pct_per_trade']*100:.2f}% of equity)")
        logger.info(f"  Stop: ${stop:.2f} (distance: ${stop_dist:.2f}, {stop_dist/price*100:.3f}%)")
        logger.info(f"  Take Profit: ${tp:.2f}")
        
        # Risk-based notional calculation
        qty_base_raw = risk_usdt / stop_dist
        risk_notional = qty_base_raw * price

        # Apply exchange filters
        f = self.filters.get(sym, {})
        step = f.get("step_size") or 0.0
        min_qty = f.get("min_qty") or 0.0
        min_notional = f.get("min_notional") or 0.0
        
        # Start with risk-based notional, ensure it meets min_notional
        target_notional = max(risk_notional, min_notional * ex["min_notional_buffer"])

        # === PORTFOLIO ALLOCATION CAPS ===
        reserve_pct = port.get("reserve_cash_pct", 0.15)
        max_total_exp_pct = port.get("max_total_exposure_pct", 0.80)
        per_sym_exp_pct = port.get("per_symbol_exposure_pct", 0.40)
        max_order_notional = port.get("max_order_notional_usdt", float('inf'))

        # 1. Reserve cash cap
        usable_cash = self.cash_usdt - (equity * reserve_pct)
        usable_cash = max(usable_cash, 0)

        # 2. Per-symbol exposure cap
        current_sym_exposure = self._compute_symbol_exposure(sym)
        sym_cap = (equity * per_sym_exp_pct) - current_sym_exposure
        sym_cap = max(sym_cap, 0)

        # 3. Total portfolio exposure cap
        current_total_exposure = self._compute_total_exposure()
        port_cap = (equity * max_total_exp_pct) - current_total_exposure
        port_cap = max(port_cap, 0)

        # Apply all caps
        capped_notional = min(
            target_notional,
            usable_cash,
            sym_cap,
            port_cap,
            max_order_notional
        )

        logger.info(f"  Portfolio caps:")
        logger.info(f"    Risk-based notional: ${target_notional:.2f}")
        logger.info(f"    Usable cash (after reserve): ${usable_cash:.2f}")
        logger.info(f"    Per-symbol cap remaining: ${sym_cap:.2f}")
        logger.info(f"    Portfolio cap remaining: ${port_cap:.2f}")
        logger.info(f"    Max order notional: ${max_order_notional:.2f}")
        logger.info(f"    → Final capped notional: ${capped_notional:.2f}")

        if capped_notional < min_notional:
            logger.warning(f"⛔ {sym}: Capped notional ${capped_notional:.2f} < min_notional ${min_notional:.2f}")
            return

        # Calculate final quantity
        qty_base = capped_notional / price
        if step:
            qty_base = floor_to_step(qty_base, step)
        if qty_base < min_qty:
            logger.warning(f"⛔ {sym}: Quantity {qty_base:.6f} < min_qty {min_qty:.6f}")
            return

        # Recompute actual notional after rounding
        actual_notional = qty_base * price
        if min_notional and actual_notional < min_notional:
            logger.warning(f"⛔ {sym}: Final notional ${actual_notional:.2f} < min_notional ${min_notional:.2f}")
            return

        reason = f"{entry_reason} | ATR%={atr_pct:.4f} stop={stop:.2f} tp={tp:.2f}"
        logger.info(f"  Final Quantity: {qty_base:.6f} {sym.replace('USDT', '')} (${actual_notional:.2f})")

        if ex["dry_run"]:
            logger.info(f"🔵 DRY RUN BUY: {sym} | Qty: {qty_base:.6f} @ ${price:.2f} | Notional: ${actual_notional:.2f}")
            logger.info(f"  Reason: {reason}")
            # Deduct cash in dry-run for proper allocation tracking
            self.cash_usdt -= actual_notional
            logger.info(f"  Cash after: ${self.cash_usdt:.2f}")
        else:
            logger.info(f"🟢 LIVE BUY: {sym} | Qty: {qty_base:.6f} @ ${price:.2f}")
            params = {"symbol": sym, "side": "BUY", "type": "MARKET", "quantity": f"{qty_base:.6f}"}
            await self.rest.order_test(**params)
            res = await self.rest.create_order(**params)
            logger.info(f"✅ Order executed: {res}")
            # In live mode, cash is deducted by the exchange
            self.cash_usdt -= actual_notional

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
            "equity_after": self._compute_equity(),
            "cash_after": self.cash_usdt,
        }, TRADE_FIELDS)
        
        self._save_state()

    async def _exit(self, sym: str, price: float, reason: str):
        ex = self.cfg["execution"]
        p = self.pos[sym]
        if p["state"] != "LONG":
            return

        qty = float(p["qty"])
        entry = float(p["entry"])
        pnl = (price - entry) * qty
        pnl_pct = (pnl / (entry * qty)) * 100 if entry * qty > 0 else 0
        
        # Add proceeds back to cash
        proceeds = qty * price
        self.cash_usdt += proceeds

        logger.info(f"💸 {sym}: Closing position...")
        logger.info(f"  Entry: ${entry:.2f} | Exit: ${price:.2f}")
        logger.info(f"  PnL: ${pnl:.2f} ({'+' if pnl >= 0 else ''}{pnl_pct:.2f}%)")
        logger.info(f"  Reason: {reason}")
        logger.info(f"  Cash after: ${self.cash_usdt:.2f}")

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
            "equity_after": self._compute_equity(),
            "cash_after": self.cash_usdt,
        }, TRADE_FIELDS)

        self.pos[sym] = {"state": "FLAT", "qty": 0.0, "entry": None, "stop": None, "tp": None}
        self._save_state()
