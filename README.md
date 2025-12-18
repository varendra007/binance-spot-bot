# Binance Spot Trading Bot

A trend-following spot trading bot for Binance testnet using EMA crossovers and ATR-based risk management.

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

## Configuration

Edit `config.yaml` to adjust:
- Trading symbols
- Timeframe (15m default)
- Risk parameters
- Strategy parameters
- Execution settings (dry_run: true/false)

## Logging

The bot includes comprehensive logging with emojis for easy monitoring:
- 🤖 Bot startup and configuration
- 📊 Real-time candle processing
- 🎯 Entry/exit signals
- 💰 Position sizing calculations
- 🔵 Dry run trades
- 🟢🔴 Live trades
- ⚠️ Risk limit warnings

See `LOGGING_GUIDE.md` for detailed logging documentation.

## Important Notes

- **Start with dry_run: true** to validate the strategy without placing real orders
- The bot only trades LONG positions (no shorting in spot market)
- Uses 0.75% risk per trade with proper position sizing
- Implements ATR-based stop loss and take profit levels
- Includes cooldown periods after exits to avoid overtrading

## CSV Output Files

The bot creates a `data/` directory with:
- `candles_SYMBOL_INTERVAL.csv` - Candle data with indicators
- `trades.csv` - All executed trades
- `status.csv` - Latest position status for dashboard
