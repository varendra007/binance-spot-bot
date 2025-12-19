from __future__ import annotations
import pandas as pd
import numpy as np

def ema(series: pd.Series, n: int) -> pd.Series:
    """Exponential Moving Average."""
    return series.ewm(span=n, adjust=False).mean()

def sma(series: pd.Series, n: int) -> pd.Series:
    """Simple Moving Average."""
    return series.rolling(n).mean()

def atr(df: pd.DataFrame, n: int) -> pd.Series:
    """Average True Range - volatility indicator."""
    high = df["high"]
    low = df["low"]
    close = df["close"]
    prev_close = close.shift(1)

    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)

    return tr.rolling(n).mean()

def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """
    Average Directional Index (ADX) - trend strength indicator.
    
    Returns values 0-100:
    - 0-20: Weak or no trend (choppy/ranging)
    - 20-40: Developing trend
    - 40-60: Strong trend
    - 60+: Very strong trend
    """
    high = df["high"]
    low = df["low"]
    close = df["close"]
    
    # True Range
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    
    # Directional Movement
    prev_high = high.shift(1)
    prev_low = low.shift(1)
    
    plus_dm = np.where(
        (high - prev_high) > (prev_low - low),
        np.maximum(high - prev_high, 0),
        0
    )
    minus_dm = np.where(
        (prev_low - low) > (high - prev_high),
        np.maximum(prev_low - low, 0),
        0
    )
    
    plus_dm = pd.Series(plus_dm, index=df.index)
    minus_dm = pd.Series(minus_dm, index=df.index)
    
    # Smoothed TR, +DM, -DM (Wilder's smoothing = EMA with alpha=1/n)
    atr_smooth = tr.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    plus_dm_smooth = plus_dm.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    minus_dm_smooth = minus_dm.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    
    # Directional Indicators
    plus_di = 100 * plus_dm_smooth / atr_smooth
    minus_di = 100 * minus_dm_smooth / atr_smooth
    
    # DX and ADX
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-10)
    adx_value = dx.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    
    return adx_value

def rsi(series: pd.Series, n: int = 14) -> pd.Series:
    """
    Relative Strength Index - momentum oscillator.
    
    Returns values 0-100:
    - 0-30: Oversold
    - 70-100: Overbought
    """
    delta = series.diff()
    gain = delta.where(delta > 0, 0)
    loss = (-delta).where(delta < 0, 0)
    
    avg_gain = gain.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
    
    rs = avg_gain / (avg_loss + 1e-10)
    rsi_value = 100 - (100 / (1 + rs))
    
    return rsi_value
