# Binance Spot Trading Bot

A trend-following spot trading bot for Binance testnet using EMA crossovers and ATR-based risk management with **intelligent portfolio allocation**.

## Features

- ✅ **EMA Crossover + Regime Entry** - EMA(9)/EMA(21) with regime-based entries
- ✅ **Portfolio Allocation** - Prevents all-in trades, supports parallel positions
- ✅ **Entry Sorting** - Prioritizes best opportunities when capital is limited
- ✅ **Cash Tracking** - Proper equity and exposure management
- ✅ **State Persistence** - Resume after restart without losing positions
- ✅ **Candle Backfill** - Indicators ready immediately on startup
- ✅ **Risk Management** - Per-trade risk, daily loss limits, cooldowns
- ✅ **Live Dashboard** - Streamlit visualization
- ✅ **Backtesting** - Independent backtest engine with results dashboard

## Setup Instructions

### 1. Create the .env file

Create a `.env` file in the project root with your Binance testnet credentials:

```
BINANCE_API_KEY="YOUR_TESTNET_KEY"
BINANCE_API_SECRET="YOUR_TESTNET_SECRET"
```

Get testnet API keys from: https://testnet.binance.vision/

### 2. Create Python virtual environment

```bash
cd binance-spot-bot
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e .
```

### 3. Run the bot (dry-run mode)

```bash
python -m src.main_testnet
```

### 4. Run the dashboard (in a separate terminal)

```bash
streamlit run src/dashboard.py
```

### 5. Backtest before going live (recommended)

```bash
# Run backtest on last 30 days
python -m src.backtest --days 30 --save

# View results
streamlit run src/backtest_dashboard.py
```

See [BACKTESTING.md](BACKTESTING.md) for complete guide.

## Configuration

Edit `config.yaml` to adjust:

### Symbols & Interval
```yaml
symbols: ["BTCUSDT", "ETHUSDT"]
interval: "1m"  # or "5m", "15m", "1h"
```

### Portfolio Allocation (prevents all-in)
```yaml
portfolio:
  reserve_cash_pct: 0.15          # Keep 15% USDT as reserve
  max_total_exposure_pct: 0.80    # Max 80% equity invested
  per_symbol_exposure_pct: 0.40   # Max 40% per symbol
  max_open_positions: 2           # BTC + ETH simultaneously
  max_order_notional_usdt: 80.0   # Hard cap per order
  min_stop_pct: 0.0025            # Min 0.25% stop distance
```

### Risk Settings
```yaml
risk:
  risk_pct_per_trade: 0.0075  # 0.75% of equity risked
  daily_loss_limit_pct: 0.02  # Stop at -2% daily
  max_trades_per_day: 8
  cooldown_candles: 2
```

### Strategy Parameters
```yaml
strategy:
  ema_fast: 9
  ema_slow: 21
  atr_len: 14
  atr_stop_mult: 1.2
  atr_tp_mult: 1.8
  atr_pct_filter: 0.002  # 0.20% ATR filter
```

## Logging

The bot includes comprehensive logging with emojis for easy monitoring:
- 🤖 Bot startup and configuration
- 📊 Real-time candle processing
- 🎯 Entry/exit signals
- 💰 Position sizing calculations (with allocation caps)
- 🔵 Dry run trades
- 🟢🔴 Live trades
- ⚠️ Risk limit warnings

See `LOGGING_GUIDE.md` for detailed logging documentation.

## State Persistence

The bot saves state to `data/state.json` after every candle/trade:
- Cash balance
- Open positions (with entry, stop, TP)
- Cooldown counters
- Trades today counter

**On restart:** State is automatically restored and 200 historical candles are backfilled so indicators are ready immediately.

## Important Notes

- **Start with dry_run: true** to validate the strategy
- The bot only trades LONG positions (spot market)
- ATR% filter is applied only to entries, not exits
- LOT_SIZE filter is preferred over MARKET_LOT_SIZE
- Cash is tracked separately from equity for proper allocation

## CSV Output Files

The bot creates a `data/` directory with:
- `candles_SYMBOL_INTERVAL.csv` - Candle data with indicators
- `trades.csv` - All executed trades with PnL
- `status.csv` - Latest position status for dashboard
- `state.json` - Persistent state for restart recovery
