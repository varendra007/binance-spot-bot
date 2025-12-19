# 🚀 Quick Backtest Guide

## Run Your First Backtest

```bash
cd binance-spot-bot
source .venv/bin/activate
python -m src.backtest --days 30 --save --verbose
```

## View Results

```bash
streamlit run src/backtest_dashboard.py
```

Then open http://localhost:8503

## What Changed?

✅ **Fee-aware filters added:**
- Only trades when expected edge > 0.35% (covers fees)
- EMA spread filter (>= 0.12%)
- ADX >= 25 (strong trends only)
- No cross exits (disable_cross_exit: true)
- Min hold 6 candles (prevents churn)

## Expected Results

- **~60 trades** in 30 days (2/day max)
- **Win rate:** 50-60%+
- **Profit factor:** > 1.5 after fees
- **Max DD:** < 10%

## Common Commands

```bash
# 30 days (default)
python -m src.backtest --days 30 --save

# 90 days (longer test)
python -m src.backtest --days 90 --save

# Different timeframe
python -m src.backtest --interval 15m --days 30 --save

# Different symbols
python -m src.backtest --symbols "BTCUSDT,ETHUSDT" --days 30 --save
```

See `HOW_TO_BACKTEST.md` for full documentation.
