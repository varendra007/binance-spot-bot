# Logging Guide

The bot now includes comprehensive logging to help you monitor its operation in real-time.

## Log Levels

- **INFO**: Important events (connections, trades, signals, position changes)
- **WARNING**: Issues that don't stop execution (risk limits hit, filtered signals)
- **DEBUG**: Detailed information (API calls, cooldowns, data writes)
- **ERROR**: Critical failures

## What Gets Logged

### Startup
```
✓ API connection successful
✓ Time synced (offset: XXXms)
✓ Exchange filters loaded
🤖 BOT STARTED - Mode: DRY RUN/LIVE TRADING
```

### WebSocket
```
✓ WebSocket connected successfully
📊 Closed candle received: BTCUSDT @ 43250.50
```

### Candle Processing
```
📈 Processing BTCUSDT: 25 candles in buffer
📊 BTCUSDT | Price: $43250.50 | Signal: BUY | EMA: 43100/43000 | ATR%: 0.450% | Position: FLAT | Equity: $200.00 | uPnL: $0.00
```

### Signal Filtering
```
🔇 BTCUSDT: Signal BUY filtered out (ATR%=0.150% < 0.200%)
```

### Entry Signals
```
🎯 BTCUSDT: Entry signal detected - attempting to enter
💰 BTCUSDT: Calculating position size...
  Risk: $1.50 (0.75% of $200.00)
  Stop: $43000.00 (distance: $250.50)
  Take Profit: $43700.00
  Quantity: 0.003500 BTC ($150.00)
🔵 DRY RUN BUY: BTCUSDT | Qty: 0.003500 @ $43250.50 | Notional: $151.38
✅ BTCUSDT: Position opened | Trades today: 1
```

### Exit Signals
```
🚪 BTCUSDT: Exit condition triggered - TAKE_PROFIT
💸 BTCUSDT: Closing position...
  Entry: $43250.50 | Exit: $43700.00
  PnL: $1.57 (+1.04%)
  Reason: TAKE_PROFIT
  New Equity: $201.57
🔵 DRY RUN SELL: BTCUSDT | Qty: 0.003500 @ $43700.00 | PnL: $1.57
⏸️  BTCUSDT: Cooldown activated for 2 candles
```

### Risk Management
```
❌ BTCUSDT: Max trades per day reached (8/8)
❌ ETHUSDT: Daily loss limit hit (-2.10% <= -2.00%)
⏸️  BTCUSDT: In cooldown (1 candles remaining)
```

## Log Format

```
YYYY-MM-DD HH:MM:SS [LEVEL] module_name: message
```

Example:
```
2024-12-18 14:30:45 [INFO] __main__: 🤖 BOT STARTED - Mode: DRY RUN
2024-12-18 14:31:02 [INFO] binance_ws: 📊 Closed candle received: BTCUSDT @ 43250.50
2024-12-18 14:31:02 [INFO] trader: 📈 Processing BTCUSDT: 25 candles in buffer
```

## Monitoring Tips

1. **Watch for these emojis:**
   - 🤖 Bot started
   - 📊 Candle received
   - 🎯 Entry signal
   - 🔵 Dry run trade
   - 🟢 Live buy
   - 🔴 Live sell
   - ✅ Success
   - ❌ Blocked/Error
   - ⏸️ Cooldown
   - 🔇 Signal filtered

2. **Key things to monitor:**
   - WebSocket connection status
   - Signal generation and filtering
   - Position sizing calculations
   - Entry/exit execution
   - PnL on each trade
   - Risk limit warnings

3. **If you see issues:**
   - WebSocket disconnects are normal and auto-reconnect
   - Timestamp sync warnings are handled automatically
   - Filtered signals mean volatility is too low
   - Cooldown messages are normal after exits
