"""
bot_ml.py — ML orchestrator for SimpleBot  (v4.9.32)

3-model architecture:
  model_price_rise.py  — PriceRise (candle indicators, XGB+RF+GB ensemble)
  model_experience.py  — ExperienceModel (per-symbol trade history)
  model_rule.py        — RuleModel (global market-condition classifier)

ALL 3 MODELS ALWAYS RUN AND LOG VOTES — even if decision application is disabled.
This ensures training data (pr_vote, exp_vote, rule_vote) is always collected.

Config (model_only_config.json):
  {
    "enabled": false,
    "min_accuracy": 20,
    "experience_model_enabled": false,
    "rule_model_enabled": false,
    "3model_decision_enabled": false,    ← controls final-decision APPLICATION only
    "voting_mode": "weighted",
    "buy_weight_threshold": 0.70,
    "weights": {"price_rise": 0.50, "experience": 0.30, "rule": 0.20}
  }

  3model_decision_enabled:
    false (default) → final decision = PriceRise alone (old behaviour, safe)
    true            → full 3-model decision table applied:
                        PR=BUY          → BUY
                        PR=SELL         → SELL
                        PR=HOLD + EXP=BUY + RULE=BUY → BUY
                        else            → HOLD

Public surface (unchanged from pre-3model — simplebot.py needs no edits):
  init()               — inject shared state; call once at startup
  load_models()        — load .pkl files from MODELS_DIR
  refresh_candles()    — fetch 1h candles for all tokens
  predict()            — BUY | SELL | HOLD | None
  get_accuracy()       — model accuracy for a symbol
  get_buy_precision()  — fraction of BUY predictions that were correct
  get_ensemble_votes() — per-adapter votes dict  {adapter_name: label}
  in_post_ml_cooldown()
  set_post_ml_sell()
  clear_post_ml_sell()
  price_history_1h     — dict {sym: [float, …]}

Circular import avoidance:
  This module imports NOTHING from simplebot.py.
"""

from __future__ import annotations
import json
import os
import time
from collections import Counter
from typing import Any

import model_price_rise
import model_experience
import model_rule

# ── Public surface ─────────────────────────────────────────────────────────────

__all__ = [
    "init",
    "load_models",
    "refresh_candles",
    "predict",
    "get_accuracy",
    "get_buy_precision",
    "get_ensemble_votes",
    "in_post_ml_cooldown",
    "set_post_ml_sell",
    "clear_post_ml_sell",
    "price_history_1h",
]

# ── Module-level state ─────────────────────────────────────────────────────────

_log        = None
_TOKENS     = {}
_MODELS_DIR = ""
_EX         = None

price_history_1h: dict[str, list[float]] = {}

_post_ml_sell: dict[str, float] = {}

# Last per-model votes from predict() — keyed by sym
_last_votes: dict[str, dict] = {}

# Voting config (loaded from model_only_config.json at predict time)
_DEFAULT_WEIGHTS = {"price_rise": 0.50, "experience": 0.30, "rule": 0.20}
_DEFAULT_THRESHOLD = 0.70

# Path to config file (set in init)
_CONFIG_PATH = ""


# ── init() ─────────────────────────────────────────────────────────────────────

def init(log_fn, tokens: dict, models_dir: str, ex,
         ph1h: dict | None = None, config_path: str = "") -> None:
    """
    Inject shared references from simplebot at startup.
    Call once before load_models().
    """
    global _log, _TOKENS, _MODELS_DIR, _EX, price_history_1h, _CONFIG_PATH
    _log        = log_fn
    _TOKENS     = tokens
    _MODELS_DIR = models_dir
    _EX         = ex
    _CONFIG_PATH = config_path or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "model_only_config.json"
    )
    if ph1h is not None:
        price_history_1h = ph1h   # share the SAME dict with simplebot

    # Initialise sub-models
    model_price_rise.init(log_fn, models_dir, price_history_1h)

    # Resolve ml_decisions.db — try BINANCE.US path first (current), then legacy
    _bot_dir = os.path.dirname(os.path.abspath(__file__))
    _db_candidates = [
        os.path.join(_bot_dir, "datastore", "BINANCE.US", "training", "ml_decisions.db"),
        os.path.join(_bot_dir, "datastore", "training", "ml_decisions.db"),
        os.path.join(_bot_dir, "datastore", "ml_decisions.db"),
    ]
    db_path = next((p for p in _db_candidates if os.path.exists(p)), _db_candidates[0])

    # Sub-model dirs (under models/ beside bot_ml.py)
    exp_models_dir  = os.path.join(_bot_dir, "models", "experience")
    rule_models_dir = os.path.join(_bot_dir, "models", "rule")

    model_experience.init(log_fn, db_path, models_dir=exp_models_dir)
    model_rule.init(log_fn, models_dir=rule_models_dir)

    _log("  🧩 bot_ml orchestrator ready (3-model architecture v4.9.29)")


# ── load_models() ──────────────────────────────────────────────────────────────

def load_models() -> None:
    """Load all adapter models at startup."""
    os.makedirs(_MODELS_DIR, exist_ok=True)

    # Load config to check which models are enabled
    cfg = _load_config()
    exp_enabled  = cfg.get("experience_model_enabled", False)
    rule_enabled = cfg.get("rule_model_enabled", False)

    # PriceRise always loads
    model_price_rise.load(_TOKENS)

    # Experience and Rule: load only if enabled
    if exp_enabled:
        model_experience.load(_TOKENS)
        _log("  📚 ExperienceModel: enabled")
    else:
        _log("  📚 ExperienceModel: disabled (set experience_model_enabled:true to enable)")

    if rule_enabled:
        model_rule.load(_TOKENS)
        _log("  📏 RuleModel: enabled")
    else:
        _log("  📏 RuleModel: disabled (set rule_model_enabled:true to enable)")

    _log("  ✅ 3-model architecture loaded: PriceRise(active) "
         f"+ Experience({'on' if exp_enabled else 'off'}) "
         f"+ Rule({'on' if rule_enabled else 'off'})")


# ── refresh_candles() ─────────────────────────────────────────────────────────

def refresh_candles() -> None:
    """Fetch the last 60 hourly candles for every token."""
    loaded = []
    failed = []
    for sym, pair in _TOKENS.items():
        try:
            candles = _EX.get_klines(pair, interval="1h", limit=60)
            if len(candles) >= 30:
                price_history_1h[sym] = candles
                loaded.append(f"{sym}({len(candles)})")
            else:
                failed.append(f"{sym}(got {len(candles)})")
        except Exception as e:
            failed.append(f"{sym}(err:{e})")
    if loaded:
        _log(f"  🕐 1h candles refreshed: {' '.join(loaded)}")
    if failed:
        _log(f"  ⚠️  1h candle refresh failed: {' '.join(failed)}", "WARN")


# ── predict() — weighted 3-model vote ─────────────────────────────────────────

def predict(sym: str, prices: list, volumes: list,
            context: dict | None = None) -> str | None:
    """
    3-model voting logic (v4.9.32):

    ALL 3 MODELS ALWAYS RUN AND VOTE — votes always stored in _last_votes[sym].
    experience_model_enabled / rule_model_enabled control whether pkl is loaded;
    if not loaded the model returns None (which is fine — None vote is logged).

    3model_decision_enabled (config flag):
      False → PR-only final decision (safe default — old behaviour)
      True  → full decision table:
                PR=BUY                     → BUY
                PR=SELL                    → SELL
                PR=HOLD + EXP=BUY + RULE=BUY → BUY (both sub-models override)
                else                       → HOLD

    context: dict passed from simplebot.should_buy() with market state
      keys: sig_score, btc_rsi, fg_value, btc_momentum, fg_zone,
            hour_utc, is_weekend, btc_price
    """
    cfg       = _load_config()
    exp_on    = cfg.get("experience_model_enabled", False)
    rule_on   = cfg.get("rule_model_enabled", False)
    three_on  = cfg.get("3model_decision_enabled", False)
    ctx       = context or {}

    # ── Step 1: ALWAYS run all 3 models — votes always logged ─────────────────
    pr_result = model_price_rise.predict(sym, prices, volumes)
    if pr_result is None:
        return None   # no PriceRise model / no data — can't decide

    # EXP: always call if loaded (returns None if no pkl — that's fine)
    exp_result = model_experience.predict(sym, prices, volumes, context=ctx)

    # RULE: always call if loaded; pass ctx as features_dict
    rule_result = model_rule.predict(sym, features_dict=ctx, prices=prices, volumes=volumes)

    # Always store votes — simplebot reads these for ml_data.insert_buy/skip
    _last_votes[sym] = {
        "pr_vote":   pr_result,
        "exp_vote":  exp_result,
        "rule_vote": rule_result,
    }

    _log(f"  🗳  {sym} votes → PR={pr_result} EXP={exp_result} RULE={rule_result} "
         f"[3model_decision={'ON' if three_on else 'OFF'}]")

    # ── Step 2: Apply decision ────────────────────────────────────────────────
    if not three_on:
        # OLD BEHAVIOUR: PriceRise decides alone — EXP/RULE votes logged but ignored
        return pr_result

    # FULL 3-MODEL DECISION TABLE (only when 3model_decision_enabled=true)
    if pr_result == "BUY":
        return "BUY"

    if pr_result == "SELL":
        return "SELL"

    # PR=HOLD: sub-models can override ONLY if BOTH have a result and BOTH say BUY
    if pr_result == "HOLD":
        both_have_result = exp_result is not None and rule_result is not None
        both_say_buy     = exp_result == "BUY" and rule_result == "BUY"
        if both_have_result and both_say_buy:
            _log(f"  🗳  {sym} PR=HOLD + EXP=BUY + RULE=BUY → BUY (3-model override)")
            return "BUY"
        return "HOLD"

    return pr_result  # fallback (should never reach)


# ── Accuracy helpers ───────────────────────────────────────────────────────────

def get_accuracy(sym: str) -> float | None:
    """Return model accuracy for sym (PriceRise preferred)."""
    return model_price_rise.get_accuracy(sym)


def get_buy_precision(sym: str) -> float | None:
    """Return buy_precision for sym — fraction of BUY predictions correct."""
    return model_price_rise.get_buy_precision(sym)


# ── get_ensemble_votes() — backward-compat API ────────────────────────────────

def get_last_votes(sym: str) -> dict:
    """
    Return the per-model votes recorded during the last predict() call for sym.
    Shape: {"pr_vote": "BUY"|"HOLD"|"SELL"|None,
            "exp_vote": ..., "rule_vote": ...}
    Returns empty dict if predict() was never called for this sym.
    """
    return _last_votes.get(sym, {})


def get_ensemble_votes(sym: str) -> dict[str, str]:
    """
    Return per-adapter votes from last predict() call.
    Shape: {"ensemble": "BUY", ...} — used by simplebot.py veto logic.
    """
    return model_price_rise.get_votes(sym)


# ── Cooldown helpers ───────────────────────────────────────────────────────────

def in_post_ml_cooldown(sym: str) -> bool:
    expiry = _post_ml_sell.get(sym)
    return expiry is not None and time.time() < expiry


def set_post_ml_sell(sym: str, secs: float) -> None:
    _post_ml_sell[sym] = time.time() + secs


def clear_post_ml_sell(sym: str) -> None:
    _post_ml_sell.pop(sym, None)


# ── Config loader ──────────────────────────────────────────────────────────────

def _load_config() -> dict:
    try:
        with open(_CONFIG_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {}
