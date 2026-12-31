"""
train_rule.py — Train global RuleModel (market-condition classifier)
=====================================================================
Reads BOTH buy_decisions AND skip_decisions from ml_decisions.db.
Trains a single global model (not per-symbol) on market-context features.

Label mapping:
  buy_decisions  buy_quality:
    great → 1  WIN
    good  → 1  WIN
    slow  → 0  LOSS (capital tied up >24h ≤72h)
    late  → 0  LOSS  *** bad entry — profitable but >72h hold, MUST penalise ***
    flat  → 0  LOSS
    loss  → 0  LOSS

  skip_decisions:
    All skips → 0  (model skipped — implied HOLD/not-buy)

  NOTE: a "late" labelled buy is intentionally penalised as LOSS.
  The RuleModel must learn that market conditions leading to very long
  holds (>72h) are BAD conditions, even if the trade eventually made money.

Features (same as model_rule.predict):
  sig_score, btc_rsi, fg_value, btc_momentum, fg_zone,
  hour_utc, is_weekend, btc_price_norm

Usage:
  python3 train_rule.py [--db PATH] [--out DIR]
"""

import argparse
import os
import pickle
import sqlite3
import sys
from datetime import datetime

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import precision_score, classification_report
from sklearn.preprocessing import StandardScaler

# ── Constants matching model_rule.py ───────────────────────────────────────────
MOMENTUM_MAP = {"up": 1.0, "down": -1.0, "flat": 0.0, None: 0.0, "": 0.0}
FG_ZONE_MAP  = {
    "extreme_fear": 0.0, "fear": 1.0, "neutral": 2.0,
    "greed": 3.0, "extreme_greed": 4.0, None: 2.0, "": 2.0
}

WIN_LABELS  = {"great", "good"}
LOSS_LABELS = {"slow", "late", "flat", "loss"}

# ── DB / output paths ──────────────────────────────────────────────────────────
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
_DB_CANDIDATES = [
    os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db"),
    os.path.join(_BOT_DIR, "datastore", "training", "ml_decisions.db"),
    os.path.join(_BOT_DIR, "datastore", "ml_decisions.db"),
]
_DEFAULT_DB  = next((p for p in _DB_CANDIDATES if os.path.exists(p)), _DB_CANDIDATES[0])
_DEFAULT_OUT = os.path.join(_BOT_DIR, "models", "rule")


def _row_to_features(row: dict, btc_mean: float, btc_std: float) -> list:
    """Extract the same 8 features as model_rule.predict()."""
    btc_raw  = float(row.get("btc_price") or btc_mean)
    btc_norm = (btc_raw - btc_mean) / max(btc_std, 1.0)

    try:
        hour = float(row.get("hour_utc") or 0.0)
    except Exception:
        hour = 0.0

    return [
        float(row.get("sig_score") or 0.0),
        float(row.get("btc_rsi") or 50.0),
        float(row.get("fg_value") or 50.0),
        MOMENTUM_MAP.get(row.get("btc_momentum"), 0.0),
        FG_ZONE_MAP.get(row.get("fg_zone"), 2.0),
        hour,
        float(row.get("is_weekend") or 0.0),
        btc_norm,
    ]


def _load_data(db_path: str):
    """
    Returns X (features), y (labels), label_sources (list of str for debugging).
    Combines buy_decisions (labelled) + skip_decisions (all label=0).
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # Buy rows — only those with a quality label
    buy_rows = conn.execute("""
        SELECT 'buy' AS src, symbol, ts, buy_quality,
               sig_score, btc_rsi, fg_value, btc_momentum,
               fg_zone, hour_utc, is_weekend, btc_price
        FROM buy_decisions
        WHERE buy_quality IS NOT NULL
        ORDER BY ts ASC
    """).fetchall()

    # Skip rows — all of them are label=0 (model said skip = not-buy)
    skip_rows = conn.execute("""
        SELECT 'skip' AS src, symbol, ts, NULL AS buy_quality,
               sig_score, btc_rsi, fg_value, btc_momentum,
               fg_zone, hour_utc, is_weekend, btc_price
        FROM skip_decisions
        ORDER BY ts ASC
    """).fetchall()

    conn.close()

    all_rows = [dict(r) for r in buy_rows] + [dict(r) for r in skip_rows]

    if not all_rows:
        return np.array([]), np.array([]), []

    # Compute BTC price normalisation from all rows
    btc_prices = [float(r.get("btc_price") or 0) for r in all_rows if r.get("btc_price")]
    btc_mean   = float(np.mean(btc_prices)) if btc_prices else 50000.0
    btc_std    = float(np.std(btc_prices))  if btc_prices else 10000.0

    X, y, srcs = [], [], []
    for r in all_rows:
        feat = _row_to_features(r, btc_mean, btc_std)
        X.append(feat)

        if r["src"] == "buy":
            quality = r.get("buy_quality") or ""
            label   = 1 if quality in WIN_LABELS else 0
            srcs.append(f"buy:{quality}")
        else:
            label = 0
            srcs.append("skip")
        y.append(label)

    return np.array(X, dtype=float), np.array(y, dtype=int), srcs, btc_mean, btc_std


def main():
    ap = argparse.ArgumentParser(description="Train global RuleModel classifier")
    ap.add_argument("--db",  default=_DEFAULT_DB,  help="Path to ml_decisions.db")
    ap.add_argument("--out", default=_DEFAULT_OUT, help="Output dir for rule_model.pkl")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"ERROR: DB not found: {args.db}", file=sys.stderr)
        sys.exit(1)

    print(f"Loading from: {args.db}")
    result = _load_data(args.db)
    X, y, srcs, btc_mean, btc_std = result

    if len(X) == 0:
        print("No rows found.", file=sys.stderr)
        sys.exit(1)

    n_buy_rows  = sum(1 for s in srcs if s.startswith("buy:"))
    n_skip_rows = sum(1 for s in srcs if s == "skip")
    n_wins      = int(y.sum())
    n_late      = sum(1 for s in srcs if s == "buy:late")

    print(f"Total rows: {len(X)} ({n_buy_rows} buys + {n_skip_rows} skips)")
    print(f"  wins (great+good): {n_wins}  |  losses: {len(y)-n_wins}")
    print(f"  *** late (>72h profit, penalised as LOSS): {n_late} rows ***")

    if len(X) < 2:
        print("ERROR: need at least 2 rows", file=sys.stderr)
        sys.exit(1)

    # Scale
    scaler = StandardScaler()
    Xs     = scaler.fit_transform(X)

    # Choose model by data volume
    if len(X) >= 200:
        model = GradientBoostingClassifier(n_estimators=100, max_depth=4, random_state=42)
    elif len(X) >= 50:
        model = RandomForestClassifier(n_estimators=50, max_depth=4, random_state=42)
    else:
        model = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)

    print(f"\nTraining {model.__class__.__name__} on {len(X)} rows…")
    model.fit(Xs, y)

    y_pred    = model.predict(Xs)
    accuracy  = float((y_pred == y).mean())
    buy_prec  = float(precision_score(y, y_pred, zero_division=0))

    print(f"\nTrain-set accuracy: {accuracy:.1%}  |  buy_precision: {buy_prec:.1%}")
    print(classification_report(y, y_pred, target_names=["hold/loss", "buy/win"]))

    os.makedirs(args.out, exist_ok=True)
    pkl_path = os.path.join(args.out, "rule_model.pkl")
    data = {
        "model":           model,
        "scaler":          scaler,
        "accuracy":        accuracy,
        "buy_precision":   buy_prec,
        "btc_price_mean":  btc_mean,
        "btc_price_std":   btc_std,
        "n_rows":          len(X),
        "n_wins":          n_wins,
        "late_penalised":  n_late,
        "trained_at":      datetime.utcnow().isoformat(),
        "win_labels":      sorted(WIN_LABELS),
        "loss_labels":     sorted(LOSS_LABELS),
        "features":        ["sig_score","btc_rsi","fg_value","btc_momentum",
                            "fg_zone","hour_utc","is_weekend","btc_price_norm"],
    }
    with open(pkl_path, "wb") as f:
        pickle.dump(data, f)

    print(f"\n✅ Saved: {pkl_path}")
    print(f"   late rows penalised as LOSS: {n_late}")
    print(f"   BTC price norm: mean={btc_mean:.0f} std={btc_std:.0f}")


if __name__ == "__main__":
    main()
