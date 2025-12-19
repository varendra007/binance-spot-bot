#!/usr/bin/env python3
"""
Backtest Mean Reversion Strategy
================================

Profits from ranging markets by:
- Buying oversold bounces (RSI < 30, price at lower BB)
- Shorting overbought reversals (RSI > 70, price at upper BB)
- AVOIDS trending markets (high ADX)

Usage:
    python -m src.backtest_mr --days 90 --interval 1h --save
"""

from __future__ import annotations
import os
import argparse
import asyncio
import yaml
import httpx
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone, date
from dataclasses import dataclass, field
from typing import Optional
import json

from .strategy_mean_reversion import compute, should_enter

def load_config(path: str = "config.yaml") -> dict:
    with open(path, "r") as f:
        return yaml.safe_load(f)


async def fetch_klines(
    symbol: str,
    interval: str,
    start_time: int,
    end_time: int,
    base_url: str = "https://api.binance.com"
) -> list[dict]:
    all_klines = []
    current_start = start_time
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        while current_start < end_time:
            params = {
                "symbol": symbol,
                "interval": interval,
                "startTime": current_start,
                "endTime": end_time,
                "limit": 1000
            }
            
            resp = await client.get(f"{base_url}/api/v3/klines", params=params)
            resp.raise_for_status()
            data = resp.json()
            
            if not data:
                break
            
            for k in data:
                all_klines.append({
                    "open_time": k[0],
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                    "close_time": k[6],
                })
            
            current_start = data[-1][6] + 1
            await asyncio.sleep(0.1)
    
    return all_klines


def interval_to_ms(interval: str) -> int:
    unit = interval[-1]
    value = int(interval[:-1])
    multipliers = {'m': 60*1000, 'h': 60*60*1000, 'd': 24*60*60*1000}
    return value * multipliers.get(unit, 60*1000)


def ts_to_date(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date()


@dataclass
class Trade:
    symbol: str
    side: str
    entry_time: int
    entry_price: float
    exit_time: int = 0
    exit_price: float = 0.0
    qty: float = 0.0
    pnl_gross: float = 0.0
    pnl_net: float = 0.0
    pnl_pct: float = 0.0
    fees_paid: float = 0.0
    reason: str = ""
    entry_type: str = ""


@dataclass
class Position:
    state: str = "FLAT"
    qty: float = 0.0
    entry: float = 0.0
    entry_time: int = 0
    stop: float = 0.0
    target: float = 0.0  # Take profit target
    entry_type: str = ""
    entry_notional: float = 0.0
    entry_fee: float = 0.0


@dataclass 
class BacktestResult:
    symbol: str
    interval: str
    start_date: str
    end_date: str
    total_candles: int
    total_days: int
    starting_equity: float
    ending_equity: float
    total_return_pct: float
    max_drawdown_pct: float
    total_trades: int
    long_trades: int
    short_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    long_win_rate: float
    short_win_rate: float
    avg_win: float
    avg_loss: float
    profit_factor: float
    avg_trade_duration_hours: float
    sharpe_ratio: float
    max_consecutive_losses: int
    total_fees_paid: float
    avg_trades_per_day: float
    expectancy: float
    trades: list = field(default_factory=list)
    equity_curve: list = field(default_factory=list)


class MeanReversionBacktest:
    """Mean reversion backtest engine."""
    
    def __init__(self, cfg: dict, verbose: bool = False):
        self.cfg = cfg
        self.verbose = verbose
        self.starting_equity = float(cfg["starting_bankroll_usdt"])
        
        # Fees
        fees_cfg = cfg.get("fees", {})
        self.taker_fee_bps = fees_cfg.get("taker_bps", 10)
        self.slippage_bps = fees_cfg.get("slippage_bps", 3)
        
        # State
        self.cash = self.starting_equity
        self.positions: dict[str, Position] = {}
        self.frames: dict[str, pd.DataFrame] = {}
        self.cooldown: dict[str, int] = {}
        
        # Daily tracking
        self.current_day: Optional[date] = None
        self.trades_today = 0
        self.daily_start_equity = self.starting_equity
        
        # Results
        self.trades: list[Trade] = []
        self.equity_curve: list[tuple[int, float]] = []
        self.total_fees_paid = 0.0
        
        for sym in cfg["symbols"]:
            self.positions[sym] = Position()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            self.cooldown[sym] = 0
    
    def _calculate_fee(self, notional: float) -> float:
        return notional * (self.taker_fee_bps + self.slippage_bps) / 10000
    
    def _check_day_change(self, ts_ms: int, prices: dict[str, float]):
        candle_day = ts_to_date(ts_ms)
        
        if self.current_day is None:
            self.current_day = candle_day
            return
        
        if candle_day != self.current_day:
            self.current_day = candle_day
            self.trades_today = 0
            self.daily_start_equity = self._compute_equity(prices)
    
    def _compute_equity(self, prices: dict[str, float]) -> float:
        equity = self.cash
        for sym, pos in self.positions.items():
            if pos.state == "FLAT":
                continue
            price = prices.get(sym, pos.entry)
            if pos.state == "LONG":
                equity += pos.qty * price
            elif pos.state == "SHORT":
                pnl = (pos.entry - price) * pos.qty
                equity += pos.entry_notional + pnl
        return equity
    
    def _can_trade(self, prices: dict[str, float]) -> tuple[bool, str]:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        if self.trades_today >= r["max_trades_per_day"]:
            return False, "max_trades_per_day"
        
        equity = self._compute_equity(prices)
        dd = (equity - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            return False, "daily_loss_limit"
        
        max_positions = port.get("max_open_positions", 2)
        open_count = sum(1 for p in self.positions.values() if p.state != "FLAT")
        if open_count >= max_positions:
            return False, "max_positions"
        
        return True, "OK"
    
    def _calculate_qty(self, price: float, stop_dist: float, prices: dict[str, float]) -> float:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        equity = self._compute_equity(prices)
        risk_usdt = equity * r["risk_pct_per_trade"]
        qty = risk_usdt / stop_dist if stop_dist > 0 else 0
        notional = qty * price
        
        min_notional = 10.0
        max_order = port.get("max_order_notional_usdt", 100.0)
        reserve_pct = port.get("reserve_cash_pct", 0.20)
        usable_cash = max(0, self.cash - (equity * reserve_pct))
        
        capped_notional = min(max(notional, min_notional), usable_cash, max_order)
        
        if capped_notional < min_notional:
            return 0.0
        
        return capped_notional / price
    
    def _open_position(
        self, 
        sym: str, 
        side: str,
        price: float, 
        atr: float,
        bb_middle: float,
        entry_type: str,
        ts: int,
        prices: dict[str, float]
    ) -> bool:
        port = self.cfg.get("portfolio", {})
        mr_cfg = self.cfg.get("mean_reversion", {})
        
        # Mean reversion uses wider stops (in case of breakout)
        stop_mult = mr_cfg.get("stop_atr_mult", 3.0)  # Wide stop
        stop_dist = stop_mult * atr
        
        min_stop_pct = port.get("min_stop_pct", 0.01)  # 1% minimum
        min_stop = price * min_stop_pct
        stop_dist = max(stop_dist, min_stop)
        
        qty = self._calculate_qty(price, stop_dist, prices)
        if qty <= 0:
            return False
        
        notional = qty * price
        entry_fee = self._calculate_fee(notional)
        self.total_fees_paid += entry_fee
        
        # Mean reversion targets the mean (middle band)
        if side == "LONG":
            stop = price - stop_dist
            target = bb_middle  # Target middle of BB
        else:
            stop = price + stop_dist
            target = bb_middle
        
        self.cash -= (notional + entry_fee)
        
        self.positions[sym] = Position(
            state=side,
            qty=qty,
            entry=price,
            entry_time=ts,
            stop=stop,
            target=target,
            entry_type=entry_type,
            entry_notional=notional,
            entry_fee=entry_fee
        )
        
        self.trades_today += 1
        
        if self.verbose:
            print(f"  🎯 {sym} {side} @ ${price:.2f} | stop=${stop:.2f} | target=${target:.2f} | {entry_type}")
        
        return True
    
    def _close_position(self, sym: str, price: float, reason: str, ts: int) -> bool:
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return False
        
        side = pos.state
        qty = pos.qty
        entry = pos.entry
        
        exit_notional = qty * price
        exit_fee = self._calculate_fee(exit_notional)
        self.total_fees_paid += exit_fee
        
        if side == "LONG":
            pnl_gross = (price - entry) * qty
        else:
            pnl_gross = (entry - price) * qty
        
        total_fees = pos.entry_fee + exit_fee
        pnl_net = pnl_gross - total_fees
        pnl_pct = (pnl_gross / (entry * qty) * 100) if entry * qty > 0 else 0
        
        trade = Trade(
            symbol=sym,
            side=side,
            entry_time=pos.entry_time,
            entry_price=entry,
            exit_time=ts,
            exit_price=price,
            qty=qty,
            pnl_gross=pnl_gross,
            pnl_net=pnl_net,
            pnl_pct=pnl_pct,
            fees_paid=total_fees,
            reason=reason,
            entry_type=pos.entry_type
        )
        self.trades.append(trade)
        
        if side == "LONG":
            self.cash += exit_notional - exit_fee
        else:
            self.cash += pos.entry_notional + pnl_gross - exit_fee
        
        self.positions[sym] = Position()
        self.cooldown[sym] = self.cfg["risk"].get("cooldown_candles", 1)
        
        if self.verbose:
            emoji = "🟢" if pnl_net > 0 else "🔴"
            print(f"  {emoji} {sym} CLOSE {side} @ ${price:.2f} | ${pnl_net:+.2f} ({pnl_pct:+.1f}%) | {reason}")
        
        return True
    
    def process_candle(self, sym: str, candle: dict, all_prices: dict[str, float]) -> Optional[str]:
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        ts = candle["close_time"]
        all_prices[sym] = price
        
        self._check_day_change(ts, all_prices)
        
        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
        
        mr_cfg = self.cfg.get("mean_reversion", {})
        out = compute(
            df,
            rsi_len=mr_cfg.get("rsi_len", 14),
            bb_len=mr_cfg.get("bb_len", 20),
            bb_std=mr_cfg.get("bb_std", 2.0),
            adx_len=mr_cfg.get("adx_len", 14),
            atr_len=mr_cfg.get("atr_len", 14)
        )
        
        if out is None:
            return None
        
        pos = self.positions[sym]
        action = None
        
        atr_val = out.get("atr")
        bb_middle = out.get("bb_middle")
        
        # === EXIT LOGIC ===
        if pos.state == "LONG":
            stop_hit = low <= pos.stop
            target_hit = high >= pos.target
            signal_exit = out.get("close_long_signal", False)
            
            if stop_hit:
                self._close_position(sym, pos.stop, "STOP", ts)
                action = "CLOSE_LONG_STOP"
            elif target_hit:
                self._close_position(sym, pos.target, "TARGET", ts)
                action = "CLOSE_LONG_TARGET"
            elif signal_exit:
                reason = out.get("close_long_reason", "SIGNAL")
                self._close_position(sym, price, reason, ts)
                action = f"CLOSE_LONG_{reason}"
        
        elif pos.state == "SHORT":
            stop_hit = high >= pos.stop
            target_hit = low <= pos.target
            signal_exit = out.get("close_short_signal", False)
            
            if stop_hit:
                self._close_position(sym, pos.stop, "STOP", ts)
                action = "CLOSE_SHORT_STOP"
            elif target_hit:
                self._close_position(sym, pos.target, "TARGET", ts)
                action = "CLOSE_SHORT_TARGET"
            elif signal_exit:
                reason = out.get("close_short_reason", "SIGNAL")
                self._close_position(sym, price, reason, ts)
                action = f"CLOSE_SHORT_{reason}"
        
        # === ENTRY LOGIC ===
        if pos.state == "FLAT" and self.cooldown[sym] == 0:
            min_quality = mr_cfg.get("min_entry_quality", 50)
            ok, direction, entry_type = should_enter(out, min_quality=min_quality)
            
            if ok and atr_val is not None and bb_middle is not None:
                can_trade, _ = self._can_trade(all_prices)
                
                if can_trade:
                    self._open_position(sym, direction, price, atr_val, bb_middle, entry_type, ts, all_prices)
                    action = f"OPEN_{direction}_{entry_type}"
        
        equity = self._compute_equity(all_prices)
        self.equity_curve.append((ts, equity))
        
        return action
    
    def run(self, klines_by_symbol: dict[str, list[dict]]) -> BacktestResult:
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        
        all_candles.sort(key=lambda x: x[0])
        
        if not all_candles:
            raise ValueError("No candles")
        
        current_prices: dict[str, float] = {}
        total_candles = 0
        
        for ts, sym, candle in all_candles:
            self.process_candle(sym, candle, current_prices)
            total_candles += 1
        
        return self._compute_results(
            symbols=list(klines_by_symbol.keys()),
            interval=self.cfg["interval"],
            total_candles=total_candles,
            start_ts=all_candles[0][0],
            end_ts=all_candles[-1][0]
        )
    
    def _compute_results(self, symbols, interval, total_candles, start_ts, end_ts) -> BacktestResult:
        final_prices = {sym: self.frames[sym]["close"].iloc[-1] for sym in symbols if not self.frames[sym].empty}
        ending_equity = self._compute_equity(final_prices)
        total_return = (ending_equity - self.starting_equity) / self.starting_equity * 100
        
        total_trades = len(self.trades)
        long_trades = [t for t in self.trades if t.side == "LONG"]
        short_trades = [t for t in self.trades if t.side == "SHORT"]
        winners = [t for t in self.trades if t.pnl_net > 0]
        losers = [t for t in self.trades if t.pnl_net <= 0]
        
        long_winners = [t for t in long_trades if t.pnl_net > 0]
        short_winners = [t for t in short_trades if t.pnl_net > 0]
        
        win_rate = (len(winners) / total_trades * 100) if total_trades > 0 else 0
        long_win_rate = (len(long_winners) / len(long_trades) * 100) if long_trades else 0
        short_win_rate = (len(short_winners) / len(short_trades) * 100) if short_trades else 0
        
        avg_win = np.mean([t.pnl_net for t in winners]) if winners else 0
        avg_loss = np.mean([t.pnl_net for t in losers]) if losers else 0
        
        total_wins = sum(t.pnl_net for t in winners)
        total_losses = abs(sum(t.pnl_net for t in losers))
        profit_factor = (total_wins / total_losses) if total_losses > 0 else float('inf')
        
        if total_trades > 0:
            expectancy = (len(winners)/total_trades * avg_win) + (len(losers)/total_trades * avg_loss)
        else:
            expectancy = 0
        
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        durations = [(t.exit_time - t.entry_time) / 3600000 for t in self.trades if t.exit_time > t.entry_time]
        avg_duration = np.mean(durations) if durations else 0
        
        max_consec = 0
        current_consec = 0
        for t in self.trades:
            if t.pnl_net <= 0:
                current_consec += 1
                max_consec = max(max_consec, current_consec)
            else:
                current_consec = 0
        
        if len(self.equity_curve) > 1:
            returns = []
            for i in range(1, len(self.equity_curve)):
                prev_eq = self.equity_curve[i-1][1]
                curr_eq = self.equity_curve[i][1]
                ret = (curr_eq - prev_eq) / prev_eq if prev_eq > 0 else 0
                returns.append(ret)
            
            if returns:
                avg_ret = np.mean(returns)
                std_ret = np.std(returns)
                interval_ms = interval_to_ms(interval)
                periods_per_year = 365 * 24 * 60 / (interval_ms / 60000)
                sharpe = (avg_ret * np.sqrt(periods_per_year)) / std_ret if std_ret > 0 else 0
            else:
                sharpe = 0
        else:
            sharpe = 0
        
        total_days = (end_ts - start_ts) / (24 * 60 * 60 * 1000) + 1
        
        return BacktestResult(
            symbol=",".join(symbols),
            interval=interval,
            start_date=datetime.fromtimestamp(start_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            end_date=datetime.fromtimestamp(end_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            total_candles=total_candles,
            total_days=int(total_days),
            starting_equity=self.starting_equity,
            ending_equity=ending_equity,
            total_return_pct=total_return,
            max_drawdown_pct=max_dd,
            total_trades=total_trades,
            long_trades=len(long_trades),
            short_trades=len(short_trades),
            winning_trades=len(winners),
            losing_trades=len(losers),
            win_rate=win_rate,
            long_win_rate=long_win_rate,
            short_win_rate=short_win_rate,
            avg_win=avg_win,
            avg_loss=avg_loss,
            profit_factor=profit_factor,
            avg_trade_duration_hours=avg_duration,
            sharpe_ratio=sharpe,
            max_consecutive_losses=max_consec,
            total_fees_paid=self.total_fees_paid,
            avg_trades_per_day=total_trades / max(total_days, 1),
            expectancy=expectancy,
            trades=self.trades,
            equity_curve=self.equity_curve,
        )


def print_results(result: BacktestResult):
    print("\n" + "="*70)
    print("📊 MEAN REVERSION BACKTEST")
    print("="*70)
    
    print(f"\n🪙 Symbols: {result.symbol}")
    print(f"⏱️  Interval: {result.interval}")
    print(f"📅 Period: {result.start_date} → {result.end_date} ({result.total_days} days)")
    
    print("\n" + "-"*50)
    print("💰 PERFORMANCE")
    print("-"*50)
    
    pnl = result.ending_equity - result.starting_equity
    emoji = "🟢" if pnl >= 0 else "🔴"
    
    print(f"Starting:     ${result.starting_equity:.2f}")
    print(f"Ending:       ${result.ending_equity:.2f}")
    print(f"{emoji} Net P&L:     ${pnl:+.2f} ({result.total_return_pct:+.2f}%)")
    print(f"💸 Fees:       ${result.total_fees_paid:.2f}")
    print(f"📉 Max DD:     {result.max_drawdown_pct:.2f}%")
    
    print("\n" + "-"*50)
    print("📈 STATISTICS")
    print("-"*50)
    
    print(f"Total Trades:   {result.total_trades}")
    print(f"  📗 LONG:      {result.long_trades} ({result.long_win_rate:.1f}% win)")
    print(f"  📕 SHORT:     {result.short_trades} ({result.short_win_rate:.1f}% win)")
    print(f"Win Rate:       {result.win_rate:.1f}%")
    print(f"Avg Win:        ${result.avg_win:.2f}")
    print(f"Avg Loss:       ${result.avg_loss:.2f}")
    pf = f"{result.profit_factor:.2f}" if result.profit_factor != float('inf') else "∞"
    print(f"Profit Factor:  {pf}")
    print(f"Expectancy:     ${result.expectancy:.2f}/trade")
    print(f"Sharpe:         {result.sharpe_ratio:.2f}")
    
    if result.trades:
        print("\n" + "-"*50)
        print("📜 LAST 15 TRADES")
        print("-"*50)
        
        for t in result.trades[-15:]:
            entry_dt = datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            emoji = "🟢" if t.pnl_net >= 0 else "🔴"
            side_emoji = "📗" if t.side == "LONG" else "📕"
            
            print(f"{side_emoji} {t.symbol} {t.side:5} | {entry_dt} | "
                  f"${t.entry_price:.2f} → ${t.exit_price:.2f} | "
                  f"{emoji} ${t.pnl_net:+.2f} | {t.reason}")
    
    print("\n" + "="*70)


def save_results(result: BacktestResult, output_dir: str = "backtest_results"):
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    summary = {
        "strategy": "mean_reversion",
        "symbol": result.symbol,
        "interval": result.interval,
        "period": f"{result.start_date} - {result.end_date}",
        "starting_equity": result.starting_equity,
        "ending_equity": result.ending_equity,
        "total_return_pct": result.total_return_pct,
        "max_drawdown_pct": result.max_drawdown_pct,
        "total_trades": result.total_trades,
        "win_rate": result.win_rate,
        "profit_factor": result.profit_factor if result.profit_factor != float('inf') else "inf",
        "expectancy": result.expectancy,
        "sharpe_ratio": result.sharpe_ratio,
    }
    
    with open(os.path.join(output_dir, f"mr_summary_{timestamp}.json"), "w") as f:
        json.dump(summary, f, indent=2)
    
    if result.trades:
        trades_data = [{
            "symbol": t.symbol,
            "side": t.side,
            "entry_type": t.entry_type,
            "entry_time": datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).isoformat(),
            "exit_time": datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).isoformat(),
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "pnl_net": t.pnl_net,
            "reason": t.reason,
        } for t in result.trades]
        
        pd.DataFrame(trades_data).to_csv(
            os.path.join(output_dir, f"mr_trades_{timestamp}.csv"), index=False
        )
    
    print(f"\n💾 Saved to {output_dir}/")


async def main():
    parser = argparse.ArgumentParser(description="Mean Reversion Backtest")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--interval", type=str)
    parser.add_argument("--symbols", type=str)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    
    args = parser.parse_args()
    
    print("📂 Loading config...")
    cfg = load_config(args.config)
    
    if args.interval:
        cfg["interval"] = args.interval
    if args.symbols:
        cfg["symbols"] = [s.strip() for s in args.symbols.split(",")]
    
    # Mean reversion defaults
    cfg.setdefault("mean_reversion", {})
    cfg["mean_reversion"].setdefault("rsi_len", 14)
    cfg["mean_reversion"].setdefault("bb_len", 20)
    cfg["mean_reversion"].setdefault("bb_std", 2.0)
    cfg["mean_reversion"].setdefault("adx_len", 14)
    cfg["mean_reversion"].setdefault("atr_len", 14)
    cfg["mean_reversion"].setdefault("stop_atr_mult", 3.0)
    cfg["mean_reversion"].setdefault("min_entry_quality", 50)
    
    cfg.setdefault("portfolio", {})
    cfg["portfolio"].setdefault("min_stop_pct", 0.01)
    cfg["portfolio"].setdefault("max_order_notional_usdt", 100.0)
    
    symbols = cfg["symbols"]
    interval = cfg["interval"]
    
    print(f"🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {interval}")
    print(f"📊 Strategy: Mean Reversion (RSI + Bollinger Bands)")
    
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=args.days)
    
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    print("\n📥 Fetching data...")
    klines_by_symbol = {}
    
    for sym in symbols:
        print(f"  {sym}...", end=" ", flush=True)
        klines = await fetch_klines(sym, interval, start_ms, end_ms)
        klines_by_symbol[sym] = klines
        print(f"{len(klines)} candles")
    
    print("\n🔄 Running backtest...")
    backtester = MeanReversionBacktest(cfg, verbose=args.verbose)
    result = backtester.run(klines_by_symbol)
    
    print_results(result)
    
    if args.save:
        save_results(result, "backtest_results")


if __name__ == "__main__":
    asyncio.run(main())

