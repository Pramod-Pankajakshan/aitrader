"""
train_experience.py — Train ExperienceModel per-symbol classifiers
===================================================================
Reads buy_decisions from ml_decisions.db, builds per-symbol sklearn models,
saves {sym}_experience.pkl to models/experience/.

Label mapping (from compute_buy_quality):
  great → 1  WIN  (profit within 2h)
  good  → 1  WIN  (profit within 24h)
  slow  → 0  LOSS (profit but capital tied up >24h, ≤72h)
  late  → 0  LOSS (profit but held >72h — BAD ENTRY, model MUST learn to avoid this)
  flat  → 0  LOSS (tiny profit)
  loss  → 0  LOSS (net loss)

"late" is intentionally penalised: a trade that took >72h to profit means the
entry timing was wrong. Even though money was made, the model should NOT learn
this was a good decision.

No minimum row threshold — train on whatever data exists per symbol.

Usage:
  python3 train_experience.py [--db PATH] [--out DIR] [--symbols BTC ETH ...]
"""

import argparse
import os
import pickle
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import precision_score
from sklearn.preprocessing import StandardScaler

# ── Constants matching model_experience.py ─────────────────────────────────────
ROLLING_WINDOW  = 20
RECENT_STREAK_N = 5
MOMENTUM_MAP    = {"up": 1.0, "down": -1.0, "flat": 0.0, None: 0.0, "": 0.0}

# Labels trained as WIN (1)
WIN_LABELS  = {"great", "good"}
# Labels trained as LOSS (0) — includes "late" explicitly
LOSS_LABELS = {"slow", "late", "flat", "loss"}

# ── DB resolution ──────────────────────────────────────────────────────────────
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
_DB_CANDIDATES = [
    os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db"),
    os.path.join(_BOT_DIR, "datastore", "training", "ml_decisions.db"),
    os.path.join(_BOT_DIR, "datastore", "ml_decisions.db"),
]
_DEFAULT_DB  = next((p for p in _DB_CANDIDATES if os.path.exists(p)), _DB_CANDIDATES[0])
_DEFAULT_OUT = os.path.join(_BOT_DIR, "models", "experience")


def _is_win(quality: str) -> int:
    """
    1 = win (great or good — profitable exit, timely).
    0 = loss (slow / late / flat / loss).
    "late" is explicitly 0 — profitable but >72h hold = bad entry, do not reward.
    """
    return 1 if quality in WIN_LABELS else 0


def _load_data(db_path: str, symbols: list | None = None) -> dict:
    """
    Returns {sym: [row, ...]} where each row is a sqlite3.Row.
    Only rows with buy_quality IS NOT NULL are included.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    if symbols:
        placeholders = ",".join("?" * len(symbols))
        rows = conn.execute(f"""
            SELECT symbol, ts, buy_quality, actual_hold_hours,
                   sig_score, btc_rsi, fg_value, btc_momentum,
                   hour_utc, is_weekend, fg_zone
            FROM buy_decisions
            WHERE buy_quality IS NOT NULL
              AND symbol IN ({placeholders})
            ORDER BY symbol, ts ASC
        """, symbols).fetchall()
    else:
        rows = conn.execute("""
            SELECT symbol, ts, buy_quality, actual_hold_hours,
                   sig_score, btc_rsi, fg_value, btc_momentum,
                   hour_utc, is_weekend, fg_zone
            FROM buy_decisions
            WHERE buy_quality IS NOT NULL
            ORDER BY symbol, ts ASC
        """).fetchall()
    conn.close()

    by_sym = defaultdict(list)
    for r in rows:
        by_sym[r["symbol"]].append(dict(r))
    return dict(by_sym)


def _build_features_for_row(i: int, history: list, row: dict) -> list:
    """
    Build the same feature vector as model_experience._build_features().
    Uses history up to (but not including) row i to avoid lookahead.
    """
    past    = history[:i]
    window  = past[-ROLLING_WINDOW:]
    win_rate = sum(1 for r in window if _is_win(r["buy_quality"])) / max(len(window), 1)
    avg_hold = sum(r.get("actual_hold_hours") or 0 for r in window) / max(len(window), 1)
    streak_rows = past[-RECENT_STREAK_N:]
    streak  = sum(1 if _is_win(r["buy_quality"]) else -1 for r in streak_rows)

    last_win_ts = next(
        (r["ts"] for r in reversed(past) if _is_win(r["buy_quality"])), None
    )
    if last_win_ts:
        try:
            dt_win     = datetime.fromisoformat(last_win_ts.replace("Z", ""))
            days_since = max((datetime.utcnow() - dt_win).total_seconds() / 86400, 0)
        except Exception:
            days_since = 7.0
    else:
        days_since = 14.0

    # Context features (stored as indicator columns at buy time)
    mom_val = MOMENTUM_MAP.get(row.get("btc_momentum"), 0.0)
    try:
        hour = float(row.get("hour_utc") or datetime.utcnow().hour)
    except Exception:
        hour = 0.0

    return [
        win_rate,
        avg_hold,
        float(streak),
        days_since,
        float(row.get("sig_score") or 0.0),
        float(row.get("btc_rsi") or 50.0),
        float(row.get("fg_value") or 50.0),
        mom_val,
        hour,
        float(row.get("is_weekend") or 0.0),
        float(len(past)),
    ]


def train_symbol(sym: str, rows: list, out_dir: str) -> dict | None:
    """Train one per-symbol model. Returns summary dict or None if skipped."""
    n = len(rows)
    print(f"  [{sym}] {n} labelled rows", end="  ")

    # Count label distribution
    label_counts = defaultdict(int)
    for r in rows:
        label_counts[r["buy_quality"]] += 1
    late_count = label_counts.get("late", 0)
    print(f"labels={dict(label_counts)}", end="  ")

    X, y = [], []
    for i, row in enumerate(rows):
        feat = _build_features_for_row(i, rows, row)
        X.append(feat)
        y.append(_is_win(row["buy_quality"]))

    X = np.array(X, dtype=float)
    y = np.array(y, dtype=int)

    if len(X) < 2:
        print("SKIP (need ≥2 rows)")
        return None

    # Scale features
    scaler = StandardScaler()
    Xs     = scaler.fit_transform(X)

    # Choose model based on data size
    if len(X) >= 20:
        model = GradientBoostingClassifier(n_estimators=50, max_depth=3, random_state=42)
    elif len(X) >= 8:
        model = RandomForestClassifier(n_estimators=30, max_depth=3, random_state=42)
    else:
        model = LogisticRegression(max_iter=500, random_state=42)

    model.fit(Xs, y)

    y_pred    = model.predict(Xs)
    n_buy     = int(y.sum())
    n_correct = int((y_pred == y).sum())
    accuracy  = n_correct / len(y)

    buy_prec  = None
    if n_buy > 0:
        try:
            buy_prec = float(precision_score(y, y_pred, zero_division=0))
        except Exception:
            pass

    data = {
        "model":          model,
        "scaler":         scaler,
        "accuracy":       accuracy,
        "buy_precision":  buy_prec or 0.0,
        "n_rows":         n,
        "n_wins":         n_buy,
        "late_penalised": late_count,
        "trained_at":     datetime.utcnow().isoformat(),
        "win_labels":     sorted(WIN_LABELS),
        "loss_labels":    sorted(LOSS_LABELS),
    }

    os.makedirs(out_dir, exist_ok=True)
    pkl_path = os.path.join(out_dir, f"{sym}_experience.pkl")
    with open(pkl_path, "wb") as f:
        pickle.dump(data, f)

    print(f"acc={accuracy:.1%} buy_prec={buy_prec:.1%} late_penalised={late_count} → {pkl_path}")
    return data


def main():
    ap = argparse.ArgumentParser(description="Train ExperienceModel per-symbol classifiers")
    ap.add_argument("--db",      default=_DEFAULT_DB,  help="Path to ml_decisions.db")
    ap.add_argument("--out",     default=_DEFAULT_OUT, help="Output dir for .pkl files")
    ap.add_argument("--symbols", nargs="*",            help="Limit to specific symbols")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"ERROR: DB not found: {args.db}", file=sys.stderr)
        sys.exit(1)

    print(f"Loading data from: {args.db}")
    by_sym = _load_data(args.db, args.symbols)

    if not by_sym:
        print("No labelled buy rows found.", file=sys.stderr)
        sys.exit(1)

    print(f"Found {sum(len(v) for v in by_sym.values())} rows across {len(by_sym)} symbols\n")
    print(f"Label key:  great/good=WIN(1)  slow/late/flat/loss=LOSS(0)")
    print(f"  *** late = profitable but >72h hold = BAD ENTRY → penalised as LOSS ***\n")

    results = {}
    for sym in sorted(by_sym):
        res = train_symbol(sym, by_sym[sym], args.out)
        if res:
            results[sym] = res

    print(f"\n✅ Trained {len(results)}/{len(by_sym)} symbols → {args.out}")
    if results:
        avg_acc = sum(r["accuracy"] for r in results.values()) / len(results)
        total_late = sum(r["late_penalised"] for r in results.values())
        print(f"   avg accuracy: {avg_acc:.1%}  |  total late-penalised rows: {total_late}")


if __name__ == "__main__":
    main()
