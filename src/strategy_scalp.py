"""
Simple Momentum Scalping Strategy
=================================

Focus on:
1. STRONG momentum only (big moves)
2. Volume confirmation
3. Quick in/out (1-3 candles)
4. No overthinking - simple rules

Entry:
- RSI extreme + price breaking BB + high volume
- OR: Strong momentum candle (>1.5% move) with volume

Exit:
- Quick TP (0.5-1% profit)
- Tight stop (0.3-0.5% loss)
- Time stop (max 3 candles)
"""

from __future__ import annotations
import pandas as pd
import numpy as np
from .indicators import ema, atr, rsi, sma

def bollinger_bands(series: pd.Series, n: int = 20, num_std: float = 2.0):
    middle = sma(series, n)
    std = series.rolling(n).std()
    return middle - num_std * std, middle, middle + num_std * std


def compute(df: pd.DataFrame) -> dict | None:
    """Simple scalping signals - focus on extreme moves."""
    if len(df) < 30:
        return None

    df = df.copy()
    
    # Fast indicators
    df["rsi"] = rsi(df["close"], 7)  # Very fast RSI
    df["atr"] = atr(df, 10)
    df["atr_pct"] = df["atr"] / df["close"]
    
    # BB for bands
    bb_lower, bb_middle, bb_upper = bollinger_bands(df["close"], 14, 2.0)
    df["bb_lower"] = bb_lower
    df["bb_upper"] = bb_upper
    df["bb_middle"] = bb_middle
    
    # Volume
    df["vol_sma"] = df["volume"].rolling(10).mean()
    df["vol_ratio"] = df["volume"] / (df["vol_sma"] + 1e-10)
    
    # Candle momentum
    df["candle_pct"] = (df["close"] - df["open"]) / df["open"] * 100
    df["body"] = abs(df["close"] - df["open"])
    df["range"] = df["high"] - df["low"]
    df["body_ratio"] = df["body"] / (df["range"] + 1e-10)
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    price = float(latest["close"])
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else 50
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    
    vol_ratio = float(latest["vol_ratio"]) if pd.notna(latest["vol_ratio"]) else 1.0
    candle_pct = float(latest["candle_pct"]) if pd.notna(latest["candle_pct"]) else 0
    body_ratio = float(latest["body_ratio"]) if pd.notna(latest["body_ratio"]) else 0.5
    
    bb_lower_val = float(latest["bb_lower"])
    bb_upper_val = float(latest["bb_upper"])
    bb_middle_val = float(latest["bb_middle"])
    
    # === SIMPLE ENTRY RULES ===
    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    
    # LONG: Extreme oversold bounce
    # RSI < 20 AND price touched lower BB AND volume spike AND bullish candle
    long_rsi = rsi_val < 20
    long_bb = price <= bb_lower_val * 1.005  # Near lower BB
    long_vol = vol_ratio > 1.5
    long_candle = candle_pct > 0 and body_ratio > 0.5  # Bullish with good body
    
    # SHORT: Extreme overbought rejection
    short_rsi = rsi_val > 80
    short_bb = price >= bb_upper_val * 0.995  # Near upper BB
    short_vol = vol_ratio > 1.5
    short_candle = candle_pct < 0 and body_ratio > 0.5  # Bearish with good body
    
    # STRONG MOMENTUM LONG: Big bullish candle with volume
    momentum_long = (candle_pct > 1.5 and vol_ratio > 2.0 and body_ratio > 0.6)
    
    # STRONG MOMENTUM SHORT: Big bearish candle with volume
    momentum_short = (candle_pct < -1.5 and vol_ratio > 2.0 and body_ratio > 0.6)
    
    # Entry decisions
    if long_rsi and long_bb and long_vol and long_candle:
        signal = "BUY"
        direction = "LONG"
        entry_type = "EXTREME_OVERSOLD"
    elif momentum_long:
        signal = "BUY"
        direction = "LONG"
        entry_type = "MOMENTUM_BURST"
    elif short_rsi and short_bb and short_vol and short_candle:
        signal = "SELL"
        direction = "SHORT"
        entry_type = "EXTREME_OVERBOUGHT"
    elif momentum_short:
        signal = "SELL"
        direction = "SHORT"
        entry_type = "MOMENTUM_BURST"
    
    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        
        "rsi": rsi_val,
        "vol_ratio": vol_ratio,
        "candle_pct": candle_pct,
        "body_ratio": body_ratio,
        
        "bb_lower": bb_lower_val,
        "bb_middle": bb_middle_val,
        "bb_upper": bb_upper_val,
        
        "atr": atr_val,
        "atr_pct": atr_pct,
        "close": price,
    }

