from __future__ import annotations
import time, hmac, hashlib, urllib.parse, logging
import httpx

logger = logging.getLogger(__name__)

class BinanceREST:
    def __init__(self, api_key: str, api_secret: str, base_url: str, recv_window: int = 5000):
        self.api_key = api_key
        self.api_secret = api_secret.encode("utf-8")
        self.base_url = base_url.rstrip("/")
        self.recv_window = recv_window
        self._time_offset_ms = 0
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=10.0)

    async def close(self):
        await self._client.aclose()

    async def _public(self, method: str, path: str, params: dict | None = None):
        r = await self._client.request(method, path, params=params)
        r.raise_for_status()
        return r.json()

    def _sign(self, params: dict) -> str:
        qs = urllib.parse.urlencode(params, doseq=True)
        return hmac.new(self.api_secret, qs.encode("utf-8"), hashlib.sha256).hexdigest()

    async def _signed(self, method: str, path: str, params: dict | None = None):
        params = dict(params or {})
        params["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
        params["recvWindow"] = self.recv_window
        params["signature"] = self._sign(params)

        headers = {"X-MBX-APIKEY": self.api_key}
        logger.debug(f"API Request: {method} {path}")
        r = await self._client.request(method, path, params=params, headers=headers)

        # -1021 timestamp drift => sync and retry once
        if r.status_code >= 400:
            try:
                j = r.json()
                if isinstance(j, dict) and j.get("code") == -1021:
                    logger.warning("Timestamp out of sync, resyncing with server...")
                    await self.sync_time()
                    params["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
                    sig_params = {k: v for k, v in params.items() if k != "signature"}
                    params["signature"] = self._sign(sig_params)
                    r = await self._client.request(method, path, params=params, headers=headers)
                    logger.info("✓ Request retried successfully after time sync")
            except Exception as e:
                logger.error(f"Error handling timestamp drift: {e}")

        r.raise_for_status()
        return r.json()

    async def sync_time(self):
        srv = await self._public("GET", "/api/v3/time")
        server_time = int(srv["serverTime"])
        local_time = int(time.time() * 1000)
        self._time_offset_ms = server_time - local_time

    async def ping(self):
        return await self._public("GET", "/api/v3/ping")

    async def exchange_info(self, symbol: str | None = None):
        params = {"symbol": symbol} if symbol else None
        return await self._public("GET", "/api/v3/exchangeInfo", params=params)

    async def create_order(self, **params):
        return await self._signed("POST", "/api/v3/order", params=params)

    async def order_test(self, **params):
        return await self._signed("POST", "/api/v3/order/test", params=params)
