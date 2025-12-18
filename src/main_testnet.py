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

    logger.info(f"Connecting to WebSocket (base: {cfg['ws_base']})")
    ws = BinanceWS(cfg["ws_base"])

    async def on_closed(candle: dict):
        await trader.on_closed_candle(candle)

    logger.info("=" * 80)
    logger.info(f"🤖 BOT STARTED - Mode: {'DRY RUN' if cfg['execution']['dry_run'] else 'LIVE TRADING'}")
    logger.info(f"Symbols: {', '.join(cfg['symbols'])} | Interval: {cfg['interval']}")
    logger.info(f"Starting bankroll: ${cfg['starting_bankroll_usdt']:.2f} USDT")
    logger.info(f"Risk per trade: {cfg['risk']['risk_pct_per_trade']*100:.2f}%")
    logger.info("=" * 80)
    logger.info("Waiting for closed candles...")
    
    await ws.listen_closed_klines(cfg["symbols"], cfg["interval"], on_closed)

if __name__ == "__main__":
    asyncio.run(main())
