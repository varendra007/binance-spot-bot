from __future__ import annotations
import os
import json
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

st.set_page_config(page_title="Binance Spot Bot Dashboard", layout="wide")

DATA_DIR = "data"
STARTING_BANKROLL = 200.0  # Default, will try to load from state

st.title("🤖 Binance Spot Bot — Live Dashboard")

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

if status_df is None:
    st.info("No data yet. Start the bot first: `python -m src.main_testnet`")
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

# Count open positions
open_positions = []
if state and "positions" in state:
    for sym, pos in state["positions"].items():
        if pos.get("state") == "LONG":
            open_positions.append({
                "symbol": sym,
                "qty": pos.get("qty", 0),
                "entry": pos.get("entry", 0),
                "stop": pos.get("stop", 0),
                "tp": pos.get("tp", 0),
            })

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

symbols = sorted(status_df["symbol"].unique())
sym = st.selectbox("Select Symbol", symbols, index=0)

# Auto refresh
refresh = st.slider("Auto-refresh interval (seconds)", 1, 10, 3)
st.caption("Dashboard reads CSV files written by the bot. Keep bot + dashboard running in separate terminals.")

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

# Load candles
interval = st.text_input("Interval (must match config.yaml)", value="1m")
candles_path = os.path.join(DATA_DIR, f"candles_{sym}_{interval}.csv")
if not os.path.exists(candles_path):
    st.warning(f"Missing: {candles_path}. Check your config interval.")
    st.stop()

cand = pd.read_csv(candles_path).tail(500)
cand["ts_close"] = pd.to_datetime(cand["ts_close"], unit="ms")

# Chart: price + EMAs + stop/tp markers
fig = make_subplots(
    rows=2, cols=1, 
    shared_xaxes=True,
    vertical_spacing=0.05,
    row_heights=[0.7, 0.3],
    subplot_titles=(f"{sym} Price & EMAs", "ATR %")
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
    # Add filter threshold line (0.2%)
    fig.add_hline(y=0.2, line_dash="dash", line_color="gray", annotation_text="Filter: 0.2%", row=2, col=1)

fig.update_layout(
    height=600, 
    margin=dict(l=10, r=10, t=40, b=10),
    legend=dict(orientation="h", yanchor="bottom", y=1.02)
)
st.plotly_chart(fig, use_container_width=True)

# Signal markers
st.subheader("📊 Recent Signals")

# Show last 30 candles with signals
recent = cand.tail(30)[["ts_close", "close", "ema_fast", "ema_slow", "atr_pct", "signal", "pos_state"]].copy()
recent["atr_pct"] = (recent["atr_pct"] * 100).round(3)
recent.columns = ["Time", "Close", "EMA Fast", "EMA Slow", "ATR %", "Signal", "Position"]

# Color signals
def highlight_signal(val):
    if val == "BUY":
        return "background-color: #00aa00; color: white"
    elif val == "SELL":
        return "background-color: #aa0000; color: white"
    return ""

st.dataframe(
    recent.style.applymap(highlight_signal, subset=["Signal"]),
    use_container_width=True
)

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
st.caption("💡 Tip: Set `execution.dry_run: false` in config.yaml only after you verify entries/exits + stop/TP behavior in dry-run mode.")
