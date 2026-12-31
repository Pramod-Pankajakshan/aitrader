"""
binance_client.py — Binance.US HTTP client
==========================================
Single responsibility: make authenticated GET requests to Binance.US.

Features:
  - httpx sync client (keep-alive connection pool)
  - pybreaker circuit breaker  → opens after CB_FAIL_MAX consecutive errors
  - tenacity retry             → 3 attempts with exponential back-off on
                                 transient network errors (not 4xx)
  - HMAC-SHA256 signing for endpoints that need it (price/klines don't)
  - Never logs the API key
"""

import hashlib
import hmac
import logging
import time
import urllib.parse

import httpx
import pybreaker
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import Config

logger = logging.getLogger(__name__)


class BinanceAPIError(Exception):
    """Non-retriable Binance error (4xx, bad symbol, etc.)."""

    def __init__(self, status: int, body: str):
        self.status = status
        super().__init__(f"Binance HTTP {status}: {body[:300]}")


class BinanceCircuitOpenError(Exception):
    """Raised when the circuit breaker is open."""


class BinanceClient:
    """
    Thread-safe Binance.US HTTP client with circuit breaker + retry.

    Usage:
        client = BinanceClient(config)
        ticker = client.get_ticker_24hr("BTCUSDT")
        klines = client.get_klines("BTCUSDT", interval="1h", limit=50)
        client.close()
    """

    def __init__(self, config: Config):
        self._base_url = config.binance_base_url.rstrip("/")
        self._api_key  = config.binance_api_key
        self._timeout  = config.request_timeout

        self._breaker = pybreaker.CircuitBreaker(
            fail_max=config.cb_fail_max,
            reset_timeout=config.cb_reset_timeout,
            name="binance_llm_cb",
            listeners=[_CBListener()],
        )

        self._http = httpx.Client(
            base_url=self._base_url,
            headers={
                "X-MBX-APIKEY": self._api_key,
                "User-Agent": "LLM-MCP/1.0",
            },
            timeout=self._timeout,
        )

    # ── Public API ─────────────────────────────────────────────────────────────

    def get_ticker_24hr(self, symbol: str) -> dict:
        """GET /api/v3/ticker/24hr — 24h price statistics."""
        return self._get("/api/v3/ticker/24hr", {"symbol": symbol.upper()})

    def get_klines(self, symbol: str, interval: str = "1h", limit: int = 50) -> list:
        """
        GET /api/v3/klines — candlestick data.
        Each kline: [openTime, open, high, low, close, volume, closeTime, ...]
        """
        return self._get(
            "/api/v3/klines",
            {"symbol": symbol.upper(), "interval": interval, "limit": limit},
        )

    def get_depth(self, symbol: str, limit: int = 10) -> dict:
        """GET /api/v3/depth — order book snapshot."""
        return self._get("/api/v3/depth", {"symbol": symbol.upper(), "limit": limit})

    def ping(self) -> bool:
        """Health check — returns True if Binance is reachable."""
        try:
            self._get("/api/v3/ping", {})
            return True
        except Exception:
            return False

    def close(self):
        """Close the underlying HTTP connection pool."""
        self._http.close()

    # ── Internal ───────────────────────────────────────────────────────────────

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.ConnectError)),
        reraise=True,
    )
    def _get(self, endpoint: str, params: dict) -> dict | list:
        """Circuit-breaker + retry wrapped GET."""
        try:
            @self._breaker
            def _call():
                resp = self._http.get(endpoint, params=params)
                if resp.status_code == 200:
                    return resp.json()
                # 4xx → don't retry, raise non-retriable error
                raise BinanceAPIError(resp.status_code, resp.text)

            return _call()

        except pybreaker.CircuitBreakerError:
            raise BinanceCircuitOpenError(
                "Binance circuit breaker is OPEN — too many recent failures. "
                f"Will retry after {self._breaker.reset_timeout}s."
            )


class _CBListener(pybreaker.CircuitBreakerListener):
    """Log circuit breaker state transitions."""

    def state_change(self, cb, old_state, new_state):
        logger.warning(
            "[circuit_breaker] binance_llm: %s → %s",
            old_state.name,
            new_state.name,
        )

    def failure(self, cb, exc):
        logger.error("[circuit_breaker] binance_llm failure: %s", exc)


def symbol_for(coin: str) -> str:
    """
    Normalise coin name to Binance symbol.
    'BTC' → 'BTCUSDT'   'btc' → 'BTCUSDT'   'BTCUSDT' → 'BTCUSDT'
    """
    coin = coin.upper().strip()
    if not coin.endswith("USDT"):
        coin += "USDT"
    return coin
