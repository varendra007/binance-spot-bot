from __future__ import annotations
import os, asyncio, yaml, logging
from dotenv import load_dotenv

from .binance_rest import BinanceREST
from .binance_ws import BinanceWS
from .trader import Trader

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

async def main():
    load_dotenv()
    logger.info("Loading configuration from config.yaml")
    cfg = yaml.safe_load(open("config.yaml", "r", encoding="utf-8"))

    logger.info(f"Initializing Binance REST client (base: {cfg['rest_base']})")
    rest = BinanceREST(
        api_key=os.environ["BINANCE_API_KEY"],
        api_secret=os.environ["BINANCE_API_SECRET"],
        base_url=cfg["rest_base"],
        recv_window=cfg["execution"]["recv_window"],
    )

    logger.info("Testing API connection...")
    await rest.ping()
    logger.info("✓ API connection successful")
    
    logger.info("Syncing time with Binance servers...")
    await rest.sync_time()
    logger.info(f"✓ Time synced (offset: {rest._time_offset_ms}ms)")

    logger.info(f"Initializing trader (symbols: {cfg['symbols']}, interval: {cfg['interval']})")
    trader = Trader(rest, cfg)
    
    logger.info("Fetching exchange filters for symbols...")
    await trader.init_filters()
    logger.info("✓ Exchange filters loaded")

    # Backfill historical candles to seed indicators immediately
    logger.info("📥 Backfilling historical candles (200 per symbol)...")
    await trader.backfill_candles(limit=200)
    logger.info("✓ Candle backfill complete - indicators ready")

    logger.info(f"Connecting to WebSocket (base: {cfg['ws_base']})")
    ws = BinanceWS(cfg["ws_base"])

    async def on_closed(candle: dict):
        await trader.on_closed_candle(candle)

    # Display configuration summary
    port = cfg.get("portfolio", {})
    logger.info("=" * 80)
    logger.info(f"🤖 BOT STARTED - Mode: {'DRY RUN' if cfg['execution']['dry_run'] else 'LIVE TRADING'}")
    logger.info(f"Symbols: {', '.join(cfg['symbols'])} | Interval: {cfg['interval']}")
    logger.info(f"Starting bankroll: ${cfg['starting_bankroll_usdt']:.2f} USDT")
    logger.info(f"Current cash: ${trader.cash_usdt:.2f} USDT | Equity: ${trader._compute_equity():.2f} USDT")
    logger.info("-" * 40)
    logger.info("Risk Settings:")
    logger.info(f"  Risk per trade: {cfg['risk']['risk_pct_per_trade']*100:.2f}%")
    logger.info(f"  Daily loss limit: {cfg['risk']['daily_loss_limit_pct']*100:.2f}%")
    logger.info(f"  Max trades/day: {cfg['risk']['max_trades_per_day']}")
    logger.info("-" * 40)
    logger.info("Portfolio Allocation:")
    logger.info(f"  Cash reserve: {port.get('reserve_cash_pct', 0.15)*100:.0f}%")
    logger.info(f"  Max total exposure: {port.get('max_total_exposure_pct', 0.80)*100:.0f}%")
    logger.info(f"  Max per symbol: {port.get('per_symbol_exposure_pct', 0.40)*100:.0f}%")
    logger.info(f"  Max order notional: ${port.get('max_order_notional_usdt', 'unlimited')}")
    logger.info(f"  Max open positions: {port.get('max_open_positions', len(cfg['symbols']))}")
    logger.info("=" * 80)
    
    # Show any restored positions
    for sym in cfg["symbols"]:
        p = trader.pos[sym]
        if p["state"] == "LONG":
            logger.info(f"📈 Active position: {sym} LONG qty={p['qty']:.6f} entry=${p['entry']:.2f}")
    
    logger.info("🔄 Listening for closed candles...")
    
    await ws.listen_closed_klines(cfg["symbols"], cfg["interval"], on_closed)

if __name__ == "__main__":
    asyncio.run(main())
