from __future__ import annotations
import asyncio, json, websockets, logging

logger = logging.getLogger(__name__)

class BinanceWS:
    def __init__(self, ws_base: str):
        self.ws_base = ws_base.rstrip("/")

    def combined_url(self, streams: list[str]) -> str:
        return f"{self.ws_base}/stream?streams={'/'.join(streams)}"

    async def listen_closed_klines(self, symbols: list[str], interval: str, on_closed):
        streams = [f"{s.lower()}@kline_{interval}" for s in symbols]
        url = self.combined_url(streams)
        logger.info(f"WebSocket connecting to: {url}")

        backoff = 1
        reconnect_count = 0
        while True:
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=60) as ws:
                    if reconnect_count > 0:
                        logger.info(f"✓ WebSocket reconnected successfully (attempt #{reconnect_count})")
                    else:
                        logger.info("✓ WebSocket connected successfully")
                    
                    backoff = 1
                    reconnect_count = 0
                    
                    async for msg in ws:
                        payload = json.loads(msg)
                        data = payload.get("data", payload)
                        if data.get("e") != "kline":
                            continue
                        k = data["k"]
                        if not k.get("x"):  # only closed candles
                            continue

                        candle = {
                            "symbol": k["s"],
                            "open_time": int(k["t"]),
                            "close_time": int(k["T"]),
                            "open": float(k["o"]),
                            "high": float(k["h"]),
                            "low": float(k["l"]),
                            "close": float(k["c"]),
                            "volume": float(k["v"]),
                        }
                        logger.info(f"📊 Closed candle received: {candle['symbol']} @ {candle['close']:.2f}")
                        await on_closed(candle)
            except Exception as e:
                reconnect_count += 1
                logger.warning(f"WebSocket disconnected: {e}. Reconnecting in {backoff}s... (attempt #{reconnect_count})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
