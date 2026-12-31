"""
model_experience.py — ExperienceModel: per-symbol historical win-rate model
=============================================================================
Loads trained .pkl files from models/experience/ and predicts BUY/HOLD
based on each token's recent win history + market context.

Public API (matches bot_ml orchestrator expectations):
  init(log_fn, db_path, models_dir=None)
  load(tokens)          — load .pkl files for given token dict
  predict(sym, prices, volumes) -> "BUY" | "HOLD" | None
  get_accuracy(sym)     -> float | None
  get_buy_precision(sym)-> float | None
  get_votes(sym)        -> {}  (single model, no sub-votes)
  reset()               — clear loaded state

Returns None if no model trained for this symbol (orchestrator treats as absent).
"""

import os
import pickle
import sqlite3
from collections import defaultdict
from datetime import datetime

# ── Module state ───────────────────────────────────────────────────────────────
enabled      = True
_log         = None
_db_path     = ""
_models_dir  = ""
_models      = {}   # sym -> {"model", "scaler", "accuracy", "buy_precision"}
_history     = defaultdict(list)  # sym -> list of labelled buy rows

ROLLING_WINDOW  = 20
RECENT_STREAK_N = 5
MOMENTUM_MAP    = {"up": 1.0, "down": -1.0, "flat": 0.0, None: 0.0, "": 0.0}


# ── Init / Load ────────────────────────────────────────────────────────────────

def init(log_fn, db_path: str, models_dir: str = None):
    global _log, _db_path, _models_dir, _models, _history
    _log        = log_fn
    _db_path    = db_path or ""
    _models_dir = models_dir or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "models", "experience"
    )
    _models  = {}
    _history = defaultdict(list)


def load(tokens: dict):
    """Load .pkl models and history for all tokens. tokens = {sym: pair}"""
    if not os.path.isdir(_models_dir):
        _log(f"[ExperienceModel] models dir not found: {_models_dir}", "WARN")
        return

    loaded = []
    for sym in tokens:
        pkl = os.path.join(_models_dir, f"{sym}_experience.pkl")
        if os.path.exists(pkl):
            try:
                with open(pkl, "rb") as f:
                    data = pickle.load(f)
                _models[sym] = data
                loaded.append(sym)
            except Exception as e:
                _log(f"[ExperienceModel] failed to load {sym}: {e}", "WARN")

    if loaded:
        _log(f"[ExperienceModel] loaded {len(loaded)} models: {sorted(loaded)}")
    else:
        _log("[ExperienceModel] no trained models found — all predict->None", "WARN")

    _load_history()


def _load_history():
    global _history
    _history = defaultdict(list)
    if not _db_path or not os.path.exists(_db_path):
        return
    try:
        conn = sqlite3.connect(_db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT symbol, ts, buy_quality, actual_hold_hours
            FROM buy_decisions
            WHERE buy_quality IS NOT NULL
            ORDER BY symbol, ts ASC
        """).fetchall()
        conn.close()
        for r in rows:
            _history[r["symbol"]].append(dict(r))
        _log(f"[ExperienceModel] history: "
             f"{sum(len(v) for v in _history.values())} rows / {len(_history)} symbols")
    except Exception as e:
        _log(f"[ExperienceModel] DB load failed: {e}", "WARN")


# ── Feature building ───────────────────────────────────────────────────────────

def _is_win(row: dict) -> bool:
    return row.get("buy_quality") in ("great", "good")


def _build_features(sym: str, context: dict) -> list:
    past        = _history.get(sym, [])
    window      = past[-ROLLING_WINDOW:]
    win_rate    = sum(1 for r in window if _is_win(r)) / max(len(window), 1)
    avg_hold    = sum(r.get("actual_hold_hours") or 0 for r in window) / max(len(window), 1)
    streak_rows = past[-RECENT_STREAK_N:]
    streak      = sum(1 if _is_win(r) else -1 for r in streak_rows)

    last_win_ts = next((r["ts"] for r in reversed(past) if _is_win(r)), None)
    if last_win_ts:
        try:
            dt_win     = datetime.fromisoformat(last_win_ts.replace("Z", ""))
            days_since = max((datetime.utcnow() - dt_win).total_seconds() / 86400, 0)
        except Exception:
            days_since = 7.0
    else:
        days_since = 14.0

    return [
        win_rate,
        avg_hold,
        float(streak),
        days_since,
        float(context.get("sig_score") or 0.0),
        float(context.get("btc_rsi") or 50.0),
        float(context.get("fg_value") or 50.0),
        MOMENTUM_MAP.get(context.get("btc_momentum"), 0.0),
        float(context.get("hour_utc") or datetime.utcnow().hour),
        float(context.get("is_weekend") or 0.0),
        float(len(past)),
    ]


# ── Predict ────────────────────────────────────────────────────────────────────

def predict(sym: str, prices: list, volumes: list, context: dict = None) -> str | None:
    if sym not in _models:
        return None
    try:
        import numpy as np
        feat   = _build_features(sym, context or {})
        X      = np.array([feat], dtype=float)
        m      = _models[sym]
        scaler = m.get("scaler")
        if scaler is not None:
            X = scaler.transform(X)
        pred   = m["model"].predict(X)[0]
        result = "BUY" if int(pred) == 1 else "HOLD"
        _log(f"[ExperienceModel] {sym}: {result} "
             f"(win_rate={feat[0]:.0%} streak={feat[2]:+.0f} days_since={feat[3]:.1f}d)")
        return result
    except Exception as e:
        _log(f"[ExperienceModel] predict error {sym}: {e}", "WARN")
        return None


def get_accuracy(sym: str) -> float | None:
    return _models[sym]["accuracy"] if sym in _models else None


def get_buy_precision(sym: str) -> float | None:
    return _models[sym]["buy_precision"] if sym in _models else None


def get_votes(sym: str) -> dict:
    return {}


def reset():
    global _models, _history
    _models  = {}
    _history = defaultdict(list)
