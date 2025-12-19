"""
Aggressive High-Return Strategy
===============================

Target: 10-20% monthly returns

Key components:
1. MOMENTUM SCALPING - Quick entries on strong moves
2. MEAN REVERSION - Fade extreme moves  
3. BREAKOUT TRADING - Catch big moves early
4. MULTI-SIGNAL SCORING - Combine signals for confidence

Higher frequency, bigger positions, tighter management.
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from .indicators import ema, atr, adx, rsi, sma

def bollinger_bands(series: pd.Series, n: int = 20, num_std: float = 2.0):
    middle = sma(series, n)
    std = series.rolling(n).std()
    return middle - num_std * std, middle, middle + num_std * std

def compute(
    df: pd.DataFrame,
    fast_ema: int = 5,
    slow_ema: int = 13,
    signal_ema: int = 21,
    rsi_len: int = 7,      # Faster RSI
    bb_len: int = 14,      # Faster BB
    atr_len: int = 10,
    adx_len: int = 10,
    vol_len: int = 10,
) -> dict | None:
    """
    Compute aggressive trading signals with multiple confirmation.
    """
    min_periods = max(signal_ema, bb_len, adx_len, vol_len) + 10
    if len(df) < min_periods:
        return None

    df = df.copy()
    
    # Fast EMAs for momentum
    df["ema_fast"] = ema(df["close"], fast_ema)
    df["ema_slow"] = ema(df["close"], slow_ema)
    df["ema_signal"] = ema(df["close"], signal_ema)
    
    # Momentum indicators
    df["rsi"] = rsi(df["close"], rsi_len)
    df["adx"] = adx(df, adx_len)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    
    # Bollinger Bands
    bb_lower, bb_middle, bb_upper = bollinger_bands(df["close"], bb_len, 2.0)
    df["bb_lower"] = bb_lower
    df["bb_middle"] = bb_middle
    df["bb_upper"] = bb_upper
    df["bb_pct"] = (df["close"] - bb_lower) / (bb_upper - bb_lower + 1e-10)
    
    # Volume analysis
    df["vol_sma"] = df["volume"].rolling(vol_len).mean()
    df["vol_ratio"] = df["volume"] / (df["vol_sma"] + 1e-10)
    
    # Price momentum (rate of change)
    df["roc_3"] = df["close"].pct_change(3) * 100
    df["roc_5"] = df["close"].pct_change(5) * 100
    
    # Candle analysis
    df["body"] = abs(df["close"] - df["open"])
    df["range"] = df["high"] - df["low"]
    df["body_ratio"] = df["body"] / (df["range"] + 1e-10)
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    prev2 = df.iloc[-3] if len(df) >= 3 else prev
    
    price = float(latest["close"])
    
    # Extract values
    ema_fast = float(latest["ema_fast"])
    ema_slow = float(latest["ema_slow"])
    ema_signal = float(latest["ema_signal"])
    
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else 50
    adx_val = float(latest["adx"]) if pd.notna(latest["adx"]) else 20
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    
    bb_pct = float(latest["bb_pct"]) if pd.notna(latest["bb_pct"]) else 0.5
    bb_lower = float(latest["bb_lower"])
    bb_middle = float(latest["bb_middle"])
    bb_upper = float(latest["bb_upper"])
    
    vol_ratio = float(latest["vol_ratio"]) if pd.notna(latest["vol_ratio"]) else 1.0
    roc_3 = float(latest["roc_3"]) if pd.notna(latest["roc_3"]) else 0
    roc_5 = float(latest["roc_5"]) if pd.notna(latest["roc_5"]) else 0
    body_ratio = float(latest["body_ratio"]) if pd.notna(latest["body_ratio"]) else 0.5
    
    # === SIGNAL SCORING SYSTEM ===
    long_score = 0
    short_score = 0
    
    # 1. EMA ALIGNMENT (0-30 points)
    if ema_fast > ema_slow > ema_signal:
        long_score += 30  # Strong bullish alignment
    elif ema_fast > ema_slow:
        long_score += 15
    elif ema_fast < ema_slow < ema_signal:
        short_score += 30  # Strong bearish alignment
    elif ema_fast < ema_slow:
        short_score += 15
    
    # 2. EMA CROSSOVER (0-25 points) - Key momentum signal
    prev_diff = prev["ema_fast"] - prev["ema_slow"]
    curr_diff = ema_fast - ema_slow
    
    cross_up = (prev_diff <= 0 and curr_diff > 0)
    cross_down = (prev_diff >= 0 and curr_diff < 0)
    
    if cross_up:
        long_score += 25
    if cross_down:
        short_score += 25
    
    # 3. RSI (0-25 points)
    if rsi_val < 25:
        long_score += 25  # Extreme oversold
    elif rsi_val < 35:
        long_score += 15  # Oversold
    elif rsi_val < 45:
        long_score += 5   # Mildly oversold
    
    if rsi_val > 75:
        short_score += 25  # Extreme overbought
    elif rsi_val > 65:
        short_score += 15  # Overbought
    elif rsi_val > 55:
        short_score += 5   # Mildly overbought
    
    # 4. BOLLINGER BAND POSITION (0-20 points)
    if bb_pct < 0.1:
        long_score += 20  # At lower band
    elif bb_pct < 0.25:
        long_score += 10
    
    if bb_pct > 0.9:
        short_score += 20  # At upper band
    elif bb_pct > 0.75:
        short_score += 10
    
    # 5. VOLUME CONFIRMATION (0-15 points)
    if vol_ratio > 2.0:
        # High volume - confirms direction
        if roc_3 > 0:
            long_score += 15
        elif roc_3 < 0:
            short_score += 15
    elif vol_ratio > 1.5:
        if roc_3 > 0:
            long_score += 10
        elif roc_3 < 0:
            short_score += 10
    
    # 6. MOMENTUM (ROC) (0-15 points)
    if roc_3 > 1.0:
        long_score += 10
    elif roc_3 > 0.5:
        long_score += 5
    
    if roc_3 < -1.0:
        short_score += 10
    elif roc_3 < -0.5:
        short_score += 5
    
    if roc_5 > 2.0:
        long_score += 5
    if roc_5 < -2.0:
        short_score += 5
    
    # 7. ADX TREND STRENGTH (modifier)
    if adx_val > 30:
        # Strong trend - boost trend direction
        if ema_fast > ema_slow:
            long_score = int(long_score * 1.2)
        else:
            short_score = int(short_score * 1.2)
    elif adx_val < 20:
        # Ranging - boost mean reversion
        if bb_pct < 0.3:
            long_score += 10
        if bb_pct > 0.7:
            short_score += 10
    
    # 8. CANDLE PATTERN (0-10 points)
    is_bullish_candle = latest["close"] > latest["open"]
    is_bearish_candle = latest["close"] < latest["open"]
    is_strong_candle = body_ratio > 0.6
    
    if is_bullish_candle and is_strong_candle:
        long_score += 10
    if is_bearish_candle and is_strong_candle:
        short_score += 10
    
    # === GENERATE SIGNALS ===
    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    confidence = 0
    
    min_score = 50  # Minimum score to trigger
    
    if long_score >= min_score and long_score > short_score + 20:
        signal = "BUY"
        direction = "LONG"
        confidence = min(long_score, 100)
        
        if cross_up:
            entry_type = "MOMENTUM_CROSS"
        elif bb_pct < 0.2:
            entry_type = "MEAN_REVERSION"
        elif vol_ratio > 1.5:
            entry_type = "VOLUME_BREAKOUT"
        else:
            entry_type = "TREND_CONTINUATION"
    
    elif short_score >= min_score and short_score > long_score + 20:
        signal = "SELL"
        direction = "SHORT"
        confidence = min(short_score, 100)
        
        if cross_down:
            entry_type = "MOMENTUM_CROSS"
        elif bb_pct > 0.8:
            entry_type = "MEAN_REVERSION"
        elif vol_ratio > 1.5:
            entry_type = "VOLUME_BREAKOUT"
        else:
            entry_type = "TREND_CONTINUATION"
    
    # === EXIT SIGNALS ===
    close_long = False
    close_short = False
    exit_reason = None
    
    # Quick profit taking on mean reversion
    if bb_pct > 0.6:
        close_long = True
        exit_reason = "BB_TARGET"
    if bb_pct < 0.4:
        close_short = True
        exit_reason = "BB_TARGET"
    
    # RSI extreme exits
    if rsi_val > 75:
        close_long = True
        exit_reason = "RSI_OVERBOUGHT"
    if rsi_val < 25:
        close_short = True
        exit_reason = "RSI_OVERSOLD"
    
    # Trend reversal exits
    if cross_down:
        close_long = True
        exit_reason = "CROSS_EXIT"
    if cross_up:
        close_short = True
        exit_reason = "CROSS_EXIT"
    
    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        "confidence": confidence,
        "long_score": long_score,
        "short_score": short_score,
        
        # Exit signals
        "close_long": close_long,
        "close_short": close_short,
        "exit_reason": exit_reason,
        
        # Indicators
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "ema_signal": ema_signal,
        "cross_up": cross_up,
        "cross_down": cross_down,
        "rsi": rsi_val,
        "adx": adx_val,
        "bb_pct": bb_pct,
        "bb_lower": bb_lower,
        "bb_middle": bb_middle,
        "bb_upper": bb_upper,
        "vol_ratio": vol_ratio,
        "roc_3": roc_3,
        "atr": atr_val,
        "atr_pct": atr_pct,
        "close": price,
    }

