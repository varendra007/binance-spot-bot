# Strategy Research & Backtest Results

## Summary

After extensive research and backtesting, here are the key findings:

### Strategies Tested

| Strategy | Timeframe | Return | Win Rate | Profit Factor | Sharpe |
|----------|-----------|--------|----------|---------------|--------|
| EMA Crossover (LONG only) | 15m | -16% to -45% | 12-37% | 0.2-1.1 | -2 to -7 |
| EMA + ADX + Trailing (V2) | 15m | -43% | 23% | 0.56 | -6.4 |
| High Probability TF (V3) | 1h | -30% | 20% | 0.30 | -7.9 |
| **Mean Reversion** | 4h | **+2.4%** | **67%** | **1.75** | **1.14** |
| Mean Reversion | 1h | -7% | 49% | 0.60 | -2.0 |
| Hybrid (MR + TF) | 4h | -2.3% | 37% | 0.78 | -0.8 |

### Key Findings

1. **Trend Following DOES NOT WORK** in current market conditions
   - EMA crossovers generate too many false signals
   - Win rate consistently below 25%
   - Getting stopped out on whipsaws

2. **Mean Reversion WORKS on 4H timeframe**
   - Buying oversold, selling overbought at Bollinger Bands
   - 55-67% win rate on SHORT trades
   - Profit factor > 1.0

3. **SHORT trades significantly outperform LONG trades**
   - SHORT win rate: 62.5%
   - LONG win rate: 28.6%
   - Market has been bearish during test period

### Recommended Configuration

```yaml
# Use 4H timeframe for Mean Reversion
interval: "4h"

# Mean Reversion Strategy
mean_reversion:
  rsi_len: 14
  bb_len: 20
  bb_std: 2.0
  stop_atr_mult: 2.5    # Wider stops
  min_entry_quality: 55

# Risk: Conservative due to lower trade frequency
risk:
  risk_pct_per_trade: 0.015  # 1.5% per trade
  max_trades_per_day: 6
```

### Why This Works

1. **4H filters noise** - Less false signals than lower timeframes
2. **RSI + BB combination** - Identifies true oversold/overbought
3. **ADX < 25 filter** - Only trades in ranging markets
4. **Wider stops** - Survives normal market fluctuations
5. **Target at middle band** - High probability exit

### Trade Examples (Winners)

| Date | Symbol | Side | Entry | Exit | PnL |
|------|--------|------|-------|------|-----|
| 10/26 | ETHUSDT | SHORT | $4158 | $3956 | +$3.04 |
| 12/01 | ETHUSDT | LONG | $2826 | $3006 | +$2.89 |
| 12/15 | BTCUSDT | LONG | $86150 | $89474 | +$2.25 |

### Next Steps for Live Trading

1. **Use Mean Reversion on 4H** timeframe
2. **Focus on SHORT trades** in current market
3. **Consider switching to LONG-only** when market turns bullish
4. **Monitor ADX** - pause trading when ADX > 30

### Code Files

- `src/strategy_mean_reversion.py` - Mean reversion strategy
- `src/backtest_mr.py` - Mean reversion backtester
- `src/strategy_hybrid.py` - Hybrid strategy (MR + TF)
- `src/backtest_hybrid.py` - Hybrid backtester
- `src/backtest_v2.py` - Long/Short trend following
- `src/backtest_v3.py` - High probability trend following

## Run Commands

```bash
# Best performing (Mean Reversion 4H)
python -m src.backtest_mr --days 90 --interval 4h --save --verbose

# Hybrid Strategy
python -m src.backtest_hybrid --days 90 --interval 4h --save --verbose

# Long/Short Trend Following (for comparison)
python -m src.backtest_v2 --days 90 --interval 1h --save --verbose
```

