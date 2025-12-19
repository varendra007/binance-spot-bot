#!/bin/bash
# Example workflow: Backtest optimization

set -e

echo "🔬 Backtest Optimization Workflow"
echo "=================================="
echo ""

# Activate virtual environment
source .venv/bin/activate

# Test 1: Baseline (current config)
echo "📊 Test 1: Baseline (5m, current config)"
python -m src.backtest --days 30 --save
echo ""

# Test 2: Try 15m interval
echo "📊 Test 2: 15m interval"
python -m src.backtest --days 30 --interval 15m --save
echo ""

# Test 3: Try 1h interval
echo "📊 Test 3: 1h interval"
python -m src.backtest --days 30 --interval 1h --save
echo ""

# Test 4: Different symbols
echo "📊 Test 4: BTC + ETH"
python -m src.backtest --days 30 --symbols BTCUSDT,ETHUSDT --save
echo ""

# Test 5: Longer period validation
echo "📊 Test 5: 90-day validation"
python -m src.backtest --days 90 --save
echo ""

echo "✅ All backtests complete!"
echo ""
echo "View results:"
echo "  streamlit run src/backtest_dashboard.py"
echo ""
echo "Results saved to: backtest_results/"
ls -lh backtest_results/summary_*.json | tail -5

