# Backtesting Guide

Complete guide to backtesting your trading strategy before going live.

## Quick Start

```bash
# 1. Run a backtest
python -m src.backtest --days 30 --save

# 2. View results in Streamlit
streamlit run src/backtest_dashboard.py
```

## Why Backtest?

✅ **Validate strategy** before risking real money  
✅ **Optimize parameters** (ATR filter, stop/TP multipliers)  
✅ **Understand drawdowns** and risk  
✅ **Compare timeframes** (5m vs 15m)  
✅ **Find best symbols** for your strategy

---

## Running Backtests

### Basic Usage

```bash
# Last 30 days (default)
python -m src.backtest

# Last 7 days with saved results
python -m src.backtest --days 7 --save

# Custom date range
python -m src.backtest --start 2024-01-01 --end 2024-06-01 --save

# Different interval
python -m src.backtest --days 30 --interval 15m --save

# Different symbols
python -m src.backtest --days 30 --symbols BTCUSDT,ETHUSDT --save
```

### All Options

```bash
python -m src.backtest \
  --config config.yaml \      # Config file to use
  --days 30 \                 # Days of history
  --start 2024-01-01 \        # Or use date range
  --end 2024-06-01 \          # 
  --interval 5m \             # Override interval
  --symbols BTC,ETH \         # Override symbols
  --save \                    # Save results to files
  --output backtest_results   # Output directory
```

---

## Viewing Results

### Console Output

Running a backtest shows immediate results:

```
📊 BACKTEST RESULTS
============================================================
🪙 Symbols: XRPUSDT,BNBUSDT
⏱️  Interval: 5m
📅 Period: 2024-12-01 → 2024-12-18

💰 PERFORMANCE
Starting Equity:  $200.00
Ending Equity:    $210.50
🟢 Total P&L:       $+10.50 (+5.25%)
📉 Max Drawdown:   2.50%

📈 TRADE STATISTICS
Total Trades:     25
Winners:          15 (60.0%)
Losers:           10
Avg Win:          $1.50
Avg Loss:         $-0.75
Profit Factor:    3.00
Avg Duration:     8.5 candles

⚠️  RISK METRICS
Sharpe Ratio:     1.85
Max Consec Loss:  3
```

### Streamlit Dashboard

**Launch:**
```bash
streamlit run src/backtest_dashboard.py
```

**Features:**
- 📉 **Equity Curve** with entry/exit markers
- 📊 **Trade Analysis** (PnL distribution, exit reasons)
- 🪙 **Per-Symbol Performance**
- 📈 **Drawdown Chart**
- 📜 **Filterable Trade Table**
- 📊 **Backtest Comparison** (compare multiple runs)
- 📥 **CSV Export** of trades

---

## Interpreting Results

### Key Metrics

| Metric | Good Target | What It Means |
|--------|-------------|---------------|
| **Total Return %** | > 5% (30 days) | Overall profitability |
| **Max Drawdown %** | < 10% | Worst peak-to-trough loss |
| **Win Rate %** | > 45% | % of profitable trades |
| **Profit Factor** | > 1.5 | Wins/Losses ratio |
| **Sharpe Ratio** | > 1.0 | Risk-adjusted return |
| **Avg Win/Loss** | > 2.0 | Win size vs loss size |

### Red Flags 🚩

❌ **Win rate < 30%** → Strategy not capturing trends  
❌ **Profit factor < 1.0** → Losing more than gaining  
❌ **Max drawdown > 20%** → Too risky for small capital  
❌ **Sharpe < 0** → Strategy has negative risk-adjusted return  
❌ **Max consecutive losses > 10** → Long losing streaks

### What to Look For ✅

✅ **Profit factor 1.5-3.0** → Good risk/reward  
✅ **Win rate 45-60%** → Balanced strategy  
✅ **Sharpe > 1.5** → Strong risk-adjusted returns  
✅ **Steady equity curve** → Consistent performance  
✅ **Small drawdowns** → Capital preservation

---

## Optimization Workflow

### 1. Baseline Test (Current Config)

```bash
python -m src.backtest --days 90 --save
```

Check results. If poor, continue to step 2.

### 2. Test Different Timeframes

```bash
# Test 5m
python -m src.backtest --days 90 --interval 5m --save

# Test 15m
python -m src.backtest --days 90 --interval 15m --save

# Test 1h
python -m src.backtest --days 90 --interval 1h --save
```

**Compare in dashboard.** Pick the interval with best Sharpe + profit factor.

### 3. Adjust ATR Filter

Edit `config.yaml`:

```yaml
strategy:
  atr_pct_filter: 0.0010  # Try: 0.0005, 0.0010, 0.0015, 0.0020
```

Run backtest after each change. Find the sweet spot.

### 4. Adjust Stop/TP Multipliers

```yaml
strategy:
  atr_stop_mult: 1.2      # Try: 1.0, 1.2, 1.5, 2.0
  atr_tp_mult: 1.8        # Try: 1.5, 1.8, 2.0, 2.5
  min_stop_pct: 0.0030    # Try: 0.0025, 0.0030, 0.0040
```

**Goal:** Reduce stops hit, improve profit factor.

### 5. Test Different Symbols

```bash
# Test majors
python -m src.backtest --days 90 --symbols BTCUSDT,ETHUSDT --save

# Test alts
python -m src.backtest --days 90 --symbols XRPUSDT,BNBUSDT --save

# Test single symbol
python -m src.backtest --days 90 --symbols SOLUSDT --save
```

Pick symbols with:
- High volume (liquidity)
- Clear trends (not too choppy)
- Low correlation (diversification)

### 6. Final Validation

Once you find optimal settings:

```bash
# Run on recent data (last 7 days)
python -m src.backtest --days 7 --save

# Run on longer period (90+ days)
python -m src.backtest --days 90 --save

# Run on different market conditions
python -m src.backtest --start 2024-01-01 --end 2024-03-31 --save  # Bull
python -m src.backtest --start 2024-08-01 --end 2024-10-31 --save  # Bear
```

Strategy should work in **multiple market conditions**.

---

## Files Generated

When using `--save`, backtest creates 3 files:

```
backtest_results/
├── summary_YYYYMMDD_HHMMSS.json    # Key metrics (JSON)
├── trades_YYYYMMDD_HHMMSS.csv      # Trade log (CSV)
└── equity_YYYYMMDD_HHMMSS.csv      # Equity curve (CSV)
```

### Summary JSON

```json
{
  "symbol": "XRPUSDT,BNBUSDT",
  "interval": "5m",
  "period": "2024-12-01 - 2024-12-18",
  "total_return_pct": 5.25,
  "max_drawdown_pct": 2.50,
  "win_rate": 60.0,
  "profit_factor": 3.0,
  "sharpe_ratio": 1.85
}
```

### Trades CSV

| symbol | entry_time | exit_time | entry_price | exit_price | pnl | pnl_pct | reason |
|--------|-----------|-----------|-------------|-----------|-----|---------|--------|
| XRPUSDT | 2024-12-01 10:00 | 2024-12-01 10:45 | 2.0100 | 2.0250 | 0.52 | 0.75 | TAKE_PROFIT |
| BNBUSDT | 2024-12-01 11:00 | 2024-12-01 11:30 | 600.50 | 599.00 | -0.12 | -0.25 | STOP |

---

## Common Issues

### "No data yet" in backtest

**Problem:** Symbol doesn't exist or date range invalid.

**Fix:**
```bash
# Use valid symbols
python -m src.backtest --symbols BTCUSDT,ETHUSDT

# Check date range (not future dates)
python -m src.backtest --start 2024-01-01 --end 2024-06-01
```

### "Not enough data for indicators"

**Problem:** Backtest period too short for EMA/ATR calculation.

**Fix:**
```bash
# Use at least 7 days
python -m src.backtest --days 7
```

### Very few trades in backtest

**Problem:** ATR filter too high or symbols not trending.

**Fix:**
```yaml
# Lower ATR filter
strategy:
  atr_pct_filter: 0.0005  # Lower = more trades
```

### All trades are losses

**Problem:** Stop too tight or strategy not suited for timeframe.

**Fix:**
```yaml
# Wider stops
portfolio:
  min_stop_pct: 0.0050  # Increase from 0.0030

strategy:
  atr_stop_mult: 1.5    # Increase from 1.2
```

---

## Best Practices

### ✅ Do

- Run 30-90 day backtests for statistical significance
- Test on multiple timeframes (5m, 15m, 1h)
- Test on different market conditions (bull, bear, sideways)
- Compare multiple symbols
- Save all backtest results for comparison
- Iterate on parameters slowly (one at a time)
- Validate on recent data before going live

### ❌ Don't

- Don't over-optimize (curve fitting)
- Don't cherry-pick best periods
- Don't ignore drawdowns
- Don't test on only 7 days
- Don't expect 100% win rate
- Don't skip regime entry testing
- Don't go live without validation

---

## Next Steps

1. **Run baseline backtest:**
   ```bash
   python -m src.backtest --days 30 --save
   ```

2. **View in dashboard:**
   ```bash
   streamlit run src/backtest_dashboard.py
   ```

3. **If results poor:**
   - Try different interval (15m instead of 5m)
   - Lower ATR filter
   - Widen stops
   - Test different symbols

4. **If results good:**
   - Validate on 90+ days
   - Test on recent 7 days
   - Compare live vs backtest after 1 week

5. **Go live (testnet first!):**
   ```bash
   # Start bot in dry_run mode
   python -m src.main_testnet
   ```

---

## Questions?

- Check console output for errors
- View `backtest_results/` files for details
- Use dashboard filters to analyze specific symbols/periods
- Compare multiple runs to find patterns

**Happy backtesting! 📈**

