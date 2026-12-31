"""
model_price_rise.py — PriceRise Model  (v1.0.0)

Predicts whether the price will rise ~6h from now using candle-based technical
indicators fed into an XGBoost + RandomForest + GradientBoosting ensemble.

This is Model 1 of the 3-model architecture (Stage 1 extraction from bot_ml.py).

Public API:
    init(log_fn, models_dir, price_history_1h)   — inject shared state
    load(tokens)                                  — load .pkl files
    predict(sym, prices, volumes) → str|None      — "BUY"|"SELL"|"HOLD"|None
    get_accuracy(sym) → float|None
    get_buy_precision(sym) → float|None
    get_votes(sym) → dict                         — last per-sub-model votes
    reset()                                       — clear state (testing)

Design:
    Adapters: EnsembleAdapter (XGB+RF+GB .pkl) and BootstrapDTAdapter (fallback).
    Ensemble is used when a .pkl exists; bootstrap DT is trained live as fallback.
    Returns HOLD when no model or confidence < threshold.
"""

from __future__ import annotations
import os
import time
from collections import Counter
from typing import Any

# ── Module-level state (injected by init()) ────────────────────────────────────
_log        = None   # log(msg, level="INFO")
_MODELS_DIR = ""
_price_history_1h: dict[str, list[float]] = {}

# Per-symbol last sub-model votes: {"xgb": "BUY", "rf": "BUY", "gb": "SELL"}
_last_votes: dict[str, dict[str, str]] = {}

# Loaded adapter instances (reset on reset())
_ensemble_adapter: "EnsembleAdapter | None"   = None
_bootstrap_adapter: "BootstrapDTAdapter | None" = None


# ── Injection ──────────────────────────────────────────────────────────────────

def init(log_fn, models_dir: str, price_history_1h: dict | None = None) -> None:
    """Inject shared references. Call before load()."""
    global _log, _MODELS_DIR, _price_history_1h
    global _ensemble_adapter, _bootstrap_adapter
    _log        = log_fn
    _MODELS_DIR = models_dir
    if price_history_1h is not None:
        _price_history_1h = price_history_1h   # share same dict with simplebot
    _ensemble_adapter  = EnsembleAdapter()
    _bootstrap_adapter = BootstrapDTAdapter()


def reset() -> None:
    """Clear all state — used in tests."""
    global _ensemble_adapter, _bootstrap_adapter, _last_votes
    _ensemble_adapter  = EnsembleAdapter()
    _bootstrap_adapter = BootstrapDTAdapter()
    _last_votes.clear()


# ── Load ────────────────────────────────────────────────────────────────────────

def load(tokens: dict) -> tuple[list, list]:
    """
    Load models for all tokens.
    Returns: (ensemble_loaded_list, bootstrap_loaded_list)
    """
    assert _ensemble_adapter is not None, "call init() first"
    ensemble_loaded  = []
    bootstrap_loaded = []

    for sym in tokens:
        if _ensemble_adapter.load(sym, _MODELS_DIR):
            from datetime import datetime
            data = _ensemble_adapter._data[sym]
            meta = data.get("meta", {})
            age  = (datetime.now() - datetime.fromisoformat(meta["trained_at"])).days
            is_ens = data.get("rf") is not None
            label  = "ens" if is_ens else "xgb"
            ensemble_loaded.append(
                f"{sym}({label} acc:{meta.get('accuracy',0)*100:.0f}% age:{age}d)"
            )
        else:
            if _bootstrap_adapter.load(sym, _MODELS_DIR):
                bootstrap_loaded.append(sym)

    if ensemble_loaded:
        _log(f"  🧠 PriceRise ensemble loaded: {', '.join(ensemble_loaded)}")

    total = len(ensemble_loaded) + len(bootstrap_loaded)
    if total == 0:
        _log("  ⚠️  PriceRise: no models available", "WARN")
    else:
        _log(f"  ✅ PriceRise ready: {len(ensemble_loaded)} ensemble, "
             f"{len(bootstrap_loaded)} bootstrap DT")

    return ensemble_loaded, bootstrap_loaded


# ── Predict ─────────────────────────────────────────────────────────────────────

def predict(sym: str, prices: list, volumes: list) -> str | None:
    """
    Run ensemble + bootstrap for sym.
    Returns "BUY" | "SELL" | "HOLD" | None (None = no model / no data).
    Stores sub-model votes in _last_votes[sym].
    """
    assert _ensemble_adapter is not None, "call init() first"
    h1 = _price_history_1h.get(sym, [])
    if len(h1) < 30:
        return None

    try:
        row, X = _build_feature_row(sym, h1)
    except Exception as e:
        _log(f"  PriceRise feature build error {sym}: {e}", "WARN")
        return None

    votes: dict[str, str] = {}

    # Ensemble adapter (primary)
    if _ensemble_adapter.has(sym):
        v = _ensemble_adapter.predict(sym, X)
        if v:
            votes["ensemble"] = v

    # Bootstrap adapter (fallback — only if no ensemble for this sym)
    elif _bootstrap_adapter.has(sym):
        v = _bootstrap_adapter.predict(sym, row)
        if v:
            votes["bootstrap"] = v

    _last_votes[sym] = votes

    if not votes:
        return None

    counts = Counter(votes.values())
    return counts.most_common(1)[0][0]


# ── Accuracy / precision ────────────────────────────────────────────────────────

def get_accuracy(sym: str) -> float | None:
    if _ensemble_adapter and _ensemble_adapter.has(sym):
        return _ensemble_adapter.accuracy(sym)
    if _bootstrap_adapter and _bootstrap_adapter.has(sym):
        return _bootstrap_adapter.accuracy(sym)
    return None


def get_buy_precision(sym: str) -> float | None:
    """Fraction of BUY predictions that were correct (from pkl meta)."""
    if _ensemble_adapter:
        data = _ensemble_adapter._data.get(sym)
        if data:
            return data.get("meta", {}).get("buy_precision")
    if _bootstrap_adapter and hasattr(_bootstrap_adapter, "_data"):
        data = _bootstrap_adapter._data.get(sym)
        if data:
            return data.get("meta", {}).get("buy_precision")
    return None


def get_votes(sym: str) -> dict[str, str]:
    """Last sub-model votes for sym from predict(). E.g. {"ensemble": "BUY"}."""
    return _last_votes.get(sym, {})


# ── EnsembleAdapter ─────────────────────────────────────────────────────────────

class EnsembleAdapter:
    """XGBoost + RandomForest + GradientBoosting ensemble from train_model.py .pkl."""

    _LABEL = {0: "SELL", 1: "HOLD", 2: "BUY"}

    def __init__(self):
        self._data: dict[str, Any] = {}

    def load(self, sym: str, models_dir: str) -> bool:
        import pickle
        path = os.path.join(models_dir, f"{sym}_model.pkl")
        if not os.path.exists(path):
            return False
        try:
            with open(path, "rb") as f:
                data = pickle.load(f)
            meta = data.get("meta", {})
            buy_prec = meta.get("buy_precision")
            if buy_prec is not None and buy_prec < 0.10:
                _log(f"  ⚠️  {sym} PriceRise skip: buy_precision={buy_prec*100:.0f}%"
                     f" < 10% (degenerate)", "WARN")
                return False
            self._data[sym] = data
            return True
        except Exception as e:
            _log(f"  ⚠️  PriceRise ensemble load error {sym}: {e}", "WARN")
            return False

    def predict(self, sym: str, X: Any) -> str | None:
        data = self._data.get(sym)
        if data is None:
            return None
        try:
            votes = []
            names = []
            for key in ("xgb", "rf", "gb"):
                m = data.get(key)
                if m is not None:
                    pred_i = int(m.predict(X)[0])
                    votes.append(pred_i)
                    names.append(f"{key}={self._LABEL.get(pred_i,'?')}")

            if not votes:
                model = data.get("model")
                if model is None:
                    return None
                pred  = model.predict(X)[0]
                proba = model.predict_proba(X)[0]
                conf  = max(proba)
                result = self._LABEL.get(int(pred), "HOLD")
                return "HOLD" if conf < 0.60 else result

            counts    = Counter(votes)
            max_count = max(counts.values())
            winners   = [v for v, c in counts.items() if c == max_count]
            winner    = votes[0] if votes[0] in winners else winners[0]
            result    = self._LABEL.get(winner, "HOLD")
            conf      = counts[winner] / len(votes)

            _log(f"  🤖 PriceRise {sym}: [{', '.join(names)}] → {result} "
                 f"({counts[winner]}/{len(votes)} agree)", "DEBUG")

            return "HOLD" if conf < 0.50 else result

        except Exception as e:
            _log(f"  PriceRise predict error {sym}: {e}", "WARN")
            return None

    def accuracy(self, sym: str) -> float | None:
        data = self._data.get(sym)
        return data.get("meta", {}).get("accuracy") if data else None

    def feature_cols(self, sym: str) -> list[str]:
        data = self._data.get(sym)
        return data.get("meta", {}).get("feature_cols", []) if data else []

    def has(self, sym: str) -> bool:
        return sym in self._data


# ── BootstrapDTAdapter ──────────────────────────────────────────────────────────

class BootstrapDTAdapter:
    """Lightweight Decision Tree from bootstrap_model.py. Fallback when no .pkl."""

    def __init__(self):
        self._data: dict[str, Any] = {}

    def load(self, sym: str, models_dir: str) -> bool:
        try:
            from bootstrap_model import load_bootstrap, train_bootstrap
            bt_data = load_bootstrap(sym)
            if bt_data is None:
                _log(f"  🌱 Training bootstrap DT for {sym}...")
                try:
                    train_bootstrap(sym)
                    bt_data = load_bootstrap(sym)
                except Exception as e:
                    _log(f"  ⚠️  Bootstrap training failed for {sym}: {e}", "WARN")
                    return False
            if bt_data:
                self._data[sym] = bt_data
                meta = bt_data.get("meta", {})
                _log(f"  🌳 Bootstrap DT: {sym} "
                     f"(candles={meta.get('n_candles','?')} "
                     f"trained={str(meta.get('trained_at','?'))[:10]})")
                return True
        except ImportError:
            _log("  ⚠️  bootstrap_model.py not found — bootstrap DT unavailable", "WARN")
        return False

    def predict(self, sym: str, row: dict) -> str | None:
        data = self._data.get(sym)
        if data is None:
            return None
        try:
            from bootstrap_model import predict as bt_predict
            bt_result, bt_conf = bt_predict(data, row)
            _log(f"  🌳 Bootstrap DT {sym}: {bt_result} (conf={bt_conf:.2f})", "DEBUG")
            return "HOLD" if bt_conf < 0.55 else bt_result
        except Exception as e:
            _log(f"  Bootstrap DT predict error {sym}: {e}", "WARN")
            return None

    def accuracy(self, sym: str) -> float | None:
        data = self._data.get(sym)
        return data.get("meta", {}).get("accuracy") if data else None

    def feature_cols(self, sym: str) -> list[str]:
        data = self._data.get(sym)
        return data.get("meta", {}).get("feature_cols", []) if data else []

    def has(self, sym: str) -> bool:
        return sym in self._data


# ── Feature extraction ──────────────────────────────────────────────────────────

def _build_feature_row(sym: str, h1_prices: list) -> tuple[dict, Any]:
    """
    Compute technical indicators from hourly candles.
    Returns (row_dict, DataFrame_X):
        row_dict — for bootstrap DT
        DataFrame_X — for sklearn ensemble
    """
    import pandas as pd

    feat_cols = (
        _ensemble_adapter.feature_cols(sym)  if _ensemble_adapter else []
    ) or (
        _bootstrap_adapter.feature_cols(sym) if _bootstrap_adapter else []
    )

    p   = pd.Series(h1_prices[-60:] if len(h1_prices) >= 60 else h1_prices)
    vol = pd.Series([1.0] * len(p))   # volumes not in klines cache — neutral

    def ema_s(s, span):
        return s.ewm(span=span, adjust=False).mean().iloc[-1]

    # RSI
    delta = p.diff()
    avg_g = delta.clip(lower=0).ewm(com=13, adjust=False).mean().iloc[-1]
    avg_l = (-delta.clip(upper=0)).ewm(com=13, adjust=False).mean().iloc[-1]
    rsi   = (50 if (avg_l == 0 and avg_g == 0) else
             100 if avg_l == 0 else
             100 - (100 / (1 + avg_g / avg_l)))

    # Stochastic RSI
    rsi_series = []
    for i in range(min(14, len(p) - 15)):
        sub = p.iloc[:-(14 - i)] if (14 - i) > 0 else p
        d   = sub.diff()
        ag  = d.clip(lower=0).ewm(com=13, adjust=False).mean().iloc[-1]
        al  = (-d.clip(upper=0)).ewm(com=13, adjust=False).mean().iloc[-1]
        rsi_series.append(100 - (100 / (1 + ag / al)) if al > 0 else 100)
    rsi_series.append(rsi)
    stoch_rsi = ((rsi - min(rsi_series)) / (max(rsi_series) - min(rsi_series)) * 100
                 if max(rsi_series) != min(rsi_series) else 50)

    # MACD
    ema12     = ema_s(p, 12)
    ema26     = ema_s(p, 26)
    macd      = ema12 - ema26
    macd_sig  = macd * 0.9
    macd_hist = macd - macd_sig

    # EMA cross
    ema9      = ema_s(p, 9)
    ema21     = ema_s(p, 21)
    ema_cross = (ema9 - ema21) / ema21 * 100 if ema21 else 0

    # Bollinger Bands
    sma20    = p.iloc[-20:].mean() if len(p) >= 20 else p.mean()
    std20    = p.iloc[-20:].std()  if len(p) >= 20 else p.std()
    upper_bb = sma20 + 2 * std20
    lower_bb = sma20 - 2 * std20
    bb_pos   = ((p.iloc[-1] - lower_bb) / (upper_bb - lower_bb)
                if upper_bb != lower_bb else 0.5)

    # ATR
    atr     = (p.diff().abs()).rolling(14).mean().iloc[-1] if len(p) >= 14 else 0
    atr_pct = atr / p.iloc[-1] * 100 if p.iloc[-1] > 0 else 0

    # Volume ratios
    vol_ratio = vol.iloc[-1] / vol.mean() if vol.mean() > 0 else 1.0
    vol_trend = (vol.ewm(span=5,  adjust=False).mean().iloc[-1] /
                 vol.ewm(span=20, adjust=False).mean().iloc[-1]
                 if vol.ewm(span=20, adjust=False).mean().iloc[-1] > 0 else 1.0)

    def mom(n):
        return (p.iloc[-1] - p.iloc[-n-1]) / p.iloc[-n-1] * 100 if len(p) > n else 0

    # Distance from 24h high/low
    window    = p.iloc[-24:] if len(p) >= 24 else p
    dist_high = (p.iloc[-1] - window.max()) / p.iloc[-1] * 100
    dist_low  = (p.iloc[-1] - window.min()) / p.iloc[-1] * 100

    # Candle shape
    body_size = abs(p.iloc[-1] - p.iloc[-2]) / p.iloc[-2] * 100 if len(p) >= 2 else 0

    row = {
        "rsi": rsi, "stoch_rsi": stoch_rsi,
        "macd": macd, "macd_signal": macd_sig, "macd_hist": macd_hist,
        "ema_cross": ema_cross,
        "bb_pos": bb_pos,
        "atr_pct": atr_pct,
        "vol_ratio": vol_ratio, "vol_trend": vol_trend,
        "mom_1": mom(1), "mom_3": mom(3), "mom_6": mom(6), "mom_12": mom(12),
        "dist_high": dist_high, "dist_low": dist_low,
        "body_size": body_size, "upper_wick": 0.0, "lower_wick": 0.0,
    }

    X = pd.DataFrame([{c: row.get(c, 0) for c in feat_cols}])
    return row, X
