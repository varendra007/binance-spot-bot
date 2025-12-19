#!/usr/bin/env python3
"""
Grid Trading Backtest
=====================

Profits from volatility by placing orders at preset price intervals.

How it works:
1. Divide price range into grid levels (e.g., every 0.5%)
2. When price drops to a level, BUY
3. When price rises to a level, SELL that position for profit
4. Repeat

Best for: Ranging/volatile markets
Avoid: Strong trending markets (can accumulate losses)

Target: 10-20% monthly returns in ranging markets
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
class GridOrder:
    level: float
    qty: float
    filled: bool = False


@dataclass
class GridTrade:
    symbol: str
    side: str
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    qty: float
    pnl_gross: float
    pnl_net: float
    pnl_pct: float


class GridBacktest:
    """Grid trading backtest engine."""
    
    def __init__(
        self,
        starting_equity: float = 200.0,
        grid_spacing_pct: float = 0.005,  # 0.5% between grid levels
        grid_profit_pct: float = 0.005,   # 0.5% profit per grid
        num_grids: int = 10,              # 10 grids on each side
        position_per_grid: float = 0.05,  # 5% of equity per grid position
        fee_bps: float = 13,              # 0.13% round trip
        verbose: bool = False
    ):
        self.starting_equity = starting_equity
        self.grid_spacing = grid_spacing_pct
        self.grid_profit = grid_profit_pct
        self.num_grids = num_grids
        self.pos_per_grid = position_per_grid
        self.fee_bps = fee_bps
        self.verbose = verbose
        
        self.cash = starting_equity
        self.positions: dict[str, list[dict]] = {}  # Symbol -> list of {entry, qty}
        self.grid_levels: dict[str, list[float]] = {}
        self.last_level: dict[str, int] = {}
        
        self.trades: list[GridTrade] = []
        self.equity_curve: list[tuple[int, float]] = []  # (timestamp, equity)
        self.total_fees = 0.0
    
    def _fee(self, notional: float) -> float:
        return notional * self.fee_bps / 10000
    
    def _equity(self, prices: dict[str, float]) -> float:
        eq = self.cash
        for sym, positions in self.positions.items():
            price = prices.get(sym, 0)
            for pos in positions:
                eq += pos["qty"] * price
        return eq
    
    def _init_grid(self, symbol: str, price: float):
        """Initialize grid levels around current price."""
        levels = []
        
        # Create levels below price (buy zones)
        for i in range(1, self.num_grids + 1):
            level = price * (1 - self.grid_spacing * i)
            levels.append(level)
        
        # Create levels above price (sell zones)
        for i in range(1, self.num_grids + 1):
            level = price * (1 + self.grid_spacing * i)
            levels.append(level)
        
        levels.sort()
        self.grid_levels[symbol] = levels
        
        # Find current level index
        self.last_level[symbol] = self._get_level_index(symbol, price)
        self.positions[symbol] = []
        
        if self.verbose:
            print(f"  📊 {symbol} Grid: ${min(levels):.2f} - ${max(levels):.2f} ({len(levels)} levels)")
    
    def _get_level_index(self, symbol: str, price: float) -> int:
        """Find which grid level the price is at."""
        levels = self.grid_levels.get(symbol, [])
        for i, level in enumerate(levels):
            if price < level:
                return i
        return len(levels)
    
    def _buy_at_level(self, symbol: str, price: float, timestamp: int, prices: dict[str, float]) -> bool:
        """Execute a grid buy."""
        eq = self._equity(prices)
        target_notional = eq * self.pos_per_grid
        
        # Don't use more than available cash minus reserve
        usable = max(0, self.cash - eq * 0.1)
        notional = min(target_notional, usable)
        
        if notional < 10:
            return False
        
        qty = notional / price
        fee = self._fee(notional)
        self.total_fees += fee
        self.cash -= (notional + fee)
        
        self.positions[symbol].append({
            "entry": price,
            "qty": qty,
            "target": price * (1 + self.grid_profit),
            "entry_time": timestamp
        })
        
        if self.verbose:
            print(f"    📥 BUY {symbol} @ ${price:.2f} | qty={qty:.6f} | target=${price * (1 + self.grid_profit):.2f}")
        
        return True
    
    def _check_sells(self, symbol: str, high: float, timestamp: int, prices: dict[str, float]):
        """Check if any positions can be sold for profit."""
        positions = self.positions.get(symbol, [])
        remaining = []
        
        for pos in positions:
            if high >= pos["target"]:
                # Sell at target
                sell_price = pos["target"]
                pnl_gross = (sell_price - pos["entry"]) * pos["qty"]
                exit_notional = pos["qty"] * sell_price
                fee = self._fee(exit_notional)
                self.total_fees += fee
                pnl_net = pnl_gross - fee
                pnl_pct = (sell_price - pos["entry"]) / pos["entry"] * 100
                
                self.cash += exit_notional - fee
                
                trade = GridTrade(
                    symbol=symbol,
                    side="GRID",
                    entry_time=pos.get("entry_time", timestamp),
                    exit_time=timestamp,
                    entry_price=pos["entry"],
                    exit_price=sell_price,
                    qty=pos["qty"],
                    pnl_gross=pnl_gross,
                    pnl_net=pnl_net,
                    pnl_pct=pnl_pct
                )
                self.trades.append(trade)
                
                if self.verbose:
                    print(f"    📤 SELL {symbol} @ ${sell_price:.2f} | ${pnl_net:+.2f} ({pnl_pct:+.2f}%)")
            else:
                remaining.append(pos)
        
        self.positions[symbol] = remaining
    
    def process(self, symbol: str, candle: dict, all_prices: dict[str, float]):
        """Process a candle for grid trading."""
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        timestamp = candle["close_time"]
        all_prices[symbol] = price
        
        # Initialize grid if needed
        if symbol not in self.grid_levels:
            self._init_grid(symbol, price)
            return
        
        # Check sells first
        self._check_sells(symbol, high, timestamp, all_prices)
        
        # Check for buy opportunities (price moved down to new level)
        current_level = self._get_level_index(symbol, low)
        last_level = self.last_level.get(symbol, current_level)
        
        if current_level < last_level:
            # Price dropped - buy at each level crossed
            levels = self.grid_levels[symbol]
            for i in range(current_level, last_level):
                if i < len(levels):
                    buy_price = levels[i]
                    if low <= buy_price:
                        self._buy_at_level(symbol, buy_price, timestamp, all_prices)
        
        self.last_level[symbol] = self._get_level_index(symbol, price)
        
        # Record equity with timestamp
        eq = self._equity(all_prices)
        self.equity_curve.append((timestamp, eq))
    
    def run(self, klines_by_symbol: dict[str, list[dict]]) -> dict:
        """Run grid backtest."""
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        all_candles.sort(key=lambda x: x[0])
        
        prices = {}
        for _, sym, candle in all_candles:
            self.process(sym, candle, prices)
        
        # Close remaining positions at market
        final_timestamp = all_candles[-1][0] if all_candles else 0
        for sym, positions in self.positions.items():
            for pos in positions:
                sell_price = prices.get(sym, pos["entry"])
                pnl_gross = (sell_price - pos["entry"]) * pos["qty"]
                exit_notional = pos["qty"] * sell_price
                fee = self._fee(exit_notional)
                pnl_net = pnl_gross - fee
                pnl_pct = (sell_price - pos["entry"]) / pos["entry"] * 100
                
                self.cash += exit_notional - fee
                self.total_fees += fee
                
                self.trades.append(GridTrade(
                    symbol=sym,
                    side="CLOSE",
                    entry_time=pos.get("entry_time", final_timestamp),
                    exit_time=final_timestamp,
                    entry_price=pos["entry"],
                    exit_price=sell_price,
                    qty=pos["qty"],
                    pnl_gross=pnl_gross,
                    pnl_net=pnl_net,
                    pnl_pct=pnl_pct
                ))
        
        return self._results(prices)
    
    def _results(self, final_prices: dict) -> dict:
        ending = self._equity(final_prices)
        ret = (ending - self.starting_equity) / self.starting_equity * 100
        
        grid_trades = [t for t in self.trades if t.side == "GRID"]
        close_trades = [t for t in self.trades if t.side == "CLOSE"]
        
        wins = [t for t in self.trades if t.pnl_net > 0]
        losses = [t for t in self.trades if t.pnl_net <= 0]
        
        win_rate = (len(wins) / len(self.trades) * 100) if self.trades else 0
        avg_win = np.mean([t.pnl_net for t in wins]) if wins else 0
        avg_loss = np.mean([t.pnl_net for t in losses]) if losses else 0
        
        tot_win = sum(t.pnl_net for t in wins)
        tot_loss = abs(sum(t.pnl_net for t in losses))
        pf = (tot_win / tot_loss) if tot_loss > 0 else float('inf')
        
        max_dd = 0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        return {
            "starting": self.starting_equity,
            "ending": ending,
            "return_pct": ret,
            "max_dd": max_dd,
            "total_trades": len(self.trades),
            "grid_trades": len(grid_trades),
            "close_trades": len(close_trades),
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "profit_factor": pf,
            "total_fees": self.total_fees,
            "grid_pnl": sum(t.pnl_net for t in grid_trades),
            "close_pnl": sum(t.pnl_net for t in close_trades),
        }


async def main():
    parser = argparse.ArgumentParser(description="Grid Trading Backtest")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--interval", type=str, default="5m")
    parser.add_argument("--symbols", type=str, default="BTCUSDT,ETHUSDT")
    parser.add_argument("--spacing", type=float, default=0.005, help="Grid spacing %")
    parser.add_argument("--profit", type=float, default=0.005, help="Profit per grid %")
    parser.add_argument("--grids", type=int, default=10, help="Number of grid levels")
    parser.add_argument("--pos-size", type=float, default=0.05, help="Position per grid")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--save", action="store_true")
    
    args = parser.parse_args()
    
    cfg = load_config(args.config)
    symbols = [s.strip() for s in args.symbols.split(",")]
    
    print("="*60)
    print("📊 GRID TRADING BACKTEST")
    print("="*60)
    
    print(f"\n🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {args.interval}")
    print(f"📐 Grid spacing: {args.spacing*100:.2f}%")
    print(f"💰 Profit/grid: {args.profit*100:.2f}%")
    print(f"📏 Num grids: {args.grids} on each side")
    print(f"📦 Position/grid: {args.pos_size*100:.0f}% of equity")
    
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=args.days)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    print("\n📥 Fetching data...")
    klines = {}
    for sym in symbols:
        print(f"  {sym}...", end=" ", flush=True)
        data = await fetch_klines(sym, args.interval, int(start_dt.timestamp()*1000), int(end_dt.timestamp()*1000))
        klines[sym] = data
        print(f"{len(data)} candles")
    
    print("\n🔄 Running grid backtest...")
    fee_bps = cfg.get("fees", {}).get("taker_bps", 10) + cfg.get("fees", {}).get("slippage_bps", 3)
    
    bt = GridBacktest(
        starting_equity=cfg.get("starting_bankroll_usdt", 200),
        grid_spacing_pct=args.spacing,
        grid_profit_pct=args.profit,
        num_grids=args.grids,
        position_per_grid=args.pos_size,
        fee_bps=fee_bps,
        verbose=args.verbose
    )
    
    r = bt.run(klines)
    
    # Print results
    print("\n" + "="*60)
    print("📊 GRID TRADING RESULTS")
    print("="*60)
    
    pnl = r["ending"] - r["starting"]
    emoji = "🟢" if pnl >= 0 else "🔴"
    monthly = r["return_pct"] / args.days * 30
    
    print(f"\n💰 PERFORMANCE")
    print(f"Starting:        ${r['starting']:.2f}")
    print(f"Ending:          ${r['ending']:.2f}")
    print(f"{emoji} Total P&L:      ${pnl:+.2f} ({r['return_pct']:+.2f}%)")
    print(f"📈 Monthly Est:   {monthly:+.1f}%")
    print(f"📉 Max Drawdown:  {r['max_dd']:.2f}%")
    print(f"💸 Total Fees:    ${r['total_fees']:.2f}")
    
    print(f"\n📊 TRADE BREAKDOWN")
    print(f"Total Trades:    {r['total_trades']}")
    print(f"  Grid Cycles:   {r['grid_trades']} (PnL: ${r['grid_pnl']:+.2f})")
    print(f"  Final Close:   {r['close_trades']} (PnL: ${r['close_pnl']:+.2f})")
    print(f"Win Rate:        {r['win_rate']:.1f}%")
    print(f"Avg Win:         ${r['avg_win']:.2f}")
    print(f"Avg Loss:        ${r['avg_loss']:.2f}")
    pf = f"{r['profit_factor']:.2f}" if r['profit_factor'] != float('inf') else "∞"
    print(f"Profit Factor:   {pf}")
    
    print("\n" + "="*60)
    
    if args.save:
        os.makedirs("backtest_results", exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # Save summary JSON
        with open(f"backtest_results/grid_{ts}.json", "w") as f:
            json.dump({
                "strategy": "grid",
                "strategy_type": "grid",
                "symbol": ",".join(symbols),
                "symbols": symbols,
                "interval": args.interval,
                "period": f"{args.days} days",
                "params": {
                    "spacing": args.spacing,
                    "profit": args.profit,
                    "grids": args.grids,
                    "pos_size": args.pos_size,
                },
                "starting_equity": r['starting'],
                "starting": r['starting'],
                "ending_equity": r['ending'],
                "ending": r['ending'],
                "return_pct": r["return_pct"],
                "total_return_pct": r["return_pct"],
                "monthly_est": monthly,
                "monthly_est_pct": monthly,
                "max_dd": r["max_dd"],
                "max_drawdown_pct": r["max_dd"],
                "total_trades": r["total_trades"],
                "grid_trades": r["grid_trades"],
                "close_trades": r["close_trades"],
                "win_rate": r["win_rate"],
                "avg_win": r["avg_win"],
                "avg_loss": r["avg_loss"],
                "profit_factor": r["profit_factor"] if r["profit_factor"] != float('inf') else "inf",
                "total_fees": r["total_fees"],
                "grid_pnl": r["grid_pnl"],
                "close_pnl": r["close_pnl"],
            }, f, indent=2)
        
        # Save trades CSV
        if bt.trades:
            trades_data = []
            for t in bt.trades:
                trades_data.append({
                    "symbol": t.symbol,
                    "side": t.side,
                    "entry_time": datetime.fromtimestamp(t.entry_time/1000 if t.entry_time > 1e10 else t.entry_time, tz=timezone.utc).isoformat() if hasattr(t, 'entry_time') else "",
                    "exit_time": datetime.fromtimestamp(t.exit_time/1000 if t.exit_time > 1e10 else t.exit_time, tz=timezone.utc).isoformat() if hasattr(t, 'exit_time') else "",
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "qty": t.qty,
                    "pnl_gross": t.pnl_gross,
                    "pnl_net": t.pnl_net,
                    "pnl": t.pnl_net,
                    "pnl_pct": t.pnl_pct,
                    "reason": t.side,  # GRID or CLOSE
                    "entry_type": "GRID",
                })
            
            pd.DataFrame(trades_data).to_csv(
                f"backtest_results/trades_grid_{ts}.csv",
                index=False
            )
        
        # Save equity curve CSV
        if bt.equity_curve:
            equity_data = []
            for timestamp_ms, eq in bt.equity_curve:
                equity_data.append({
                    "timestamp": datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat(),
                    "equity": eq
                })
            
            pd.DataFrame(equity_data).to_csv(
                f"backtest_results/equity_grid_{ts}.csv",
                index=False
            )
        
        print(f"💾 Saved to backtest_results/grid_{ts}.json")
        print(f"💾 Saved trades to backtest_results/trades_grid_{ts}.csv ({len(bt.trades)} trades)")
        print(f"💾 Saved equity curve to backtest_results/equity_grid_{ts}.csv ({len(bt.equity_curve)} points)")


if __name__ == "__main__":
    asyncio.run(main())

