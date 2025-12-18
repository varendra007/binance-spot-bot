from __future__ import annotations
import os
import json
import yaml
import glob
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

st.set_page_config(page_title="Binance Spot Bot Dashboard", layout="wide")

DATA_DIR = "data"
CONFIG_PATH = "config.yaml"
STARTING_BANKROLL = 200.0  # Default, will try to load from state

# === LOAD CONFIG ===

def load_config():
    """Load config.yaml for bot settings."""
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r") as f:
                return yaml.safe_load(f)
        except:
            pass
    return None

config = load_config()

# Extract key config values
config_symbols = config.get("symbols", []) if config else []
config_interval = config.get("interval", "15m") if config else "15m"
config_atr_filter = config.get("strategy", {}).get("atr_pct_filter", 0.002) if config else 0.002

# === HEADER WITH CONFIG INFO ===

st.title("🤖 Binance Spot Bot — Live Dashboard")

# Show bot configuration prominently
if config:
    config_col1, config_col2, config_col3, config_col4 = st.columns(4)
    
    config_col1.markdown(f"""
    **📊 Timeframe:** `{config_interval}`
    """)
    
    config_col2.markdown(f"""
    **🪙 Symbols:** `{', '.join(config_symbols)}`
    """)
    
    config_col3.markdown(f"""
    **🎚️ ATR Filter:** `{config_atr_filter*100:.3f}%`
    """)
    
    dry_run = config.get("execution", {}).get("dry_run", True)
    mode_emoji = "🔵" if dry_run else "🟢"
    mode_text = "DRY RUN" if dry_run else "LIVE"
    config_col4.markdown(f"""
    **{mode_emoji} Mode:** `{mode_text}`
    """)

st.divider()

# === HELPER FUNCTIONS ===

def load_state():
    """Load state.json for portfolio info."""
    path = os.path.join(DATA_DIR, "state.json")
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                return json.load(f)
        except:
            pass
    return None

def detect_available_data():
    """Detect available candle files and their timeframes."""
    candle_files = glob.glob(os.path.join(DATA_DIR, "candles_*.csv"))
    data_info = []
    for f in candle_files:
        # Extract symbol and interval from filename: candles_BTCUSDT_5m.csv
        basename = os.path.basename(f)
        parts = basename.replace("candles_", "").replace(".csv", "").rsplit("_", 1)
        if len(parts) == 2:
            sym, interval = parts
            data_info.append({"symbol": sym, "interval": interval, "path": f})
    return data_info

def latest_status():
    path = os.path.join(DATA_DIR, "status.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    if df.empty:
        return None
    return df

def load_trades():
    path = os.path.join(DATA_DIR, "trades.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    if df.empty:
        return None
    df["ts"] = pd.to_datetime(df["ts"], unit="ms")
    return df

def calculate_trade_stats(trades_df):
    """Calculate trading statistics from trades."""
    if trades_df is None or trades_df.empty:
        return None
    
    # Only look at completed round trips (SELL trades have PnL)
    sells = trades_df[trades_df["action"] == "SELL"].copy()
    if sells.empty:
        return {"total_trades": 0}
    
    # Calculate PnL per trade
    sells["pnl"] = sells.apply(
        lambda r: (r["price"] - r["entry"]) * r["qty_base"] if pd.notna(r["entry"]) else 0, 
        axis=1
    )
    
    winners = sells[sells["pnl"] > 0]
    losers = sells[sells["pnl"] < 0]
    
    total_pnl = sells["pnl"].sum()
    total_trades = len(sells)
    win_count = len(winners)
    loss_count = len(losers)
    
    return {
        "total_trades": total_trades,
        "total_pnl": total_pnl,
        "win_count": win_count,
        "loss_count": loss_count,
        "win_rate": (win_count / total_trades * 100) if total_trades > 0 else 0,
        "avg_win": winners["pnl"].mean() if not winners.empty else 0,
        "avg_loss": losers["pnl"].mean() if not losers.empty else 0,
        "largest_win": winners["pnl"].max() if not winners.empty else 0,
        "largest_loss": losers["pnl"].min() if not losers.empty else 0,
        "profit_factor": abs(winners["pnl"].sum() / losers["pnl"].sum()) if not losers.empty and losers["pnl"].sum() != 0 else float('inf'),
    }

# === LOAD DATA ===

status_df = latest_status()
state = load_state()
trades_df = load_trades()
available_data = detect_available_data()

# Check for data/config mismatch
if available_data and config_symbols:
    available_symbols = set(d["symbol"] for d in available_data)
    config_symbol_set = set(config_symbols)
    
    # Check if any data files don't match config
    mismatched = available_symbols - config_symbol_set
    if mismatched:
        st.warning(f"""
        ⚠️ **Data/Config Mismatch Detected!**
        
        Found data for symbols not in config: **{', '.join(mismatched)}**
        
        Config symbols: `{config_symbols}`
        
        The dashboard may show stale data. Consider:
        1. Delete old CSV files: `rm -f data/candles_*.csv data/status.csv data/trades.csv`
        2. Restart the bot to generate fresh data
        """)
    
    # Check interval mismatch
    available_intervals = set(d["interval"] for d in available_data)
    if config_interval not in available_intervals and available_intervals:
        st.warning(f"""
        ⚠️ **Timeframe Mismatch!**
        
        Config interval: `{config_interval}`
        
        Available data intervals: `{', '.join(available_intervals)}`
        
        Delete old data and restart bot to match config.
        """)

if status_df is None:
    st.info("No data yet. Start the bot first: `python -m src.main_testnet`")
    
    # Show detected data files
    if available_data:
        st.subheader("📁 Available Data Files")
        for d in available_data:
            st.text(f"  - {d['symbol']} @ {d['interval']}")
    
    st.stop()

# === PORTFOLIO OVERVIEW (TOP SECTION) ===

st.header("📊 Portfolio Overview")

# Get current values
latest_equity = status_df["equity"].iloc[-1] if "equity" in status_df.columns else STARTING_BANKROLL
latest_cash = status_df["cash_usdt"].iloc[-1] if "cash_usdt" in status_df.columns else latest_equity

# Calculate starting equity
starting_equity = STARTING_BANKROLL
if state:
    starting_equity = state.get("daily_start_equity", STARTING_BANKROLL)

# Calculate overall PnL
total_pnl = latest_equity - starting_equity
pnl_pct = (total_pnl / starting_equity * 100) if starting_equity > 0 else 0

# Calculate exposure
exposure = latest_equity - latest_cash if latest_cash else 0
exposure_pct = (exposure / latest_equity * 100) if latest_equity > 0 else 0

# Count open positions and get regime info
open_positions = []
regime_info = {}
if state:
    # Get positions
    if "positions" in state:
        for sym, pos in state["positions"].items():
            if pos.get("state") == "LONG":
                open_positions.append({
                    "symbol": sym,
                    "qty": pos.get("qty", 0),
                    "entry": pos.get("entry", 0),
                    "stop": pos.get("stop", 0),
                    "tp": pos.get("tp", 0),
                })
    
    # Get regime info
    if "current_trend" in state:
        for sym in config_symbols:
            trend = state.get("current_trend", {}).get(sym, "UNKNOWN")
            regime_id = state.get("regime_id", {}).get(sym, 0)
            last_traded = state.get("last_traded_regime_id", {}).get(sym, -1)
            regime_info[sym] = {
                "trend": trend,
                "regime_id": regime_id,
                "last_traded": last_traded,
                "can_enter": (trend == "BULL" and regime_id != last_traded)
            }

# Portfolio metrics row
col1, col2, col3, col4, col5 = st.columns(5)

col1.metric(
    "💰 Total Equity", 
    f"${latest_equity:.2f}",
    delta=f"${total_pnl:+.2f} ({pnl_pct:+.2f}%)" if total_pnl != 0 else None,
    delta_color="normal"
)

col2.metric(
    "💵 Cash Available", 
    f"${latest_cash:.2f}"
)

col3.metric(
    "📈 Exposure",
    f"${exposure:.2f}",
    delta=f"{exposure_pct:.1f}% of equity"
)

trades_today = int(status_df["trades_today"].iloc[-1]) if "trades_today" in status_df.columns else 0
col4.metric(
    "🔄 Trades Today",
    trades_today
)

col5.metric(
    "📍 Open Positions",
    len(open_positions)
)

# === REGIME STATUS (with sorting info) ===

if regime_info:
    st.subheader("🔄 Regime Status & Entry Priority")
    
    # Calculate entry scores for display
    entry_candidates = []
    sort_weights = config.get("sorting", {
        "atr_pct": 0.40,
        "ema_momentum": 0.30,
        "entry_type": 0.20,
        "regime_freshness": 0.10
    }) if config else {}
    
    regime_cols = st.columns(len(config_symbols))
    
    for i, sym in enumerate(config_symbols):
        with regime_cols[i]:
            info = regime_info.get(sym, {})
            trend = info.get("trend", "UNKNOWN")
            regime_id = info.get("regime_id", 0)
            can_enter = info.get("can_enter", False)
            
            trend_emoji = "🟢" if trend == "BULL" else ("🔴" if trend == "BEAR" else "⚪")
            entry_status = "✅ Can enter" if can_enter else "⏸️ Waiting"
            
            # Get latest ATR% from candles if available
            atr_pct_display = "-"
            ema_diff_display = "-"
            
            # Try to get from candle data
            interval = config_interval
            candles_path = os.path.join(DATA_DIR, f"candles_{sym}_{interval}.csv")
            if os.path.exists(candles_path):
                try:
                    cdf = pd.read_csv(candles_path).tail(1)
                    if not cdf.empty and "atr_pct" in cdf.columns:
                        atr_val = cdf["atr_pct"].iloc[-1]
                        if pd.notna(atr_val):
                            atr_pct_display = f"{atr_val*100:.3f}%"
                    if not cdf.empty and "ema_fast" in cdf.columns and "ema_slow" in cdf.columns:
                        ema_f = cdf["ema_fast"].iloc[-1]
                        ema_s = cdf["ema_slow"].iloc[-1]
                        if pd.notna(ema_f) and pd.notna(ema_s):
                            ema_diff_display = f"{ema_f - ema_s:.4f}"
                except:
                    pass
            
            st.markdown(f"""
            **{sym}** {trend_emoji} {trend}
            - Regime #{regime_id}
            - {entry_status}
            - ATR%: `{atr_pct_display}`
            - EMA diff: `{ema_diff_display}`
            """)
    
    # Show sorting weights info
    with st.expander("📊 Entry Priority Weights"):
        st.markdown(f"""
        When multiple symbols signal entries simultaneously, they are sorted by score:
        
        | Factor | Weight | Description |
        |--------|--------|-------------|
        | ATR % | {sort_weights.get('atr_pct', 0.40)*100:.0f}% | Higher volatility = more opportunity |
        | EMA Momentum | {sort_weights.get('ema_momentum', 0.30)*100:.0f}% | Stronger trend = better signal |
        | Entry Type | {sort_weights.get('entry_type', 0.20)*100:.0f}% | Crossover (1.0) > Regime (0.5) |
        | Regime Fresh | {sort_weights.get('regime_freshness', 0.10)*100:.0f}% | Newer regimes preferred |
        
        **Higher score = executed first** when capital is limited.
        """)

# === OPEN POSITIONS DETAIL ===

if open_positions:
    st.subheader("📍 Open Positions")
    pos_cols = st.columns(len(open_positions))
    for i, pos in enumerate(open_positions):
        with pos_cols[i]:
            # Get current price from status
            sym_status = status_df[status_df["symbol"] == pos["symbol"]]
            current_price = sym_status["last_price"].iloc[-1] if not sym_status.empty else pos["entry"]
            
            # Calculate unrealized PnL
            unrealized_pnl = (current_price - pos["entry"]) * pos["qty"]
            unrealized_pct = ((current_price - pos["entry"]) / pos["entry"] * 100) if pos["entry"] > 0 else 0
            
            notional = pos["qty"] * current_price
            
            st.markdown(f"""
            **{pos['symbol']}** 🟢 LONG
            - Qty: `{pos['qty']:.6f}`
            - Entry: `${pos['entry']:.2f}`
            - Current: `${current_price:.2f}`
            - Notional: `${notional:.2f}`
            - **uPnL: `${unrealized_pnl:+.2f}` ({unrealized_pct:+.2f}%)**
            - Stop: `${pos['stop']:.2f}` | TP: `${pos['tp']:.2f}`
            """)

st.divider()

# === TRADING STATISTICS ===

trade_stats = calculate_trade_stats(trades_df)

if trade_stats and trade_stats["total_trades"] > 0:
    st.header("📈 Trading Statistics")
    
    stat_cols = st.columns(6)
    
    stat_cols[0].metric(
        "Total Closed Trades",
        trade_stats["total_trades"]
    )
    
    stat_cols[1].metric(
        "Realized PnL",
        f"${trade_stats['total_pnl']:.2f}",
        delta_color="normal"
    )
    
    stat_cols[2].metric(
        "Win Rate",
        f"{trade_stats['win_rate']:.1f}%",
        delta=f"{trade_stats['win_count']}W / {trade_stats['loss_count']}L"
    )
    
    stat_cols[3].metric(
        "Avg Win",
        f"${trade_stats['avg_win']:.2f}" if trade_stats['avg_win'] else "-"
    )
    
    stat_cols[4].metric(
        "Avg Loss",
        f"${trade_stats['avg_loss']:.2f}" if trade_stats['avg_loss'] else "-"
    )
    
    stat_cols[5].metric(
        "Profit Factor",
        f"{trade_stats['profit_factor']:.2f}" if trade_stats['profit_factor'] != float('inf') else "∞"
    )
    
    # Win/Loss breakdown
    if trade_stats["total_trades"] > 0:
        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown(f"**Best Trade:** ${trade_stats['largest_win']:.2f}" if trade_stats['largest_win'] else "**Best Trade:** -")
        with col_b:
            st.markdown(f"**Worst Trade:** ${trade_stats['largest_loss']:.2f}" if trade_stats['largest_loss'] else "**Worst Trade:** -")

st.divider()

# === EQUITY CURVE ===

st.header("📉 Equity Curve")

# Build equity curve from status data
equity_data = status_df.copy()
equity_data["ts"] = pd.to_datetime(equity_data["ts"], unit="ms")

# Get unique timestamps with latest equity value
# Handle case where cash_usdt column might not exist (old data)
agg_dict = {"equity": "last"}
if "cash_usdt" in equity_data.columns:
    agg_dict["cash_usdt"] = "last"

equity_curve = equity_data.groupby("ts").agg(agg_dict).reset_index()

if len(equity_curve) > 1:
    fig_equity = go.Figure()
    
    fig_equity.add_trace(go.Scatter(
        x=equity_curve["ts"],
        y=equity_curve["equity"],
        name="Total Equity",
        fill="tozeroy",
        line=dict(color="#00d4aa", width=2)
    ))
    
    if "cash_usdt" in equity_curve.columns:
        fig_equity.add_trace(go.Scatter(
            x=equity_curve["ts"],
            y=equity_curve["cash_usdt"],
            name="Cash",
            line=dict(color="#ffa500", width=1, dash="dot")
        ))
    
    # Add starting bankroll reference line
    fig_equity.add_hline(
        y=starting_equity, 
        line_dash="dash", 
        line_color="gray",
        annotation_text=f"Starting: ${starting_equity:.2f}"
    )
    
    fig_equity.update_layout(
        height=300,
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        yaxis_title="USDT"
    )
    st.plotly_chart(fig_equity, use_container_width=True)
else:
    st.info("Not enough data for equity curve yet.")

st.divider()

# === SYMBOL DETAIL SECTION ===

st.header("🔍 Symbol Details")

# Get symbols from status data
data_symbols = sorted(status_df["symbol"].unique())
sym = st.selectbox("Select Symbol", data_symbols, index=0)

# Auto refresh
refresh = st.slider("Auto-refresh interval (seconds)", 1, 10, 3)
st.caption(f"Dashboard reads CSV files written by the bot. Bot interval: **{config_interval}**")

# Latest row for selected symbol
sym_status = status_df[status_df["symbol"] == sym]
if sym_status.empty:
    st.warning(f"No data for {sym}")
    st.stop()

last_row = sym_status.tail(1).iloc[0]

# Symbol metrics
sym_cols = st.columns(5)
sym_cols[0].metric("Position", str(last_row["pos_state"]))
sym_cols[1].metric("Last Price", f"${last_row['last_price']:.2f}")
sym_cols[2].metric("Entry", f"${last_row['entry']:.2f}" if pd.notna(last_row["entry"]) else "-")
sym_cols[3].metric("Stop", f"${last_row['stop']:.2f}" if pd.notna(last_row["stop"]) else "-")
sym_cols[4].metric("Take Profit", f"${last_row['tp']:.2f}" if pd.notna(last_row["tp"]) else "-")

# Use config interval by default, allow override
interval = st.text_input("Interval (auto-filled from config)", value=config_interval)

# Warn if interval doesn't match config
if interval != config_interval:
    st.warning(f"⚠️ Interval `{interval}` doesn't match config `{config_interval}`. Data may not exist.")

candles_path = os.path.join(DATA_DIR, f"candles_{sym}_{interval}.csv")
if not os.path.exists(candles_path):
    st.error(f"❌ File not found: `{candles_path}`")
    st.info(f"""
    **Available candle files:**
    """)
    for d in available_data:
        if d["symbol"] == sym:
            st.text(f"  - candles_{d['symbol']}_{d['interval']}.csv")
    
    st.info(f"If you changed config, delete old data and restart the bot.")
    st.stop()

cand = pd.read_csv(candles_path).tail(500)
cand["ts_close"] = pd.to_datetime(cand["ts_close"], unit="ms")

# Chart: price + EMAs + stop/tp markers
fig = make_subplots(
    rows=2, cols=1, 
    shared_xaxes=True,
    vertical_spacing=0.05,
    row_heights=[0.7, 0.3],
    subplot_titles=(f"{sym} Price & EMAs ({interval})", "ATR %")
)

# Price chart
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["close"], name="Close", line=dict(color="#ffffff", width=1)), row=1, col=1)
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["ema_fast"], name="EMA Fast", line=dict(color="#00d4aa", width=1)), row=1, col=1)
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["ema_slow"], name="EMA Slow", line=dict(color="#ff6b6b", width=1)), row=1, col=1)

# Stop/TP lines (latest)
if pd.notna(last_row["stop"]) and pd.notna(last_row["tp"]) and last_row["pos_state"] == "LONG":
    fig.add_hline(y=float(last_row["stop"]), line_dash="dash", line_color="red", annotation_text="STOP", row=1, col=1)
    fig.add_hline(y=float(last_row["tp"]), line_dash="dash", line_color="green", annotation_text="TP", row=1, col=1)

# ATR% chart
if "atr_pct" in cand.columns:
    fig.add_trace(go.Scatter(
        x=cand["ts_close"], 
        y=cand["atr_pct"] * 100, 
        name="ATR %",
        line=dict(color="#ffa500", width=1),
        fill="tozeroy"
    ), row=2, col=1)
    # Add filter threshold line from config
    fig.add_hline(y=config_atr_filter * 100, line_dash="dash", line_color="gray", 
                  annotation_text=f"Filter: {config_atr_filter*100:.2f}%", row=2, col=1)

fig.update_layout(
    height=600, 
    margin=dict(l=10, r=10, t=40, b=10),
    legend=dict(orientation="h", yanchor="bottom", y=1.02)
)
st.plotly_chart(fig, use_container_width=True)

# Signal markers with trend info
st.subheader("📊 Recent Signals")

# Show last 30 candles with signals - include trend if available
cols_to_show = ["ts_close", "close", "ema_fast", "ema_slow", "atr_pct", "signal", "pos_state"]
col_names = ["Time", "Close", "EMA Fast", "EMA Slow", "ATR %", "Signal", "Position"]

if "trend" in cand.columns:
    cols_to_show.insert(6, "trend")
    col_names.insert(6, "Trend")

recent = cand.tail(30)[cols_to_show].copy()
recent["atr_pct"] = (recent["atr_pct"] * 100).round(3)
recent.columns = col_names

# Color signals
def highlight_signal(val):
    if val == "BUY":
        return "background-color: #00aa00; color: white"
    elif val == "SELL":
        return "background-color: #aa0000; color: white"
    return ""

def highlight_trend(val):
    if val == "BULL":
        return "color: #00ff00"
    elif val == "BEAR":
        return "color: #ff6666"
    return ""

style_subsets = {"Signal": highlight_signal}
if "Trend" in recent.columns:
    style_subsets["Trend"] = highlight_trend

styled_df = recent.style
for col, func in style_subsets.items():
    styled_df = styled_df.applymap(func, subset=[col])

st.dataframe(styled_df, use_container_width=True)

st.divider()

# === TRADE HISTORY ===

st.header("📜 Trade History")

if trades_df is not None and not trades_df.empty:
    # Filter by symbol option
    show_all = st.checkbox("Show all symbols", value=True)
    
    if show_all:
        display_trades = trades_df
    else:
        display_trades = trades_df[trades_df["symbol"] == sym]
    
    if not display_trades.empty:
        # Calculate PnL for display
        display_trades = display_trades.copy()
        display_trades["pnl"] = display_trades.apply(
            lambda r: (r["price"] - r["entry"]) * r["qty_base"] if r["action"] == "SELL" and pd.notna(r["entry"]) else None,
            axis=1
        )
        
        # Format for display
        display_cols = ["ts", "symbol", "action", "qty_base", "price", "notional_usdt", "pnl", "reason"]
        display_trades = display_trades[display_cols].tail(50)
        display_trades.columns = ["Time", "Symbol", "Action", "Qty", "Price", "Notional", "PnL", "Reason"]
        
        def highlight_action(val):
            if val == "BUY":
                return "background-color: #004400"
            elif val == "SELL":
                return "background-color: #440000"
            return ""
        
        def highlight_pnl(val):
            if pd.isna(val):
                return ""
            if val > 0:
                return "color: #00ff00"
            elif val < 0:
                return "color: #ff0000"
            return ""
        
        # Custom formatter that handles None/NaN values
        def format_pnl(val):
            if pd.isna(val) or val is None:
                return "-"
            return f"${val:+.2f}"
        
        st.dataframe(
            display_trades.style
                .applymap(highlight_action, subset=["Action"])
                .applymap(highlight_pnl, subset=["PnL"])
                .format({
                    "Qty": "{:.6f}", 
                    "Price": "${:.2f}", 
                    "Notional": "${:.2f}", 
                    "PnL": format_pnl
                }),
            use_container_width=True
        )
else:
    st.info("No trades yet.")

st.divider()
st.caption(f"💡 Bot running: **{', '.join(config_symbols)}** @ **{config_interval}** | Set `execution.dry_run: false` in config.yaml only after validating behavior.")
