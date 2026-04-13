#!/usr/bin/env python3
"""
Dynamic Grid Trading Backtest
=============================

This backtest implements the Dynamic Grid‑Based Trading (DGT) strategy described
in the accompanying research report.  Like the static grid backtest, it places
buy orders at regular intervals below the current price and sell orders above.
However, when the market price moves outside of the grid's range, the bot
calculates the value of any open positions at the breakout price, closes them
and re‑centers a new grid around the breakout price.  This ensures the bot
continues trading through large moves rather than leaving residual positions
unclosed.

Usage:
    python -m src.backtest_dynamic_grid --days 30 --spacing 0.003 --profit 0.003

The command‑line arguments mirror those of `backtest_grid.py` but the
implementation differs in how breakouts are handled.

Key parameters:
    --spacing     grid spacing as a decimal (e.g., 0.003 for 0.3 %)
    --profit      profit target per level (same as spacing by default)
    --grids       number of grid levels on each side of the centre
    --pos-size    fraction of equity allocated to each level

See the associated report for a detailed explanation of the DGT algorithm and
the rationale behind the parameter choices.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple

import httpx
import numpy as np
import yaml


def load_config(path: str = "config.yaml") -> dict:
    """Load YAML configuration file."""
    with open(path, "r") as f:
        return yaml.safe_load(f)


async def fetch_klines(
    symbol: str,
    interval: str,
    start_time: int,
    end_time: int,
    base_url: str = "https://api.binance.com"
) -> List[Dict]:
    """Fetch historical klines from Binance API.  Returns a list of candle dicts."""
    all_klines: List[Dict] = []
    current_start = start_time
    async with httpx.AsyncClient(timeout=30.0) as client:
        while current_start < end_time:
            params = {
                "symbol": symbol,
                "interval": interval,
                "startTime": current_start,
                "endTime": end_time,
                "limit": 1000,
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
            await asyncio.sleep(0.05)
    return all_klines


@dataclass
class GridTrade:
    """Record of an individual grid trade."""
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


class DynamicGridBacktest:
    """
    Grid trading backtest engine with dynamic resets.  When the price breaks
    outside of the grid range, the engine closes all open positions at the
    breakout price, realises profits/losses, re‑centres the grid and
    continues trading.
    """

    def __init__(
        self,
        starting_equity: float = 200.0,
        grid_spacing_pct: float = 0.005,
        grid_profit_pct: float = 0.005,
        num_grids: int = 10,
        position_per_grid: float = 0.05,
        fee_bps: float = 13,
        verbose: bool = False,
    ):
        self.starting_equity = starting_equity
        self.grid_spacing = grid_spacing_pct
        self.grid_profit = grid_profit_pct
        self.num_grids = num_grids
        self.pos_per_grid = position_per_grid
        self.fee_bps = fee_bps
        self.verbose = verbose

        # Cash in USDT
        self.cash: float = starting_equity
        # Open positions per symbol: list of dicts with entry, qty, target
        self.positions: Dict[str, List[Dict]] = {}
        # Grid levels per symbol
        self.grid_levels: Dict[str, List[float]] = {}
        # Last grid index per symbol
        self.last_level: Dict[str, int] = {}
        # Dynamic grid boundaries per symbol
        self.lower_bound: Dict[str, float] = {}
        self.upper_bound: Dict[str, float] = {}

        # Trade log and equity curve
        self.trades: List[GridTrade] = []
        self.equity_curve: List[Tuple[int, float]] = []  # (timestamp, equity)
        self.total_fees: float = 0.0

    def _fee(self, notional: float) -> float:
        """Calculate fee paid on a notional amount (round trip)."""
        return notional * self.fee_bps / 10000

    def _equity(self, prices: Dict[str, float]) -> float:
        """Return total equity across cash and positions."""
        eq = self.cash
        for sym, positions in self.positions.items():
            price = prices.get(sym, 0)
            for pos in positions:
                eq += pos["qty"] * price
        return eq

    def _init_grid(self, symbol: str, price: float) -> None:
        """Initialise grid levels and boundaries around the provided price."""
        levels: List[float] = []
        # Buy levels below centre
        for i in range(1, self.num_grids + 1):
            levels.append(price * (1 - self.grid_spacing * i))
        # Sell levels above centre
        for i in range(1, self.num_grids + 1):
            levels.append(price * (1 + self.grid_spacing * i))
        levels.sort()
        self.grid_levels[symbol] = levels
        # Set boundaries for dynamic resets
        self.lower_bound[symbol] = min(levels)
        self.upper_bound[symbol] = max(levels)
        # Store current level index and reset positions list
        self.last_level[symbol] = self._get_level_index(symbol, price)
        self.positions[symbol] = []
        if self.verbose:
            print(f"  📊 {symbol} Dynamic Grid initialised: ${self.lower_bound[symbol]:.2f} – ${self.upper_bound[symbol]:.2f} ({len(levels)} levels)")

    def _get_level_index(self, symbol: str, price: float) -> int:
        """Find the index of the grid level corresponding to a price."""
        levels = self.grid_levels.get(symbol, [])
        for i, level in enumerate(levels):
            if price < level:
                return i
        return len(levels)

    def _buy_at_level(self, symbol: str, price: float, timestamp: int, prices: Dict[str, float]) -> bool:
        """Execute a buy order at a given grid price."""
        eq = self._equity(prices)
        target_notional = eq * self.pos_per_grid
        # Reserve 10 % cash buffer
        usable = max(0.0, self.cash - eq * 0.1)
        notional = min(target_notional, usable)
        if notional < 10:  # Skip tiny orders to avoid noise
            return False
        qty = notional / price
        fee = self._fee(notional)
        self.total_fees += fee
        self.cash -= (notional + fee)
        # Append position with target profit price
        self.positions[symbol].append({
            "entry": price,
            "qty": qty,
            "target": price * (1 + self.grid_profit),
            "entry_time": timestamp,
        })
        if self.verbose:
            print(f"    📥 BUY {symbol} @ ${price:.4f} | qty={qty:.6f} | target=${price * (1 + self.grid_profit):.4f}")
        return True

    def _check_sells(self, symbol: str, high: float, timestamp: int, prices: Dict[str, float]) -> None:
        """Check open positions and execute sells if their targets have been reached."""
        positions = self.positions.get(symbol, [])
        remaining: List[Dict] = []
        for pos in positions:
            if high >= pos["target"]:
                sell_price = pos["target"]
                pnl_gross = (sell_price - pos["entry"]) * pos["qty"]
                exit_notional = pos["qty"] * sell_price
                fee = self._fee(exit_notional)
                self.total_fees += fee
                pnl_net = pnl_gross - fee
                pnl_pct = (sell_price - pos["entry"]) / pos["entry"] * 100
                # Update cash after selling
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
                    pnl_pct=pnl_pct,
                )
                self.trades.append(trade)
                if self.verbose:
                    print(f"    📤 SELL {symbol} @ ${sell_price:.4f} | {pnl_net:+.4f} ({pnl_pct:+.2f}%)")
            else:
                remaining.append(pos)
        self.positions[symbol] = remaining

    def _reset_grid(self, symbol: str, price: float, timestamp: int, prices: Dict[str, float]) -> None:
        """
        Close all open positions at the breakout price, realise profits/losses
        and re‑centre the grid around the new price.
        """
        # Close all current positions at breakout price
        positions = self.positions.get(symbol, [])
        for pos in positions:
            exit_price = price
            pnl_gross = (exit_price - pos["entry"]) * pos["qty"]
            exit_notional = pos["qty"] * exit_price
            fee = self._fee(exit_notional)
            pnl_net = pnl_gross - fee
            self.total_fees += fee
            self.cash += exit_notional - fee
            pnl_pct = (exit_price - pos["entry"]) / pos["entry"] * 100
            trade = GridTrade(
                symbol=symbol,
                side="RESET",
                entry_time=pos.get("entry_time", timestamp),
                exit_time=timestamp,
                entry_price=pos["entry"],
                exit_price=exit_price,
                qty=pos["qty"],
                pnl_gross=pnl_gross,
                pnl_net=pnl_net,
                pnl_pct=pnl_pct,
            )
                # Note: closing open positions ensures we do not accumulate inventory in trending markets [oai_citation:0‡arxiv.org](https://arxiv.org/html/2506.11921v1#:~:text=From%20Figure%203%20and%204%2C,maintaining%20an%20active%20trading%20frequency).
            self.trades.append(trade)
            if self.verbose:
                print(f"    🔁 RESET {symbol} @ ${exit_price:.4f} | {pnl_net:+.4f} ({pnl_pct:+.2f}%)")
        # Clear positions and re‑initialise grid around new price
        self.positions[symbol] = []
        self._init_grid(symbol, price)
        # Update last level to current price
        self.last_level[symbol] = self._get_level_index(symbol, price)

    def process(self, symbol: str, candle: Dict, all_prices: Dict[str, float]) -> None:
        """Process a candle for dynamic grid trading."""
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        timestamp = candle["close_time"]
        all_prices[symbol] = price
        # Initialise grid on first encounter
        if symbol not in self.grid_levels:
            self._init_grid(symbol, price)
            return
        # Check for boundary breakouts; note that we use low/high extremes
        lb = self.lower_bound[symbol]
        ub = self.upper_bound[symbol]
        # If price falls below lower bound or rises above upper bound, reset
        if low < lb or high > ub:
            self._reset_grid(symbol, price, timestamp, all_prices)
            # after reset, do not process further actions for this candle
            # record equity and return
            eq = self._equity(all_prices)
            self.equity_curve.append((timestamp, eq))
            return
        # Otherwise, process sells first
        self._check_sells(symbol, high, timestamp, all_prices)
        # Determine current and last grid indices
        current_level = self._get_level_index(symbol, low)
        last_level = self.last_level.get(symbol, current_level)
        # If price dropped to lower levels, buy at each crossed level
        if current_level < last_level:
            levels = self.grid_levels[symbol]
            for i in range(current_level, last_level):
                if i < len(levels):
                    buy_price = levels[i]
                    # If the candle's low touches or dips below the level, buy
                    if low <= buy_price:
                        self._buy_at_level(symbol, buy_price, timestamp, all_prices)
        # Update last level based on closing price
        self.last_level[symbol] = self._get_level_index(symbol, price)
        # Record equity curve
        eq = self._equity(all_prices)
        self.equity_curve.append((timestamp, eq))

    def run(self, klines_by_symbol: Dict[str, List[Dict]]) -> Dict:
        """Run the backtest across multiple symbols and return summary metrics."""
        # Flatten all candles across symbols and sort by time
        all_candles: List[Tuple[int, str, Dict]] = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        all_candles.sort(key=lambda x: x[0])
        prices: Dict[str, float] = {}
        for _, sym, candle in all_candles:
            self.process(sym, candle, prices)
        # Close any remaining positions at final price
        final_timestamp = all_candles[-1][0] if all_candles else 0
        for sym, positions in self.positions.items():
            for pos in positions:
                exit_price = prices.get(sym, pos["entry"])
                pnl_gross = (exit_price - pos["entry"]) * pos["qty"]
                exit_notional = pos["qty"] * exit_price
                fee = self._fee(exit_notional)
                pnl_net = pnl_gross - fee
                self.cash += exit_notional - fee
                self.total_fees += fee
                pnl_pct = (exit_price - pos["entry"]) / pos["entry"] * 100
                trade = GridTrade(
                    symbol=sym,
                    side="CLOSE",
                    entry_time=pos.get("entry_time", final_timestamp),
                    exit_time=final_timestamp,
                    entry_price=pos["entry"],
                    exit_price=exit_price,
                    qty=pos["qty"],
                    pnl_gross=pnl_gross,
                    pnl_net=pnl_net,
                    pnl_pct=pnl_pct,
                )
                self.trades.append(trade)
        # Compute summary stats
        return self._results(prices)

    def _results(self, final_prices: Dict[str, float]) -> Dict:
        """Compute summary statistics for the backtest."""
        ending = self._equity(final_prices)
        ret_pct = (ending - self.starting_equity) / self.starting_equity * 100
        # Separate trades by type
        grid_trades = [t for t in self.trades if t.side == "GRID"]
        reset_trades = [t for t in self.trades if t.side == "RESET"]
        close_trades = [t for t in self.trades if t.side == "CLOSE"]
        wins = [t for t in self.trades if t.pnl_net > 0]
        losses = [t for t in self.trades if t.pnl_net <= 0]
        win_rate = (len(wins) / len(self.trades) * 100) if self.trades else 0.0
        avg_win = float(np.mean([t.pnl_net for t in wins])) if wins else 0.0
        avg_loss = float(np.mean([t.pnl_net for t in losses])) if losses else 0.0
        tot_win = sum(t.pnl_net for t in wins)
        tot_loss = abs(sum(t.pnl_net for t in losses))
        profit_factor = (tot_win / tot_loss) if tot_loss > 0 else float('inf')
        # Max drawdown from equity curve
        max_dd = 0.0
        peak = self.starting_equity
        for _, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            if dd > max_dd:
                max_dd = dd
        return {
            "starting": self.starting_equity,
            "ending": ending,
            "return_pct": ret_pct,
            "max_drawdown_pct": max_dd,
            "total_trades": len(self.trades),
            "grid_trades": len(grid_trades),
            "reset_trades": len(reset_trades),
            "close_trades": len(close_trades),
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "profit_factor": profit_factor,
            "total_fees": self.total_fees,
            "grid_pnl": sum(t.pnl_net for t in grid_trades),
            "reset_pnl": sum(t.pnl_net for t in reset_trades),
            "close_pnl": sum(t.pnl_net for t in close_trades),
        }


async def main():
    """Example CLI for running the dynamic grid backtest."""
    parser = argparse.ArgumentParser(description="Run dynamic grid backtest")
    parser.add_argument("--symbol", type=str, default="BNBUSDT")
    parser.add_argument("--interval", type=str, default="1h")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--spacing", type=float, default=0.003, help="Grid spacing (decimal)")
    parser.add_argument("--profit", type=float, default=None, help="Profit per grid level (decimal)")
    parser.add_argument("--grids", type=int, default=10)
    parser.add_argument("--pos-size", type=float, default=0.05)
    parser.add_argument("--fee-bps", type=float, default=13)
    parser.add_argument("--save", action="store_true", help="Save trades and equity curves to CSV/JSON")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")
    args = parser.parse_args()

    cfg = load_config()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.days)
    start_ts = int(start.timestamp() * 1000)
    end_ts = int(end.timestamp() * 1000)
    klines = await fetch_klines(args.symbol, args.interval, start_ts, end_ts)

    klines_by_symbol = {args.symbol: klines}
    dgt = DynamicGridBacktest(
        starting_equity=cfg.get("starting_bankroll_usdt", 200.0),
        grid_spacing_pct=args.spacing,
        grid_profit_pct=args.profit or args.spacing,
        num_grids=args.grids,
        position_per_grid=args.pos_size,
        fee_bps=args.fee_bps,
        verbose=args.verbose,
    )
    results = dgt.run(klines_by_symbol)
    print("----- Dynamic Grid Backtest Results -----")
    for k, v in results.items():
        print(f"{k:>20}: {v:.2f}" if isinstance(v, (int, float)) else f"{k:>20}: {v}")

    if args.save:
        import os
        import json
        import pandas as pd
        ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = os.path.join("binance-spot-bot", "backtest_results")
        os.makedirs(out_dir, exist_ok=True)
        # Trades
        trades = pd.DataFrame([t.__dict__ for t in dgt.trades])
        trades_file = os.path.join(out_dir, f"trades_grid_{ts_str}.csv")
        trades.to_csv(trades_file, index=False)
        # Equity curve
        equity = pd.DataFrame(dgt.equity_curve, columns=["timestamp", "equity"])
        eq_file = os.path.join(out_dir, f"equity_grid_{ts_str}.csv")
        equity.to_csv(eq_file, index=False)
        # Summary
        summary_file = os.path.join(out_dir, f"grid_{ts_str}.json")
        with open(summary_file, "w") as f:
            json.dump(results, f, indent=2)
        print(f"Results saved to {out_dir}")

if __name__ == "__main__":
    asyncio.run(main())