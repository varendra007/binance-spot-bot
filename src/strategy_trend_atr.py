from __future__ import annotations
import pandas as pd
from .indicators import ema, atr

def compute(df: pd.DataFrame, ema_fast: int, ema_slow: int, atr_len: int):
    if len(df) < max(ema_slow, atr_len) + 3:
        return None

    df = df.copy()
    df["ema_fast"] = ema(df["close"], ema_fast)
    df["ema_slow"] = ema(df["close"], ema_slow)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]

    # Cross detection on last closed candle
    prev = df["ema_fast"].iloc[-2] - df["ema_slow"].iloc[-2]
    curr = df["ema_fast"].iloc[-1] - df["ema_slow"].iloc[-1]

    if prev <= 0 and curr > 0:
        sig = "BUY"
    elif prev >= 0 and curr < 0:
        sig = "SELL"
    else:
        sig = "HOLD"

    latest = df.iloc[-1]
    return {
        "signal": sig,
        "ema_fast": float(latest["ema_fast"]),
        "ema_slow": float(latest["ema_slow"]),
        "atr": float(latest["atr"]) if pd.notna(latest["atr"]) else None,
        "atr_pct": float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None,
    }
