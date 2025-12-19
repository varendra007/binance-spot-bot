#!/usr/bin/env python3
"""
Hybrid Strategy Backtest
========================

Adaptive strategy that uses:
- Mean Reversion when ADX < 25 (ranging)
- Trend Following when ADX > 30 (trending)
- No trades when ADX 25-30 (uncertain)

Usage:
    python -m src.backtest_hybrid --days 90 --interval 4h --save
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

from .strategy_hybrid import compute, should_enter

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
    strategy: str = ""


@dataclass
class Position:
    state: str = "FLAT"
    qty: float = 0.0
    entry: float = 0.0
    entry_time: int = 0
    stop: float = 0.0
    target: float = 0.0
    trail_stop: float = 0.0
    highest: float = 0.0
    lowest: float = 0.0
    entry_type: str = ""
    strategy: str = ""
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
    mr_trades: int
    tf_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    mr_win_rate: float
    tf_win_rate: float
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


class HybridBacktest:
    """Hybrid strategy backtest engine."""
    
    def __init__(self, cfg: dict, verbose: bool = False):
        self.cfg = cfg
        self.verbose = verbose
        self.starting_equity = float(cfg["starting_bankroll_usdt"])
        
        fees_cfg = cfg.get("fees", {})
        self.taker_fee_bps = fees_cfg.get("taker_bps", 10)
        self.slippage_bps = fees_cfg.get("slippage_bps", 3)
        
        self.cash = self.starting_equity
        self.positions: dict[str, Position] = {}
        self.frames: dict[str, pd.DataFrame] = {}
        
        self.regime_id: dict[str, int] = {}
        self.last_traded_regime_id: dict[str, int] = {}
        self.cooldown: dict[str, int] = {}
        
        self.current_day: Optional[date] = None
        self.trades_today = 0
        self.daily_start_equity = self.starting_equity
        
        self.trades: list[Trade] = []
        self.equity_curve: list[tuple[int, float]] = []
        self.total_fees_paid = 0.0
        
        for sym in cfg["symbols"]:
            self.positions[sym] = Position()
            self.frames[sym] = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
            self.regime_id[sym] = 0
            self.last_traded_regime_id[sym] = -1
            self.cooldown[sym] = 0
    
    def _fee(self, notional: float) -> float:
        return notional * (self.taker_fee_bps + self.slippage_bps) / 10000
    
    def _check_day(self, ts: int, prices: dict[str, float]):
        day = ts_to_date(ts)
        if self.current_day is None:
            self.current_day = day
            return
        if day != self.current_day:
            self.current_day = day
            self.trades_today = 0
            self.daily_start_equity = self._equity(prices)
    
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
    
    def _can_trade(self, prices: dict[str, float]) -> tuple[bool, str]:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        if self.trades_today >= r["max_trades_per_day"]:
            return False, "max_trades"
        
        eq = self._equity(prices)
        dd = (eq - self.daily_start_equity) / max(self.daily_start_equity, 1e-9)
        if dd <= -r["daily_loss_limit_pct"]:
            return False, "daily_limit"
        
        max_pos = port.get("max_open_positions", 2)
        open_cnt = sum(1 for p in self.positions.values() if p.state != "FLAT")
        if open_cnt >= max_pos:
            return False, "max_positions"
        
        return True, "OK"
    
    def _calc_qty(self, price: float, stop_dist: float, prices: dict[str, float]) -> float:
        r = self.cfg["risk"]
        port = self.cfg.get("portfolio", {})
        
        eq = self._equity(prices)
        risk = eq * r["risk_pct_per_trade"]
        qty = risk / stop_dist if stop_dist > 0 else 0
        notional = qty * price
        
        min_n = 10.0
        max_n = port.get("max_order_notional_usdt", 100.0)
        reserve = port.get("reserve_cash_pct", 0.20)
        usable = max(0, self.cash - eq * reserve)
        
        capped = min(max(notional, min_n), usable, max_n)
        return capped / price if capped >= min_n else 0.0
    
    def _open(self, sym: str, side: str, price: float, atr: float, stop_mult: float, 
              target: float | None, entry_type: str, strategy: str, ts: int, prices: dict[str, float]) -> bool:
        port = self.cfg.get("portfolio", {})
        
        min_stop_pct = port.get("min_stop_pct", 0.005)
        stop_dist = max(stop_mult * atr, price * min_stop_pct)
        
        qty = self._calc_qty(price, stop_dist, prices)
        if qty <= 0:
            return False
        
        notional = qty * price
        fee = self._fee(notional)
        self.total_fees_paid += fee
        self.cash -= (notional + fee)
        
        if side == "LONG":
            stop = price - stop_dist
            trail = price - 1.8 * atr if strategy == "TREND_FOLLOW" else 0
        else:
            stop = price + stop_dist
            trail = price + 1.8 * atr if strategy == "TREND_FOLLOW" else 0
        
        self.positions[sym] = Position(
            state=side,
            qty=qty,
            entry=price,
            entry_time=ts,
            stop=stop,
            target=target or 0,
            trail_stop=trail,
            highest=price if side == "LONG" else 0,
            lowest=price if side == "SHORT" else 0,
            entry_type=entry_type,
            strategy=strategy,
            entry_notional=notional,
            entry_fee=fee
        )
        
        self.trades_today += 1
        
        if self.verbose:
            strat = "MR" if strategy == "MEAN_REVERSION" else "TF"
            print(f"  🎯 {sym} {side} [{strat}] @ ${price:.2f} | stop=${stop:.2f} | {entry_type}")
        
        return True
    
    def _close(self, sym: str, price: float, reason: str, ts: int) -> bool:
        pos = self.positions[sym]
        if pos.state == "FLAT":
            return False
        
        side = pos.state
        exit_n = pos.qty * price
        fee = self._fee(exit_n)
        self.total_fees_paid += fee
        
        if side == "LONG":
            pnl = (price - pos.entry) * pos.qty
        else:
            pnl = (pos.entry - price) * pos.qty
        
        pnl_net = pnl - pos.entry_fee - fee
        pnl_pct = (pnl / (pos.entry * pos.qty) * 100) if pos.entry * pos.qty > 0 else 0
        
        trade = Trade(
            symbol=sym,
            side=side,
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
            strategy=pos.strategy
        )
        self.trades.append(trade)
        
        if side == "LONG":
            self.cash += exit_n - fee
        else:
            self.cash += pos.entry_notional + pnl - fee
        
        self.positions[sym] = Position()
        self.cooldown[sym] = self.cfg["risk"].get("cooldown_candles", 1)
        
        if self.verbose:
            emoji = "🟢" if pnl_net > 0 else "🔴"
            strat = "MR" if trade.strategy == "MEAN_REVERSION" else "TF"
            print(f"  {emoji} {sym} CLOSE {side} [{strat}] @ ${price:.2f} | ${pnl_net:+.2f} | {reason}")
        
        return True
    
    def _update_trail(self, sym: str, high: float, low: float, atr: float):
        pos = self.positions[sym]
        if pos.state == "FLAT" or pos.strategy != "TREND_FOLLOW":
            return
        
        if pos.state == "LONG":
            if high > pos.highest:
                pos.highest = high
            new_trail = pos.highest - 1.8 * atr
            if new_trail > pos.trail_stop:
                pos.trail_stop = new_trail
        else:
            if pos.lowest == 0 or low < pos.lowest:
                pos.lowest = low
            new_trail = pos.lowest + 1.8 * atr
            if pos.trail_stop == 0 or new_trail < pos.trail_stop:
                pos.trail_stop = new_trail
        
        self.positions[sym] = pos
    
    def process(self, sym: str, candle: dict, all_prices: dict[str, float]) -> Optional[str]:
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
        
        s = self.cfg.get("strategy", {})
        out = compute(
            df,
            ema_fast=s.get("ema_fast", 9),
            ema_slow=s.get("ema_slow", 21),
            rsi_len=s.get("rsi_len", 14),
            bb_len=s.get("bb_len", 20),
            bb_std=s.get("bb_std", 2.0),
            adx_len=s.get("adx_len", 14),
            atr_len=s.get("atr_len", 14)
        )
        
        if out is None:
            return None
        
        atr_val = out.get("atr")
        pos = self.positions[sym]
        action = None
        
        # Regime tracking
        regime = out.get("regime", "UNKNOWN")
        old_trend = out.get("ema_trend", "BULL")
        if regime in ("RANGING", "TRENDING"):
            curr_trend = out.get("ema_trend", "UNKNOWN")
            if self.regime_id.get(sym) is None:
                self.regime_id[sym] = 0
            # Increment on trend flip
            prev_diff_sign = (self.frames[sym].iloc[-2]["close"] - float(self.frames[sym].iloc[-2]["close"])) if len(self.frames[sym]) > 1 else 0
        
        # Update trailing for TF
        if atr_val:
            self._update_trail(sym, high, low, atr_val)
        
        # === EXITS ===
        if pos.state == "LONG":
            stop_hit = low <= pos.stop
            trail_hit = pos.trail_stop > 0 and low <= pos.trail_stop
            target_hit = pos.target > 0 and high >= pos.target
            sig_exit = out.get("close_long_signal", False)
            
            if trail_hit:
                self._close(sym, pos.trail_stop, "TRAIL", ts)
                action = "EXIT_TRAIL"
            elif stop_hit:
                self._close(sym, pos.stop, "STOP", ts)
                action = "EXIT_STOP"
            elif target_hit:
                self._close(sym, pos.target, "TARGET", ts)
                action = "EXIT_TARGET"
            elif sig_exit:
                self._close(sym, price, out.get("close_reason", "SIGNAL"), ts)
                action = "EXIT_SIGNAL"
        
        elif pos.state == "SHORT":
            stop_hit = high >= pos.stop
            trail_hit = pos.trail_stop > 0 and high >= pos.trail_stop
            target_hit = pos.target > 0 and low <= pos.target
            sig_exit = out.get("close_short_signal", False)
            
            if trail_hit:
                self._close(sym, pos.trail_stop, "TRAIL", ts)
                action = "EXIT_TRAIL"
            elif stop_hit:
                self._close(sym, pos.stop, "STOP", ts)
                action = "EXIT_STOP"
            elif target_hit:
                self._close(sym, pos.target, "TARGET", ts)
                action = "EXIT_TARGET"
            elif sig_exit:
                self._close(sym, price, out.get("close_reason", "SIGNAL"), ts)
                action = "EXIT_SIGNAL"
        
        # === ENTRIES ===
        if pos.state == "FLAT" and self.cooldown[sym] == 0:
            min_q = s.get("min_entry_quality", 55)
            ok, direction, entry_type, stop_mult, target = should_enter(
                out,
                self.regime_id.get(sym, 0),
                self.last_traded_regime_id.get(sym, -1),
                min_quality=min_q
            )
            
            if ok and atr_val:
                can, _ = self._can_trade(all_prices)
                if can:
                    strategy = out.get("strategy_used", "UNKNOWN")
                    success = self._open(sym, direction, price, atr_val, stop_mult, target, 
                                        entry_type, strategy, ts, all_prices)
                    if success:
                        self.last_traded_regime_id[sym] = self.regime_id.get(sym, 0)
                        action = f"OPEN_{direction}"
        
        eq = self._equity(all_prices)
        self.equity_curve.append((ts, eq))
        
        return action
    
    def run(self, klines_by_symbol: dict[str, list[dict]]) -> BacktestResult:
        all_candles = []
        for sym, klines in klines_by_symbol.items():
            for k in klines:
                all_candles.append((k["close_time"], sym, k))
        all_candles.sort(key=lambda x: x[0])
        
        if not all_candles:
            raise ValueError("No candles")
        
        prices: dict[str, float] = {}
        total = 0
        
        for ts, sym, candle in all_candles:
            self.process(sym, candle, prices)
            total += 1
        
        return self._results(
            list(klines_by_symbol.keys()),
            self.cfg["interval"],
            total,
            all_candles[0][0],
            all_candles[-1][0]
        )
    
    def _results(self, symbols, interval, total_candles, start_ts, end_ts) -> BacktestResult:
        final_prices = {s: self.frames[s]["close"].iloc[-1] for s in symbols if not self.frames[s].empty}
        ending = self._equity(final_prices)
        ret = (ending - self.starting_equity) / self.starting_equity * 100
        
        total = len(self.trades)
        longs = [t for t in self.trades if t.side == "LONG"]
        shorts = [t for t in self.trades if t.side == "SHORT"]
        mr = [t for t in self.trades if t.strategy == "MEAN_REVERSION"]
        tf = [t for t in self.trades if t.strategy == "TREND_FOLLOW"]
        
        wins = [t for t in self.trades if t.pnl_net > 0]
        losses = [t for t in self.trades if t.pnl_net <= 0]
        mr_wins = [t for t in mr if t.pnl_net > 0]
        tf_wins = [t for t in tf if t.pnl_net > 0]
        
        win_rate = (len(wins) / total * 100) if total > 0 else 0
        mr_win_rate = (len(mr_wins) / len(mr) * 100) if mr else 0
        tf_win_rate = (len(tf_wins) / len(tf) * 100) if tf else 0
        
        avg_win = np.mean([t.pnl_net for t in wins]) if wins else 0
        avg_loss = np.mean([t.pnl_net for t in losses]) if losses else 0
        
        tot_win = sum(t.pnl_net for t in wins)
        tot_loss = abs(sum(t.pnl_net for t in losses))
        pf = (tot_win / tot_loss) if tot_loss > 0 else float('inf')
        
        expectancy = (len(wins)/total * avg_win) + (len(losses)/total * avg_loss) if total > 0 else 0
        
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        durs = [(t.exit_time - t.entry_time) / 3600000 for t in self.trades if t.exit_time > t.entry_time]
        avg_dur = np.mean(durs) if durs else 0
        
        max_consec = curr_consec = 0
        for t in self.trades:
            if t.pnl_net <= 0:
                curr_consec += 1
                max_consec = max(max_consec, curr_consec)
            else:
                curr_consec = 0
        
        if len(self.equity_curve) > 1:
            rets = []
            for i in range(1, len(self.equity_curve)):
                prev = self.equity_curve[i-1][1]
                curr = self.equity_curve[i][1]
                rets.append((curr - prev) / prev if prev > 0 else 0)
            
            if rets:
                avg_r = np.mean(rets)
                std_r = np.std(rets)
                interval_ms = interval_to_ms(interval)
                periods = 365 * 24 * 60 / (interval_ms / 60000)
                sharpe = (avg_r * np.sqrt(periods)) / std_r if std_r > 0 else 0
            else:
                sharpe = 0
        else:
            sharpe = 0
        
        total_days = int((end_ts - start_ts) / (24 * 60 * 60 * 1000)) + 1
        
        return BacktestResult(
            symbol=",".join(symbols),
            interval=interval,
            start_date=datetime.fromtimestamp(start_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            end_date=datetime.fromtimestamp(end_ts/1000, tz=timezone.utc).strftime("%Y-%m-%d"),
            total_candles=total_candles,
            total_days=total_days,
            starting_equity=self.starting_equity,
            ending_equity=ending,
            total_return_pct=ret,
            max_drawdown_pct=max_dd,
            total_trades=total,
            long_trades=len(longs),
            short_trades=len(shorts),
            mr_trades=len(mr),
            tf_trades=len(tf),
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate=win_rate,
            mr_win_rate=mr_win_rate,
            tf_win_rate=tf_win_rate,
            avg_win=avg_win,
            avg_loss=avg_loss,
            profit_factor=pf,
            avg_trade_duration_hours=avg_dur,
            sharpe_ratio=sharpe,
            max_consecutive_losses=max_consec,
            total_fees_paid=self.total_fees_paid,
            avg_trades_per_day=total / max(total_days, 1),
            expectancy=expectancy,
            trades=self.trades,
            equity_curve=self.equity_curve,
        )


def print_results(r: BacktestResult):
    print("\n" + "="*70)
    print("📊 HYBRID STRATEGY BACKTEST")
    print("="*70)
    
    print(f"\n🪙 Symbols: {r.symbol}")
    print(f"⏱️  Interval: {r.interval}")
    print(f"📅 Period: {r.start_date} → {r.end_date} ({r.total_days} days)")
    
    print("\n" + "-"*50)
    print("💰 PERFORMANCE")
    print("-"*50)
    
    pnl = r.ending_equity - r.starting_equity
    emoji = "🟢" if pnl >= 0 else "🔴"
    
    print(f"Starting:     ${r.starting_equity:.2f}")
    print(f"Ending:       ${r.ending_equity:.2f}")
    print(f"{emoji} Net P&L:     ${pnl:+.2f} ({r.total_return_pct:+.2f}%)")
    print(f"💸 Fees:       ${r.total_fees_paid:.2f}")
    print(f"📉 Max DD:     {r.max_drawdown_pct:.2f}%")
    
    print("\n" + "-"*50)
    print("📈 BY STRATEGY")
    print("-"*50)
    
    print(f"Mean Reversion: {r.mr_trades} trades ({r.mr_win_rate:.1f}% win)")
    print(f"Trend Follow:   {r.tf_trades} trades ({r.tf_win_rate:.1f}% win)")
    
    print("\n" + "-"*50)
    print("📈 OVERALL STATS")
    print("-"*50)
    
    print(f"Total Trades:   {r.total_trades}")
    print(f"  📗 LONG:      {r.long_trades}")
    print(f"  📕 SHORT:     {r.short_trades}")
    print(f"Win Rate:       {r.win_rate:.1f}%")
    print(f"Avg Win:        ${r.avg_win:.2f}")
    print(f"Avg Loss:       ${r.avg_loss:.2f}")
    pf = f"{r.profit_factor:.2f}" if r.profit_factor != float('inf') else "∞"
    print(f"Profit Factor:  {pf}")
    print(f"Expectancy:     ${r.expectancy:.2f}/trade")
    print(f"Sharpe:         {r.sharpe_ratio:.2f}")
    
    if r.trades:
        print("\n" + "-"*50)
        print("📜 LAST 15 TRADES")
        print("-"*50)
        
        for t in r.trades[-15:]:
            dt = datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).strftime("%m/%d %H:%M")
            emoji = "🟢" if t.pnl_net >= 0 else "🔴"
            side_emoji = "📗" if t.side == "LONG" else "📕"
            strat = "MR" if t.strategy == "MEAN_REVERSION" else "TF"
            
            print(f"{side_emoji} {t.symbol} {t.side:5} [{strat}] | {dt} | "
                  f"${t.entry_price:.2f} → ${t.exit_price:.2f} | "
                  f"{emoji} ${t.pnl_net:+.2f} | {t.reason}")
    
    print("\n" + "="*70)


def save_results(r: BacktestResult, output_dir: str = "backtest_results"):
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    summary = {
        "strategy": "hybrid",
        "symbol": r.symbol,
        "interval": r.interval,
        "period": f"{r.start_date} - {r.end_date}",
        "total_return_pct": r.total_return_pct,
        "max_drawdown_pct": r.max_drawdown_pct,
        "total_trades": r.total_trades,
        "mr_trades": r.mr_trades,
        "tf_trades": r.tf_trades,
        "win_rate": r.win_rate,
        "mr_win_rate": r.mr_win_rate,
        "tf_win_rate": r.tf_win_rate,
        "profit_factor": r.profit_factor if r.profit_factor != float('inf') else "inf",
        "expectancy": r.expectancy,
        "sharpe_ratio": r.sharpe_ratio,
    }
    
    with open(os.path.join(output_dir, f"hybrid_summary_{ts}.json"), "w") as f:
        json.dump(summary, f, indent=2)
    
    if r.trades:
        trades_data = [{
            "symbol": t.symbol,
            "side": t.side,
            "strategy": t.strategy,
            "entry_type": t.entry_type,
            "entry_time": datetime.fromtimestamp(t.entry_time/1000, tz=timezone.utc).isoformat(),
            "exit_time": datetime.fromtimestamp(t.exit_time/1000, tz=timezone.utc).isoformat(),
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "pnl_net": t.pnl_net,
            "reason": t.reason,
        } for t in r.trades]
        
        pd.DataFrame(trades_data).to_csv(
            os.path.join(output_dir, f"hybrid_trades_{ts}.csv"), index=False
        )
    
    print(f"\n💾 Saved to {output_dir}/")


async def main():
    parser = argparse.ArgumentParser(description="Hybrid Backtest")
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
    
    symbols = cfg["symbols"]
    interval = cfg["interval"]
    
    print(f"🪙 Symbols: {symbols}")
    print(f"⏱️  Interval: {interval}")
    print(f"📊 Strategy: HYBRID (MR when ADX<25, TF when ADX>30)")
    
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
    
    print("\n🔄 Running backtest...")
    bt = HybridBacktest(cfg, verbose=args.verbose)
    result = bt.run(klines)
    
    print_results(result)
    
    if args.save:
        save_results(result, "backtest_results")


if __name__ == "__main__":
    asyncio.run(main())

