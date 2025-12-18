from __future__ import annotations
import os
import pandas as pd
import streamlit as st
import plotly.graph_objects as go

st.set_page_config(page_title="Binance Spot Bot Dashboard", layout="wide")

DATA_DIR = "data"

st.title("Binance Spot Bot — Live Dashboard (Testnet / CSV-driven)")

def latest_status():
    path = os.path.join(DATA_DIR, "status.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    if df.empty:
        return None
    return df

status_df = latest_status()
if status_df is None:
    st.info("No data yet. Start the bot first: `python -m src.main_testnet`")
    st.stop()

symbols = sorted(status_df["symbol"].unique())
sym = st.selectbox("Symbol", symbols, index=0)

# Auto refresh
refresh = st.slider("Refresh seconds", 1, 10, 3)
st.caption("Dashboard reads CSV files written by the bot. Keep bot + dashboard running in separate terminals.")
st.autorefresh = st.empty()

# Latest row
last_row = status_df[status_df["symbol"] == sym].tail(1).iloc[0]

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Position", str(last_row["pos_state"]))
c2.metric("Last Price", f"{last_row['last_price']:.2f}")
c3.metric("Equity (internal)", f"{last_row['equity']:.2f} USDT")
c4.metric("Entry", f"{last_row['entry']:.2f}" if pd.notna(last_row["entry"]) else "-")
c5.metric("Trades Today", int(last_row["trades_today"]))

st.divider()

# Load candles
interval = st.text_input("Interval (must match config.yaml)", value="15m")
candles_path = os.path.join(DATA_DIR, f"candles_{sym}_{interval}.csv")
if not os.path.exists(candles_path):
    st.warning(f"Missing: {candles_path}. Check your config interval.")
    st.stop()

cand = pd.read_csv(candles_path).tail(500)
cand["ts_close"] = pd.to_datetime(cand["ts_close"], unit="ms")

# Chart: price + EMAs + stop/tp markers
fig = go.Figure()
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["close"], name="Close"))
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["ema_fast"], name="EMA Fast"))
fig.add_trace(go.Scatter(x=cand["ts_close"], y=cand["ema_slow"], name="EMA Slow"))

# Stop/TP lines (latest)
if pd.notna(last_row["stop"]) and pd.notna(last_row["tp"]) and last_row["pos_state"] == "LONG":
    fig.add_hline(y=float(last_row["stop"]), line_dash="dash", annotation_text="STOP")
    fig.add_hline(y=float(last_row["tp"]), line_dash="dash", annotation_text="TAKE PROFIT")

fig.update_layout(height=520, margin=dict(l=10, r=10, t=30, b=10))
st.plotly_chart(fig, use_container_width=True)

st.subheader("Latest Candles / Signals")
st.dataframe(cand.tail(30), use_container_width=True)

# Trades
trades_path = os.path.join(DATA_DIR, "trades.csv")
if os.path.exists(trades_path):
    tdf = pd.read_csv(trades_path)
    tdf["ts"] = pd.to_datetime(tdf["ts"], unit="ms")
    st.subheader("Trades (all symbols)")
    st.dataframe(tdf.tail(100), use_container_width=True)

st.divider()
st.caption("Tip: set `execution.dry_run: false` only after you verify entries/exits + stop/TP behavior in dry-run.")
