"""
diagnose_ml_accuracy.py
Check WHY NEAR (24%), ATOM (27%), THETA (not loaded) have low ML accuracy.
Investigates:
  1. How many training rows exist in ml_data for each token
  2. Label distribution (BUY/HOLD/SELL ratio)
  3. Whether model pkl files exist in models/
  4. Model metadata (accuracy, features, training date)
  5. TOKEN_THRESHOLDS for buy/sell labels
"""
import os, sys, sqlite3, pickle, json, glob
from pathlib import Path

BOT_DIR = Path("/Users/pramod/Documents/bot")
ML_DB   = BOT_DIR / "datastore" / "ml_data.db"
MODELS  = BOT_DIR / "models"

TOKENS = ["NEAR", "ATOM", "THETA"]  # the problem tokens
ALL_TOKENS = ["NEAR", "ATOM", "THETA", "HBAR", "XRP", "XLM", "LTC", "UNI", "AVAX", "LINK"]

# ── 1. Check ml_data.db ───────────────────────────────────────────────────────
print("=" * 70)
print("1. ml_data.db — row counts per token")
print("=" * 70)

if not ML_DB.exists():
    # Try alternate paths
    for candidate in BOT_DIR.rglob("ml_data.db"):
        ML_DB = candidate
        break
    else:
        print(f"  !! ml_data.db not found under {BOT_DIR}")
        ML_DB = None

if ML_DB:
    con = sqlite3.connect(ML_DB)
    cur = con.cursor()
    # Get tables
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    print(f"  Tables: {tables}")

    for tbl in tables:
        # Get column names
        cur.execute(f"PRAGMA table_info({tbl})")
        cols = [r[1] for r in cur.fetchall()]
        if "symbol" not in cols and "sym" not in cols:
            cur.execute(f"SELECT COUNT(*) FROM {tbl}")
            print(f"  {tbl}: {cur.fetchone()[0]} rows (no sym column)")
            continue
        sym_col = "symbol" if "symbol" in cols else "sym"
        label_col = "label" if "label" in cols else None

        print(f"\n  Table: {tbl}  (cols: {cols[:8]}...)")
        for sym in ALL_TOKENS:
            cur.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {sym_col}=?", (sym,))
            n = cur.fetchone()[0]
            if n == 0:
                continue
            if label_col:
                cur.execute(f"""
                    SELECT {label_col}, COUNT(*) FROM {tbl}
                    WHERE {sym_col}=?
                    GROUP BY {label_col}
                    ORDER BY {label_col}
                """, (sym,))
                dist = {r[0]: r[1] for r in cur.fetchall()}
                total = sum(dist.values())
                buy_pct  = dist.get("BUY",  dist.get(1, 0)) / total * 100
                sell_pct = dist.get("SELL", dist.get(2, 0)) / total * 100
                hold_pct = dist.get("HOLD", dist.get(0, 0)) / total * 100
                print(f"    {sym:<6}  {n:>6} rows  BUY={buy_pct:.1f}%  HOLD={hold_pct:.1f}%  SELL={sell_pct:.1f}%  dist={dist}")
            else:
                print(f"    {sym:<6}  {n:>6} rows")
    con.close()

# ── 2. Check model pkl files ──────────────────────────────────────────────────
print("\n" + "=" * 70)
print("2. Model .pkl files in models/")
print("=" * 70)

if MODELS.exists():
    pkl_files = sorted(MODELS.glob("*.pkl"))
    print(f"  Total pkl files: {len(pkl_files)}")
    for sym in ALL_TOKENS:
        matches = [p for p in pkl_files if sym.lower() in p.name.lower() or sym.upper() in p.name]
        if not matches:
            print(f"  {sym:<6}  NO MODEL FILE")
            continue
        for pf in matches:
            size_kb = pf.stat().st_size // 1024
            try:
                with open(pf, "rb") as f:
                    data = pickle.load(f)
                meta = data.get("meta", {}) if isinstance(data, dict) else {}
                acc = meta.get("accuracy", "N/A")
                trained = meta.get("trained_at", meta.get("timestamp", "?"))
                n_samples = meta.get("n_samples", meta.get("train_rows", "?"))
                models_k = list(data.keys()) if isinstance(data, dict) else type(data).__name__
                print(f"  {sym:<6}  {pf.name:<30}  {size_kb:>5}KB  acc={acc}  trained={trained}  n={n_samples}")
                if isinstance(data, dict) and "meta" in data:
                    print(f"         meta keys: {list(meta.keys())}")
            except Exception as e:
                print(f"  {sym:<6}  {pf.name}  ERROR: {e}")
else:
    print(f"  models/ dir not found at {MODELS}")
    # Search elsewhere
    for candidate in BOT_DIR.rglob("*.pkl"):
        sym = candidate.stem.upper()[:4]
        print(f"  Found: {candidate}")

# ── 3. Check train_model TOKEN_THRESHOLDS ────────────────────────────────────
print("\n" + "=" * 70)
print("3. ML label thresholds (ml_buy_thr, ml_sell_thr) per token")
print("=" * 70)

sys.path.insert(0, str(BOT_DIR))
try:
    from tokens_config import ML_THRESHOLDS, LABEL_LOOKAHEAD
    for sym in ALL_TOKENS:
        t = ML_THRESHOLDS.get(sym, {})
        print(f"  {sym:<6}  buy_thr={t.get('buy','?')}%  sell_thr={t.get('sell','?')}%")
except ImportError:
    print("  Could not import tokens_config")

try:
    import train_model as tm
    print(f"\n  LABEL_LOOKAHEAD: {tm.LABEL_LOOKAHEAD} candles")
    print(f"  WF_FOLDS: {tm.WF_FOLDS}")
    print(f"  MIN_ROWS / min threshold for training: check train() fn")
except Exception as e:
    print(f"  Could not import train_model: {e}")

# ── 4. Check recent training logs if any ─────────────────────────────────────
print("\n" + "=" * 70)
print("4. Recent training logs")
print("=" * 70)

log_paths = [
    BOT_DIR / "logs",
    BOT_DIR / "trainer",
    Path("/tmp/mint_logs"),
]

for lp in log_paths:
    if not lp.exists():
        continue
    for f in sorted(lp.glob("*.log"))[-5:]:
        print(f"  {f}")

# ── 5. Summarize ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("SUMMARY — Root causes to investigate")
print("=" * 70)
print("""
Hypothesis A: Not enough training rows
  → If NEAR/ATOM/THETA have < 500 rows, walk_forward_cv() can't learn
  → WF_FOLDS=5 means each test fold has < 100 rows (too little signal)

Hypothesis B: Label imbalance
  → If BUY labels are < 5% of data, classifier predicts HOLD always
  → Accuracy = % of correct HOLD predictions = looks high but useless
  → BUT actual buy_precision = 0 → degenerate guard kicks in → model skipped

Hypothesis C: Threshold too strict (2.0% in 6 candles)
  → NEAR/ATOM/THETA rarely move 2.0%+ in 6h → few BUY labels
  → Model sees 95% HOLD → learns to always predict HOLD
  → walk_forward_cv accuracy is % correct overall (HOLD correct most of time)
  → but per the degenerate guard: buy_precision < 10% → model SKIPPED

Hypothesis D: THETA has no model at all
  → pkl file simply missing → bot_ml returns None → ml_ignored
""")
print("Done.")
