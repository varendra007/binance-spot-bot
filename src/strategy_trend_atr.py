from __future__ import annotations
import pandas as pd
from .indicators import ema, atr, adx

def compute(df: pd.DataFrame, ema_fast: int, ema_slow: int, atr_len: int, adx_len: int = 14):
    """
    Compute EMA crossover signals with regime detection and ADX trend strength.
    
    Returns:
        - signal: "BUY" / "SELL" / "HOLD" (crossover event on last candle)
        - trend: "BULL" / "BEAR" (current regime)
        - cross_up: True if EMA fast just crossed above slow
        - cross_down: True if EMA fast just crossed below slow
        - ema_fast, ema_slow, atr, atr_pct: indicator values
        - adx: ADX trend strength (0-100)
    """
    min_periods = max(ema_slow, atr_len, adx_len) + 3
    if len(df) < min_periods:
        return None

    df = df.copy()
    df["ema_fast"] = ema(df["close"], ema_fast)
    df["ema_slow"] = ema(df["close"], ema_slow)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    df["adx"] = adx(df, adx_len)

    # Cross detection on last closed candle
    prev_diff = df["ema_fast"].iloc[-2] - df["ema_slow"].iloc[-2]
    curr_diff = df["ema_fast"].iloc[-1] - df["ema_slow"].iloc[-1]

    # Crossover events
    cross_up = (prev_diff <= 0 and curr_diff > 0)
    cross_down = (prev_diff >= 0 and curr_diff < 0)
    
    # Current trend/regime
    trend = "BULL" if curr_diff > 0 else "BEAR"

    # Legacy signal for compatibility
    if cross_up:
        sig = "BUY"
    elif cross_down:
        sig = "SELL"
    else:
        sig = "HOLD"

    latest = df.iloc[-1]
    return {
        "signal": sig,
        "trend": trend,
        "cross_up": cross_up,
        "cross_down": cross_down,
        "ema_fast": float(latest["ema_fast"]),
        "ema_slow": float(latest["ema_slow"]),
        "ema_diff": float(curr_diff),
        "atr": float(latest["atr"]) if pd.notna(latest["atr"]) else None,
        "atr_pct": float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None,
        "adx": float(latest["adx"]) if pd.notna(latest["adx"]) else None,
    }
