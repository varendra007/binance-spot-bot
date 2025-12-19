"""
Dual Direction Strategy - LONG and SHORT trades
================================================

This strategy can trade both directions:
- LONG when uptrend confirmed
- SHORT when downtrend confirmed

Entry signals:
- EMA crossover for trend direction
- ADX for trend strength (filter)
- RSI for momentum confirmation (not overbought/oversold)

Exit signals:
- Stop loss / Trailing stop
- Take profit (optional)
- Trend reversal (cross in opposite direction)
- RSI extreme (overbought for longs, oversold for shorts)
"""

from __future__ import annotations
import pandas as pd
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
    Compute comprehensive trading signals for both LONG and SHORT.
    
    Returns:
        - direction: "LONG" / "SHORT" / "NEUTRAL"
        - signal: "BUY" / "SELL" / "CLOSE_LONG" / "CLOSE_SHORT" / "HOLD"
        - trend: "BULL" / "BEAR" (current EMA trend)
        - All indicator values
    """
    min_periods = max(ema_slow, atr_len, adx_len, rsi_len) + 5
    if len(df) < min_periods:
        return None

    df = df.copy()
    df["ema_fast"] = ema(df["close"], ema_fast)
    df["ema_slow"] = ema(df["close"], ema_slow)
    df["atr"] = atr(df, atr_len)
    df["atr_pct"] = df["atr"] / df["close"]
    df["adx"] = adx(df, adx_len)
    df["rsi"] = rsi(df["close"], rsi_len)

    # Current values
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    ema_fast_val = float(latest["ema_fast"])
    ema_slow_val = float(latest["ema_slow"])
    ema_diff = ema_fast_val - ema_slow_val
    
    atr_val = float(latest["atr"]) if pd.notna(latest["atr"]) else None
    atr_pct = float(latest["atr_pct"]) if pd.notna(latest["atr_pct"]) else None
    adx_val = float(latest["adx"]) if pd.notna(latest["adx"]) else None
    rsi_val = float(latest["rsi"]) if pd.notna(latest["rsi"]) else None
    
    # Cross detection
    prev_diff = prev["ema_fast"] - prev["ema_slow"]
    cross_up = (prev_diff <= 0 and ema_diff > 0)
    cross_down = (prev_diff >= 0 and ema_diff < 0)
    
    # Trend
    trend = "BULL" if ema_diff > 0 else "BEAR"
    
    # Determine direction and signal
    direction = "NEUTRAL"
    signal = "HOLD"
    
    # === ENTRY LOGIC ===
    
    # LONG entry conditions:
    # 1. EMA cross up OR already in uptrend
    # 2. RSI not overbought (< 70) - room to run
    # 3. RSI not extremely oversold (> 25) - some momentum
    long_entry_rsi = (rsi_val is not None and 25 < rsi_val < 70)
    
    # SHORT entry conditions:
    # 1. EMA cross down OR already in downtrend
    # 2. RSI not oversold (> 30) - room to fall
    # 3. RSI not extremely overbought (< 75) - some momentum
    short_entry_rsi = (rsi_val is not None and 30 < rsi_val < 75)
    
    if cross_up and long_entry_rsi:
        signal = "BUY"
        direction = "LONG"
    elif cross_down and short_entry_rsi:
        signal = "SELL"  # Open SHORT
        direction = "SHORT"
    elif trend == "BULL":
        direction = "LONG"
    elif trend == "BEAR":
        direction = "SHORT"
    
    # === EXIT SIGNALS ===
    
    # Exit LONG signals:
    # - Cross down (trend reversal)
    # - RSI > 80 (extremely overbought)
    close_long_cross = cross_down
    close_long_rsi = (rsi_val is not None and rsi_val > 80)
    
    # Exit SHORT signals:
    # - Cross up (trend reversal)
    # - RSI < 20 (extremely oversold)
    close_short_cross = cross_up
    close_short_rsi = (rsi_val is not None and rsi_val < 20)
    
    return {
        "signal": signal,
        "direction": direction,
        "trend": trend,
        
        # Crossovers
        "cross_up": cross_up,
        "cross_down": cross_down,
        
        # Exit signals
        "close_long_signal": close_long_cross or close_long_rsi,
        "close_short_signal": close_short_cross or close_short_rsi,
        "close_long_reason": "CROSS_DOWN" if close_long_cross else ("RSI_HIGH" if close_long_rsi else None),
        "close_short_reason": "CROSS_UP" if close_short_cross else ("RSI_LOW" if close_short_rsi else None),
        
        # Indicator values
        "ema_fast": ema_fast_val,
        "ema_slow": ema_slow_val,
        "ema_diff": ema_diff,
        "atr": atr_val,
        "atr_pct": atr_pct,
        "adx": adx_val,
        "rsi": rsi_val,
        
        # Price
        "close": float(latest["close"]),
    }


def compute_regime_entry(
    current_trend: str,
    regime_id: int,
    last_traded_regime_id: int,
    indicators: dict,
    adx_min: float = 25,
    atr_pct_min: float = 0.001
) -> tuple[bool, str, str]:
    """
    Determine if regime entry is allowed.
    
    Returns: (allowed, direction, entry_type)
    """
    if indicators is None:
        return False, "NEUTRAL", ""
    
    trend = indicators["trend"]
    cross_up = indicators["cross_up"]
    cross_down = indicators["cross_down"]
    adx_val = indicators.get("adx")
    atr_pct = indicators.get("atr_pct")
    rsi_val = indicators.get("rsi")
    
    # ADX filter
    if adx_min > 0 and (adx_val is None or adx_val < adx_min):
        return False, "NEUTRAL", "ADX_LOW"
    
    # ATR% filter
    if atr_pct_min > 0 and (atr_pct is None or atr_pct < atr_pct_min):
        return False, "NEUTRAL", "ATR_LOW"
    
    # Crossover entries (highest priority)
    if cross_up:
        # Check RSI for LONG entry
        if rsi_val is not None and 25 < rsi_val < 70:
            return True, "LONG", "CROSS_UP"
        else:
            return False, "NEUTRAL", "RSI_FILTER"
    
    if cross_down:
        # Check RSI for SHORT entry
        if rsi_val is not None and 30 < rsi_val < 75:
            return True, "SHORT", "CROSS_DOWN"
        else:
            return False, "NEUTRAL", "RSI_FILTER"
    
    # Regime entries (if haven't traded this regime)
    if regime_id != last_traded_regime_id:
        if trend == "BULL":
            # LONG regime entry
            if rsi_val is not None and 30 < rsi_val < 65:
                return True, "LONG", "REGIME_ENTRY"
        elif trend == "BEAR":
            # SHORT regime entry
            if rsi_val is not None and 35 < rsi_val < 70:
                return True, "SHORT", "REGIME_ENTRY"
    
    return False, "NEUTRAL", "NO_SIGNAL"

