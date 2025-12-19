#!/usr/bin/env python3
"""
Standalone Backtester for Binance Spot Bot
==========================================

Uses the same config.yaml and strategy logic as the live bot.
Fetches historical data and simulates trading with:
- Daily resets for trades_today and daily_start_equity
- Trading fees and slippage
- ADX trend strength filter
- ATR trailing stops

Usage:
    python -m src.backtest
    python -m src.backtest --days 30 --interval 5m
    python -m src.backtest --start 2024-01-01 --end 2024-06-01
"""

from __future__ import annotations
import os
import sys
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

# Import strategy and indicators (reuse live bot logic)
from .strategy_trend_atr import compute
from .filters import floor_to_step

# ============================================================================
# CONFIGURATION
# ============================================================================

def load_config(path: str = "config.yaml") -> dict:
    """Load config.yaml"""
    with open(path, "r") as f:
        return yaml.safe_load(f)


# ============================================================================
# DATA FETCHING
# ============================================================================

async def fetch_klines(
    symbol: str,
    interval: str,
    start_time: int,
    end_time: int,
    base_url: str = "https://api.binance.com"
) -> list[dict]:
    """Fetch historical klines from Binance API."""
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
    """Convert interval string to milliseconds."""
    unit = interval[-1]
    value = int(interval[:-1])
    multipliers = {
        'm': 60 * 1000,
        'h': 60 * 60 * 1000,
        'd': 24 * 60 * 60 * 1000,
        'w': 7 * 24 * 60 * 60 * 1000,
    }
    return value * multipliers.get(unit, 60 * 1000)


def ts_to_date(ts_ms: int) -> date:
    """Convert timestamp (ms) to UTC date."""
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date()


# ============================================================================
# BACKTEST DATA STRUCTURES
# ============================================================================

@dataclass
class BacktestTrade:
    """Record of a single trade."""
    symbol: str
    entry_time: int
    entry_price: float
    exit_time: int = 0
    exit_price: float = 0.0
    qty: float = 0.0
    pnl_gross: float = 0.0  # Before fees
    pnl_net: float = 0.0    # After fees
    pnl_pct: float = 0.0
    fees_paid: float = 0.0
    reason: str = ""
    entry_type: str = ""


@dataclass
class BacktestPosition:
    """Current position state."""
    state: str = "FLAT"
    qty: float = 0.0
    entry: float = 0.0
    entry_time: int = 0
    stop: float = 0.0
    tp: float = 0.0
    trail_stop: float = 0.0  # ATR trailing stop
    entry_type: str = ""
    entry_notional: float = 0.0
    entry_fee: float = 0.0


@dataclass
class BacktestResult:
    """Results of a backtest run."""
    symbol: str
    interval: str
    start_date: str
    end_date: str
    total_candles: int
    total_days: int
    
    # Performance
    starting_equity: float
    ending_equity: float
    total_return_pct: float
    total_return_pct_after_fees: float
    max_drawdown_pct: float
    
    # Trades
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    
    # Averages
    avg_win: float
    avg_loss: float
    profit_factor: float
    avg_trade_duration_candles: float
    
    # Risk
    sharpe_ratio: float
    max_consecutive_losses: int
    
    # Costs
    total_fees_paid: float
    
    # Daily stats
    avg_trades_per_day: float
    
    # Details
    trades: list = field(default_factory=list)
    equity_curve: list = field(default_factory=list)
    daily_stats: list = field(default_factory=list)


# ============================================================================
# BACKTEST ENGINE
# ============================================================================

class Backtester:
    """
    Backtesting engine with:
    - Daily reset for trades_today and daily_start_equity
    - Trading fees and slippage
    - ADX trend strength filter
    - ATR trailing stops
    """
    
    def __init__(self, cfg: dict, verbose: bool = False):
        self.cfg = cfg
        self.verbose = verbose
        self.starting_equity = float(cfg["starting_bankroll_usdt"])
        
        # Fee configuration
        fees_cfg = cfg.get("fees", {})
        self.taker_fee_bps = fees_cfg.get("taker_bps", 10)  # 0.10% default
        self.maker_fee_bps = fees_cfg.get("maker_bps", 10)
        self.slippage_bps = fees_cfg.get("slippage_bps", 3)  # 0.03% default
        
        # Per-symbol state
        self.cash = self.starting_equity
        self.positions: dict[str, BacktestPosition] = {}
        self.frames: dict[str, pd.DataFrame] = {}
        
        # Regime tracking
        self.regime_id: dict[str, int] = {}
        self.last_traded_regime_id: dict[str, int] = {}
        self.current_trend: dict[str, str] = {}
        self.cooldown: dict[str, int] = {}
        
        # Daily tracking (KEY FIX!)
        self.current_day: Optional[date] = None
        self.trades_today = 0
        self.daily_start_equity = self.starting_equity
        self.daily_stats: list[dict] = []
        
        # Tracking
        self.trades: list[BacktestTrade] = []
        self.equity_curve: list[tuple[int, float]] = []
        self.total_fees_paid = 0.0
        
        # Initialize for each symbol
        for sym in cfg["symbols"]:
            self.positions[sym] = BacktestPosition()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            self.regime_id[sym] = 0
            self.last_traded_regime_id[sym] = -1
            self.current_trend[sym] = "UNKNOWN"
            self.cooldown[sym] = 0
    
    def _calculate_fee(self, notional: float, is_taker: bool = True) -> float:
        """Calculate trading fee for a transaction."""
        fee_bps = self.taker_fee_bps if is_taker else self.maker_fee_bps
        slippage = notional * self.slippage_bps / 10000
        fee = notional * fee_bps / 10000
        return fee + slippage
    
    def _check_day_change(self, ts_ms: int, prices: dict[str, float]):
        """Check if day changed and reset daily counters."""
        candle_day = ts_to_date(ts_ms)
        
        if self.current_day is None:
            self.current_day = candle_day
            return
        
        if candle_day != self.current_day:
            # NEW DAY - record previous day stats and reset
            equity = self._compute_equity(prices)
            day_pnl = equity - self.daily_start_equity
            
            self.daily_stats.append({
                "date": self.current_day.isoformat(),
                "trades": self.trades_today,
                "start_equity": self.daily_start_equity,
                "end_equity": equity,
                "pnl": day_pnl,
            })
            
            if self.verbose:
                print(f"📅 NEW_DAY reset: {candle_day} | "
                      f"trades_today: {self.trades_today} → 0 | "
                      f"daily_start_equity: ${self.daily_start_equity:.2f} → ${equity:.2f}")
            
            # Reset for new day
            self.current_day = candle_day
            self.trades_today = 0
            self.daily_start_equity = equity
    
    def _compute_equity(self, prices: dict[str, float]) -> float:
        """Compute total equity with mark-to-market."""
        equity = self.cash
        for sym, pos in self.positions.items():
            if pos.state == "LONG" and pos.qty > 0:
                price = prices.get(sym, pos.entry)
                equity += pos.qty * price
        return equity
    
    def _compute_total_exposure(self, prices: dict[str, float]) -> float:
        """Compute total exposure."""
        exposure = 0.0
        for sym, pos in self.positions.items():
            if pos.state == "LONG" and pos.qty > 0:
                price = prices.get(sym, pos.entry)
                exposure += pos.qty * price
        return exposure
    
    def _can_trade(self, sym: str, prices: dict[str, float]) -> tuple[bool, str]:
        """Check if trading is allowed."""
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        if self.trades_today >= r["max_trades_per_day"]:
            return False, f"max_trades_per_day ({self.trades_today}/{r['max_trades_per_day']})"
        
        if self.cooldown[sym] > 0:
            return False, f"cooldown ({self.cooldown[sym]})"
        
        equity = self._compute_equity(prices)
        dd = (equity - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            return False, f"daily_loss_limit ({dd*100:.2f}%)"
        
        max_positions = port.get("max_open_positions", len(self.cfg["symbols"]))
        open_count = sum(1 for p in self.positions.values() if p.state == "LONG")
        if open_count >= max_positions:
            return False, f"max_open_positions ({open_count}/{max_positions})"
        
        return True, "OK"
    
    def _check_fee_aware_edge(self, sym: str, price: float, atr: float, s_cfg: dict) -> bool:
        """
        Check if expected move (based on trailing stop) is large enough to cover fees + slippage.
        Returns True if edge > min_edge_bps, False otherwise.
        """
        fees_cfg = self.cfg.get("fees", {})
        min_edge_bps = fees_cfg.get("min_edge_bps", 0)
        
        if min_edge_bps <= 0:
            return True  # Disabled
        
        if atr is None or atr <= 0 or price <= 0:
            return False
        
        # Expected move = trailing stop distance (how far price can move before we exit)
        trail_mult = s_cfg.get("atr_trail_mult", 2.5)
        expected_move = trail_mult * atr
        
        # Convert to basis points
        expected_move_bps = (expected_move / price) * 10000
        
        # Total cost = taker fee (entry) + taker fee (exit) + slippage (entry) + slippage (exit)
        taker_bps = fees_cfg.get("taker_bps", 10)
        slippage_bps = fees_cfg.get("slippage_bps", 3)
        total_cost_bps = (taker_bps * 2) + (slippage_bps * 2)  # Round trip
        
        # Edge = expected move - costs
        edge_bps = expected_move_bps - total_cost_bps
        
        if edge_bps < min_edge_bps:
            if self.verbose:
                print(f"    ⏭️  {sym}: Fee-aware edge check failed: "
                      f"expected_move={expected_move_bps:.1f}bps, costs={total_cost_bps:.1f}bps, "
                      f"edge={edge_bps:.1f}bps < {min_edge_bps}bps")
            return False
        
        if self.verbose:
            print(f"    ✅ {sym}: Fee-aware edge check passed: "
                  f"expected_move={expected_move_bps:.1f}bps, costs={total_cost_bps:.1f}bps, "
                  f"edge={edge_bps:.1f}bps >= {min_edge_bps}bps")
        return True
    
    def _calculate_position_size(
        self, 
        sym: str, 
        price: float, 
        stop_dist: float,
        prices: dict[str, float]
    ) -> float:
        """Calculate position size with all caps."""
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        ex = self.cfg["execution"]
        
        equity = self._compute_equity(prices)
        risk_usdt = equity * r["risk_pct_per_trade"]
        
        qty_raw = risk_usdt / stop_dist
        risk_notional = qty_raw * price
        
        min_notional = 5.0
        target_notional = max(risk_notional, min_notional * ex["min_notional_buffer"])
        
        reserve_pct = port.get("reserve_cash_pct", 0.15)
        max_total_exp_pct = port.get("max_total_exposure_pct", 0.80)
        per_sym_exp_pct = port.get("per_symbol_exposure_pct", 0.40)
        max_order_notional = port.get("max_order_notional_usdt", float('inf'))
        
        usable_cash = max(0, self.cash - (equity * reserve_pct))
        
        current_sym_exp = self.positions[sym].qty * price if self.positions[sym].state == "LONG" else 0
        sym_cap = max(0, (equity * per_sym_exp_pct) - current_sym_exp)
        
        current_total_exp = self._compute_total_exposure(prices)
        port_cap = max(0, (equity * max_total_exp_pct) - current_total_exp)
        
        capped_notional = min(target_notional, usable_cash, sym_cap, port_cap, max_order_notional)
        
        if capped_notional < min_notional:
            return 0.0
        
        qty = capped_notional / price
        return qty
    
    def _update_trailing_stop(self, sym: str, price: float, atr_val: float):
        """Update ATR trailing stop for open position."""
        pos = self.positions[sym]
        if pos.state != "LONG" or pos.qty <= 0:
            return
        
        s_cfg = self.cfg["strategy"]
        trail_mult = s_cfg.get("atr_trail_mult", 2.0)
        
        if trail_mult <= 0:
            return  # Trailing disabled
        
        # New trail level based on current price
        new_trail = price - (trail_mult * atr_val)
        
        # Only move trail UP (never down)
        if new_trail > pos.trail_stop:
            pos.trail_stop = new_trail
            self.positions[sym] = pos
    
    def process_candle(
        self, 
        sym: str, 
        candle: dict,
        all_prices: dict[str, float]
    ) -> Optional[str]:
        """Process a single candle."""
        # Add candle to dataframe
        df = self.frames[sym]
        df.loc[len(df)] = [
            candle["open"], candle["high"], candle["low"], 
            candle["close"], candle["volume"]
        ]
        self.frames[sym] = df
        
        price = candle["close"]
        ts = candle["close_time"]
        all_prices[sym] = price
        
        # Check for day change (KEY FIX!)
        self._check_day_change(ts, all_prices)
        
        # Cooldown
        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
        
        # Compute indicators with ADX
        s_cfg = self.cfg["strategy"]
        adx_len = s_cfg.get("adx_len", 14)
        out = compute(df, s_cfg["ema_fast"], s_cfg["ema_slow"], s_cfg["atr_len"], adx_len)
        
        if out is None:
            return None
        
        trend = out["trend"]
        cross_up = out["cross_up"]
        cross_down = out["cross_down"]
        atr_val = out["atr"]
        atr_pct = out["atr_pct"]
        adx_val = out["adx"]
        
        # Regime tracking
        old_trend = self.current_trend.get(sym, "UNKNOWN")
        if old_trend != "UNKNOWN" and old_trend != trend:
            self.regime_id[sym] = self.regime_id.get(sym, 0) + 1
        self.current_trend[sym] = trend
        
        current_regime = self.regime_id.get(sym, 0)
        last_traded_regime = self.last_traded_regime_id.get(sym, -1)
        
        pos = self.positions[sym]
        action = None
        
        # === UPDATE TRAILING STOP ===
        if pos.state == "LONG" and atr_val is not None:
            self._update_trailing_stop(sym, price, atr_val)
        
        # === EXIT LOGIC ===
        if pos.state == "LONG":
            # Check all exit conditions
            stop_hit = price <= pos.stop
            trail_hit = (pos.trail_stop > 0 and price <= pos.trail_stop)
            
            # Only check TP if enabled (atr_tp_mult > 0)
            tp_mult = s_cfg.get("atr_tp_mult", 0)
            tp_hit = (tp_mult > 0 and pos.tp > 0 and price >= pos.tp)
            
            # Cross exit (can be disabled to reduce churn)
            disable_cross_exit = s_cfg.get("disable_cross_exit", False)
            cross_exit = (not disable_cross_exit) and cross_down
            
            # Min hold candles check (prevent immediate exits)
            min_hold = s_cfg.get("min_hold_candles", 0)
            entry_candle = getattr(pos, 'entry_candle', 0)
            current_candle = len(self.frames[sym])
            candles_held = current_candle - entry_candle if entry_candle > 0 else 0
            min_hold_pass = (min_hold <= 0) or (candles_held >= min_hold)
            
            # Only exit if min hold passed (unless it's a stop loss)
            if (stop_hit or trail_hit or tp_hit or (cross_exit and min_hold_pass)):
                if stop_hit:
                    reason = "STOP"
                elif trail_hit:
                    reason = "TRAIL_STOP"
                elif tp_hit:
                    reason = "TAKE_PROFIT"
                elif cross_exit:
                    reason = "CROSS_EXIT"
                else:
                    reason = "UNKNOWN"
                
                # Calculate exit fee
                exit_notional = pos.qty * price
                exit_fee = self._calculate_fee(exit_notional)
                self.total_fees_paid += exit_fee
                
                # Calculate PnL
                pnl_gross = (price - pos.entry) * pos.qty
                total_fees = pos.entry_fee + exit_fee
                pnl_net = pnl_gross - total_fees
                pnl_pct = ((price - pos.entry) / pos.entry * 100) if pos.entry > 0 else 0
                
                # Record trade
                trade = BacktestTrade(
                    symbol=sym,
                    entry_time=pos.entry_time,
                    entry_price=pos.entry,
                    exit_time=ts,
                    exit_price=price,
                    qty=pos.qty,
                    pnl_gross=pnl_gross,
                    pnl_net=pnl_net,
                    pnl_pct=pnl_pct,
                    fees_paid=total_fees,
                    reason=reason,
                    entry_type=pos.entry_type
                )
                self.trades.append(trade)
                
                # Update cash (minus exit fee)
                self.cash += exit_notional - exit_fee
                
                # Reset position
                self.positions[sym] = BacktestPosition()
                self.cooldown[sym] = self.cfg["risk"]["cooldown_candles"]
                
                action = f"EXIT_{reason}"
        
        # === ENTRY LOGIC ===
        if pos.state == "FLAT":
            regime_entry_allowed = (trend == "BULL" and current_regime != last_traded_regime)
            crossover_entry = cross_up
            entry_signal = crossover_entry or regime_entry_allowed
            
            if entry_signal:
                entry_type = "CROSS_UP" if crossover_entry else "REGIME_ENTRY"
                
                # ATR filter
                atr_filter = s_cfg.get("atr_pct_filter", 0.001)
                atr_filter_pass = (atr_val is not None and atr_pct is not None and atr_pct >= atr_filter)
                
                # ADX filter (trend strength)
                adx_min = s_cfg.get("adx_min", 0)  # 0 = disabled
                adx_filter_pass = (adx_min <= 0) or (adx_val is not None and adx_val >= adx_min)
                
                # EMA spread filter (avoid weak signals)
                ema_diff = out.get("ema_diff", 0)
                ema_diff_pct = abs(ema_diff) / price if price > 0 else 0
                min_ema_diff = s_cfg.get("min_ema_diff_pct", 0)
                ema_filter_pass = (min_ema_diff <= 0) or (ema_diff_pct >= min_ema_diff)
                
                # Fee-aware edge filter
                fee_edge_pass = self._check_fee_aware_edge(sym, price, atr_val, s_cfg) if atr_val else False
                
                can_trade, block_reason = self._can_trade(sym, all_prices)
                
                if atr_filter_pass and adx_filter_pass and ema_filter_pass and fee_edge_pass and can_trade:
                    # Calculate stop/tp
                    port = self.cfg.get("portfolio", {})
                    min_stop_pct = port.get("min_stop_pct", 0.0025)
                    atr_stop = s_cfg["atr_stop_mult"] * atr_val
                    min_stop_dist = price * min_stop_pct
                    stop_dist = max(atr_stop, min_stop_dist)
                    
                    stop = price - stop_dist
                    
                    # TP (0 = disabled, use trailing instead)
                    tp_mult = s_cfg.get("atr_tp_mult", 0)
                    tp = price + (tp_mult * atr_val) if tp_mult > 0 else 0
                    
                    # Initial trailing stop
                    trail_mult = s_cfg.get("atr_trail_mult", 2.0)
                    trail_stop = price - (trail_mult * atr_val) if trail_mult > 0 else 0
                    
                    # Calculate qty
                    qty = self._calculate_position_size(sym, price, stop_dist, all_prices)
                    
                    if qty > 0:
                        notional = qty * price
                        entry_fee = self._calculate_fee(notional)
                        self.total_fees_paid += entry_fee
                        
                        # Execute entry (deduct notional + fee)
                        self.cash -= (notional + entry_fee)
                        
                        # Track entry candle for min_hold check
                        entry_candle = len(self.frames[sym])
                        
                        self.positions[sym] = BacktestPosition(
                            state="LONG",
                            qty=qty,
                            entry=price,
                            entry_time=ts,
                            stop=stop,
                            tp=tp,
                            trail_stop=trail_stop,
                            entry_type=entry_type,
                            entry_notional=notional,
                            entry_fee=entry_fee
                        )
                        # Store entry_candle as attribute (not in dataclass to avoid breaking existing code)
                        self.positions[sym].entry_candle = entry_candle
                        
                        self.last_traded_regime_id[sym] = current_regime
                        self.trades_today += 1
                        
                        if self.verbose:
                            print(f"  🎯 {sym} ENTRY ({entry_type}) @ ${price:.4f} | "
                                  f"ADX={adx_val:.1f} | ATR%={atr_pct*100:.3f}% | "
                                  f"trades_today={self.trades_today}")
                        
                        action = f"ENTRY_{entry_type}"
        
        # Record equity
        equity = self._compute_equity(all_prices)
        self.equity_curve.append((ts, equity))
        
        return action
    
    def run(self, klines_by_symbol: dict[str, list[dict]]) -> BacktestResult:
        """Run backtest on historical data."""
        # Merge and sort all candles by timestamp
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        
        all_candles.sort(key=lambda x: x[0])
        
        if not all_candles:
            raise ValueError("No candles to backtest")
        
        current_prices: dict[str, float] = {}
        total_candles = 0
        
        for ts, sym, candle in all_candles:
            self.process_candle(sym, candle, current_prices)
            total_candles += 1
        
        # Final day stats
        if self.current_day:
            equity = self._compute_equity(current_prices)
            self.daily_stats.append({
                "date": self.current_day.isoformat(),
                "trades": self.trades_today,
                "start_equity": self.daily_start_equity,
                "end_equity": equity,
                "pnl": equity - self.daily_start_equity,
            })
        
        return self._compute_results(
            symbols=list(klines_by_symbol.keys()),
            interval=self.cfg["interval"],
            total_candles=total_candles,
            start_ts=all_candles[0][0],
            end_ts=all_candles[-1][0]
        )
    
    def _compute_results(
        self, 
        symbols: list[str],
        interval: str,
        total_candles: int,
        start_ts: int,
        end_ts: int
    ) -> BacktestResult:
        """Compute final backtest results."""
        
        final_prices = {}
        for sym in symbols:
            if not self.frames[sym].empty:
                final_prices[sym] = self.frames[sym]["close"].iloc[-1]
        
        ending_equity = self._compute_equity(final_prices)
        total_return = (ending_equity - self.starting_equity) / self.starting_equity * 100
        
        # Calculate return after fees
        gross_pnl = sum(t.pnl_gross for t in self.trades)
        net_pnl = ending_equity - self.starting_equity
        total_return_after_fees = net_pnl / self.starting_equity * 100
        
        # Trade statistics
        total_trades = len(self.trades)
        winners = [t for t in self.trades if t.pnl_net > 0]
        losers = [t for t in self.trades if t.pnl_net <= 0]
        
        win_rate = (len(winners) / total_trades * 100) if total_trades > 0 else 0
        avg_win = np.mean([t.pnl_net for t in winners]) if winners else 0
        avg_loss = np.mean([t.pnl_net for t in losers]) if losers else 0
        
        total_wins = sum(t.pnl_net for t in winners)
        total_losses = abs(sum(t.pnl_net for t in losers))
        profit_factor = (total_wins / total_losses) if total_losses > 0 else float('inf')
        
        # Max drawdown
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        # Avg trade duration
        durations = []
        interval_ms = interval_to_ms(interval)
        for t in self.trades:
            if t.exit_time > t.entry_time:
                dur_candles = (t.exit_time - t.entry_time) / interval_ms
                durations.append(dur_candles)
        avg_duration = np.mean(durations) if durations else 0
        
        # Max consecutive losses
        max_consec_losses = 0
        current_consec = 0
        for t in self.trades:
            if t.pnl_net <= 0:
                current_consec += 1
                max_consec_losses = max(max_consec_losses, current_consec)
            else:
                current_consec = 0
        
        # Sharpe ratio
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
                periods_per_year = 365 * 24 * 60 / (interval_to_ms(interval) / 60000)
                sharpe = (avg_ret * np.sqrt(periods_per_year)) / std_ret if std_ret > 0 else 0
            else:
                sharpe = 0
        else:
            sharpe = 0
        
        # Total days
        total_days = len(self.daily_stats)
        avg_trades_per_day = total_trades / max(total_days, 1)
        
        return BacktestResult(
            symbol=",".join(symbols),
            interval=interval,
            start_date=datetime.fromtimestamp(start_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            end_date=datetime.fromtimestamp(end_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            total_candles=total_candles,
            total_days=total_days,
            starting_equity=self.starting_equity,
            ending_equity=ending_equity,
            total_return_pct=total_return,
            total_return_pct_after_fees=total_return_after_fees,
            max_drawdown_pct=max_dd,
            total_trades=total_trades,
            winning_trades=len(winners),
            losing_trades=len(losers),
            win_rate=win_rate,
            avg_win=avg_win,
            avg_loss=avg_loss,
            profit_factor=profit_factor,
            avg_trade_duration_candles=avg_duration,
            sharpe_ratio=sharpe,
            max_consecutive_losses=max_consec_losses,
            total_fees_paid=self.total_fees_paid,
            avg_trades_per_day=avg_trades_per_day,
            trades=self.trades,
            equity_curve=self.equity_curve,
            daily_stats=self.daily_stats
        )


# ============================================================================
# OUTPUT & REPORTING
# ============================================================================

def print_results(result: BacktestResult):
    """Print backtest results to console."""
    
    print("\n" + "="*60)
    print("📊 BACKTEST RESULTS")
    print("="*60)
    
    print(f"\n🪙 Symbols: {result.symbol}")
    print(f"⏱️  Interval: {result.interval}")
    print(f"📅 Period: {result.start_date} → {result.end_date} ({result.total_days} days)")
    print(f"📈 Total Candles: {result.total_candles:,}")
    
    print("\n" + "-"*40)
    print("💰 PERFORMANCE")
    print("-"*40)
    
    pnl = result.ending_equity - result.starting_equity
    pnl_emoji = "🟢" if pnl >= 0 else "🔴"
    
    print(f"Starting Equity:    ${result.starting_equity:.2f}")
    print(f"Ending Equity:      ${result.ending_equity:.2f}")
    print(f"{pnl_emoji} Gross P&L:         ${pnl:+.2f} ({result.total_return_pct:+.2f}%)")
    print(f"💸 Total Fees:       ${result.total_fees_paid:.2f}")
    print(f"{pnl_emoji} Net P&L (w/fees):  ${pnl - result.total_fees_paid:+.2f} ({result.total_return_pct_after_fees:+.2f}%)")
    print(f"📉 Max Drawdown:     {result.max_drawdown_pct:.2f}%")
    
    print("\n" + "-"*40)
    print("📈 TRADE STATISTICS")
    print("-"*40)
    
    print(f"Total Trades:       {result.total_trades}")
    print(f"Avg Trades/Day:     {result.avg_trades_per_day:.1f}")
    print(f"Winners:            {result.winning_trades} ({result.win_rate:.1f}%)")
    print(f"Losers:             {result.losing_trades}")
    print(f"Avg Win:            ${result.avg_win:.2f}")
    print(f"Avg Loss:           ${result.avg_loss:.2f}")
    pf_str = f"{result.profit_factor:.2f}" if result.profit_factor != float('inf') else "∞"
    print(f"Profit Factor:      {pf_str}")
    print(f"Avg Duration:       {result.avg_trade_duration_candles:.1f} candles")
    
    print("\n" + "-"*40)
    print("⚠️  RISK METRICS")
    print("-"*40)
    
    print(f"Sharpe Ratio:       {result.sharpe_ratio:.2f}")
    print(f"Max Consec Loss:    {result.max_consecutive_losses}")
    
    # Trade list
    if result.trades:
        print("\n" + "-"*40)
        print("📜 TRADE LOG (last 15)")
        print("-"*40)
        
        for t in result.trades[-15:]:
            entry_dt = datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            exit_dt = datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            pnl_emoji = "🟢" if t.pnl_net >= 0 else "🔴"
            
            print(f"{t.symbol} | {entry_dt} → {exit_dt} | "
                  f"${t.entry_price:.4f} → ${t.exit_price:.4f} | "
                  f"{pnl_emoji} ${t.pnl_net:+.2f} ({t.pnl_pct:+.1f}%) | {t.reason}")
    
    # Daily stats summary
    if result.daily_stats:
        print("\n" + "-"*40)
        print("📅 DAILY SUMMARY (last 7 days)")
        print("-"*40)
        
        for day in result.daily_stats[-7:]:
            pnl_emoji = "🟢" if day['pnl'] >= 0 else "🔴"
            print(f"{day['date']} | Trades: {day['trades']} | {pnl_emoji} PnL: ${day['pnl']:+.2f}")
    
    print("\n" + "="*60)


def save_results(result: BacktestResult, output_dir: str = "backtest_results"):
    """Save backtest results to files."""
    os.makedirs(output_dir, exist_ok=True)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    # Save summary JSON
    summary = {
        "symbol": result.symbol,
        "interval": result.interval,
        "period": f"{result.start_date} - {result.end_date}",
        "total_days": result.total_days,
        "total_candles": result.total_candles,
        "starting_equity": result.starting_equity,
        "ending_equity": result.ending_equity,
        "total_return_pct": result.total_return_pct,
        "total_return_pct_after_fees": result.total_return_pct_after_fees,
        "max_drawdown_pct": result.max_drawdown_pct,
        "total_trades": result.total_trades,
        "avg_trades_per_day": result.avg_trades_per_day,
        "win_rate": result.win_rate,
        "profit_factor": result.profit_factor if result.profit_factor != float('inf') else "inf",
        "sharpe_ratio": result.sharpe_ratio,
        "total_fees_paid": result.total_fees_paid,
    }
    
    with open(os.path.join(output_dir, f"summary_{timestamp}.json"), "w") as f:
        json.dump(summary, f, indent=2)
    
    # Save trades CSV
    if result.trades:
        trades_data = []
        for t in result.trades:
            trades_data.append({
                "symbol": t.symbol,
                "entry_time": datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).isoformat(),
                "exit_time": datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).isoformat(),
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "qty": t.qty,
                "pnl_gross": t.pnl_gross,
                "pnl_net": t.pnl_net,
                "pnl_pct": t.pnl_pct,
                "fees_paid": t.fees_paid,
                "reason": t.reason,
                "entry_type": t.entry_type,
            })
        
        df = pd.DataFrame(trades_data)
        df.to_csv(os.path.join(output_dir, f"trades_{timestamp}.csv"), index=False)
    
    # Save equity curve CSV
    if result.equity_curve:
        eq_data = [
            {"timestamp": datetime.fromtimestamp(ts/1000, tz=timezone.utc).isoformat(), "equity": eq}
            for ts, eq in result.equity_curve
        ]
        df = pd.DataFrame(eq_data)
        df.to_csv(os.path.join(output_dir, f"equity_{timestamp}.csv"), index=False)
    
    # Save daily stats
    if result.daily_stats:
        df = pd.DataFrame(result.daily_stats)
        df.to_csv(os.path.join(output_dir, f"daily_{timestamp}.csv"), index=False)
    
    print(f"\n💾 Results saved to {output_dir}/")


# ============================================================================
# MAIN
# ============================================================================

async def main():
    parser = argparse.ArgumentParser(description="Backtest trading strategy")
    parser.add_argument("--config", default="config.yaml", help="Path to config file")
    parser.add_argument("--days", type=int, default=30, help="Days of history to backtest")
    parser.add_argument("--start", type=str, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, help="End date (YYYY-MM-DD)")
    parser.add_argument("--interval", type=str, help="Override config interval")
    parser.add_argument("--symbols", type=str, help="Override symbols (comma-separated)")
    parser.add_argument("--save", action="store_true", help="Save results to files")
    parser.add_argument("--output", default="backtest_results", help="Output directory")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")
    
    args = parser.parse_args()
    
    print("📂 Loading config...")
    cfg = load_config(args.config)
    
    if args.interval:
        cfg["interval"] = args.interval
    if args.symbols:
        cfg["symbols"] = [s.strip() for s in args.symbols.split(",")]
    
    symbols = cfg["symbols"]
    interval = cfg["interval"]
    
    print(f"🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {interval}")
    
    # Show key strategy params
    s_cfg = cfg.get("strategy", {})
    print(f"📊 Strategy: EMA({s_cfg.get('ema_fast', 9)}/{s_cfg.get('ema_slow', 21)}) | "
          f"ATR({s_cfg.get('atr_len', 14)}) | ADX min={s_cfg.get('adx_min', 0)}")
    
    # Show fee config
    fees_cfg = cfg.get("fees", {})
    print(f"💸 Fees: {fees_cfg.get('taker_bps', 10)}bps + {fees_cfg.get('slippage_bps', 3)}bps slippage")
    
    # Determine time range
    if args.start and args.end:
        start_dt = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end_dt = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=args.days)
    
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    # Fetch historical data
    print("\n📥 Fetching historical data...")
    klines_by_symbol = {}
    
    for sym in symbols:
        print(f"  {sym}...", end=" ", flush=True)
        klines = await fetch_klines(
            symbol=sym,
            interval=interval,
            start_time=start_ms,
            end_time=end_ms,
            base_url="https://api.binance.com"
        )
        klines_by_symbol[sym] = klines
        print(f"{len(klines)} candles")
    
    # Run backtest
    print("\n🔄 Running backtest...")
    backtester = Backtester(cfg, verbose=args.verbose)
    result = backtester.run(klines_by_symbol)
    
    # Print results
    print_results(result)
    
    # Save if requested
    if args.save:
        save_results(result, args.output)


if __name__ == "__main__":
    asyncio.run(main())
