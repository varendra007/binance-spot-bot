"""
Mean Reversion Strategy
=======================

This strategy profits from ranging/sideways markets by:
- Buying at oversold levels (low RSI, near lower Bollinger Band)
- Selling at overbought levels (high RSI, near upper Bollinger Band)
- AVOIDING trades in strong trends (when ADX is high)

Key differences from trend-following:
1. BUY when RSI < 30 and price near lower band (oversold bounce)
2. SELL/SHORT when RSI > 70 and price near upper band (overbought reversal)
3. Only trade when ADX < 25 (ranging market)
4. Tighter profit targets (mean reversion is quick)
5. Wider stops (in case of breakout)
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from .indicators import ema, atr, adx, rsi, sma

def bollinger_bands(series: pd.Series, n: int = 20, num_std: float = 2.0):
    """Calculate Bollinger Bands."""
    middle = sma(series, n)
    std = series.rolling(n).std()
    upper = middle + (num_std * std)
    lower = middle - (num_std * std)
    return lower, middle, upper

def compute(
    df: pd.DataFrame, 
    rsi_len: int = 14,
    bb_len: int = 20,
    bb_std: float = 2.0,
    adx_len: int = 14,
    atr_len: int = 14
) -> dict | None:
    """
    Compute mean reversion trading signals.
    
    Returns signals for both LONG (buy dips) and SHORT (sell rallies).
    """
    min_periods = max(bb_len, adx_len, rsi_len, atr_len) + 5
    if len(df) < min_periods:
        return None

    df = df.copy()
    
    # Indicators
    df["rsi"] = rsi(df["close"], rsi_len)
    df["adx"] = adx(df, adx_len)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    
    # Bollinger Bands
    bb_lower, bb_middle, bb_upper = bollinger_bands(df["close"], bb_len, bb_std)
    df["bb_lower"] = bb_lower
    df["bb_middle"] = bb_middle
    df["bb_upper"] = bb_upper
    df["bb_width"] = (bb_upper - bb_lower) / bb_middle * 100  # As percentage
    
    # %B indicator (where price is within bands, 0 = lower, 1 = upper)
    df["bb_pct"] = (df["close"] - bb_lower) / (bb_upper - bb_lower + 1e-10)
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    price = float(latest["close"])
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else None
    adx_val = float(latest["adx"]) if pd.notna(latest["adx"]) else None
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    
    bb_lower_val = float(latest["bb_lower"])
    bb_middle_val = float(latest["bb_middle"])
    bb_upper_val = float(latest["bb_upper"])
    bb_pct_val = float(latest["bb_pct"]) if pd.notna(latest["bb_pct"]) else None
    bb_width = float(latest["bb_width"]) if pd.notna(latest["bb_width"]) else None
    
    # Market regime
    is_ranging = adx_val is not None and adx_val < 25  # Low ADX = ranging
    is_strongly_trending = adx_val is not None and adx_val > 35
    
    # RSI zones
    is_oversold = rsi_val is not None and rsi_val < 30
    is_overbought = rsi_val is not None and rsi_val > 70
    is_extreme_oversold = rsi_val is not None and rsi_val < 20
    is_extreme_overbought = rsi_val is not None and rsi_val > 80
    rsi_neutral = rsi_val is not None and 40 <= rsi_val <= 60
    
    # Band position
    near_lower_band = bb_pct_val is not None and bb_pct_val < 0.2  # Below 20% of range
    near_upper_band = bb_pct_val is not None and bb_pct_val > 0.8  # Above 80% of range
    at_lower_band = bb_pct_val is not None and bb_pct_val < 0.05  # Touching lower
    at_upper_band = bb_pct_val is not None and bb_pct_val > 0.95  # Touching upper
    
    # RSI momentum (turning from extreme)
    prev_rsi = float(prev["rsi"]) if pd.notna(prev["rsi"]) else None
    rsi_turning_up = (prev_rsi is not None and rsi_val is not None and 
                      prev_rsi < rsi_val and prev_rsi < 35)
    rsi_turning_down = (prev_rsi is not None and rsi_val is not None and 
                        prev_rsi > rsi_val and prev_rsi > 65)
    
    # === SIGNAL GENERATION ===
    
    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    entry_quality = 0
    
    # Skip if strongly trending (mean reversion won't work)
    if is_strongly_trending:
        return {
            "signal": "HOLD",
            "direction": "NEUTRAL",
            "entry_type": "",
            "entry_quality": 0,
            "market_regime": "TRENDING",
            "adx": adx_val,
            "rsi": rsi_val,
            "bb_pct": bb_pct_val,
            "close": price,
            "atr": atr_val,
            "atr_pct": atr_pct,
            "bb_lower": bb_lower_val,
            "bb_middle": bb_middle_val,
            "bb_upper": bb_upper_val,
            "bb_width": bb_width,
        }
    
    # === LONG (Buy the dip) ===
    # Best setup: RSI oversold + price at lower band + ranging market
    # NOTE: Can be disabled for SHORT-only mode
    long_enabled = True  # Set to False for SHORT-only
    
    if long_enabled and is_ranging and is_oversold and near_lower_band:
        entry_quality = 50
        
        if at_lower_band:
            entry_quality += 20  # Touching band
        if is_extreme_oversold:
            entry_quality += 15  # Very oversold
        if rsi_turning_up:
            entry_quality += 15  # RSI bouncing
        
        signal = "BUY"
        direction = "LONG"
        entry_type = "OVERSOLD_BOUNCE"
    
    # === SHORT (Sell the rally) ===
    # Best setup: RSI overbought + price at upper band + ranging market
    elif is_ranging and is_overbought and near_upper_band:
        entry_quality = 50
        
        if at_upper_band:
            entry_quality += 20  # Touching band
        if is_extreme_overbought:
            entry_quality += 15  # Very overbought
        if rsi_turning_down:
            entry_quality += 15  # RSI dropping
        
        signal = "SELL"
        direction = "SHORT"
        entry_type = "OVERBOUGHT_REVERSAL"
    
    # === EXIT SIGNALS ===
    
    # Exit LONG when:
    # - Price reaches middle band or upper band
    # - RSI reaches neutral or overbought
    close_long_signal = False
    close_long_reason = None
    
    if rsi_val is not None:
        if rsi_val > 60:  # RSI recovered
            close_long_signal = True
            close_long_reason = "RSI_TARGET"
        elif bb_pct_val is not None and bb_pct_val > 0.6:  # Near middle/upper
            close_long_signal = True
            close_long_reason = "BB_TARGET"
    
    # Exit SHORT when:
    # - Price reaches middle band or lower band
    # - RSI reaches neutral or oversold
    close_short_signal = False
    close_short_reason = None
    
    if rsi_val is not None:
        if rsi_val < 40:  # RSI dropped
            close_short_signal = True
            close_short_reason = "RSI_TARGET"
        elif bb_pct_val is not None and bb_pct_val < 0.4:  # Near middle/lower
            close_short_signal = True
            close_short_reason = "BB_TARGET"
    
    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        "entry_quality": entry_quality,
        
        # Market regime
        "market_regime": "RANGING" if is_ranging else "TRENDING",
        "is_ranging": is_ranging,
        
        # Exit signals
        "close_long_signal": close_long_signal,
        "close_short_signal": close_short_signal,
        "close_long_reason": close_long_reason,
        "close_short_reason": close_short_reason,
        
        # Indicators
        "adx": adx_val,
        "rsi": rsi_val,
        "bb_pct": bb_pct_val,
        "bb_lower": bb_lower_val,
        "bb_middle": bb_middle_val,
        "bb_upper": bb_upper_val,
        "bb_width": bb_width,
        "atr": atr_val,
        "atr_pct": atr_pct,
        "close": price,
    }


def should_enter(
    indicators: dict,
    min_quality: int = 50
) -> tuple[bool, str, str]:
    """
    Determine if we should enter a mean reversion trade.
    
    Returns: (should_enter, direction, entry_type)
    """
    if indicators is None:
        return False, "NEUTRAL", ""
    
    # Don't trade in trending markets
    if indicators.get("market_regime") == "TRENDING":
        return False, "NEUTRAL", "TRENDING_MARKET"
    
    entry_quality = indicators.get("entry_quality", 0)
    entry_type = indicators.get("entry_type", "")
    direction = indicators.get("direction", "NEUTRAL")
    
    if entry_quality < min_quality:
        return False, "NEUTRAL", "QUALITY_LOW"
    
    if direction in ("LONG", "SHORT") and entry_type:
        return True, direction, entry_type
    
    return False, "NEUTRAL", "NO_SIGNAL"

