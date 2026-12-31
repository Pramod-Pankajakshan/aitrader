"""
rally_detector.py — Rally mode detector (v4.9.17)

Computes a rally score (0–4) for each token from 2h candle data and tracks
confirmation state across consecutive readings.

Rally Score signals (each worth 1 point):
  1. MACD line > 0
  2. MACD histogram > 0
  3. EMA9 > EMA21 (bull cross)
  4. mom12 > +0.5% (12-period momentum)

Confirmation rules (same for ALL risk modes):
  - score >= 3 for 2 consecutive 2h readings
  - confirm_price > prev_confirm_price (price must be rising between readings)
  - If not confirmed → Option B: normal trade allowed, no rally sizing

State is persisted to rally_state.json in the data directory.
"""

import os
import json
import time
import logging

_log = logging.getLogger(__name__)

# ── State file location ───────────────────────────────────────────────────────
_STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "rally_state.json"
)

# ── In-memory state ───────────────────────────────────────────────────────────
# {symbol: {"score": int, "consecutive": int, "confirmed": bool,
#           "confirm_price": float, "prev_confirm_price": float,
#           "last_updated": float, "features": dict}}
_rally_state: dict = {}


# ─────────────────────────────────────────────────────────────────────────────
# Core scoring
# ─────────────────────────────────────────────────────────────────────────────

def compute_rally_score(prices_2h: list) -> tuple[int, dict]:
    """
    Compute rally score (0-4) from a list of 2h closing prices.

    Args:
        prices_2h: list of floats, most recent last. Min 26 bars recommended.

    Returns:
        (score, features_dict)
        features_dict keys: macd_line, macd_hist, ema9, ema21, mom12,
                            sig_macd_pos, sig_hist_pos, sig_bull_cross, sig_mom12
    """
    if len(prices_2h) < 14:
        return 0, {}

    import pandas as pd

    p = pd.Series(prices_2h)

    # EMA helpers
    def ema(span):
        return p.ewm(span=span, adjust=False).mean().iloc[-1]

    # MACD
    ema12 = ema(12)
    ema26 = ema(26) if len(prices_2h) >= 26 else ema(12)
    macd_line = ema12 - ema26
    macd_signal = p.ewm(span=9, adjust=False).mean().iloc[-1] * 0   # simplified signal
    # Proper signal line: 9-period EMA of MACD
    macd_series = p.ewm(span=12, adjust=False).mean() - p.ewm(span=26, adjust=False).mean()
    macd_signal_series = macd_series.ewm(span=9, adjust=False).mean()
    macd_line_val = macd_series.iloc[-1]
    macd_hist_val = macd_line_val - macd_signal_series.iloc[-1]

    # EMA cross
    ema9_val  = p.ewm(span=9,  adjust=False).mean().iloc[-1]
    ema21_val = p.ewm(span=21, adjust=False).mean().iloc[-1]

    # Momentum (12 periods)
    mom12 = ((p.iloc[-1] - p.iloc[-13]) / p.iloc[-13] * 100) if len(prices_2h) > 12 else 0.0

    # Score signals
    sig_macd_pos   = 1 if macd_line_val > 0 else 0      # Signal 1
    sig_hist_pos   = 1 if macd_hist_val > 0 else 0      # Signal 2
    sig_bull_cross = 1 if ema9_val > ema21_val else 0   # Signal 3
    sig_mom12      = 1 if mom12 > 0.5 else 0             # Signal 4

    score = sig_macd_pos + sig_hist_pos + sig_bull_cross + sig_mom12

    features = {
        "macd_line":     round(macd_line_val, 6),
        "macd_hist":     round(macd_hist_val, 6),
        "ema9":          round(ema9_val, 6),
        "ema21":         round(ema21_val, 6),
        "mom12":         round(mom12, 4),
        "sig_macd_pos":  sig_macd_pos,
        "sig_hist_pos":  sig_hist_pos,
        "sig_bull_cross": sig_bull_cross,
        "sig_mom12":     sig_mom12,
    }

    return score, features


# ─────────────────────────────────────────────────────────────────────────────
# State update (called every 2h by simplebot main loop)
# ─────────────────────────────────────────────────────────────────────────────

def update_rally_state(symbol: str, price: float, prices_2h: list) -> dict:
    """
    Called every 2h. Computes rally score and updates confirmation state.

    Confirmation logic:
      - score >= 3 AND consecutive >= 2 AND price > prev_confirm_price → confirmed=True
      - score < 3 → reset consecutive to 0, confirmed=False
      - price <= prev_confirm_price → confirmed stays False (price-higher filter)

    Returns: current state dict for this symbol
    """
    score, features = compute_rally_score(prices_2h)
    state = _rally_state.get(symbol, {
        "score": 0, "consecutive": 0, "confirmed": False,
        "confirm_price": 0.0, "prev_confirm_price": 0.0,
        "last_updated": 0.0, "features": {},
    })

    prev_price = state.get("confirm_price", 0.0)

    if score >= 3:
        consecutive = state.get("consecutive", 0) + 1
        price_rising = price > prev_price if prev_price > 0 else True  # first reading: no filter

        if consecutive >= 2 and price_rising:
            confirmed = True
        else:
            confirmed = False   # need one more reading, or price not rising

        state.update({
            "score":              score,
            "consecutive":        consecutive,
            "confirmed":          confirmed,
            "price_rising":       price_rising,
            "prev_confirm_price": prev_price,
            "confirm_price":      price,
            "last_updated":       time.time(),
            "features":           features,
        })
    else:
        # Score dropped below threshold — reset
        state.update({
            "score":              score,
            "consecutive":        0,
            "confirmed":          False,
            "price_rising":       False,
            "prev_confirm_price": prev_price,
            "confirm_price":      price,
            "last_updated":       time.time(),
            "features":           features,
        })

    _rally_state[symbol] = state
    _save_state()
    return state


def get_rally_state(symbol: str) -> dict:
    """Return current rally state for symbol. Empty dict if never updated."""
    return _rally_state.get(symbol, {
        "score": 0, "consecutive": 0, "confirmed": False,
        "confirm_price": 0.0, "prev_confirm_price": 0.0,
        "price_rising": False, "last_updated": 0.0, "features": {},
    })


# ─────────────────────────────────────────────────────────────────────────────
# Ranking — which confirmed token is rank #1?
# ─────────────────────────────────────────────────────────────────────────────

def get_rally_rank(binance_volume: dict | None = None) -> list[dict]:
    """
    Return confirmed tokens ranked for rally sizing priority.

    Ranking order:
      1. confirmed=True first
      2. Highest score
      3. Highest consecutive readings
      4. Tie-break: Binance 24h volume (highest wins) — pass binance_volume={sym: vol}
         If not provided, tie stays unresolved (stable sort order)

    Returns: list of dicts [{symbol, score, consecutive, confirmed, rank}, ...]
             sorted best-first. Only confirmed tokens get rank 1.
    """
    rows = []
    for sym, state in _rally_state.items():
        rows.append({
            "symbol":      sym,
            "score":       state.get("score", 0),
            "consecutive": state.get("consecutive", 0),
            "confirmed":   state.get("confirmed", False),
            "volume_24h":  (binance_volume or {}).get(sym, 0),
        })

    # Sort: confirmed desc, score desc, consecutive desc, volume desc
    rows.sort(key=lambda r: (
        1 if r["confirmed"] else 0,
        r["score"],
        r["consecutive"],
        r["volume_24h"],
    ), reverse=True)

    for i, row in enumerate(rows):
        row["rank"] = i + 1

    return rows


def get_rank1_symbol(binance_volume: dict | None = None) -> str | None:
    """Return the rank-1 confirmed symbol, or None if no token is confirmed."""
    ranked = get_rally_rank(binance_volume)
    if ranked and ranked[0]["confirmed"]:
        return ranked[0]["symbol"]
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Persistence
# ─────────────────────────────────────────────────────────────────────────────

def _save_state():
    try:
        os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
        with open(_STATE_FILE, "w") as f:
            json.dump(_rally_state, f, indent=2)
    except Exception as e:
        _log.warning(f"rally_detector: could not save state: {e}")


def load_state():
    """Load persisted rally state from disk. Call once at bot startup."""
    global _rally_state
    try:
        if os.path.exists(_STATE_FILE):
            with open(_STATE_FILE) as f:
                _rally_state = json.load(f)
            _log.info(f"rally_detector: loaded state for {len(_rally_state)} tokens")
    except Exception as e:
        _log.warning(f"rally_detector: could not load state: {e}")
        _rally_state = {}


def reset_state(symbol: str | None = None):
    """Reset rally state — one symbol or all. Used in tests and on crash."""
    global _rally_state
    if symbol:
        _rally_state.pop(symbol, None)
    else:
        _rally_state = {}
    _save_state()
