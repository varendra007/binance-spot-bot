"""
Hybrid Strategy - Adaptive to Market Conditions
================================================

Combines the best of both worlds:
- MEAN REVERSION when ADX < 25 (ranging market)
- TREND FOLLOWING when ADX > 30 (trending market)
- NO TRADES when 25 <= ADX <= 30 (uncertain regime)

This strategy adapts to the market environment rather than
forcing one approach on all conditions.
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from .indicators import ema, atr, adx, rsi, sma

def bollinger_bands(series: pd.Series, n: int = 20, num_std: float = 2.0):
    middle = sma(series, n)
    std = series.rolling(n).std()
    upper = middle + (num_std * std)
    lower = middle - (num_std * std)
    return lower, middle, upper


def compute(
    df: pd.DataFrame, 
    ema_fast: int = 9,
    ema_slow: int = 21,
    rsi_len: int = 14,
    bb_len: int = 20,
    bb_std: float = 2.0,
    adx_len: int = 14,
    atr_len: int = 14
) -> dict | None:
    """
    Compute hybrid trading signals.
    
    Returns adaptive signals based on market regime.
    """
    min_periods = max(bb_len, adx_len, rsi_len, atr_len, ema_slow) + 10
    if len(df) < min_periods:
        return None

    df = df.copy()
    
    # All indicators
    df["ema_fast"] = ema(df["close"], ema_fast)
    df["ema_slow"] = ema(df["close"], ema_slow)
    df["rsi"] = rsi(df["close"], rsi_len)
    df["adx"] = adx(df, adx_len)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    
    # Bollinger Bands
    bb_lower, bb_middle, bb_upper = bollinger_bands(df["close"], bb_len, bb_std)
    df["bb_lower"] = bb_lower
    df["bb_middle"] = bb_middle
    df["bb_upper"] = bb_upper
    df["bb_pct"] = (df["close"] - bb_lower) / (bb_upper - bb_lower + 1e-10)
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    price = float(latest["close"])
    ema_fast_val = float(latest["ema_fast"])
    ema_slow_val = float(latest["ema_slow"])
    ema_diff = ema_fast_val - ema_slow_val
    
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else None
    adx_val = float(latest["adx"]) if pd.notna(latest["adx"]) else None
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    
    bb_lower_val = float(latest["bb_lower"])
    bb_middle_val = float(latest["bb_middle"])
    bb_upper_val = float(latest["bb_upper"])
    bb_pct_val = float(latest["bb_pct"]) if pd.notna(latest["bb_pct"]) else None
    
    # EMA cross detection
    prev_diff = prev["ema_fast"] - prev["ema_slow"]
    cross_up = (prev_diff <= 0 and ema_diff > 0)
    cross_down = (prev_diff >= 0 and ema_diff < 0)
    ema_trend = "BULL" if ema_diff > 0 else "BEAR"
    
    # === DETERMINE MARKET REGIME ===
    if adx_val is None:
        regime = "UNKNOWN"
    elif adx_val < 25:
        regime = "RANGING"
    elif adx_val > 30:
        regime = "TRENDING"
    else:
        regime = "NEUTRAL"  # No trade zone
    
    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    entry_quality = 0
    strategy_used = "NONE"
    target = None
    stop_mult = 2.0  # Default
    
    # === RANGING MARKET - MEAN REVERSION ===
    if regime == "RANGING":
        strategy_used = "MEAN_REVERSION"
        
        is_oversold = rsi_val is not None and rsi_val < 30
        is_overbought = rsi_val is not None and rsi_val > 70
        near_lower = bb_pct_val is not None and bb_pct_val < 0.2
        near_upper = bb_pct_val is not None and bb_pct_val > 0.8
        
        # RSI turning
        prev_rsi = float(prev["rsi"]) if pd.notna(prev["rsi"]) else None
        rsi_turning_up = (prev_rsi is not None and rsi_val is not None and 
                          prev_rsi < rsi_val and prev_rsi < 35)
        rsi_turning_down = (prev_rsi is not None and rsi_val is not None and 
                            prev_rsi > rsi_val and prev_rsi > 65)
        
        # LONG setup (buy dip)
        if is_oversold and near_lower:
            entry_quality = 55
            if bb_pct_val < 0.05:
                entry_quality += 15
            if rsi_val < 20:
                entry_quality += 10
            if rsi_turning_up:
                entry_quality += 10
            
            signal = "BUY"
            direction = "LONG"
            entry_type = "MR_OVERSOLD"
            target = bb_middle_val  # Target: middle band
            stop_mult = 2.5  # Wider stop for MR
        
        # SHORT setup (sell rally)
        elif is_overbought and near_upper:
            entry_quality = 55
            if bb_pct_val > 0.95:
                entry_quality += 15
            if rsi_val > 80:
                entry_quality += 10
            if rsi_turning_down:
                entry_quality += 10
            
            signal = "SELL"
            direction = "SHORT"
            entry_type = "MR_OVERBOUGHT"
            target = bb_middle_val
            stop_mult = 2.5
    
    # === TRENDING MARKET - TREND FOLLOWING ===
    elif regime == "TRENDING":
        strategy_used = "TREND_FOLLOW"
        
        # Strong trend confirmation
        is_strong = adx_val is not None and adx_val >= 35
        
        # RSI filter (not extreme)
        rsi_ok_long = rsi_val is not None and 30 < rsi_val < 65
        rsi_ok_short = rsi_val is not None and 35 < rsi_val < 70
        
        # LONG on cross up or pullback in uptrend
        if cross_up and rsi_ok_long:
            entry_quality = 60
            if is_strong:
                entry_quality += 15
            if rsi_val and 40 < rsi_val < 55:
                entry_quality += 10
            
            signal = "BUY"
            direction = "LONG"
            entry_type = "TF_CROSS_UP"
            target = None  # No fixed target, use trailing
            stop_mult = 1.5  # Tighter stop for TF
        
        # SHORT on cross down or pullback in downtrend
        elif cross_down and rsi_ok_short:
            entry_quality = 60
            if is_strong:
                entry_quality += 15
            if rsi_val and 45 < rsi_val < 60:
                entry_quality += 10
            
            signal = "SELL"
            direction = "SHORT"
            entry_type = "TF_CROSS_DOWN"
            target = None
            stop_mult = 1.5
    
    # === EXIT SIGNALS ===
    close_long_signal = False
    close_short_signal = False
    close_reason = None
    
    if strategy_used == "MEAN_REVERSION":
        # MR exits on RSI normalization
        if rsi_val is not None and rsi_val > 55:
            close_long_signal = True
            close_reason = "RSI_NORMAL"
        if rsi_val is not None and rsi_val < 45:
            close_short_signal = True
            close_reason = "RSI_NORMAL"
    else:
        # TF exits on trend reversal or RSI extreme
        if cross_down:
            close_long_signal = True
            close_reason = "CROSS_DOWN"
        if cross_up:
            close_short_signal = True
            close_reason = "CROSS_UP"
        if rsi_val is not None and rsi_val > 80:
            close_long_signal = True
            close_reason = "RSI_OVERBOUGHT"
        if rsi_val is not None and rsi_val < 20:
            close_short_signal = True
            close_reason = "RSI_OVERSOLD"
    
    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        "entry_quality": entry_quality,
        
        # Strategy info
        "regime": regime,
        "strategy_used": strategy_used,
        "target": target,
        "stop_mult": stop_mult,
        
        # Trends
        "ema_trend": ema_trend,
        "cross_up": cross_up,
        "cross_down": cross_down,
        
        # Exit signals
        "close_long_signal": close_long_signal,
        "close_short_signal": close_short_signal,
        "close_reason": close_reason,
        
        # Indicators
        "ema_fast": ema_fast_val,
        "ema_slow": ema_slow_val,
        "ema_diff": ema_diff,
        "adx": adx_val,
        "rsi": rsi_val,
        "bb_pct": bb_pct_val,
        "bb_lower": bb_lower_val,
        "bb_middle": bb_middle_val,
        "bb_upper": bb_upper_val,
        "atr": atr_val,
        "atr_pct": atr_pct,
        "close": price,
    }


def should_enter(
    indicators: dict,
    regime_id: int,
    last_traded_regime_id: int,
    min_quality: int = 55
) -> tuple[bool, str, str, float, float | None]:
    """
    Determine if we should enter.
    
    Returns: (should_enter, direction, entry_type, stop_mult, target)
    """
    if indicators is None:
        return False, "NEUTRAL", "", 2.0, None
    
    # Skip uncertain regimes
    regime = indicators.get("regime", "UNKNOWN")
    if regime in ("UNKNOWN", "NEUTRAL"):
        return False, "NEUTRAL", "BAD_REGIME", 2.0, None
    
    entry_quality = indicators.get("entry_quality", 0)
    entry_type = indicators.get("entry_type", "")
    direction = indicators.get("direction", "NEUTRAL")
    stop_mult = indicators.get("stop_mult", 2.0)
    target = indicators.get("target")
    
    if entry_quality < min_quality:
        return False, "NEUTRAL", "QUALITY_LOW", 2.0, None
    
    # For TF: allow regime entry if haven't traded this regime
    if indicators.get("strategy_used") == "TREND_FOLLOW":
        if not entry_type:  # No crossover
            if regime_id != last_traded_regime_id:
                # Allow regime entry in strong trend
                ema_trend = indicators.get("ema_trend")
                rsi = indicators.get("rsi")
                adx = indicators.get("adx")
                
                if ema_trend == "BULL" and adx and adx > 35:
                    if rsi and 35 < rsi < 60:
                        return True, "LONG", "TF_REGIME", 1.5, None
                elif ema_trend == "BEAR" and adx and adx > 35:
                    if rsi and 40 < rsi < 65:
                        return True, "SHORT", "TF_REGIME", 1.5, None
            return False, "NEUTRAL", "NO_SIGNAL", 2.0, None
    
    if direction in ("LONG", "SHORT") and entry_type:
        return True, direction, entry_type, stop_mult, target
    
    return False, "NEUTRAL", "NO_SIGNAL", 2.0, None

