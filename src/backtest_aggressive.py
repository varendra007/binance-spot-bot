#!/usr/bin/env python3
"""
Aggressive High-Return Backtest
===============================

Target: 10-20% monthly returns

Key differences:
- Higher risk per trade (2.5-3%)
- More trades per day (up to 15)
- Tighter stops for quick exits
- Quick profit taking
- Multiple signal confirmation

Usage:
    python -m src.backtest_aggressive --days 30 --interval 15m --save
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

from .strategy_aggressive import compute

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
            await asyncio.sleep(0.05)  # Faster requests
    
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
    confidence: int = 0


@dataclass
class Position:
    state: str = "FLAT"
    qty: float = 0.0
    entry: float = 0.0
    entry_time: int = 0
    stop: float = 0.0
    target: float = 0.0
    trail: float = 0.0
    best_price: float = 0.0
    entry_type: str = ""
    confidence: int = 0
    entry_notional: float = 0.0
    entry_fee: float = 0.0


class AggressiveBacktest:
    """High-frequency aggressive backtest engine."""
    
    def __init__(self, cfg: dict, verbose: bool = False):
        self.cfg = cfg
        self.verbose = verbose
        self.starting_equity = float(cfg.get("starting_bankroll_usdt", 200))
        
        # AGGRESSIVE PARAMETERS
        self.risk_per_trade = cfg.get("aggressive", {}).get("risk_per_trade", 0.025)  # 2.5%
        self.max_trades_day = cfg.get("aggressive", {}).get("max_trades_day", 15)
        self.daily_loss_limit = cfg.get("aggressive", {}).get("daily_loss_limit", 0.08)  # 8%
        self.min_confidence = cfg.get("aggressive", {}).get("min_confidence", 50)
        self.stop_atr_mult = cfg.get("aggressive", {}).get("stop_atr_mult", 1.2)  # Tighter
        self.target_atr_mult = cfg.get("aggressive", {}).get("target_atr_mult", 1.5)  # Quick TP
        self.trail_atr_mult = cfg.get("aggressive", {}).get("trail_atr_mult", 1.0)  # Tight trail
        
        # Fees
        fees = cfg.get("fees", {})
        self.fee_bps = fees.get("taker_bps", 10) + fees.get("slippage_bps", 3)
        
        # State
        self.cash = self.starting_equity
        self.positions: dict[str, Position] = {}
        self.frames: dict[str, pd.DataFrame] = {}
        self.cooldown: dict[str, int] = {}
        
        # Daily tracking
        self.current_day: Optional[date] = None
        self.trades_today = 0
        self.daily_start_equity = self.starting_equity
        self.wins_today = 0
        self.losses_today = 0
        
        # Results
        self.trades: list[Trade] = []
        self.equity_curve: list[tuple[int, float]] = []
        self.total_fees = 0.0
        
        for sym in cfg["symbols"]:
            self.positions[sym] = Position()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            self.cooldown[sym] = 0
    
    def _fee(self, notional: float) -> float:
        return notional * self.fee_bps / 10000
    
    def _equity(self, prices: dict[str, float]) -> float:
        eq = self.cash
        for sym, pos in self.positions.items():
            if pos.state == "FLAT":
                continue
            p = prices.get(sym, pos.entry)
            if pos.state == "LONG":
                eq += pos.qty * p
            else:
                eq += pos.entry_notional + (pos.entry - p) * pos.qty
        return eq
    
    def _check_day(self, ts: int, prices: dict[str, float]):
        day = ts_to_date(ts)
        if self.current_day is None:
            self.current_day = day
            return
        if day != self.current_day:
            if self.verbose:
                eq = self._equity(prices)
                daily_pnl = eq - self.daily_start_equity
                print(f"📅 {day} | Trades: {self.trades_today} | W:{self.wins_today} L:{self.losses_today} | PnL: ${daily_pnl:+.2f}")
            
            self.current_day = day
            self.trades_today = 0
            self.wins_today = 0
            self.losses_today = 0
            self.daily_start_equity = self._equity(prices)
    
    def _can_trade(self, prices: dict[str, float]) -> tuple[bool, str]:
        if self.trades_today >= self.max_trades_day:
            return False, "max_trades"
        
        eq = self._equity(prices)
        dd = (eq - self.daily_start_equity) / max(self.daily_start_equity, 1)
        if dd <= -self.daily_loss_limit:
            return False, "daily_limit"
        
        open_count = sum(1 for p in self.positions.values() if p.state != "FLAT")
        if open_count >= 2:
            return False, "max_positions"
        
        return True, "OK"
    
    def _calc_qty(self, price: float, stop_dist: float, prices: dict[str, float]) -> float:
        eq = self._equity(prices)
        risk = eq * self.risk_per_trade
        qty = risk / stop_dist if stop_dist > 0 else 0
        notional = qty * price
        
        min_n = 10.0
        max_n = min(eq * 0.4, 100.0)  # Max 40% of equity per trade
        usable = max(0, self.cash - eq * 0.1)  # Keep 10% reserve
        
        capped = min(max(notional, min_n), usable, max_n)
        return capped / price if capped >= min_n else 0.0
    
    def _open(self, sym: str, side: str, price: float, atr: float, 
              entry_type: str, confidence: int, ts: int, prices: dict[str, float]) -> bool:
        
        stop_dist = max(self.stop_atr_mult * atr, price * 0.004)  # Min 0.4% stop
        
        qty = self._calc_qty(price, stop_dist, prices)
        if qty <= 0:
            return False
        
        notional = qty * price
        fee = self._fee(notional)
        self.total_fees += fee
        self.cash -= (notional + fee)
        
        if side == "LONG":
            stop = price - stop_dist
            target = price + self.target_atr_mult * atr
            trail = price - self.trail_atr_mult * atr
        else:
            stop = price + stop_dist
            target = price - self.target_atr_mult * atr
            trail = price + self.trail_atr_mult * atr
        
        self.positions[sym] = Position(
            state=side,
            qty=qty,
            entry=price,
            entry_time=ts,
            stop=stop,
            target=target,
            trail=trail,
            best_price=price,
            entry_type=entry_type,
            confidence=confidence,
            entry_notional=notional,
            entry_fee=fee
        )
        
        self.trades_today += 1
        
        if self.verbose:
            print(f"    🎯 {sym} {side} C{confidence} @ ${price:.2f} | stop=${stop:.2f} | {entry_type}")
        
        return True
    
    def _close(self, sym: str, price: float, reason: str, ts: int) -> bool:
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return False
        
        exit_n = pos.qty * price
        fee = self._fee(exit_n)
        self.total_fees += fee
        
        if pos.state == "LONG":
            pnl = (price - pos.entry) * pos.qty
        else:
            pnl = (pos.entry - price) * pos.qty
        
        pnl_net = pnl - pos.entry_fee - fee
        pnl_pct = (pnl / (pos.entry * pos.qty) * 100) if pos.entry * pos.qty > 0 else 0
        
        if pnl_net > 0:
            self.wins_today += 1
        else:
            self.losses_today += 1
        
        trade = Trade(
            symbol=sym,
            side=pos.state,
            entry_time=pos.entry_time,
            entry_price=pos.entry,
            exit_time=ts,
            exit_price=price,
            qty=pos.qty,
            pnl_gross=pnl,
            pnl_net=pnl_net,
            pnl_pct=pnl_pct,
            fees_paid=pos.entry_fee + fee,
            reason=reason,
            entry_type=pos.entry_type,
            confidence=pos.confidence
        )
        self.trades.append(trade)
        
        if pos.state == "LONG":
            self.cash += exit_n - fee
        else:
            self.cash += pos.entry_notional + pnl - fee
        
        self.positions[sym] = Position()
        self.cooldown[sym] = 1  # Quick cooldown
        
        if self.verbose:
            emoji = "🟢" if pnl_net > 0 else "🔴"
            print(f"    {emoji} {sym} EXIT {pos.state} @ ${price:.2f} | ${pnl_net:+.2f} ({pnl_pct:+.1f}%) | {reason}")
        
        return True
    
    def _update_trail(self, sym: str, high: float, low: float, atr: float):
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return
        
        if pos.state == "LONG":
            if high > pos.best_price:
                pos.best_price = high
                new_trail = high - self.trail_atr_mult * atr
                if new_trail > pos.trail:
                    pos.trail = new_trail
        else:
            if pos.best_price == 0 or low < pos.best_price:
                pos.best_price = low
                new_trail = low + self.trail_atr_mult * atr
                if pos.trail == 0 or new_trail < pos.trail:
                    pos.trail = new_trail
        
        self.positions[sym] = pos
    
    def process(self, sym: str, candle: dict, all_prices: dict[str, float]):
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        ts = candle["close_time"]
        all_prices[sym] = price
        
        self._check_day(ts, all_prices)
        
        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
        
        out = compute(df)
        if out is None:
            return
        
        atr = out.get("atr")
        pos = self.positions[sym]
        
        # Update trailing stop
        if atr and pos.state != "FLAT":
            self._update_trail(sym, high, low, atr)
        
        # === EXITS ===
        if pos.state == "LONG":
            # Priority: trail > stop > target > signal
            if pos.trail > 0 and low <= pos.trail:
                self._close(sym, pos.trail, "TRAIL", ts)
            elif low <= pos.stop:
                self._close(sym, pos.stop, "STOP", ts)
            elif high >= pos.target:
                self._close(sym, pos.target, "TARGET", ts)
            elif out.get("close_long"):
                self._close(sym, price, out.get("exit_reason", "SIGNAL"), ts)
        
        elif pos.state == "SHORT":
            if pos.trail > 0 and high >= pos.trail:
                self._close(sym, pos.trail, "TRAIL", ts)
            elif high >= pos.stop:
                self._close(sym, pos.stop, "STOP", ts)
            elif low <= pos.target:
                self._close(sym, pos.target, "TARGET", ts)
            elif out.get("close_short"):
                self._close(sym, price, out.get("exit_reason", "SIGNAL"), ts)
        
        # === ENTRIES ===
        if pos.state == "FLAT" and self.cooldown[sym] == 0 and atr:
            confidence = out.get("confidence", 0)
            direction = out.get("direction", "NEUTRAL")
            entry_type = out.get("entry_type", "")
            
            if confidence >= self.min_confidence and direction in ("LONG", "SHORT"):
                can, _ = self._can_trade(all_prices)
                if can:
                    self._open(sym, direction, price, atr, entry_type, confidence, ts, all_prices)
        
        eq = self._equity(all_prices)
        self.equity_curve.append((ts, eq))
    
    def run(self, klines_by_symbol: dict[str, list[dict]]):
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        all_candles.sort(key=lambda x: x[0])
        
        if not all_candles:
            raise ValueError("No candles")
        
        prices: dict[str, float] = {}
        
        for ts, sym, candle in all_candles:
            self.process(sym, candle, prices)
        
        return self._results(
            list(klines_by_symbol.keys()),
            all_candles[0][0],
            all_candles[-1][0]
        )
    
    def _results(self, symbols, start_ts, end_ts) -> dict:
        final_prices = {s: self.frames[s]["close"].iloc[-1] for s in symbols if not self.frames[s].empty}
        ending = self._equity(final_prices)
        ret = (ending - self.starting_equity) / self.starting_equity * 100
        
        total = len(self.trades)
        wins = [t for t in self.trades if t.pnl_net > 0]
        losses = [t for t in self.trades if t.pnl_net <= 0]
        longs = [t for t in self.trades if t.side == "LONG"]
        shorts = [t for t in self.trades if t.side == "SHORT"]
        
        win_rate = (len(wins) / total * 100) if total > 0 else 0
        avg_win = np.mean([t.pnl_net for t in wins]) if wins else 0
        avg_loss = np.mean([t.pnl_net for t in losses]) if losses else 0
        
        tot_win = sum(t.pnl_net for t in wins)
        tot_loss = abs(sum(t.pnl_net for t in losses))
        pf = (tot_win / tot_loss) if tot_loss > 0 else float('inf')
        
        expectancy = (len(wins)/total * avg_win) + (len(losses)/total * avg_loss) if total > 0 else 0
        
        max_dd = 0.0
        peak = self.starting_equity
        for _, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        total_days = max(1, int((end_ts - start_ts) / (24 * 60 * 60 * 1000)) + 1)
        
        # Calculate by entry type
        by_type = {}
        for t in self.trades:
            et = t.entry_type
            if et not in by_type:
                by_type[et] = {"wins": 0, "losses": 0, "pnl": 0}
            if t.pnl_net > 0:
                by_type[et]["wins"] += 1
            else:
                by_type[et]["losses"] += 1
            by_type[et]["pnl"] += t.pnl_net
        
        return {
            "starting_equity": self.starting_equity,
            "ending_equity": ending,
            "total_return_pct": ret,
            "max_drawdown_pct": max_dd,
            "total_trades": total,
            "long_trades": len(longs),
            "short_trades": len(shorts),
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "profit_factor": pf,
            "expectancy": expectancy,
            "total_fees": self.total_fees,
            "total_days": total_days,
            "trades_per_day": total / total_days,
            "by_entry_type": by_type,
            "trades": self.trades,
            "equity_curve": self.equity_curve,
        }


def print_results(r: dict, interval: str, symbols: list):
    print("\n" + "="*70)
    print("🚀 AGGRESSIVE HIGH-RETURN BACKTEST")
    print("="*70)
    
    print(f"\n🪙 Symbols: {', '.join(symbols)}")
    print(f"⏱️  Interval: {interval}")
    print(f"📅 Days: {r['total_days']}")
    
    print("\n" + "-"*50)
    print("💰 PERFORMANCE")
    print("-"*50)
    
    pnl = r['ending_equity'] - r['starting_equity']
    emoji = "🟢" if pnl >= 0 else "🔴"
    monthly_ret = r['total_return_pct'] / max(r['total_days'], 1) * 30
    
    print(f"Starting:       ${r['starting_equity']:.2f}")
    print(f"Ending:         ${r['ending_equity']:.2f}")
    print(f"{emoji} Total P&L:     ${pnl:+.2f} ({r['total_return_pct']:+.2f}%)")
    print(f"📈 Monthly Est: {monthly_ret:+.1f}%")
    print(f"💸 Total Fees:  ${r['total_fees']:.2f}")
    print(f"📉 Max DD:      {r['max_drawdown_pct']:.2f}%")
    
    print("\n" + "-"*50)
    print("📊 STATISTICS")
    print("-"*50)
    
    print(f"Total Trades:   {r['total_trades']}")
    print(f"  📗 LONG:      {r['long_trades']}")
    print(f"  📕 SHORT:     {r['short_trades']}")
    print(f"Trades/Day:     {r['trades_per_day']:.1f}")
    print(f"Win Rate:       {r['win_rate']:.1f}%")
    print(f"Avg Win:        ${r['avg_win']:.2f}")
    print(f"Avg Loss:       ${r['avg_loss']:.2f}")
    pf = f"{r['profit_factor']:.2f}" if r['profit_factor'] != float('inf') else "∞"
    print(f"Profit Factor:  {pf}")
    print(f"Expectancy:     ${r['expectancy']:.2f}/trade")
    
    # By entry type
    if r.get("by_entry_type"):
        print("\n" + "-"*50)
        print("📈 BY ENTRY TYPE")
        print("-"*50)
        
        for et, stats in r["by_entry_type"].items():
            total_et = stats["wins"] + stats["losses"]
            wr = (stats["wins"] / total_et * 100) if total_et > 0 else 0
            print(f"{et:20} | {total_et:3} trades | WR: {wr:.0f}% | PnL: ${stats['pnl']:+.2f}")
    
    print("\n" + "="*70)


def save_results(r: dict, interval: str, symbols: list, output_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    summary = {
        "strategy": "aggressive",
        "symbols": symbols,
        "interval": interval,
        "total_return_pct": r["total_return_pct"],
        "monthly_est_pct": r["total_return_pct"] / max(r["total_days"], 1) * 30,
        "max_drawdown_pct": r["max_drawdown_pct"],
        "total_trades": r["total_trades"],
        "win_rate": r["win_rate"],
        "profit_factor": r["profit_factor"] if r["profit_factor"] != float('inf') else "inf",
        "expectancy": r["expectancy"],
        "by_entry_type": r.get("by_entry_type", {}),
    }
    
    with open(os.path.join(output_dir, f"aggressive_{ts}.json"), "w") as f:
        json.dump(summary, f, indent=2)
    
    if r["trades"]:
        trades_data = [{
            "symbol": t.symbol,
            "side": t.side,
            "entry_type": t.entry_type,
            "confidence": t.confidence,
            "entry_time": datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).isoformat(),
            "exit_time": datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).isoformat(),
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "pnl_net": t.pnl_net,
            "pnl_pct": t.pnl_pct,
            "reason": t.reason,
        } for t in r["trades"]]
        
        pd.DataFrame(trades_data).to_csv(
            os.path.join(output_dir, f"aggressive_trades_{ts}.csv"), index=False
        )
    
    print(f"\n💾 Saved to {output_dir}/")


async def main():
    parser = argparse.ArgumentParser(description="Aggressive Backtest")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--interval", type=str, default="15m")
    parser.add_argument("--symbols", type=str, default="BTCUSDT,ETHUSDT")
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    
    # Aggressive parameters
    parser.add_argument("--risk", type=float, default=0.025, help="Risk per trade (0.025 = 2.5%)")
    parser.add_argument("--max-trades", type=int, default=15, help="Max trades per day")
    parser.add_argument("--min-conf", type=int, default=50, help="Min confidence score")
    
    args = parser.parse_args()
    
    print("📂 Loading config...")
    cfg = load_config(args.config)
    
    cfg["symbols"] = [s.strip() for s in args.symbols.split(",")]
    cfg["interval"] = args.interval
    
    # Set aggressive parameters
    cfg["aggressive"] = {
        "risk_per_trade": args.risk,
        "max_trades_day": args.max_trades,
        "min_confidence": args.min_conf,
        "daily_loss_limit": 0.08,
        "stop_atr_mult": 1.2,
        "target_atr_mult": 1.5,
        "trail_atr_mult": 1.0,
    }
    
    symbols = cfg["symbols"]
    interval = cfg["interval"]
    
    print(f"🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {interval}")
    print(f"⚡ Risk/Trade: {args.risk*100:.1f}%")
    print(f"📊 Max Trades/Day: {args.max_trades}")
    print(f"🎯 Min Confidence: {args.min_conf}")
    
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=args.days)
    
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    print("\n📥 Fetching data...")
    klines = {}
    
    for sym in symbols:
        print(f"  {sym}...", end=" ", flush=True)
        data = await fetch_klines(sym, interval, start_ms, end_ms)
        klines[sym] = data
        print(f"{len(data)} candles")
    
    print("\n🔄 Running aggressive backtest...")
    bt = AggressiveBacktest(cfg, verbose=args.verbose)
    result = bt.run(klines)
    
    print_results(result, interval, symbols)
    
    if args.save:
        save_results(result, interval, symbols, "backtest_results")


if __name__ == "__main__":
    asyncio.run(main())

