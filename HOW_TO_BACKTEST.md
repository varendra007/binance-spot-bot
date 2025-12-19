# 📊 How to Run Backtests

## Quick Start

### 1. Basic Backtest (30 days, uses config.yaml)
```bash
cd binance-spot-bot
source .venv/bin/activate
python -m src.backtest --save
```

### 2. Custom Period
```bash
# 60 days
python -m src.backtest --days 60 --save

# Specific date range
python -m src.backtest --start 2024-11-01 --end 2024-12-01 --save
```

### 3. Override Config Settings
```bash
# Test different timeframe
python -m src.backtest --interval 15m --days 30 --save

# Test different symbols
python -m src.backtest --symbols "BTCUSDT,ETHUSDT" --days 30 --save
```

### 4. View Results
```bash
# Launch Streamlit dashboard
streamlit run src/backtest_dashboard.py
```

Then open http://localhost:8503 in your browser.

---

## Command Line Options

```bash
python -m src.backtest [OPTIONS]

Options:
  --config PATH          Path to config.yaml (default: config.yaml)
  --days N               Days of history (default: 30)
  --start YYYY-MM-DD     Start date
  --end YYYY-MM-DD       End date
  --interval INTERVAL    Override config interval (e.g., 1h, 15m, 5m)
  --symbols SYMBOLS     Override symbols (comma-separated, e.g., "BTCUSDT,ETHUSDT")
  --save                 Save results to backtest_results/
  --output DIR           Output directory (default: backtest_results)
  --verbose              Show detailed progress
```

---

## Examples

### Example 1: Test Fee-Aware Strategy (1h, 30 days)
```bash
python -m src.backtest --days 30 --save --verbose
```

**Expected Output:**
- ~60 trades (2/day max)
- Higher win rate (50-60%+)
- Profit factor > 1.5 after fees

### Example 2: Compare Timeframes
```bash
# Test 1h
python -m src.backtest --interval 1h --days 30 --save

# Test 15m
python -m src.backtest --interval 15m --days 30 --save

# Test 5m
python -m src.backtest --interval 5m --days 30 --save
```

### Example 3: Test Different Symbols
```bash
# XRP + BNB (current config)
python -m src.backtest --symbols "XRPUSDT,BNBUSDT" --days 30 --save

# BTC + ETH
python -m src.backtest --symbols "BTCUSDT,ETHUSDT" --days 30 --save
```

### Example 4: Long-Term Test (90 days)
```bash
python -m src.backtest --days 90 --save --verbose
```

---

## Output Files

When you use `--save`, results are saved to `backtest_results/`:

```
backtest_results/
├── summary_20251218_123456.json    # Summary metrics
├── trades_20251218_123456.csv     # All trades
├── equity_20251218_123456.csv     # Equity curve
└── daily_20251218_123456.csv      # Daily stats
```

---

## Viewing Results

### Option 1: Streamlit Dashboard (Recommended)
```bash
streamlit run src/backtest_dashboard.py
```

Features:
- 📊 Interactive charts
- 📈 Equity curve
- 📉 Drawdown analysis
- 📋 Trade table with filters
- 🔍 Per-symbol performance
- 📊 Comparison view

### Option 2: Command Line Summary
The backtest prints a summary automatically:

```
============================================================
📊 BACKTEST RESULTS
============================================================

💰 PERFORMANCE
Starting:        $200.00
Ending:          $245.50
Total Return:     +22.75%
Return (net):    +20.12% (after fees)
Max Drawdown:     8.34%

📊 TRADES
Total:            58
Winners:          35 (60.3%)
Losers:           23 (39.7%)
Win Rate:         60.3%
Avg Win:          $+3.45
Avg Loss:         $-2.12
Profit Factor:    2.15

💸 FEES
Total Fees:       $5.26
Avg Fee/Trade:    $0.09
```

---

## Understanding Results

### Key Metrics

1. **Total Return** - Gross return before fees
2. **Return (net)** - Return after fees (this is what matters!)
3. **Max Drawdown** - Largest peak-to-trough decline
4. **Win Rate** - % of profitable trades
5. **Profit Factor** - Total wins / Total losses (should be > 1.5)
6. **Sharpe Ratio** - Risk-adjusted return (should be > 1.0)

### Good Results (Fee-Aware Strategy)

- ✅ **Trade Count:** ~60 trades in 30 days (2/day max)
- ✅ **Win Rate:** 50-60%+
- ✅ **Profit Factor:** > 1.5 after fees
- ✅ **Max DD:** < 10%
- ✅ **Sharpe:** > 1.0

### Bad Results (Too Many Trades)

- ❌ **Trade Count:** > 200 trades in 30 days
- ❌ **Win Rate:** < 40%
- ❌ **Profit Factor:** < 1.0 (losing money)
- ❌ **Avg Win:** < $0.50 (fees eating profits)

---

## Troubleshooting

### Problem: "No candles to backtest"
**Solution:** Check your date range. Binance API may not have data for very old dates.

### Problem: "Too few trades"
**Solution:** Lower filters in `config.yaml`:
- `adx_min: 25 → 22`
- `atr_pct_filter: 0.0020 → 0.0015`
- `min_edge_bps: 35 → 30`

### Problem: "Too many trades"
**Solution:** Raise filters:
- `adx_min: 25 → 28`
- `atr_pct_filter: 0.0020 → 0.0025`
- `min_entry_quality: 0.70 → 0.75`

### Problem: "Negative returns"
**Solution:** 
1. Check if fees are too high relative to edge
2. Increase `min_edge_bps` (35 → 40)
3. Test on different timeframes
4. Check if market was trending (ADX filter may be too strict)

---

## Next Steps

1. ✅ Run backtest with current config
2. ✅ Review results in dashboard
3. ✅ Tune parameters if needed
4. ✅ Run multiple timeframes
5. ✅ Compare different symbol pairs
6. ✅ When satisfied, test live with `dry_run: true`

---

## Advanced: Multiple Backtests

Run multiple backtests and compare:

```bash
# Test 1h
python -m src.backtest --interval 1h --days 30 --save

# Test 15m
python -m src.backtest --interval 15m --days 30 --save

# Test 5m
python -m src.backtest --interval 5m --days 30 --save
```

Then open the dashboard to compare all three side-by-side!

---

**Ready to test?** Run:
```bash
python -m src.backtest --days 30 --save --verbose
```

