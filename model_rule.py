"""
model_rule.py — RuleModel: global market-condition classifier
=============================================================
Loads a single trained rule_model.pkl and predicts BUY/HOLD
based on market conditions (sig_score, btc_rsi, fear/greed, etc.)
independent of which token is being considered.

Public API:
  init(log_fn, models_dir=None)
  load(tokens)
  predict(sym, features_dict=None, prices=None, volumes=None) -> "BUY"|"HOLD"|None
  get_accuracy(sym)      -> float | None  (same model for all syms)
  get_buy_precision(sym) -> float | None
  get_votes(sym)         -> {}
  reset()
"""

import os
import pickle
from datetime import datetime

# ── Module state ───────────────────────────────────────────────────────────────
enabled     = True
_log        = None
_models_dir = ""
_model_data = None   # single global rule model

MOMENTUM_MAP = {"up": 1.0, "down": -1.0, "flat": 0.0, None: 0.0, "": 0.0}
FG_ZONE_MAP  = {
    "extreme_fear": 0.0, "fear": 1.0, "neutral": 2.0,
    "greed": 3.0, "extreme_greed": 4.0, None: 2.0, "": 2.0
}


# ── Init / Load ────────────────────────────────────────────────────────────────

def init(log_fn, models_dir: str = None):
    global _log, _models_dir, _model_data
    _log        = log_fn
    _models_dir = models_dir or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "models", "rule"
    )
    _model_data = None


def load(tokens: dict):
    global _model_data
    pkl = os.path.join(_models_dir, "rule_model.pkl")
    if not os.path.exists(pkl):
        _log(f"[RuleModel] no trained model found at {pkl} — predict->None", "WARN")
        return
    try:
        with open(pkl, "rb") as f:
            _model_data = pickle.load(f)
        acc = _model_data.get("accuracy", 0)
        bp  = _model_data.get("buy_precision", 0)
        _log(f"[RuleModel] loaded rule_model.pkl acc={acc:.1%} buy_prec={bp:.1%}")
    except Exception as e:
        _log(f"[RuleModel] failed to load rule_model.pkl: {e}", "WARN")


# ── Predict ────────────────────────────────────────────────────────────────────

def predict(sym: str, features_dict: dict = None,
            prices: list = None, volumes: list = None) -> str | None:
    if _model_data is None:
        return None

    ctx = features_dict or {}

    # BTC price normalization uses training-time mean/std if available
    btc_mean = _model_data.get("btc_price_mean", 50000.0)
    btc_std  = max(_model_data.get("btc_price_std", 10000.0), 1.0)
    btc_raw  = float(ctx.get("btc_price") or btc_mean)
    btc_norm = (btc_raw - btc_mean) / btc_std

    feat = [
        float(ctx.get("sig_score") or 0.0),
        float(ctx.get("btc_rsi") or 50.0),
        float(ctx.get("fg_value") or 50.0),
        MOMENTUM_MAP.get(ctx.get("btc_momentum"), 0.0),
        FG_ZONE_MAP.get(ctx.get("fg_zone"), 2.0),
        float(ctx.get("hour_utc") or datetime.utcnow().hour),
        float(ctx.get("is_weekend") or 0.0),
        btc_norm,
    ]

    try:
        import numpy as np
        X      = np.array([feat], dtype=float)
        scaler = _model_data.get("scaler")
        model  = _model_data["model"]
        if scaler is not None:
            X = scaler.transform(X)
        pred   = model.predict(X)[0]
        result = "BUY" if int(pred) == 1 else "HOLD"
        _log(f"[RuleModel] {sym}: {result} "
             f"(sig={feat[0]:.1f} rsi={feat[1]:.0f} fg={feat[2]:.0f})")
        return result
    except Exception as e:
        _log(f"[RuleModel] predict error: {e}", "WARN")
        return None


def get_accuracy(sym: str) -> float | None:
    return _model_data["accuracy"] if _model_data else None


def get_buy_precision(sym: str) -> float | None:
    return _model_data["buy_precision"] if _model_data else None


def get_votes(sym: str) -> dict:
    return {}


def reset():
    global _model_data
    _model_data = None
