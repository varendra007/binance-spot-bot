#!/usr/bin/env python3
"""
Backtest V3 - High-Probability Trend Following
==============================================

Key differences from V2:
- Higher quality entry filters (quality score system)
- Wider stops to avoid noise
- Longer holding periods
- Focus on 1H+ timeframes
- Better exit logic

Usage:
    python -m src.backtest_v3 --days 90 --interval 1h --save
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

from .strategy_v3 import compute, should_enter

# ============================================================================
# CONFIGURATION
# ============================================================================

def load_config(path: str = "config.yaml") -> dict:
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
    multipliers = {
        'm': 60 * 1000,
        'h': 60 * 60 * 1000,
        'd': 24 * 60 * 60 * 1000,
    }
    return value * multipliers.get(unit, 60 * 1000)


def ts_to_date(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date()


# ============================================================================
# DATA STRUCTURES
# ============================================================================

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
    entry_quality: int = 0


@dataclass
class Position:
    state: str = "FLAT"
    qty: float = 0.0
    entry: float = 0.0
    entry_time: int = 0
    stop: float = 0.0
    tp: float = 0.0
    trail_stop: float = 0.0
    highest_price: float = 0.0  # For longs
    lowest_price: float = 0.0   # For shorts
    entry_type: str = ""
    entry_quality: int = 0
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
    sortino_ratio: float
    max_consecutive_losses: int
    total_fees_paid: float
    avg_trades_per_day: float
    expectancy: float
    
    trades: list = field(default_factory=list)
    equity_curve: list = field(default_factory=list)
    daily_stats: list = field(default_factory=list)


# ============================================================================
# BACKTEST ENGINE V3
# ============================================================================

class BacktesterV3:
    """High-probability trend following backtest engine."""
    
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
        
        # Regime tracking
        self.regime_id: dict[str, int] = {}
        self.last_traded_regime_id: dict[str, int] = {}
        self.current_trend: dict[str, str] = {}
        self.cooldown: dict[str, int] = {}
        
        # Daily tracking
        self.current_day: Optional[date] = None
        self.trades_today = 0
        self.daily_start_equity = self.starting_equity
        self.daily_stats: list[dict] = []
        
        # Results
        self.trades: list[Trade] = []
        self.equity_curve: list[tuple[int, float]] = []
        self.total_fees_paid = 0.0
        
        # Initialize per symbol
        for sym in cfg["symbols"]:
            self.positions[sym] = Position()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            self.regime_id[sym] = 0
            self.last_traded_regime_id[sym] = -1
            self.current_trend[sym] = "UNKNOWN"
            self.cooldown[sym] = 0
    
    def _calculate_fee(self, notional: float) -> float:
        slippage = notional * self.slippage_bps / 10000
        fee = notional * self.taker_fee_bps / 10000
        return fee + slippage
    
    def _check_day_change(self, ts_ms: int, prices: dict[str, float]):
        candle_day = ts_to_date(ts_ms)
        
        if self.current_day is None:
            self.current_day = candle_day
            return
        
        if candle_day != self.current_day:
            equity = self._compute_equity(prices)
            self.daily_stats.append({
                "date": self.current_day.isoformat(),
                "trades": self.trades_today,
                "start_equity": self.daily_start_equity,
                "end_equity": equity,
                "pnl": equity - self.daily_start_equity,
            })
            
            self.current_day = candle_day
            self.trades_today = 0
            self.daily_start_equity = equity
    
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
    
    def _can_trade(self, sym: str, prices: dict[str, float]) -> tuple[bool, str]:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        if self.trades_today >= r["max_trades_per_day"]:
            return False, "max_trades_per_day"
        
        if self.cooldown[sym] > 0:
            return False, "cooldown"
        
        equity = self._compute_equity(prices)
        dd = (equity - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            return False, "daily_loss_limit"
        
        max_positions = port.get("max_open_positions", 2)
        open_count = sum(1 for p in self.positions.values() if p.state != "FLAT")
        if open_count >= max_positions:
            return False, "max_positions"
        
        return True, "OK"
    
    def _calculate_qty(self, sym: str, price: float, stop_dist: float, prices: dict[str, float]) -> float:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        equity = self._compute_equity(prices)
        
        # Risk-based sizing
        risk_usdt = equity * r["risk_pct_per_trade"]
        qty_raw = risk_usdt / stop_dist if stop_dist > 0 else 0
        risk_notional = qty_raw * price
        
        # Caps
        min_notional = 10.0
        target_notional = max(risk_notional, min_notional)
        
        reserve_pct = port.get("reserve_cash_pct", 0.20)
        max_order = port.get("max_order_notional_usdt", 100.0)
        
        usable_cash = max(0, self.cash - (equity * reserve_pct))
        capped_notional = min(target_notional, usable_cash, max_order)
        
        if capped_notional < min_notional:
            return 0.0
        
        return capped_notional / price
    
    def _update_trailing(self, sym: str, high: float, low: float, atr_val: float):
        """Update trailing stop and track price extremes."""
        pos = self.positions[sym]
        if pos.state == "FLAT" or atr_val is None:
            return
        
        s_cfg = self.cfg["strategy"]
        trail_mult = s_cfg.get("atr_trail_mult", 2.5)
        if trail_mult <= 0:
            return
        
        if pos.state == "LONG":
            # Track highest price
            if high > pos.highest_price:
                pos.highest_price = high
            
            # Trail from highest
            new_trail = pos.highest_price - (trail_mult * atr_val)
            if new_trail > pos.trail_stop:
                pos.trail_stop = new_trail
                
        elif pos.state == "SHORT":
            # Track lowest price
            if pos.lowest_price == 0 or low < pos.lowest_price:
                pos.lowest_price = low
            
            # Trail from lowest
            new_trail = pos.lowest_price + (trail_mult * atr_val)
            if pos.trail_stop == 0 or new_trail < pos.trail_stop:
                pos.trail_stop = new_trail
        
        self.positions[sym] = pos
    
    def _open_position(
        self, 
        sym: str, 
        side: str,
        price: float, 
        atr_val: float, 
        entry_type: str,
        entry_quality: int,
        ts: int,
        prices: dict[str, float]
    ) -> bool:
        s_cfg = self.cfg["strategy"]
        port = self.cfg.get("portfolio", {})
        
        # Wider stops for less noise
        min_stop_pct = port.get("min_stop_pct", 0.005)  # 0.5% minimum
        atr_stop_mult = s_cfg.get("atr_stop_mult", 2.0)  # 2x ATR default
        
        atr_stop = atr_stop_mult * atr_val
        min_stop_dist = price * min_stop_pct
        stop_dist = max(atr_stop, min_stop_dist)
        
        # Calculate qty
        qty = self._calculate_qty(sym, price, stop_dist, prices)
        if qty <= 0:
            return False
        
        notional = qty * price
        entry_fee = self._calculate_fee(notional)
        self.total_fees_paid += entry_fee
        
        # Stop and TP
        tp_mult = s_cfg.get("atr_tp_mult", 0)
        trail_mult = s_cfg.get("atr_trail_mult", 2.5)
        
        if side == "LONG":
            stop = price - stop_dist
            tp = price + (tp_mult * atr_val) if tp_mult > 0 else 0
            trail = price - (trail_mult * atr_val) if trail_mult > 0 else 0
            highest = price
            lowest = 0
        else:  # SHORT
            stop = price + stop_dist
            tp = price - (tp_mult * atr_val) if tp_mult > 0 else 0
            trail = price + (trail_mult * atr_val) if trail_mult > 0 else 0
            highest = 0
            lowest = price
        
        # Deduct cash
        self.cash -= (notional + entry_fee)
        
        self.positions[sym] = Position(
            state=side,
            qty=qty,
            entry=price,
            entry_time=ts,
            stop=stop,
            tp=tp,
            trail_stop=trail,
            highest_price=highest,
            lowest_price=lowest,
            entry_type=entry_type,
            entry_quality=entry_quality,
            entry_notional=notional,
            entry_fee=entry_fee
        )
        
        self.trades_today += 1
        
        if self.verbose:
            print(f"  🎯 {sym} {side} Q{entry_quality} @ ${price:.2f} | stop=${stop:.2f} | {entry_type}")
        
        return True
    
    def _close_position(self, sym: str, price: float, reason: str, ts: int) -> bool:
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return False
        
        side = pos.state
        qty = pos.qty
        entry = pos.entry
        
        # Exit fee
        exit_notional = qty * price
        exit_fee = self._calculate_fee(exit_notional)
        self.total_fees_paid += exit_fee
        
        # Calculate PnL
        if side == "LONG":
            pnl_gross = (price - entry) * qty
        else:
            pnl_gross = (entry - price) * qty
        
        total_fees = pos.entry_fee + exit_fee
        pnl_net = pnl_gross - total_fees
        pnl_pct = (pnl_gross / (entry * qty) * 100) if entry * qty > 0 else 0
        
        # Record trade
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
            entry_type=pos.entry_type,
            entry_quality=pos.entry_quality
        )
        self.trades.append(trade)
        
        # Return cash
        if side == "LONG":
            self.cash += exit_notional - exit_fee
        else:
            self.cash += pos.entry_notional + pnl_gross - exit_fee
        
        # Reset
        self.positions[sym] = Position()
        self.cooldown[sym] = self.cfg["risk"].get("cooldown_candles", 2)
        
        if self.verbose:
            emoji = "🟢" if pnl_net > 0 else "🔴"
            print(f"  {emoji} {sym} CLOSE {side} @ ${price:.2f} | ${pnl_net:+.2f} ({pnl_pct:+.1f}%) | {reason}")
        
        return True
    
    def process_candle(self, sym: str, candle: dict, all_prices: dict[str, float]) -> Optional[str]:
        # Add candle
        df = self.frames[sym]
        df.loc[len(df)] = [candle["open"], candle["high"], candle["low"], candle["close"], candle["volume"]]
        self.frames[sym] = df
        
        price = candle["close"]
        high = candle["high"]
        low = candle["low"]
        ts = candle["close_time"]
        all_prices[sym] = price
        
        # Day change
        self._check_day_change(ts, all_prices)
        
        # Cooldown
        if self.cooldown[sym] > 0:
            self.cooldown[sym] -= 1
        
        # Compute indicators
        s_cfg = self.cfg["strategy"]
        out = compute(
            df, 
            s_cfg["ema_fast"], 
            s_cfg["ema_slow"], 
            s_cfg["atr_len"],
            s_cfg.get("adx_len", 14),
            s_cfg.get("rsi_len", 14)
        )
        
        if out is None:
            return None
        
        short_trend = out.get("short_trend", "UNKNOWN")
        atr_val = out.get("atr")
        
        # Regime tracking
        old_trend = self.current_trend.get(sym, "UNKNOWN")
        if old_trend != "UNKNOWN" and old_trend != short_trend:
            self.regime_id[sym] = self.regime_id.get(sym, 0) + 1
        self.current_trend[sym] = short_trend
        
        pos = self.positions[sym]
        action = None
        
        # Update trailing
        if atr_val is not None:
            self._update_trailing(sym, high, low, atr_val)
        
        # === EXIT LOGIC ===
        if pos.state == "LONG":
            stop_hit = low <= pos.stop
            trail_hit = (pos.trail_stop > 0 and low <= pos.trail_stop)
            tp_hit = (pos.tp > 0 and high >= pos.tp)
            signal_exit = out.get("close_long_signal", False)
            
            # Use most recent trail if it's tighter than initial stop
            effective_stop = max(pos.stop, pos.trail_stop) if pos.trail_stop > 0 else pos.stop
            
            if trail_hit:
                reason = "TRAIL_STOP"
                self._close_position(sym, pos.trail_stop, reason, ts)
                action = f"CLOSE_LONG_{reason}"
            elif stop_hit:
                reason = "STOP"
                self._close_position(sym, pos.stop, reason, ts)
                action = f"CLOSE_LONG_{reason}"
            elif tp_hit:
                reason = "TAKE_PROFIT"
                self._close_position(sym, pos.tp, reason, ts)
                action = f"CLOSE_LONG_{reason}"
            elif signal_exit:
                reason = out.get("close_reason", "SIGNAL_EXIT")
                self._close_position(sym, price, reason, ts)
                action = f"CLOSE_LONG_{reason}"
        
        elif pos.state == "SHORT":
            stop_hit = high >= pos.stop
            trail_hit = (pos.trail_stop > 0 and high >= pos.trail_stop)
            tp_hit = (pos.tp > 0 and low <= pos.tp)
            signal_exit = out.get("close_short_signal", False)
            
            if trail_hit:
                reason = "TRAIL_STOP"
                self._close_position(sym, pos.trail_stop, reason, ts)
                action = f"CLOSE_SHORT_{reason}"
            elif stop_hit:
                reason = "STOP"
                self._close_position(sym, pos.stop, reason, ts)
                action = f"CLOSE_SHORT_{reason}"
            elif tp_hit:
                reason = "TAKE_PROFIT"
                self._close_position(sym, pos.tp, reason, ts)
                action = f"CLOSE_SHORT_{reason}"
            elif signal_exit:
                reason = out.get("close_reason", "SIGNAL_EXIT")
                self._close_position(sym, price, reason, ts)
                action = f"CLOSE_SHORT_{reason}"
        
        # === ENTRY LOGIC ===
        if pos.state == "FLAT":
            min_quality = s_cfg.get("min_entry_quality", 60)
            
            ok, direction, entry_type = should_enter(
                out,
                self.regime_id.get(sym, 0),
                self.last_traded_regime_id.get(sym, -1),
                min_quality=min_quality
            )
            
            if ok and atr_val is not None:
                can_trade, reason = self._can_trade(sym, all_prices)
                
                if can_trade:
                    quality = out.get("entry_quality", 0)
                    success = self._open_position(
                        sym, direction, price, atr_val, 
                        entry_type, quality, ts, all_prices
                    )
                    if success:
                        self.last_traded_regime_id[sym] = self.regime_id.get(sym, 0)
                        action = f"OPEN_{direction}_{entry_type}"
        
        # Record equity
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
    
    def _compute_results(self, symbols, interval, total_candles, start_ts, end_ts) -> BacktestResult:
        final_prices = {sym: self.frames[sym]["close"].iloc[-1] for sym in symbols if not self.frames[sym].empty}
        
        ending_equity = self._compute_equity(final_prices)
        total_return = (ending_equity - self.starting_equity) / self.starting_equity * 100
        
        # Trade stats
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
        
        # Expectancy = (Win% * Avg Win) + (Loss% * Avg Loss)
        if total_trades > 0:
            win_pct = len(winners) / total_trades
            loss_pct = len(losers) / total_trades
            expectancy = (win_pct * avg_win) + (loss_pct * avg_loss)
        else:
            expectancy = 0
        
        # Max drawdown
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        # Duration (in hours)
        interval_ms = interval_to_ms(interval)
        durations = [(t.exit_time - t.entry_time) / 3600000 for t in self.trades if t.exit_time > t.entry_time]
        avg_duration = np.mean(durations) if durations else 0
        
        # Max consecutive losses
        max_consec = 0
        current_consec = 0
        for t in self.trades:
            if t.pnl_net <= 0:
                current_consec += 1
                max_consec = max(max_consec, current_consec)
            else:
                current_consec = 0
        
        # Sharpe & Sortino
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
                periods_per_year = 365 * 24 * 60 / (interval_ms / 60000)
                sharpe = (avg_ret * np.sqrt(periods_per_year)) / std_ret if std_ret > 0 else 0
                
                # Sortino (downside deviation only)
                negative_returns = [r for r in returns if r < 0]
                downside_std = np.std(negative_returns) if negative_returns else std_ret
                sortino = (avg_ret * np.sqrt(periods_per_year)) / downside_std if downside_std > 0 else 0
            else:
                sharpe = 0
                sortino = 0
        else:
            sharpe = 0
            sortino = 0
        
        total_days = len(self.daily_stats)
        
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
            sortino_ratio=sortino,
            max_consecutive_losses=max_consec,
            total_fees_paid=self.total_fees_paid,
            avg_trades_per_day=total_trades / max(total_days, 1),
            expectancy=expectancy,
            trades=self.trades,
            equity_curve=self.equity_curve,
            daily_stats=self.daily_stats
        )


# ============================================================================
# OUTPUT
# ============================================================================

def print_results(result: BacktestResult):
    print("\n" + "="*70)
    print("📊 BACKTEST V3 - HIGH PROBABILITY TREND FOLLOWING")
    print("="*70)
    
    print(f"\n🪙 Symbols: {result.symbol}")
    print(f"⏱️  Interval: {result.interval}")
    print(f"📅 Period: {result.start_date} → {result.end_date} ({result.total_days} days)")
    print(f"📈 Total Candles: {result.total_candles:,}")
    
    print("\n" + "-"*50)
    print("💰 PERFORMANCE")
    print("-"*50)
    
    pnl = result.ending_equity - result.starting_equity
    emoji = "🟢" if pnl >= 0 else "🔴"
    
    print(f"Starting Equity:    ${result.starting_equity:.2f}")
    print(f"Ending Equity:      ${result.ending_equity:.2f}")
    print(f"{emoji} Net P&L:           ${pnl:+.2f} ({result.total_return_pct:+.2f}%)")
    print(f"💸 Total Fees:       ${result.total_fees_paid:.2f}")
    print(f"📉 Max Drawdown:     {result.max_drawdown_pct:.2f}%")
    
    print("\n" + "-"*50)
    print("📈 TRADE STATISTICS")
    print("-"*50)
    
    print(f"Total Trades:       {result.total_trades}")
    print(f"  📗 LONG trades:   {result.long_trades} (win rate: {result.long_win_rate:.1f}%)")
    print(f"  📕 SHORT trades:  {result.short_trades} (win rate: {result.short_win_rate:.1f}%)")
    print(f"Avg Trades/Day:     {result.avg_trades_per_day:.2f}")
    print(f"Overall Win Rate:   {result.win_rate:.1f}%")
    print(f"Avg Win:            ${result.avg_win:.2f}")
    print(f"Avg Loss:           ${result.avg_loss:.2f}")
    pf = f"{result.profit_factor:.2f}" if result.profit_factor != float('inf') else "∞"
    print(f"Profit Factor:      {pf}")
    print(f"Expectancy:         ${result.expectancy:.2f} / trade")
    print(f"Avg Duration:       {result.avg_trade_duration_hours:.1f} hours")
    
    print("\n" + "-"*50)
    print("⚠️  RISK METRICS")
    print("-"*50)
    
    print(f"Sharpe Ratio:       {result.sharpe_ratio:.2f}")
    print(f"Sortino Ratio:      {result.sortino_ratio:.2f}")
    print(f"Max Consec Loss:    {result.max_consecutive_losses}")
    
    # Trade log
    if result.trades:
        print("\n" + "-"*50)
        print("📜 TRADE LOG (last 20)")
        print("-"*50)
        
        for t in result.trades[-20:]:
            entry_dt = datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            exit_dt = datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            emoji = "🟢" if t.pnl_net >= 0 else "🔴"
            side_emoji = "📗" if t.side == "LONG" else "📕"
            
            print(f"{side_emoji} {t.symbol} {t.side:5} Q{t.entry_quality} | {entry_dt} → {exit_dt} | "
                  f"${t.entry_price:.2f} → ${t.exit_price:.2f} | "
                  f"{emoji} ${t.pnl_net:+.2f} | {t.reason}")
    
    print("\n" + "="*70)


def save_results(result: BacktestResult, output_dir: str = "backtest_results"):
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    # Summary JSON
    summary = {
        "version": "v3",
        "symbol": result.symbol,
        "interval": result.interval,
        "period": f"{result.start_date} - {result.end_date}",
        "total_days": result.total_days,
        "starting_equity": result.starting_equity,
        "ending_equity": result.ending_equity,
        "total_return_pct": result.total_return_pct,
        "max_drawdown_pct": result.max_drawdown_pct,
        "total_trades": result.total_trades,
        "long_trades": result.long_trades,
        "short_trades": result.short_trades,
        "win_rate": result.win_rate,
        "long_win_rate": result.long_win_rate,
        "short_win_rate": result.short_win_rate,
        "profit_factor": result.profit_factor if result.profit_factor != float('inf') else "inf",
        "expectancy": result.expectancy,
        "sharpe_ratio": result.sharpe_ratio,
        "sortino_ratio": result.sortino_ratio,
        "total_fees_paid": result.total_fees_paid,
    }
    
    with open(os.path.join(output_dir, f"summary_v3_{timestamp}.json"), "w") as f:
        json.dump(summary, f, indent=2)
    
    # Trades CSV
    if result.trades:
        trades_data = [{
            "symbol": t.symbol,
            "side": t.side,
            "entry_type": t.entry_type,
            "entry_quality": t.entry_quality,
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
        } for t in result.trades]
        
        pd.DataFrame(trades_data).to_csv(
            os.path.join(output_dir, f"trades_v3_{timestamp}.csv"), index=False
        )
    
    # Equity CSV
    if result.equity_curve:
        eq_data = [
            {"timestamp": datetime.fromtimestamp(ts/1000, tz=timezone.utc).isoformat(), "equity": eq}
            for ts, eq in result.equity_curve
        ]
        pd.DataFrame(eq_data).to_csv(
            os.path.join(output_dir, f"equity_v3_{timestamp}.csv"), index=False
        )
    
    print(f"\n💾 Results saved to {output_dir}/")


# ============================================================================
# MAIN
# ============================================================================

async def main():
    parser = argparse.ArgumentParser(description="Backtest V3 - High Probability")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--start", type=str)
    parser.add_argument("--end", type=str)
    parser.add_argument("--interval", type=str)
    parser.add_argument("--symbols", type=str)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--output", default="backtest_results")
    parser.add_argument("--verbose", action="store_true")
    
    args = parser.parse_args()
    
    print("📂 Loading config...")
    cfg = load_config(args.config)
    
    if args.interval:
        cfg["interval"] = args.interval
    if args.symbols:
        cfg["symbols"] = [s.strip() for s in args.symbols.split(",")]
    
    # V3 defaults
    cfg.setdefault("strategy", {})
    cfg["strategy"].setdefault("min_entry_quality", 60)
    cfg["strategy"].setdefault("atr_stop_mult", 2.0)
    cfg["strategy"].setdefault("atr_trail_mult", 2.5)
    
    cfg.setdefault("portfolio", {})
    cfg["portfolio"].setdefault("min_stop_pct", 0.005)
    cfg["portfolio"].setdefault("max_order_notional_usdt", 100.0)
    
    symbols = cfg["symbols"]
    interval = cfg["interval"]
    
    print(f"🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {interval}")
    
    s_cfg = cfg.get("strategy", {})
    print(f"📊 Strategy: EMA({s_cfg.get('ema_fast', 9)}/{s_cfg.get('ema_slow', 21)}/50) | "
          f"ADX + RSI + Volume filter | Quality ≥ {s_cfg.get('min_entry_quality', 60)}")
    
    fees = cfg.get("fees", {})
    print(f"💸 Fees: {fees.get('taker_bps', 10)}bps + {fees.get('slippage_bps', 3)}bps slippage")
    
    # Time range
    if args.start and args.end:
        start_dt = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end_dt = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=args.days)
    
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)
    
    print(f"📅 Period: {start_dt.strftime('%Y-%m-%d')} → {end_dt.strftime('%Y-%m-%d')}")
    
    # Fetch data
    print("\n📥 Fetching historical data...")
    klines_by_symbol = {}
    
    for sym in symbols:
        print(f"  {sym}...", end=" ", flush=True)
        klines = await fetch_klines(sym, interval, start_ms, end_ms)
        klines_by_symbol[sym] = klines
        print(f"{len(klines)} candles")
    
    # Run backtest
    print("\n🔄 Running V3 backtest...")
    backtester = BacktesterV3(cfg, verbose=args.verbose)
    result = backtester.run(klines_by_symbol)
    
    # Output
    print_results(result)
    
    if args.save:
        save_results(result, args.output)


if __name__ == "__main__":
    asyncio.run(main())

