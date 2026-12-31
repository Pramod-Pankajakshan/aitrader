"""
server.py — Binance LLM MCP server (SSE transport)
====================================================
Exposes 5 tools to the LangGraph LLM orchestrator:
  get_live_price(symbol)        → current price, 24h stats
  get_volume_spike(symbol)      → volume vs 7-day average
  get_rsi(symbol, period=14)    → RSI on 1h candles
  get_macd(symbol)              → MACD(12,26,9) on 1h candles
  get_portfolio_state()         → reads bot_persist.json

Transport: SSE (Server-Sent Events) — HTTP-based, Docker-friendly.
LangGraph connects via:  http://localhost:8002/sse

Start:
  python server.py               # uses .env
  docker compose up              # production

Architecture:
  [LangGraph on Mint]
       │  MCP/SSE  http://localhost:8002/sse
       ▼
  [Docker: this server]
       │  HTTPS + X-MBX-APIKEY
       ▼
  [Binance.US API]

The LangGraph orchestrator (coin_evaluator.py) NEVER calls Binance directly.
This container is the ONLY path from LLM → Binance.

NEVER add withdrawal permissions to the Binance.US API key.
"""

import logging
import os
import sys

import uvicorn
from mcp.server.fastmcp import FastMCP

from .config import load_config
from .binance_client import BinanceClient
from .tools.market import get_live_price as _get_live_price
from .tools.market import get_volume_spike as _get_volume_spike
from .tools.indicators import get_rsi as _get_rsi
from .tools.indicators import get_macd as _get_macd
from .tools.portfolio import get_portfolio_state as _get_portfolio_state

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("binance_mcp")

# ── Startup ───────────────────────────────────────────────────────────────────
config = load_config()
_client = BinanceClient(config)

logger.info("Binance LLM MCP server starting — base_url=%s", config.binance_base_url)

# ── MCP server ────────────────────────────────────────────────────────────────
mcp = FastMCP(
    "binance-llm-mcp",
    description=(
        "Read-only Binance.US market data for the LLM trading orchestrator. "
        "Provides live prices, volume analysis, RSI, MACD, and portfolio state. "
        "No write permissions — never executes trades."
    ),
)


# ── Tool registrations ────────────────────────────────────────────────────────

@mcp.tool()
def get_live_price(symbol: str) -> dict:
    """
    Live price and 24-hour statistics for a coin from Binance.US.

    Args:
        symbol: Coin ticker symbol, e.g. 'BTC', 'ETH', 'ADA', 'XRP', 'SOL', 'HBAR'

    Returns:
        price (float), change_24h_pct, high_24h, low_24h,
        volume_24h_coin, volume_24h_usd, weighted_avg_price
    """
    logger.info("Tool: get_live_price(%s)", symbol)
    return _get_live_price(_client, symbol)


@mcp.tool()
def get_volume_spike(symbol: str) -> dict:
    """
    Volume spike detection for a coin.
    Compares today's volume against the 7-day average using daily klines.

    Args:
        symbol: Coin ticker symbol, e.g. 'BTC', 'ADA', 'XRP'

    Returns:
        volume_today, volume_7d_avg, volume_ratio,
        spike (bool), verdict ('HIGH'|'ELEVATED'|'NORMAL'|'LOW')
    """
    logger.info("Tool: get_volume_spike(%s)", symbol)
    return _get_volume_spike(_client, symbol)


@mcp.tool()
def get_rsi(symbol: str, period: int = 14) -> dict:
    """
    RSI (Relative Strength Index) computed from 1-hour Binance.US klines.

    Args:
        symbol: Coin ticker symbol, e.g. 'BTC', 'ETH', 'SOL'
        period: RSI period (default 14, range 7–21)

    Returns:
        rsi (0–100), zone ('OVERBOUGHT'|'NEUTRAL'|'OVERSOLD'),
        signal ('SELL_PRESSURE'|'HOLD'|'BUY_PRESSURE')
    """
    logger.info("Tool: get_rsi(%s, period=%s)", symbol, period)
    # Guard period range
    period = max(7, min(period, 21))
    return _get_rsi(_client, symbol, period)


@mcp.tool()
def get_macd(symbol: str) -> dict:
    """
    MACD(12, 26, 9) computed from 1-hour Binance.US klines.

    Args:
        symbol: Coin ticker symbol, e.g. 'BTC', 'ETH', 'ADA'

    Returns:
        macd, signal, histogram,
        crossover (bool — bullish MACD cross just occurred),
        crossunder (bool — bearish MACD cross just occurred),
        trend ('BULLISH_CROSSOVER'|'BEARISH_CROSSUNDER'|'BULLISH'|'BEARISH'|'NEUTRAL')
    """
    logger.info("Tool: get_macd(%s)", symbol)
    return _get_macd(_client, symbol)


@mcp.tool()
def get_portfolio_state() -> dict:
    """
    Current portfolio state from bot_persist.json (written by simplebot).
    This is the single source of truth for trading capital and open positions.

    Returns:
        trading_capital, daily_profit, monthly_profit,
        total_profit, total_losses,
        open_positions (list), position_count,
        watched_tokens (list of symbols being tracked),
        today, saved_at
    """
    logger.info("Tool: get_portfolio_state()")
    return _get_portfolio_state(config.bot_persist_path)


# ── Health check endpoint (for docker healthcheck) ────────────────────────────
# FastMCP SSE transport auto-exposes /sse endpoint.
# We add a simple /health route via the underlying Starlette app.

def _add_health_route(app):
    """Add /health route to the Starlette ASGI app."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def health(request: Request) -> JSONResponse:
        binance_ok = _client.ping()
        return JSONResponse(
            {
                "status":    "ok" if binance_ok else "degraded",
                "binance":   "reachable" if binance_ok else "unreachable",
                "circuit":   _client._breaker.state.name,
            },
            status_code=200 if binance_ok else 503,
        )

    app.routes.append(Route("/health", health))
    return app


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Build SSE ASGI app from FastMCP
    sse_app = mcp.sse_app()
    _add_health_route(sse_app)

    logger.info(
        "Binance LLM MCP server ready — SSE endpoint: http://%s:%s/sse",
        config.server_host,
        config.server_port,
    )

    uvicorn.run(
        sse_app,
        host=config.server_host,
        port=config.server_port,
        log_level="info",
    )
