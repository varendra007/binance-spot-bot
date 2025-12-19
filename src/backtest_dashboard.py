#!/usr/bin/env python3
"""
Backtest Results Viewer
=======================

Streamlit dashboard for visualizing backtest results.
Separate from live trading dashboard.

Usage:
    streamlit run src/backtest_dashboard.py
"""

import os
import json
import glob
import pandas as pd
import numpy as np
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime

st.set_page_config(
    page_title="Backtest Results Viewer",
    page_icon="📈",
    layout="wide"
)

# ============================================================================
# CONFIGURATION & DATA LOADING
# ============================================================================

BACKTEST_DIR = "backtest_results"

def load_all_backtests():
    """Load all backtest summary files."""
    if not os.path.exists(BACKTEST_DIR):
        return []
    
    summaries = []
    
    # Load standard backtest summaries
    for file in glob.glob(os.path.join(BACKTEST_DIR, "summary_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                # Extract timestamp from filename
                basename = os.path.basename(file)
                timestamp = basename.replace("summary_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = data.get("version", "v1")
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Load grid trading results
    for file in glob.glob(os.path.join(BACKTEST_DIR, "grid_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                basename = os.path.basename(file)
                timestamp = basename.replace("grid_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = "grid"
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Load aggressive backtest results
    for file in glob.glob(os.path.join(BACKTEST_DIR, "aggressive_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                basename = os.path.basename(file)
                timestamp = basename.replace("aggressive_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = "aggressive"
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Load scalping results
    for file in glob.glob(os.path.join(BACKTEST_DIR, "scalp_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                basename = os.path.basename(file)
                timestamp = basename.replace("scalp_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = "scalp"
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Load mean reversion results
    for file in glob.glob(os.path.join(BACKTEST_DIR, "mr_summary_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                basename = os.path.basename(file)
                timestamp = basename.replace("mr_summary_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = "mean_reversion"
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Load hybrid results
    for file in glob.glob(os.path.join(BACKTEST_DIR, "hybrid_summary_*.json")):
        try:
            with open(file, "r") as f:
                data = json.load(f)
                basename = os.path.basename(file)
                timestamp = basename.replace("hybrid_summary_", "").replace(".json", "")
                data["timestamp"] = timestamp
                data["file"] = file
                data["strategy_type"] = "hybrid"
                summaries.append(data)
        except Exception as e:
            st.warning(f"Failed to load {file}: {e}")
    
    # Sort by timestamp (newest first)
    summaries.sort(key=lambda x: x["timestamp"], reverse=True)
    return summaries

def load_backtest_details(timestamp: str, strategy_type: str = "standard"):
    """Load trades and equity curve for a specific backtest."""
    # Try different file patterns based on strategy type
    trades_patterns = [
        f"trades_{timestamp}.csv",
        f"trades_v2_{timestamp}.csv",
        f"trades_v3_{timestamp}.csv",
        f"mr_trades_{timestamp}.csv",
        f"hybrid_trades_{timestamp}.csv",
        f"aggressive_trades_{timestamp}.csv",
        f"scalp_trades_{timestamp}.csv",
        f"trades_grid_{timestamp}.csv",  # Grid trading trades
    ]
    
    equity_patterns = [
        f"equity_{timestamp}.csv",
        f"equity_v2_{timestamp}.csv",
        f"equity_v3_{timestamp}.csv",
        f"mr_equity_{timestamp}.csv",
        f"hybrid_equity_{timestamp}.csv",
        f"equity_grid_{timestamp}.csv",  # Grid trading equity
        # Aggressive/scalp don't have separate equity files
    ]
    
    trades = None
    equity = None
    
    # Try to load trades
    for pattern in trades_patterns:
        trades_file = os.path.join(BACKTEST_DIR, pattern)
        if os.path.exists(trades_file):
            try:
                trades = pd.read_csv(trades_file)
                trades["entry_time"] = pd.to_datetime(trades["entry_time"])
                if "exit_time" in trades.columns:
                    trades["exit_time"] = pd.to_datetime(trades["exit_time"])
                
                # Handle different column names
                if "pnl_net" not in trades.columns and "pnl" in trades.columns:
                    trades["pnl"] = trades["pnl"]  # Already exists
                elif "pnl_net" in trades.columns and "pnl" not in trades.columns:
                    trades["pnl"] = trades["pnl_net"]
                
                break
            except Exception as e:
                print(f"Error loading {trades_file}: {e}")
                continue
    
    # Try to load equity
    for pattern in equity_patterns:
        equity_file = os.path.join(BACKTEST_DIR, pattern)
        if os.path.exists(equity_file):
            try:
                equity = pd.read_csv(equity_file)
                equity["timestamp"] = pd.to_datetime(equity["timestamp"])
                break
            except Exception as e:
                print(f"Error loading {equity_file}: {e}")
                continue
    
    return trades, equity

def format_timestamp(ts_str: str) -> str:
    """Format timestamp string for display."""
    try:
        dt = datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except:
        return ts_str

# ============================================================================
# HEADER
# ============================================================================

st.title("📈 Backtest Results Viewer")
st.caption("Analyze historical backtest performance — independent from live trading")

st.divider()

# ============================================================================
# LOAD BACKTESTS
# ============================================================================

backtests = load_all_backtests()

if not backtests:
    st.warning(f"""
    ⚠️ No backtest results found in `{BACKTEST_DIR}/`
    
    Run a backtest first:
    ```bash
    python -m src.backtest --days 30 --save
    ```
    """)
    st.stop()

st.success(f"✅ Found {len(backtests)} backtest run(s)")

# ============================================================================
# BACKTEST SELECTOR
# ============================================================================

st.header("📂 Select Backtest Run")

# Create selection options
options = []
for bt in backtests:
    strategy_type = bt.get("strategy_type", "standard")
    strategy_label = {
        "grid": "🔲 GRID",
        "aggressive": "⚡ AGGRESSIVE",
        "scalp": "⚡ SCALP",
        "mean_reversion": "↔️ MEAN_REV",
        "hybrid": "🔀 HYBRID",
        "v2": "TF_V2",
        "v3": "TF_V3",
        "v1": "STANDARD"
    }.get(strategy_type, strategy_type.upper())
    
    symbol = bt.get('symbol', bt.get('symbols', 'N/A'))
    interval = bt.get('interval', 'N/A')
    period = bt.get('period', 'N/A')
    
    label = f"{strategy_label} | {format_timestamp(bt['timestamp'])} | {symbol} | {interval}"
    if period != 'N/A':
        label += f" | {period}"
    options.append(label)

selected_idx = st.selectbox(
    "Backtest Run",
    range(len(options)),
    format_func=lambda i: options[i],
    index=0
)

selected_bt = backtests[selected_idx]
timestamp = selected_bt["timestamp"]

st.divider()

# ============================================================================
# SUMMARY METRICS
# ============================================================================

st.header("📊 Performance Summary")

col1, col2, col3, col4, col5 = st.columns(5)

# Handle different result formats
starting = selected_bt.get("starting_equity", selected_bt.get("starting", 200))
ending = selected_bt.get("ending_equity", selected_bt.get("ending", starting))
pnl = ending - starting
pnl_emoji = "🟢" if pnl >= 0 else "🔴"

return_pct = selected_bt.get("total_return_pct", selected_bt.get("return_pct", 0))
col1.metric(
    "Total Return",
    f"{return_pct:.2f}%",
    delta=f"${pnl:+.2f}",
    delta_color="normal"
)

# Monthly estimate for short backtests
monthly_est = selected_bt.get("monthly_est_pct", selected_bt.get("monthly_est"))
if monthly_est:
    col1.caption(f"Monthly Est: {monthly_est:+.1f}%")

max_dd = selected_bt.get("max_drawdown_pct", selected_bt.get("max_dd", 0))
col2.metric(
    "Max Drawdown",
    f"{max_dd:.2f}%"
)

win_rate = selected_bt.get("win_rate", 0)
col3.metric(
    "Win Rate",
    f"{win_rate:.1f}%"
)

profit_factor = selected_bt.get('profit_factor', 0)
pf_display = f"{profit_factor:.2f}" if profit_factor not in ['inf', float('inf')] else "∞"
col4.metric(
    "Profit Factor",
    pf_display
)

sharpe = selected_bt.get('sharpe_ratio', 0)
col5.metric(
    "Sharpe Ratio",
    f"{sharpe:.2f}" if sharpe else "N/A"
)

# Additional info - handle different formats
strategy_type = selected_bt.get("strategy_type", "standard")
symbol = selected_bt.get('symbol', selected_bt.get('symbols', 'N/A'))
interval = selected_bt.get('interval', 'N/A')
period = selected_bt.get('period', 'N/A')
total_candles = selected_bt.get('total_candles', 'N/A')
total_trades = selected_bt.get('total_trades', 0)

info_lines = [
    f"**🎯 Strategy:** {strategy_type.upper().replace('_', ' ')}",
    f"**🪙 Symbols:** {symbol}",
    f"**⏱️  Interval:** {interval}",
]

if period != 'N/A':
    info_lines.append(f"**📅 Period:** {period}")
if total_candles != 'N/A':
    info_lines.append(f"**📈 Candles:** {total_candles:,}")
    
info_lines.append(f"**🔄 Trades:** {total_trades}")
info_lines.append(f"**💰 Start:** ${starting:.2f} → **End:** ${ending:.2f}")

# Strategy-specific info
if strategy_type == "grid":
    grid_trades = selected_bt.get('grid_trades', 0)
    close_trades = selected_bt.get('close_trades', 0)
    if grid_trades:
        info_lines.append(f"**🔲 Grid Cycles:** {grid_trades}")
    if close_trades:
        info_lines.append(f"**📦 Final Close:** {close_trades} positions")

if strategy_type in ["aggressive", "scalp"]:
    by_type = selected_bt.get('by_type', selected_bt.get('by_entry_type', {}))
    if by_type:
        info_lines.append(f"**📊 Entry Types:** {len(by_type)}")

if strategy_type in ["hybrid", "mean_reversion"]:
    mr_trades = selected_bt.get('mr_trades', 0)
    tf_trades = selected_bt.get('tf_trades', 0)
    if mr_trades:
        info_lines.append(f"**↔️ Mean Reversion:** {mr_trades} trades")
    if tf_trades:
        info_lines.append(f"**📈 Trend Following:** {tf_trades} trades")

st.markdown("  \n".join(info_lines))

st.divider()

# ============================================================================
# LOAD DETAILED DATA
# ============================================================================

strategy_type = selected_bt.get("strategy_type", "standard")
trades_df, equity_df = load_backtest_details(timestamp, strategy_type)

# ============================================================================
# EQUITY CURVE
# ============================================================================

st.header("📉 Equity Curve")

if equity_df is not None and not equity_df.empty:
    fig_equity = go.Figure()
    
    # Equity line
    fig_equity.add_trace(go.Scatter(
        x=equity_df["timestamp"],
        y=equity_df["equity"],
        name="Equity",
        line=dict(color="#00d4aa", width=2),
        fill="tozeroy",
        fillcolor="rgba(0, 212, 170, 0.1)"
    ))
    
    # Starting equity reference
    fig_equity.add_hline(
        y=starting,
        line_dash="dash",
        line_color="gray",
        annotation_text=f"Start: ${starting:.2f}"
    )
    
    # Calculate and show drawdown periods
    equity_df["peak"] = equity_df["equity"].cummax()
    equity_df["drawdown"] = (equity_df["equity"] - equity_df["peak"]) / equity_df["peak"] * 100
    
    # Mark entry/exit points from trades
    if trades_df is not None and not trades_df.empty:
        # Entry points
        if "entry_time" in trades_df.columns:
            fig_equity.add_trace(go.Scatter(
                x=trades_df["entry_time"],
                y=[starting] * len(trades_df),  # Placeholder, will need to map to actual equity
                mode="markers",
                marker=dict(symbol="triangle-up", size=8, color="green"),
                name="Entries",
                hovertext=[f"{row['symbol']} Entry<br>${row['entry_price']:.4f}<br>{row.get('entry_type', 'N/A')}" 
                          for _, row in trades_df.iterrows()],
                hoverinfo="text"
            ))
        
        # Exit points
        if "exit_time" in trades_df.columns:
            pnl_col = "pnl" if "pnl" in trades_df.columns else "pnl_net"
            exit_colors = ["red" if pnl < 0 else "lightgreen" for pnl in trades_df[pnl_col]]
            fig_equity.add_trace(go.Scatter(
                x=trades_df["exit_time"],
                y=[starting] * len(trades_df),
                mode="markers",
                marker=dict(symbol="triangle-down", size=8, color=exit_colors),
                name="Exits",
                hovertext=[f"{row['symbol']} Exit<br>${row['exit_price']:.4f}<br>{row.get('reason', 'N/A')}<br>PnL: ${row[pnl_col]:+.2f}" 
                          for _, row in trades_df.iterrows()],
                hoverinfo="text"
            ))
    
    fig_equity.update_layout(
        height=400,
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        yaxis_title="Equity (USDT)",
        xaxis_title="Time",
        hovermode="x unified"
    )
    
    st.plotly_chart(fig_equity, use_container_width=True)
    
    # Drawdown chart
    st.subheader("📉 Drawdown")
    fig_dd = go.Figure()
    
    fig_dd.add_trace(go.Scatter(
        x=equity_df["timestamp"],
        y=equity_df["drawdown"],
        name="Drawdown %",
        line=dict(color="#ff6b6b", width=2),
        fill="tozeroy",
        fillcolor="rgba(255, 107, 107, 0.2)"
    ))
    
    fig_dd.update_layout(
        height=250,
        margin=dict(l=10, r=10, t=30, b=10),
        yaxis_title="Drawdown %",
        xaxis_title="Time",
        hovermode="x unified"
    )
    
    st.plotly_chart(fig_dd, use_container_width=True)
    
else:
    st.info("Equity curve data not available")

st.divider()

# ============================================================================
# TRADES ANALYSIS
# ============================================================================

if trades_df is not None and not trades_df.empty:
    st.header("📊 Trade Analysis")
    
    # Trade distribution
    col1, col2 = st.columns(2)
    
    # Determine PnL column
    pnl_col = "pnl" if "pnl" in trades_df.columns else "pnl_net" if "pnl_net" in trades_df.columns else None
    
    if pnl_col:
        with col1:
            st.subheader("PnL Distribution")
            
            fig_dist = go.Figure()
            
            # Histogram of PnL
            fig_dist.add_trace(go.Histogram(
                x=trades_df[pnl_col],
                nbinsx=20,
                marker_color=["red" if x < 0 else "green" for x in trades_df[pnl_col]],
                name="Trade PnL"
            ))
            
            fig_dist.update_layout(
                height=300,
                margin=dict(l=10, r=10, t=30, b=10),
                xaxis_title="PnL (USDT)",
                yaxis_title="Frequency",
                showlegend=False
            )
            
            st.plotly_chart(fig_dist, use_container_width=True)
        
        with col2:
            st.subheader("Win/Loss Breakdown")
            
            winners = trades_df[trades_df[pnl_col] > 0]
            losers = trades_df[trades_df[pnl_col] <= 0]
            
            fig_pie = go.Figure(data=[go.Pie(
                labels=["Winners", "Losers"],
                values=[len(winners), len(losers)],
                marker=dict(colors=["#00d4aa", "#ff6b6b"]),
                hole=0.4
            )])
            
            fig_pie.update_layout(
                height=300,
                margin=dict(l=10, r=10, t=30, b=10),
                showlegend=True
            )
            
            st.plotly_chart(fig_pie, use_container_width=True)
    else:
        st.info("PnL data not available in this backtest format")
    
    # Exit reason breakdown
    if "reason" in trades_df.columns:
        st.subheader("🚪 Exit Reasons")
        
        exit_counts = trades_df["reason"].value_counts()
        
        fig_exits = go.Figure(data=[go.Bar(
            x=exit_counts.index,
            y=exit_counts.values,
            marker_color=["green" if "TARGET" in str(reason) or "PROFIT" in str(reason) else "orange" if "CROSS" in str(reason) else "red" 
                          for reason in exit_counts.index]
        )])
        
        fig_exits.update_layout(
            height=300,
            margin=dict(l=10, r=10, t=30, b=10),
            xaxis_title="Exit Reason",
            yaxis_title="Count",
            showlegend=False
        )
        
        st.plotly_chart(fig_exits, use_container_width=True)
    
    # Entry type breakdown
    if "entry_type" in trades_df.columns and pnl_col:
        st.subheader("🎯 Entry Types")
        
        entry_counts = trades_df["entry_type"].value_counts()
        
        col1, col2 = st.columns(2)
        
        with col1:
            fig_entry = go.Figure(data=[go.Pie(
                labels=entry_counts.index,
                values=entry_counts.values,
                marker=dict(colors=["#4ecdc4", "#ffd93d", "#ff6b6b", "#00d4aa"])
            )])
            
            fig_entry.update_layout(
                height=300,
                margin=dict(l=10, r=10, t=30, b=10),
                showlegend=True
            )
            
            st.plotly_chart(fig_entry, use_container_width=True)
        
        with col2:
            # Per-entry-type performance
            entry_perf = trades_df.groupby("entry_type")[pnl_col].agg(["sum", "mean", "count"])
            
            st.markdown("**Entry Type Performance**")
            for entry_type in entry_perf.index:
                total_pnl = entry_perf.loc[entry_type, "sum"]
                avg_pnl = entry_perf.loc[entry_type, "mean"]
                count = int(entry_perf.loc[entry_type, "count"])
                
                st.markdown(f"""
                **{entry_type}**  
                - Total PnL: ${total_pnl:+.2f}  
                - Avg PnL: ${avg_pnl:+.2f}  
                - Count: {count}
                """)
    
    # Symbol performance
    if pnl_col and "symbol" in trades_df.columns and len(trades_df["symbol"].unique()) > 1:
        st.subheader("🪙 Per-Symbol Performance")
        
        agg_dict = {pnl_col: ["sum", "mean", "count"]}
        if "pnl_pct" in trades_df.columns:
            agg_dict["pnl_pct"] = "mean"
        
        symbol_perf = trades_df.groupby("symbol").agg(agg_dict).round(2)
        
        fig_symbols = go.Figure(data=[go.Bar(
            x=symbol_perf.index,
            y=symbol_perf[(pnl_col, "sum")],
            marker_color=[("#00d4aa" if x > 0 else "#ff6b6b") for x in symbol_perf[(pnl_col, "sum")]],
            text=[f"${x:+.2f}" for x in symbol_perf[(pnl_col, "sum")]],
            textposition="auto"
        )])
        
        fig_symbols.update_layout(
            height=300,
            margin=dict(l=10, r=10, t=30, b=10),
            xaxis_title="Symbol",
            yaxis_title="Total PnL (USDT)",
            showlegend=False
        )
        
        st.plotly_chart(fig_symbols, use_container_width=True)
    
    st.divider()
    
    # ========================================================================
    # TRADE TABLE
    # ========================================================================
    
    st.header("📜 Trade History")
    
    # Filters - only show if columns exist
    filter_cols = st.columns(3)
    
    filter_symbol = None
    filter_reason = None
    filter_entry = None
    
    col_idx = 0
    
    if "symbol" in trades_df.columns:
        with filter_cols[col_idx]:
            filter_symbol = st.multiselect(
                "Symbol",
                options=trades_df["symbol"].unique(),
                default=trades_df["symbol"].unique()
            )
            col_idx += 1
    
    if "reason" in trades_df.columns:
        with filter_cols[min(col_idx, 2)]:
            filter_reason = st.multiselect(
                "Exit Reason",
                options=trades_df["reason"].unique(),
                default=trades_df["reason"].unique()
            )
            col_idx += 1
    
    if "entry_type" in trades_df.columns:
        with filter_cols[min(col_idx, 2)]:
            filter_entry = st.multiselect(
                "Entry Type",
                options=trades_df["entry_type"].unique(),
                default=trades_df["entry_type"].unique()
            )
    
    # Apply filters
    filtered_trades = trades_df.copy()
    if filter_symbol is not None and "symbol" in filtered_trades.columns:
        filtered_trades = filtered_trades[filtered_trades["symbol"].isin(filter_symbol)]
    if filter_reason is not None and "reason" in filtered_trades.columns:
        filtered_trades = filtered_trades[filtered_trades["reason"].isin(filter_reason)]
    if filter_entry is not None and "entry_type" in filtered_trades.columns:
        filtered_trades = filtered_trades[filtered_trades["entry_type"].isin(filter_entry)]
    
    # Sort options - build based on available columns
    sort_options = []
    if "exit_time" in filtered_trades.columns:
        sort_options.extend(["Exit Time (newest)", "Exit Time (oldest)"])
    if "pnl" in filtered_trades.columns or "pnl_net" in filtered_trades.columns:
        sort_options.extend(["PnL (highest)", "PnL (lowest)"])
    if "pnl_pct" in filtered_trades.columns:
        sort_options.extend(["PnL % (highest)", "PnL % (lowest)"])
    
    if not sort_options:
        sort_options = ["Default"]
    
    sort_by = st.selectbox("Sort by", sort_options)
    
    pnl_sort_col = "pnl" if "pnl" in filtered_trades.columns else "pnl_net" if "pnl_net" in filtered_trades.columns else None
    
    if sort_by == "Exit Time (newest)" and "exit_time" in filtered_trades.columns:
        filtered_trades = filtered_trades.sort_values("exit_time", ascending=False)
    elif sort_by == "Exit Time (oldest)" and "exit_time" in filtered_trades.columns:
        filtered_trades = filtered_trades.sort_values("exit_time", ascending=True)
    elif sort_by == "PnL (highest)" and pnl_sort_col:
        filtered_trades = filtered_trades.sort_values(pnl_sort_col, ascending=False)
    elif sort_by == "PnL (lowest)" and pnl_sort_col:
        filtered_trades = filtered_trades.sort_values(pnl_sort_col, ascending=True)
    elif sort_by == "PnL % (highest)" and "pnl_pct" in filtered_trades.columns:
        filtered_trades = filtered_trades.sort_values("pnl_pct", ascending=False)
    elif sort_by == "PnL % (lowest)" and "pnl_pct" in filtered_trades.columns:
        filtered_trades = filtered_trades.sort_values("pnl_pct", ascending=True)
    
    # Display table - handle different column sets
    display_cols = []
    for col in ["symbol", "side", "entry_time", "exit_time", "entry_price", "exit_price", 
                "qty", "pnl", "pnl_net", "pnl_pct", "reason", "entry_type", "confidence"]:
        if col in filtered_trades.columns:
            display_cols.append(col)
    
    # Ensure we have pnl in display
    if "pnl" not in display_cols and "pnl_net" in display_cols:
        filtered_trades["pnl"] = filtered_trades["pnl_net"]
        display_cols.append("pnl")
    
    display_df = filtered_trades[display_cols].copy()
    
    # Create column mapping based on what columns we have
    col_rename = {}
    if "symbol" in display_cols:
        col_rename["symbol"] = "Symbol"
    if "side" in display_cols:
        col_rename["side"] = "Side"
    if "entry_time" in display_cols:
        col_rename["entry_time"] = "Entry Time"
    if "exit_time" in display_cols:
        col_rename["exit_time"] = "Exit Time"
    if "entry_price" in display_cols:
        col_rename["entry_price"] = "Entry $"
    if "exit_price" in display_cols:
        col_rename["exit_price"] = "Exit $"
    if "qty" in display_cols:
        col_rename["qty"] = "Qty"
    if "pnl" in display_cols:
        col_rename["pnl"] = "PnL"
    if "pnl_net" in display_cols:
        col_rename["pnl_net"] = "PnL Net"
    if "pnl_pct" in display_cols:
        col_rename["pnl_pct"] = "PnL %"
    if "reason" in display_cols:
        col_rename["reason"] = "Exit Reason"
    if "entry_type" in display_cols:
        col_rename["entry_type"] = "Entry Type"
    if "confidence" in display_cols:
        col_rename["confidence"] = "Confidence"
    
    display_df = display_df.rename(columns=col_rename)
    
    # Styling functions
    def highlight_pnl(val):
        if pd.isna(val):
            return ""
        if val > 0:
            return "color: #00ff00"
        elif val < 0:
            return "color: #ff0000"
        return ""
    
    def highlight_reason(val):
        if val == "TAKE_PROFIT" or val == "TARGET":
            return "background-color: #004400"
        elif val == "STOP":
            return "background-color: #440000"
        else:
            return "background-color: #444400"
    
    # Apply styling only to columns that exist
    styled_df = display_df.style
    
    # PnL highlighting
    pnl_cols = [c for c in ["PnL", "PnL Net", "PnL %"] if c in display_df.columns]
    if pnl_cols:
        styled_df = styled_df.applymap(highlight_pnl, subset=pnl_cols)
    
    # Reason highlighting
    if "Exit Reason" in display_df.columns:
        styled_df = styled_df.applymap(highlight_reason, subset=["Exit Reason"])
    
    # Formatting
    format_dict = {}
    if "Entry $" in display_df.columns:
        format_dict["Entry $"] = "${:.4f}"
    if "Exit $" in display_df.columns:
        format_dict["Exit $"] = "${:.4f}"
    if "Qty" in display_df.columns:
        format_dict["Qty"] = "{:.6f}"
    if "PnL" in display_df.columns:
        format_dict["PnL"] = "${:+.2f}"
    if "PnL Net" in display_df.columns:
        format_dict["PnL Net"] = "${:+.2f}"
    if "PnL %" in display_df.columns:
        format_dict["PnL %"] = "{:+.2f}%"
    
    if format_dict:
        styled_df = styled_df.format(format_dict)
    
    st.dataframe(styled_df, use_container_width=True, height=400)
    
    # Download trades
    csv = display_df.to_csv(index=False)
    st.download_button(
        label="📥 Download Trades CSV",
        data=csv,
        file_name=f"trades_{timestamp}.csv",
        mime="text/csv"
    )

else:
    st.warning("No trade data available for this backtest")

st.divider()

# ============================================================================
# COMPARISON (if multiple backtests)
# ============================================================================

if len(backtests) > 1:
    st.header("📊 Compare Backtests")
    
    # Create comparison DataFrame
    compare_data = []
    for bt in backtests[:10]:  # Limit to 10 most recent
        # Handle different field names
        symbol = bt.get("symbol", bt.get("symbols", "N/A"))
        interval = bt.get("interval", "N/A")
        period = bt.get("period", "N/A")
        total_trades = bt.get("total_trades", 0)
        return_pct = bt.get("total_return_pct", bt.get("return_pct", 0))
        max_dd = bt.get("max_drawdown_pct", bt.get("max_dd", 0))
        win_rate = bt.get("win_rate", 0)
        pf = bt.get("profit_factor", 0)
        sharpe = bt.get("sharpe_ratio", 0)
        
        compare_data.append({
            "Run": format_timestamp(bt["timestamp"]),
            "Strategy": bt.get("strategy_type", "standard").upper(),
            "Symbol": symbol,
            "Interval": interval,
            "Period": period,
            "Trades": total_trades,
            "Return %": return_pct,
            "Max DD %": max_dd,
            "Win Rate %": win_rate,
            "Profit Factor": pf if pf not in ['inf', float('inf')] else 999,
            "Sharpe": sharpe if sharpe else 0
        })
    
    compare_df = pd.DataFrame(compare_data)
    
    # Show table
    st.dataframe(compare_df, use_container_width=True)
    
    # Plot comparison
    fig_compare = make_subplots(
        rows=2, cols=2,
        subplot_titles=("Return %", "Max Drawdown %", "Win Rate %", "Profit Factor"),
        vertical_spacing=0.15
    )
    
    fig_compare.add_trace(
        go.Bar(x=compare_df["Run"], y=compare_df["Return %"], name="Return %", 
               marker_color=[("#00d4aa" if x > 0 else "#ff6b6b") for x in compare_df["Return %"]]),
        row=1, col=1
    )
    
    fig_compare.add_trace(
        go.Bar(x=compare_df["Run"], y=compare_df["Max DD %"], name="Max DD %", marker_color="#ff6b6b"),
        row=1, col=2
    )
    
    fig_compare.add_trace(
        go.Bar(x=compare_df["Run"], y=compare_df["Win Rate %"], name="Win Rate %", marker_color="#4ecdc4"),
        row=2, col=1
    )
    
    fig_compare.add_trace(
        go.Bar(x=compare_df["Run"], y=compare_df["Profit Factor"], name="Profit Factor", marker_color="#ffd93d"),
        row=2, col=2
    )
    
    fig_compare.update_xaxes(tickangle=-45)
    fig_compare.update_layout(
        height=600,
        showlegend=False,
        margin=dict(l=10, r=10, t=50, b=10)
    )
    
    st.plotly_chart(fig_compare, use_container_width=True)

st.divider()

# ============================================================================
# FOOTER
# ============================================================================

st.caption(f"""
💡 **Tips:**  
- Run longer backtests (90+ days) for statistical significance  
- Compare different intervals (5m vs 15m) to find optimal timeframe  
- Adjust strategy parameters in `config.yaml` and re-run backtest  
- Look for consistent profit factor > 1.5 and Sharpe > 1.0
""")

# Auto-refresh option
auto_refresh = st.checkbox("Auto-refresh (check for new backtests)")
if auto_refresh:
    st.rerun()

