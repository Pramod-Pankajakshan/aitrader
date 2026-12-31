"""
tools/market.py — Real-time market data tools
=============================================
Tools:
  get_live_price(symbol)   → price, 24h change, high/low/volume
  get_volume_spike(symbol) → volume vs 7-day average, spike flag

Both tools use get_klines(1d, 8) to compute the 7-day average volume
so the spike ratio is accurate rather than approximated from a single ticker.
"""

from __future__ import annotations

import logging
from typing import Any

from ..binance_client import BinanceClient, BinanceAPIError, BinanceCircuitOpenError, symbol_for

logger = logging.getLogger(__name__)


# ── get_live_price ─────────────────────────────────────────────────────────────

def get_live_price(client: BinanceClient, symbol: str) -> dict[str, Any]:
    """
    Current price and 24-hour statistics for a coin.

    Args:
        symbol: Coin ticker, e.g. 'BTC', 'ETH', 'ADA', 'XRP', 'SOL', 'HBAR'

    Returns:
        {
            symbol, price, change_24h_pct,
            high_24h, low_24h,
            volume_24h_coin, volume_24h_usd,
            weighted_avg_price,
            source
        }
    """
    sym = symbol_for(symbol)
    try:
        data = client.get_ticker_24hr(sym)
        return {
            "symbol":            symbol.upper(),
            "price":             float(data["lastPrice"]),
            "change_24h_pct":    float(data["priceChangePercent"]),
            "high_24h":          float(data["highPrice"]),
            "low_24h":           float(data["lowPrice"]),
            "volume_24h_coin":   float(data["volume"]),
            "volume_24h_usd":    float(data["quoteVolume"]),
            "weighted_avg_price":float(data["weightedAvgPrice"]),
            "source":            "binance.us/live",
        }
    except (BinanceAPIError, BinanceCircuitOpenError) as exc:
        logger.error("get_live_price(%s) failed: %s", symbol, exc)
        return {"symbol": symbol.upper(), "error": str(exc)}
    except Exception as exc:
        logger.exception("get_live_price(%s) unexpected error", symbol)
        return {"symbol": symbol.upper(), "error": f"unexpected: {exc}"}


# ── get_volume_spike ───────────────────────────────────────────────────────────

def get_volume_spike(client: BinanceClient, symbol: str) -> dict[str, Any]:
    """
    Detect unusual trading volume by comparing today's volume
    against the 7-day average computed from daily klines.

    Args:
        symbol: Coin ticker, e.g. 'BTC', 'SOL'

    Returns:
        {
            symbol,
            volume_today,
            volume_7d_avg,
            volume_ratio,       ← today / 7d_avg
            spike,              ← True if ratio > 1.5
            verdict,            ← 'HIGH' | 'NORMAL' | 'LOW'
            source
        }
    """
    sym = symbol_for(symbol)
    try:
        # 8 daily klines → last 7 complete days + current partial day
        klines = client.get_klines(sym, interval="1d", limit=8)
        if len(klines) < 2:
            return {"symbol": symbol.upper(), "error": "insufficient kline data"}

        volumes = [float(k[5]) for k in klines]   # index 5 = base asset volume
        today_vol   = volumes[-1]
        past_7d_avg = sum(volumes[:-1]) / len(volumes[:-1])

        ratio = round(today_vol / past_7d_avg, 3) if past_7d_avg > 0 else 1.0

        if ratio > 2.0:
            verdict = "HIGH"
        elif ratio > 1.5:
            verdict = "ELEVATED"
        elif ratio < 0.5:
            verdict = "LOW"
        else:
            verdict = "NORMAL"

        return {
            "symbol":       symbol.upper(),
            "volume_today": round(today_vol, 2),
            "volume_7d_avg":round(past_7d_avg, 2),
            "volume_ratio": ratio,
            "spike":        ratio > 1.5,
            "verdict":      verdict,
            "source":       "binance.us/klines",
        }
    except (BinanceAPIError, BinanceCircuitOpenError) as exc:
        logger.error("get_volume_spike(%s) failed: %s", symbol, exc)
        return {"symbol": symbol.upper(), "error": str(exc)}
    except Exception as exc:
        logger.exception("get_volume_spike(%s) unexpected error", symbol)
        return {"symbol": symbol.upper(), "error": f"unexpected: {exc}"}
