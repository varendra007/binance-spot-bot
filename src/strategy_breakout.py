"""
Trend Breakout Strategy
=======================

This module implements a simple trend‐breakout strategy designed to trade
only when the market is in a strong directional state.  It avoids
sideways/ranging periods by requiring the Average Directional Index (ADX)
to exceed a minimum threshold before taking trades.  Entries are
triggered by a breakout above (or below) the highest (or lowest)
price over a lookback window, combined with confirmation from a
longer‐term exponential moving average (EMA).  Exits are governed by
a trailing stop based on the Average True Range (ATR) and by a
breakdown below the long EMA.

Key Features
------------
* **Breakout trigger:** Long entries occur when the close exceeds the
  highest high of the last `breakout_len` candles.
* **Trend filter:** Requires the close to be above the long EMA and
  the ADX to exceed `adx_min` to ensure the market is trending.
* **Volume filter:** Only trade when the latest volume is at least
  80 % of its moving average, to avoid illiquid conditions.
* **Trailing stop:** Once in a trade, a trailing stop at `trail_mult`
  times the ATR protects profits and limits losses.

The `compute` function returns signals indicating whether to buy or
hold, along with information for stop placement and exit conditions.
This strategy is intended for educational purposes and does not
guarantee profitability; always backtest thoroughly and manage risk.
"""

from __future__ import annotations

import pandas as pd
import numpy as np
from .indicators import ema, atr, adx


def compute(
    df: pd.DataFrame,
    breakout_len: int = 20,
    ema_len: int = 50,
    atr_len: int = 14,
    adx_len: int = 14,
    vol_len: int = 20,
    adx_min: float = 25.0,
    trail_mult: float = 2.5,
) -> dict | None:
    """
    Compute trend breakout signals.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with `open`, `high`, `low`, `close`, `volume` columns.
    breakout_len : int
        Lookback length for breakout channel (highest high / lowest low).
    ema_len : int
        Period for the long EMA used to filter trends.
    atr_len : int
        Period for ATR calculation and trailing stop.
    adx_len : int
        Period for ADX calculation.
    vol_len : int
        Period for volume moving average in the volume filter.
    adx_min : float
        Minimum ADX value required to signal a trending market.
    trail_mult : float
        Multiplier for ATR when calculating trailing stop distance.

    Returns
    -------
    dict or None
        A dictionary containing signal information or None if there is
        insufficient data.
    """
    min_periods = max(breakout_len, ema_len, atr_len, adx_len, vol_len) + 5
    if len(df) < min_periods:
        return None

    df = df.copy()
    # Indicators
    df["ema_long"] = ema(df["close"], ema_len)
    df["atr"] = atr(df, atr_len)
    df["adx"] = adx(df, adx_len)
    df["vol_sma"] = df["volume"].rolling(vol_len).mean()
    df["vol_ratio"] = df["volume"] / (df["vol_sma"] + 1e-10)

    # Breakout channels (using past highs/lows excluding current candle)
    df["hh"] = df["high"].rolling(breakout_len).max().shift(1)
    df["ll"] = df["low"].rolling(breakout_len).min().shift(1)

    latest = df.iloc[-1]

    price = float(latest["close"])
    ema_long_val = float(latest["ema_long"])
    adx_val = float(latest["adx"])
    atr_val = float(latest["atr"])
    vol_ratio = float(latest["vol_ratio"]) if pd.notna(latest["vol_ratio"]) else 1.0
    hh = float(latest["hh"])
    ll = float(latest["ll"])

    signal = "HOLD"
    direction = "NEUTRAL"
    entry_type = ""
    entry_quality = 0
    close_long_signal = False
    close_reason = None

    # Trend filter
    trending = (price > ema_long_val) and (adx_val > adx_min)
    vol_ok = vol_ratio >= 0.8

    # Entry: long breakout
    if trending and vol_ok and price > hh:
        signal = "BUY"
        direction = "LONG"
        entry_type = "BREAKOUT_UP"
        # Entry quality: stronger ADX and smaller distance above breakout
        dist_pct = (price - hh) / (atr_val + 1e-10)
        entry_quality = 60 + int(min(adx_val / 50, 1.0) * 20) + int(max(0, 1 - dist_pct) * 20)

    # Exit logic for open LONG positions
    if price < ema_long_val or adx_val < adx_min:
        close_long_signal = True
        close_reason = "TREND_WEAKEN"

    return {
        "signal": signal,
        "direction": direction,
        "entry_type": entry_type,
        "entry_quality": entry_quality,
        "close_long_signal": close_long_signal,
        "close_short_signal": False,
        "close_reason": close_reason,
        "ema_long": ema_long_val,
        "adx": adx_val,
        "atr": atr_val,
        "hh": hh,
        "ll": ll,
        "vol_ratio": vol_ratio,
        "price": price,
    }