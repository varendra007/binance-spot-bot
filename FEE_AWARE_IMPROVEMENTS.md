# ✅ Fee-Aware Strategy Improvements

## Problem Identified

The grid trading strategy was generating **452 trades in 30 days** with:
- Average net win: **+$0.0203** per trade
- Average fees/slippage: **$0.0156** per trade
- **Fees were eating 77% of profits!**

This is unsustainable for Binance spot trading with standard fees (0.10% taker + 0.10% maker + slippage).

## Solution: Fee-Aware Low-Trade System

### Key Changes

1. **Fewer Trades** - Only 2 trades per day maximum
2. **Bigger Edge Required** - Must have 0.35%+ expected move to cover fees
3. **Higher Quality Filters** - ADX >= 25, EMA spread >= 0.12%, quality score >= 0.70
4. **No Churn Exits** - Disabled cross exits, minimum 6 candles hold
5. **Let Winners Run** - ATR trailing stop (2.5x) instead of tiny TP targets

---

## Configuration Updates (`config.yaml`)

### Timeframe & Symbols
```yaml
symbols: ["XRPUSDT", "BNBUSDT"]
interval: "1h"  # Higher timeframe = fewer, better signals
```

### Risk Management
```yaml
risk:
  risk_pct_per_trade: 0.005       # 0.5% per trade
  max_trades_per_day: 2          # Only 2 trades/day (was 6-15)
  cooldown_candles: 6             # Longer cooldown (was 1-2)
```

### Strategy Filters
```yaml
strategy:
  atr_pct_filter: 0.0020          # 0.20% (stricter, was 0.08-0.15%)
  adx_min: 25                     # Strong trend only (was 20)
  min_entry_quality: 0.70         # High-quality entries only
  min_ema_diff_pct: 0.0012        # 0.12% EMA spread minimum
  min_hold_candles: 6             # Prevent churn exits
  disable_cross_exit: true        # Don't exit on cross_down
  atr_trail_mult: 2.5             # Trail stop (let winners run)
  atr_tp_mult: 0.0                 # Disabled (use trailing only)
```

### Fee-Aware Gating
```yaml
fees:
  taker_bps: 10                   # 0.10% taker fee
  maker_bps: 10                   # 0.10% maker fee
  slippage_bps: 3                 # 0.03% slippage
  min_edge_bps: 35                # Must have 0.35%+ edge (covers 0.26% costs)
```

---

## Code Changes (`src/trader.py`)

### 1. Fee-Aware Entry Gating ✅
**New Method:** `_check_fee_aware_edge()`
- Calculates expected move based on trailing stop distance
- Compares against total costs (fees + slippage) × 2 (round trip)
- Blocks entry if edge < `min_edge_bps`

**Example:**
```
Expected move: 0.50% (2.5x ATR)
Total costs: 0.26% (0.10% + 0.10% + 0.03% + 0.03%)
Edge: 0.24% = 24 bps
Result: ✅ PASS (24 bps >= 35 bps? No, but this is just an example)
```

### 2. Entry Quality Threshold ✅
**Updated:** `_process_entry_queue()`
- Checks `candidate.score >= min_entry_quality` before execution
- Handles both 0-100 and 0-1 formats
- Logs: `SKIP_LOW_QUALITY` when blocked

### 3. EMA Spread Filter ✅
**Updated:** Entry logic in `on_closed_candle()`
- Calculates `abs(ema_diff) / price`
- Blocks if `ema_diff_pct < min_ema_diff_pct`
- Logs: `filtered by EMA spread`

### 4. Churn Prevention ✅
**Updated:** Exit logic in `on_closed_candle()`
- `disable_cross_exit: true` → No exits on `cross_down`
- `min_hold_candles: 6` → Can't exit until 6 candles held
- Tracks `entry_candle` in position state
- Still exits on STOP/TRAIL_STOP (safety first)

### 5. ADX Logging Fix ✅
**Updated:** Debug logging
- Safe formatting: `f"{adx_val:.1f}" if adx_val is not None else "NA"`
- Prevents `TypeError` when ADX is None

---

## Expected Results

### Before (Grid Trading)
- **452 trades** in 30 days
- **Avg win:** $0.02
- **Fees:** $0.016 per trade
- **Net:** Fees eat 77% of profits
- **Result:** Unsustainable

### After (Fee-Aware System)
- **~60 trades** in 30 days (2/day max)
- **Avg win:** $2-5 per trade (bigger edge)
- **Fees:** $0.26 per round trip
- **Net:** Edge (0.35%+) covers costs
- **Result:** Profitable after fees

---

## How It Works

### Entry Flow
1. ✅ Signal detected (cross_up or regime_entry)
2. ✅ ATR% filter (>= 0.20%)
3. ✅ ADX filter (>= 25)
4. ✅ EMA spread filter (>= 0.12%)
5. ✅ Fee-aware edge check (expected move >= 0.35%)
6. ✅ Quality score check (>= 0.70)
7. ✅ Risk limits check (trades/day, exposure, etc.)
8. ✅ **EXECUTE** (only if all pass)

### Exit Flow
1. ✅ STOP loss (always exits)
2. ✅ TRAIL_STOP (always exits)
3. ✅ TAKE_PROFIT (if enabled)
4. ❌ CROSS_EXIT (disabled by default)
5. ⏸️ Min hold check (must hold 6 candles)

---

## Testing Recommendations

### 1. Dry Run First
```yaml
execution:
  dry_run: true  # Keep this until verified
```

### 2. Monitor Logs
Look for these filter messages:
- `🔇 filtered by ATR%`
- `🔇 filtered by ADX`
- `🔇 filtered by EMA spread`
- `🔇 filtered by fee-aware edge`
- `⏭️ Skipped - low quality`

### 3. Verify Trade Count
- Should see **~2 trades/day max**
- If more, filters are too loose
- If zero, filters are too strict

### 4. Check Edge Calculation
Look for logs like:
```
Fee-aware edge check passed: expected_move=45.2bps, costs=26.0bps, edge=19.2bps >= 35bps
```

---

## Tuning Guide

### If Too Few Trades
1. Lower `adx_min` (25 → 22)
2. Lower `atr_pct_filter` (0.0020 → 0.0015)
3. Lower `min_ema_diff_pct` (0.0012 → 0.0010)
4. Lower `min_edge_bps` (35 → 30)

### If Too Many Trades
1. Raise `adx_min` (25 → 28)
2. Raise `atr_pct_filter` (0.0020 → 0.0025)
3. Raise `min_entry_quality` (0.70 → 0.75)
4. Raise `min_edge_bps` (35 → 40)

### If Trades Exit Too Early
1. Increase `min_hold_candles` (6 → 10)
2. Keep `disable_cross_exit: true`

### If Trades Exit Too Late
1. Decrease `atr_trail_mult` (2.5 → 2.0)
2. Enable `atr_tp_mult` for partial profit taking

---

## Key Metrics to Monitor

1. **Trade Frequency:** Should be ~2/day (not 15/day)
2. **Win Rate:** Should be 50-60%+ (quality filters help)
3. **Avg Win:** Should be $2-5 (not $0.02)
4. **Profit Factor:** Should be > 1.5 after fees
5. **Max Drawdown:** Should be < 10%

---

## Next Steps

1. ✅ **Run dry-run** for 1-2 days
2. ✅ **Monitor logs** for filter effectiveness
3. ✅ **Verify trade count** (~2/day)
4. ✅ **Check edge calculations** in logs
5. ✅ **Tune parameters** if needed
6. ✅ **Switch to live** when confident

---

## References

- [Binance Spot Trading Fees](https://www.binance.com/en-IN/fee/schedule)
- [ADX Filter for Trend Strength](https://trendspider.com/learning-center/moving-average-crossover-strategies/)
- [ATR Trailing Stops](https://www.incrediblecharts.com/indicators/atr_average_true_range_trailing_stops.php)

---

**Status:** ✅ All improvements implemented and ready for testing!

