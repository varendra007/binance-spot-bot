#!/usr/bin/env python3
"""
Scalping Backtest
=================

Simple rules:
- Entry: Extreme RSI + BB touch + Volume spike
- Exit: Quick TP (0.8%) or Tight Stop (0.4%) or Max 3 candles
- Position: 5% of equity per trade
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
from dataclasses import dataclass
from typing import Optional
import json

from .strategy_scalp import compute

def load_config(path: str = "config.yaml") -> dict:
    with open(path, "r") as f:
        return yaml.safe_load(f)

async def fetch_klines(symbol, interval, start_time, end_time, base_url="https://api.binance.com"):
    all_klines = []
    current_start = start_time
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        while current_start < end_time:
            params = {"symbol": symbol, "interval": interval, "startTime": current_start, "endTime": end_time, "limit": 1000}
            resp = await client.get(f"{base_url}/api/v3/klines", params=params)
            resp.raise_for_status()
            data = resp.json()
            if not data:
                break
            
            for k in data:
                all_klines.append({
                    "open_time": k[0], "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]), "volume": float(k[5]), "close_time": k[6],
                })
            current_start = data[-1][6] + 1
            await asyncio.sleep(0.05)
    return all_klines


@dataclass
class Trade:
    symbol: str
    side: str
    entry_price: float
    exit_price: float
    pnl_pct: float
    pnl_net: float
    reason: str
    entry_type: str
    candles_held: int


@dataclass
class Position:
    state: str = "FLAT"
    entry: float = 0.0
    qty: float = 0.0
    stop: float = 0.0
    tp: float = 0.0
    entry_type: str = ""
    candles: int = 0
    notional: float = 0.0


class ScalpBacktest:
    def __init__(self, cfg: dict, tp_pct: float = 0.008, stop_pct: float = 0.004, 
                 max_candles: int = 3, pos_size: float = 0.05, verbose: bool = False):
        self.cfg = cfg
        self.tp_pct = tp_pct
        self.stop_pct = stop_pct
        self.max_candles = max_candles
        self.pos_size = pos_size
        self.verbose = verbose
        
        self.starting = float(cfg.get("starting_bankroll_usdt", 200))
        self.fee_bps = cfg.get("fees", {}).get("taker_bps", 10) + cfg.get("fees", {}).get("slippage_bps", 3)
        
        self.cash = self.starting
        self.positions: dict[str, Position] = {}
        self.frames: dict[str, pd.DataFrame] = {}
        
        self.trades: list[Trade] = []
        self.equity: list[float] = [self.starting]
        self.total_fees = 0.0
        
        for sym in cfg["symbols"]:
            self.positions[sym] = Position()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    
    def _fee(self, notional):
        return notional * self.fee_bps / 10000
    
    def _equity(self, prices):
        eq = self.cash
        for sym, pos in self.positions.items():
            if pos.state != "FLAT":
                p = prices.get(sym, pos.entry)
                if pos.state == "LONG":
                    eq += pos.qty * p
                else:
                    eq += pos.notional + (pos.entry - p) * pos.qty
        return eq
    
    def _open(self, sym: str, side: str, price: float, entry_type: str, prices: dict):
        eq = self._equity(prices)
        notional = eq * self.pos_size
        
        if notional < 10:
            return False
        
        usable = max(0, self.cash - eq * 0.1)
        notional = min(notional, usable)
        
        if notional < 10:
            return False
        
        qty = notional / price
        fee = self._fee(notional)
        self.total_fees += fee
        self.cash -= (notional + fee)
        
        if side == "LONG":
            stop = price * (1 - self.stop_pct)
            tp = price * (1 + self.tp_pct)
        else:
            stop = price * (1 + self.stop_pct)
            tp = price * (1 - self.tp_pct)
        
        self.positions[sym] = Position(
            state=side, entry=price, qty=qty, stop=stop, tp=tp,
            entry_type=entry_type, candles=0, notional=notional
        )
        
        if self.verbose:
            print(f"  🎯 {sym} {side} @ ${price:.2f} | TP=${tp:.2f} | Stop=${stop:.2f} | {entry_type}")
        
        return True
    
    def _close(self, sym: str, price: float, reason: str, prices: dict):
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return
        
        exit_n = pos.qty * price
        fee = self._fee(exit_n)
        self.total_fees += fee
        
        if pos.state == "LONG":
            pnl = (price - pos.entry) * pos.qty
        else:
            pnl = (pos.entry - price) * pos.qty
        
        pnl_pct = ((price - pos.entry) / pos.entry * 100) if pos.state == "LONG" else ((pos.entry - price) / pos.entry * 100)
        pnl_net = pnl - fee - self._fee(pos.notional)
        
        if pos.state == "LONG":
            self.cash += exit_n - fee
        else:
            self.cash += pos.notional + pnl - fee
        
        trade = Trade(
            symbol=sym, side=pos.state, entry_price=pos.entry, exit_price=price,
            pnl_pct=pnl_pct, pnl_net=pnl_net, reason=reason,
            entry_type=pos.entry_type, candles_held=pos.candles
        )
        self.trades.append(trade)
        
        if self.verbose:
            emoji = "🟢" if pnl_net > 0 else "🔴"
            print(f"  {emoji} {sym} EXIT {pos.state} @ ${price:.2f} | {pnl_pct:+.2f}% | ${pnl_net:+.2f} | {reason}")
        
        self.positions[sym] = Position()
    
    def process(self, sym: str, candle: dict, all_prices: dict):
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        all_prices[sym] = price
        
        out = compute(df)
        if out is None:
            return
        
        pos = self.positions[sym]
        
        # Exit logic
        if pos.state == "LONG":
            pos.candles += 1
            if high >= pos.tp:
                self._close(sym, pos.tp, "TP", all_prices)
            elif low <= pos.stop:
                self._close(sym, pos.stop, "STOP", all_prices)
            elif pos.candles >= self.max_candles:
                self._close(sym, price, "TIME", all_prices)
            else:
                self.positions[sym] = pos
        
        elif pos.state == "SHORT":
            pos.candles += 1
            if low <= pos.tp:
                self._close(sym, pos.tp, "TP", all_prices)
            elif high >= pos.stop:
                self._close(sym, pos.stop, "STOP", all_prices)
            elif pos.candles >= self.max_candles:
                self._close(sym, price, "TIME", all_prices)
            else:
                self.positions[sym] = pos
        
        # Entry logic
        pos = self.positions[sym]  # Refresh
        if pos.state == "FLAT":
            direction = out.get("direction", "NEUTRAL")
            entry_type = out.get("entry_type", "")
            
            if direction in ("LONG", "SHORT") and entry_type:
                open_cnt = sum(1 for p in self.positions.values() if p.state != "FLAT")
                if open_cnt < 2:
                    self._open(sym, direction, price, entry_type, all_prices)
        
        self.equity.append(self._equity(all_prices))
    
    def run(self, klines_by_symbol: dict):
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        all_candles.sort(key=lambda x: x[0])
        
        prices = {}
        for _, sym, candle in all_candles:
            self.process(sym, candle, prices)
        
        return self._results()
    
    def _results(self):
        ending = self.equity[-1] if self.equity else self.starting
        ret = (ending - self.starting) / self.starting * 100
        
        total = len(self.trades)
        wins = [t for t in self.trades if t.pnl_net > 0]
        losses = [t for t in self.trades if t.pnl_net <= 0]
        
        win_rate = (len(wins) / total * 100) if total > 0 else 0
        avg_win = np.mean([t.pnl_net for t in wins]) if wins else 0
        avg_loss = np.mean([t.pnl_net for t in losses]) if losses else 0
        
        tot_win = sum(t.pnl_net for t in wins)
        tot_loss = abs(sum(t.pnl_net for t in losses))
        pf = (tot_win / tot_loss) if tot_loss > 0 else float('inf')
        
        max_dd = 0
        peak = self.starting
        for eq in self.equity:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        # By entry type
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
            "starting": self.starting,
            "ending": ending,
            "return_pct": ret,
            "max_dd": max_dd,
            "total_trades": total,
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "profit_factor": pf,
            "total_fees": self.total_fees,
            "by_type": by_type,
            "trades": self.trades,
        }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--interval", type=str, default="5m")
    parser.add_argument("--symbols", type=str, default="BTCUSDT,ETHUSDT")
    parser.add_argument("--tp", type=float, default=0.008, help="Take profit %")
    parser.add_argument("--stop", type=float, default=0.004, help="Stop loss %")
    parser.add_argument("--max-candles", type=int, default=3)
    parser.add_argument("--pos-size", type=float, default=0.05, help="Position size as % of equity")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--save", action="store_true")
    
    args = parser.parse_args()
    
    cfg = load_config(args.config)
    cfg["symbols"] = [s.strip() for s in args.symbols.split(",")]
    
    print(f"🪙 Symbols: {cfg['symbols']}")
    print(f"⏱️  Interval: {args.interval}")
    print(f"📊 TP: {args.tp*100:.1f}% | Stop: {args.stop*100:.1f}% | Max candles: {args.max_candles}")
    print(f"💰 Position: {args.pos_size*100:.0f}% of equity")
    
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=args.days)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    print("\n📥 Fetching data...")
    klines = {}
    for sym in cfg["symbols"]:
        print(f"  {sym}...", end=" ", flush=True)
        data = await fetch_klines(sym, args.interval, int(start_dt.timestamp()*1000), int(end_dt.timestamp()*1000))
        klines[sym] = data
        print(f"{len(data)} candles")
    
    print("\n🔄 Running scalp backtest...")
    bt = ScalpBacktest(cfg, tp_pct=args.tp, stop_pct=args.stop, max_candles=args.max_candles, 
                       pos_size=args.pos_size, verbose=args.verbose)
    r = bt.run(klines)
    
    # Print results
    print("\n" + "="*60)
    print("📈 SCALPING BACKTEST RESULTS")
    print("="*60)
    
    pnl = r["ending"] - r["starting"]
    emoji = "🟢" if pnl >= 0 else "🔴"
    monthly = r["return_pct"] / args.days * 30
    
    print(f"\nStarting:      ${r['starting']:.2f}")
    print(f"Ending:        ${r['ending']:.2f}")
    print(f"{emoji} P&L:          ${pnl:+.2f} ({r['return_pct']:+.2f}%)")
    print(f"📈 Monthly Est: {monthly:+.1f}%")
    print(f"📉 Max DD:      {r['max_dd']:.2f}%")
    print(f"💸 Fees:        ${r['total_fees']:.2f}")
    
    print(f"\nTotal Trades:  {r['total_trades']}")
    print(f"Win Rate:      {r['win_rate']:.1f}%")
    print(f"Avg Win:       ${r['avg_win']:.2f}")
    print(f"Avg Loss:      ${r['avg_loss']:.2f}")
    pf = f"{r['profit_factor']:.2f}" if r['profit_factor'] != float('inf') else "∞"
    print(f"Profit Factor: {pf}")
    
    if r.get("by_type"):
        print("\n--- BY ENTRY TYPE ---")
        for et, stats in r["by_type"].items():
            total_et = stats["wins"] + stats["losses"]
            wr = (stats["wins"] / total_et * 100) if total_et > 0 else 0
            print(f"{et:20} | {total_et:3} | WR: {wr:.0f}% | PnL: ${stats['pnl']:+.2f}")
    
    print("\n" + "="*60)
    
    if args.save:
        os.makedirs("backtest_results", exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        with open(f"backtest_results/scalp_{ts}.json", "w") as f:
            json.dump({
                "return_pct": r["return_pct"],
                "monthly_est": monthly,
                "max_dd": r["max_dd"],
                "total_trades": r["total_trades"],
                "win_rate": r["win_rate"],
                "profit_factor": r["profit_factor"] if r["profit_factor"] != float('inf') else "inf",
                "by_type": r.get("by_type", {})
            }, f, indent=2)
        print(f"💾 Saved to backtest_results/scalp_{ts}.json")


if __name__ == "__main__":
    asyncio.run(main())

