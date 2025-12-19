# Grid Trading Strategy Guide

## Overview

Grid trading is a systematic strategy that profits from market volatility by placing buy and sell orders at preset intervals. It works best in **ranging/sideways markets**.

## How It Works

1. **Set up a grid** of price levels (e.g., every 0.3-0.5%)
2. **When price drops** to a grid level → BUY
3. **When price rises** 0.3-0.5% from buy price → SELL for profit
4. **Repeat** as price oscillates

## Performance (30-day backtest)

| Configuration | Return | Win Rate | Trades | Max DD |
|---------------|--------|----------|--------|--------|
| 5m, 0.5% spacing | +79.7% | 91% | 113 cycles | 13% |
| 15m, 0.3% spacing | +81.7% | 97% | 455 cycles | 12% |

## Pros & Cons

### ✅ Advantages
- Very high win rate (90-97%)
- Profits from volatility regardless of direction
- Automated, systematic approach
- No need to predict market direction

### ⚠️ Risks
- **Strong trends** can cause losses (accumulate positions on one side)
- Requires sufficient capital to maintain multiple positions
- Final close positions may show losses if trend continues
- Fee accumulation from many trades

## Recommended Configuration

```bash
# For BTC/ETH (moderate volatility)
python -m src.backtest_grid \
  --days 30 \
  --interval 15m \
  --spacing 0.003 \    # 0.3% between levels
  --profit 0.003 \     # 0.3% profit per cycle
  --grids 8 \          # 8 levels on each side
  --pos-size 0.06 \    # 6% of equity per position
  --save

# For more volatile pairs (XRP, SOL, etc.)
python -m src.backtest_grid \
  --spacing 0.005 \    # 0.5% (wider for more volatility)
  --profit 0.005
```

## Parameters Explained

- **spacing**: Distance between grid levels (% of price)
  - Lower = more trades, higher fees
  - Higher = fewer trades, may miss moves
  - Sweet spot: 0.3-0.5%

- **profit**: Profit target per grid cycle
  - Should match spacing for clean cycles
  - Too small = eaten by fees
  - Too large = fewer completions

- **grids**: Number of levels above/below current price
  - More grids = can handle larger moves
  - But ties up more capital
  - Recommended: 6-10

- **pos-size**: Position size per grid as % of equity
  - Lower = safer but slower growth
  - Higher = more aggressive
  - Recommended: 5-8%

## Best Markets For Grid Trading

1. **Ranging markets** (ADX < 25)
2. **Mean-reverting pairs** (oscillate around moving average)
3. **Stable volatility** (not too quiet, not explosive)

## When to AVOID Grid Trading

- Strong uptrend or downtrend
- Low volatility (price barely moves)
- High volatility spikes (flash crashes)
- News events / major announcements

## Risk Management

1. **Set maximum grid count** to limit capital exposure
2. **Use stop-loss** if market trends strongly (manually close all grids)
3. **Reserve cash** for rebalancing (don't use 100% of capital)
4. **Monitor open positions** - don't let one side accumulate too much

## Viewing Results

Grid trading results are now supported in the Streamlit dashboard:

```bash
streamlit run src/backtest_dashboard.py
```

The dashboard will show:
- Grid cycles completed
- Final close positions (still open at end)
- Win rate per cycle
- Total PnL breakdown

## Comparison with Other Strategies

| Strategy | 30-day Return | Best For |
|----------|---------------|----------|
| Grid Trading | +80% | Ranging markets |
| Mean Reversion (4H) | +2.4% | Selective entries |
| Trend Following | -30% | Strong trends (not current market) |

## Next Steps

1. ✅ Backtest on your target timeframe
2. ✅ Verify results in Streamlit dashboard
3. ⚠️ Paper trade first (dry_run: true)
4. ⚠️ Start with small position sizes
5. ⚠️ Monitor daily and adjust if market trends

## Known Issues

- Final close positions may show losses (market moved away from grid)
- High fee costs with very tight grids
- Needs manual intervention in strong trends

## Files

- `src/backtest_grid.py` - Grid trading backtest engine
- `src/backtest_dashboard.py` - Visualization (now supports grid results)
- `backtest_results/grid_*.json` - Saved results

