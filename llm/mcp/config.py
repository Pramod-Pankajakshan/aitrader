"""
config.py — MCP Binance container configuration
================================================
All settings come from environment variables — NO hardcoded keys.
Copy .env.example → .env and fill in BINANCE_LLM_API_KEY.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    # Binance.US
    binance_api_key: str
    binance_base_url: str

    # Server
    server_host: str
    server_port: int

    # Circuit breaker (pybreaker)
    cb_fail_max: int           # open after this many consecutive failures
    cb_reset_timeout: int      # seconds before half-open retry

    # HTTP
    request_timeout: float     # seconds per Binance call

    # Portfolio data
    bot_persist_path: str


def load_config() -> Config:
    """Load and validate configuration from environment."""
    api_key = os.environ.get("BINANCE_LLM_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "BINANCE_LLM_API_KEY is not set. "
            "Copy .env.example → .env and add your read-only Binance.US key."
        )

    return Config(
        binance_api_key=api_key,
        binance_base_url=os.getenv("BINANCE_BASE_URL", "https://api.binance.us"),
        server_host=os.getenv("MCP_HOST", "0.0.0.0"),
        server_port=int(os.getenv("MCP_PORT", "8002")),
        cb_fail_max=int(os.getenv("CB_FAIL_MAX", "3")),
        cb_reset_timeout=int(os.getenv("CB_RESET_TIMEOUT", "60")),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT_SEC", "10.0")),
        bot_persist_path=os.getenv(
            "BOT_PERSIST_PATH",
            "/home/pramod/Documents/bot/datastore/trades/bot_persist.json",
        ),
    )
