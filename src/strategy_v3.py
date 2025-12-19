"""
Strategy V3 - High-Probability Trend Following
===============================================

Key improvements over v2:
1. Multi-timeframe confirmation (use higher TF bias)
2. Stronger entry filters (ADX + RSI + Volume)
3. Wait for pullbacks instead of chasing breakouts
4. Wider stops, let winners run
5. Only trade in strong trends

Entry rules:
- LONG: ADX > 25, RSI between 40-60 (not overbought), EMA bullish
- SHORT: ADX > 25, RSI between 40-60 (not oversold), EMA bearish
- Only enter on pullbacks (price near EMA slow)

Exit rules:
- ATR trailing stop (tight enough to lock profits)
- RSI extremes (>80 for longs, <20 for shorts)
- Trend reversal
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from .indicators import ema, atr, adx, rsi

def compute(
    df: pd.DataFrame, 
    ema_fast: int, 
    ema_slow: int, 
    atr_len: int, 
    adx_len: int = 14,
    rsi_len: int = 14
) -> dict | None:
    """
    Compute high-probability trading signals.
    """
    min_periods = max(ema_slow, atr_len, adx_len, rsi_len) + 10
    if len(df) < min_periods:
        return None

    df = df.copy()
    df["ema_fast"] = ema(df["close"], ema_fast)
    df["ema_slow"] = ema(df["close"], ema_slow)
    df["ema_long"] = ema(df["close"], 50)  # Longer term trend
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    df["adx"] = adx(df, adx_len)
    df["rsi"] = rsi(df["close"], rsi_len)
    
    # Volume filter (compare to average)
    df["vol_sma"] = df["volume"].rolling(20).mean()
    df["vol_ratio"] = df["volume"] / (df["vol_sma"] + 1e-10)

    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    price = float(latest["close"])
    ema_fast_val = float(latest["ema_fast"])
    ema_slow_val = float(latest["ema_slow"])
    ema_long_val = float(latest["ema_long"])
    ema_diff = ema_fast_val - ema_slow_val
    
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    adx_val = float(latest["adx"]) if pd.notna(latest["adx"]) else None
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else None
    vol_ratio = float(latest["vol_ratio"]) if pd.notna(latest["vol_ratio"]) else 1.0
    
    # Cross detection
    prev_diff = prev["ema_fast"] - prev["ema_slow"]
    cross_up = (prev_diff <= 0 and ema_diff > 0)
    cross_down = (prev_diff >= 0 and ema_diff < 0)
    
    # Multi-timeframe trend (using EMA50 as proxy for higher TF)
    long_trend = "BULL" if price > ema_long_val else "BEAR"
    short_trend = "BULL" if ema_diff > 0 else "BEAR"
    
    # Distance from slow EMA (for pullback detection)
    ema_distance_pct = (price - ema_slow_val) / ema_slow_val * 100
    
    # Determine quality of setup
    is_strong_trend = adx_val is not None and adx_val >= 25
    is_trending_market = adx_val is not None and adx_val >= 20
    is_rsi_neutral = rsi_val is not None and 35 <= rsi_val <= 65
    is_good_volume = vol_ratio >= 0.8
    has_atr = atr_val is not None and atr_pct is not None
    
    # Pullback detection (price near EMA, not chasing)
    is_bullish_pullback = (
        long_trend == "BULL" and 
        short_trend == "BULL" and
        -1.0 <= ema_distance_pct <= 1.5  # Near but not too extended
    )
    
    is_bearish_pullback = (
        long_trend == "BEAR" and 
        short_trend == "BEAR" and
        -1.5 <= ema_distance_pct <= 1.0  # Near but not too extended
    )
    
    # Entry signals
    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    entry_quality = 0
    
    # === LONG SETUP ===
    long_conditions = [
        long_trend == "BULL",
        short_trend == "BULL",
        is_strong_trend,
        is_rsi_neutral or (rsi_val and 30 <= rsi_val <= 55),  # Not overbought
        is_good_volume,
        has_atr,
    ]
    
    # Quality score (0-100)
    long_quality = sum([
        30 if long_conditions[0] and long_conditions[1] else 0,  # Trend alignment
        25 if is_strong_trend else (15 if is_trending_market else 0),  # ADX
        20 if is_rsi_neutral else 10,  # RSI
        15 if is_bullish_pullback else 5,  # Pullback
        10 if is_good_volume else 0,  # Volume
    ])
    
    # === SHORT SETUP ===
    short_conditions = [
        long_trend == "BEAR",
        short_trend == "BEAR",
        is_strong_trend,
        is_rsi_neutral or (rsi_val and 45 <= rsi_val <= 70),  # Not oversold
        is_good_volume,
        has_atr,
    ]
    
    short_quality = sum([
        30 if short_conditions[0] and short_conditions[1] else 0,  # Trend alignment
        25 if is_strong_trend else (15 if is_trending_market else 0),  # ADX
        20 if is_rsi_neutral else 10,  # RSI
        15 if is_bearish_pullback else 5,  # Pullback
        10 if is_good_volume else 0,  # Volume
    ])
    
    # Generate signals
    min_quality = 60  # Only high-probability setups
    
    if cross_up and long_quality >= min_quality:
        signal = "BUY"
        direction = "LONG"
        entry_type = "CROSS_UP"
        entry_quality = long_quality
    elif cross_down and short_quality >= min_quality:
        signal = "SELL"
        direction = "SHORT"
        entry_type = "CROSS_DOWN"
        entry_quality = short_quality
    elif is_bullish_pullback and long_quality >= min_quality + 10:
        # Higher bar for pullback entries
        direction = "LONG"
        entry_type = "PULLBACK"
        entry_quality = long_quality
    elif is_bearish_pullback and short_quality >= min_quality + 10:
        direction = "SHORT"
        entry_type = "PULLBACK"
        entry_quality = short_quality
    else:
        direction = "LONG" if short_trend == "BULL" else "SHORT"
    
    # === EXIT SIGNALS ===
    close_long_signal = False
    close_short_signal = False
    close_reason = None
    
    # RSI extreme exits
    if rsi_val is not None:
        if rsi_val > 80:
            close_long_signal = True
            close_reason = "RSI_OVERBOUGHT"
        elif rsi_val < 20:
            close_short_signal = True
            close_reason = "RSI_OVERSOLD"
    
    # Trend reversal exits
    if cross_down:
        close_long_signal = True
        close_reason = close_reason or "CROSS_DOWN"
    elif cross_up:
        close_short_signal = True
        close_reason = close_reason or "CROSS_UP"
    
    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        "entry_quality": entry_quality,
        
        # Trends
        "long_trend": long_trend,
        "short_trend": short_trend,
        "cross_up": cross_up,
        "cross_down": cross_down,
        
        # Exit signals
        "close_long_signal": close_long_signal,
        "close_short_signal": close_short_signal,
        "close_reason": close_reason,
        
        # Setup quality
        "is_strong_trend": is_strong_trend,
        "is_pullback": is_bullish_pullback or is_bearish_pullback,
        
        # Indicators
        "ema_fast": ema_fast_val,
        "ema_slow": ema_slow_val,
        "ema_long": ema_long_val,
        "ema_diff": ema_diff,
        "ema_distance_pct": ema_distance_pct,
        "atr": atr_val,
        "atr_pct": atr_pct,
        "adx": adx_val,
        "rsi": rsi_val,
        "vol_ratio": vol_ratio,
        "close": price,
    }


def should_enter(
    indicators: dict,
    regime_id: int,
    last_traded_regime_id: int,
    min_quality: int = 60
) -> tuple[bool, str, str]:
    """
    Determine if we should enter a trade.
    
    Returns: (should_enter, direction, entry_type)
    """
    if indicators is None:
        return False, "NEUTRAL", ""
    
    entry_quality = indicators.get("entry_quality", 0)
    entry_type = indicators.get("entry_type", "")
    direction = indicators.get("direction", "NEUTRAL")
    
    # Must have valid entry signal
    if entry_quality < min_quality:
        return False, "NEUTRAL", "QUALITY_LOW"
    
    # Cross entries always allowed
    if entry_type in ("CROSS_UP", "CROSS_DOWN"):
        return True, direction, entry_type
    
    # Pullback entries: only one per regime
    if entry_type == "PULLBACK":
        if regime_id != last_traded_regime_id:
            return True, direction, entry_type
        else:
            return False, "NEUTRAL", "REGIME_TRADED"
    
    return False, "NEUTRAL", "NO_SIGNAL"

