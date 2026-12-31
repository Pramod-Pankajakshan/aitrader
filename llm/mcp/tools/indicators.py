"""
tools/indicators.py — Technical indicator tools
================================================
Tools:
  get_rsi(symbol, period=14)  → RSI + zone classification
  get_macd(symbol)            → MACD line, signal, histogram, crossover flag

Both fetch 1h klines from Binance.US and compute indicators locally.
No external TA library dependency — pure Python arithmetic.
"""

from __future__ import annotations

import logging
from typing import Any

from ..binance_client import BinanceClient, BinanceAPIError, BinanceCircuitOpenError, symbol_for

logger = logging.getLogger(__name__)


# ── Math helpers ──────────────────────────────────────────────────────────────

def _rsi(closes: list[float], period: int = 14) -> float | None:
    """
    Wilder's RSI with EMA smoothing (standard implementation).
    Returns None if fewer than period+1 data points.
    """
    if len(closes) < period + 1:
        return None

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains  = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    # Seed first average (simple average over first `period` deltas)
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    # Wilder's EMA: α = 1/period
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _ema(values: list[float], period: int) -> list[float]:
    """Exponential moving average. Returns same length as input."""
    k   = 2.0 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def _macd(closes: list[float],
          fast: int = 12, slow: int = 26, signal: int = 9
          ) -> dict[str, float] | None:
    """
    MACD = EMA(fast) − EMA(slow)
    Signal line = EMA(MACD, signal)
    Histogram  = MACD − Signal

    Returns None if insufficient data.
    """
    if len(closes) < slow + signal:
        return None

    ema_fast   = _ema(closes, fast)
    ema_slow   = _ema(closes, slow)
    macd_line  = [f - s for f, s in zip(ema_fast, ema_slow)]
    signal_line= _ema(macd_line, signal)
    histogram  = [m - s for m, s in zip(macd_line, signal_line)]

    # Cross-over: MACD crossed above signal in the last bar?
    crossover  = (macd_line[-2] < signal_line[-2] and
                  macd_line[-1] > signal_line[-1])
    crossunder = (macd_line[-2] > signal_line[-2] and
                  macd_line[-1] < signal_line[-1])

    return {
        "macd":       round(macd_line[-1], 6),
        "signal":     round(signal_line[-1], 6),
        "histogram":  round(histogram[-1], 6),
        "crossover":  crossover,    # bullish: MACD just crossed above signal
        "crossunder": crossunder,   # bearish: MACD just crossed below signal
    }


# ── Tools ─────────────────────────────────────────────────────────────────────

def get_rsi(client: BinanceClient, symbol: str, period: int = 14) -> dict[str, Any]:
    """
    RSI(14) on 1-hour candles.

    Args:
        symbol: Coin ticker, e.g. 'BTC', 'ADA'
        period: RSI period (default 14)

    Returns:
        {
            symbol, rsi, period,
            zone,       ← 'OVERBOUGHT' | 'NEUTRAL' | 'OVERSOLD'
            signal,     ← 'SELL_PRESSURE' | 'HOLD' | 'BUY_PRESSURE'
            bars_used,
            source
        }
    """
    sym  = symbol_for(symbol)
    need = period + 2          # minimum bars for first valid EMA
    fetch= max(need + 20, 50)  # fetch more for stability

    try:
        klines = client.get_klines(sym, interval="1h", limit=fetch)
        closes = [float(k[4]) for k in klines]   # index 4 = close price

        rsi_val = _rsi(closes, period)
        if rsi_val is None:
            return {
                "symbol": symbol.upper(),
                "error": f"Need ≥{period+1} bars, got {len(closes)}",
            }

        if rsi_val >= 70:
            zone, signal = "OVERBOUGHT", "SELL_PRESSURE"
        elif rsi_val <= 30:
            zone, signal = "OVERSOLD", "BUY_PRESSURE"
        else:
            zone, signal = "NEUTRAL", "HOLD"

        return {
            "symbol":    symbol.upper(),
            "rsi":       rsi_val,
            "period":    period,
            "zone":      zone,
            "signal":    signal,
            "bars_used": len(closes),
            "source":    "binance.us/klines/1h",
        }

    except (BinanceAPIError, BinanceCircuitOpenError) as exc:
        logger.error("get_rsi(%s) failed: %s", symbol, exc)
        return {"symbol": symbol.upper(), "error": str(exc)}
    except Exception as exc:
        logger.exception("get_rsi(%s) unexpected error", symbol)
        return {"symbol": symbol.upper(), "error": f"unexpected: {exc}"}


def get_macd(client: BinanceClient, symbol: str) -> dict[str, Any]:
    """
    MACD(12, 26, 9) on 1-hour candles.

    Args:
        symbol: Coin ticker, e.g. 'ETH', 'SOL'

    Returns:
        {
            symbol, macd, signal, histogram,
            crossover,   ← True = bullish MACD crossover just happened
            crossunder,  ← True = bearish MACD crossunder just happened
            trend,       ← 'BULLISH' | 'BEARISH' | 'NEUTRAL'
            bars_used,
            source
        }
    """
    sym   = symbol_for(symbol)
    # need slow(26) + signal(9) + buffer = 50 bars
    fetch = 60

    try:
        klines = client.get_klines(sym, interval="1h", limit=fetch)
        closes = [float(k[4]) for k in klines]

        result = _macd(closes)
        if result is None:
            return {
                "symbol": symbol.upper(),
                "error": f"Need ≥35 bars, got {len(closes)}",
            }

        # Overall trend: histogram direction
        hist = result["histogram"]
        if result["crossover"]:
            trend = "BULLISH_CROSSOVER"
        elif result["crossunder"]:
            trend = "BEARISH_CROSSUNDER"
        elif hist > 0:
            trend = "BULLISH"
        elif hist < 0:
            trend = "BEARISH"
        else:
            trend = "NEUTRAL"

        return {
            "symbol":    symbol.upper(),
            "macd":      result["macd"],
            "signal":    result["signal"],
            "histogram": result["histogram"],
            "crossover": result["crossover"],
            "crossunder":result["crossunder"],
            "trend":     trend,
            "bars_used": len(closes),
            "source":    "binance.us/klines/1h",
        }

    except (BinanceAPIError, BinanceCircuitOpenError) as exc:
        logger.error("get_macd(%s) failed: %s", symbol, exc)
        return {"symbol": symbol.upper(), "error": str(exc)}
    except Exception as exc:
        logger.exception("get_macd(%s) unexpected error", symbol)
        return {"symbol": symbol.upper(), "error": f"unexpected: {exc}"}
