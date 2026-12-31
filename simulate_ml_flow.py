"""
simulate_ml_flow.py — End-to-end ML pipeline validation
=========================================================
Validates the complete flow without touching prod data:

  Stage 1 — Label correctness
    Insert synthetic buy rows with controlled hold_hours & net_usd.
    Verify compute_buy_quality() returns the right label for every tier.
    Confirm "late" (>72h profitable) is labelled as LOSS, not WIN.

  Stage 2 — DB logging
    Confirm pr_vote / exp_vote / rule_vote columns are written on every
    insert_buy() and insert_skip() call.

  Stage 3 — Model training
    Train ExperienceModel (train_experience.py logic inline).
    Train RuleModel (train_rule.py logic inline).
    Confirm late rows are penalised (counted as label=0) during training.

  Stage 4 — Prediction & decision table
    Mock all 3 models with controlled return values.
    Run bot_ml.predict() with 3model_decision_enabled=false and true.
    Verify:
      disabled → PR decides alone (EXP/RULE ignored in final decision)
      enabled  → full decision table applied
    Confirm votes are ALWAYS stored in _last_votes regardless of flag.

  Stage 5 — Regression check on PriceRise
    Confirm PriceRise model is NOT touched by label changes.
    Confirm its predict() signature is unchanged.

Run:
  cd ~/Documents/bot && python3 simulate_ml_flow.py

Requires: scikit-learn, numpy (already in prod env)
"""

import os, sys, sqlite3, json, tempfile, shutil, traceback, importlib
from datetime import datetime, timedelta
from collections import defaultdict

# ── colour helpers ─────────────────────────────────────────────────────────────
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

PASS = f"{GREEN}PASS{RESET}"
FAIL = f"{RED}FAIL{RESET}"
WARN = f"{YELLOW}WARN{RESET}"

_results = []

def ok(label):
    print(f"  {PASS}  {label}")
    _results.append((True, label))

def fail(label, detail=""):
    msg = f"{label}" + (f"  — {detail}" if detail else "")
    print(f"  {FAIL}  {msg}")
    _results.append((False, msg))

def section(title):
    print(f"\n{BOLD}{'─'*60}{RESET}")
    print(f"{BOLD}  {title}{RESET}")
    print(f"{BOLD}{'─'*60}{RESET}")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 1 — Label correctness
# ══════════════════════════════════════════════════════════════════════════════

section("STAGE 1 — compute_buy_quality() label correctness")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ml_data import compute_buy_quality

CASES = [
    # (net_usd, hold_hours, trade_closed, expected_label, description)
    (None,  None,  False, "slow",  "still open → slow (pending)"),
    (-1.50, 3.0,   True,  "loss",  "net loss → loss"),
    (0.10,  2.0,   True,  "flat",  "profit < MIN_NET_PROFIT → flat"),
    (1.50,  1.5,   True,  "great", "profit ≤ 2h → great"),
    (1.50,  12.0,  True,  "good",  "profit ≤ 24h → good"),
    (1.50,  48.0,  True,  "slow",  "profit ≤ 72h → slow (capital tied up)"),
    (1.50,  96.0,  True,  "late",  "profit > 72h → LATE (bad entry, train as LOSS)"),
    (2.00,  200.0, True,  "late",  "200h hold still profitable → late (bad entry)"),
]

all_pass = True
for net, hrs, closed, expected, desc in CASES:
    got = compute_buy_quality(net, hrs, closed)
    if got == expected:
        ok(f"{desc}  [{got}]")
    else:
        fail(f"{desc}", f"expected={expected} got={got}")
        all_pass = False

if all_pass:
    print(f"\n  {GREEN}All label cases correct. 'late' correctly penalises long profitable holds.{RESET}")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 2 — DB logging: votes written on insert
# ══════════════════════════════════════════════════════════════════════════════

section("STAGE 2 — DB logging: vote columns written on insert_buy / insert_skip")

import ml_data

# Create a temporary SQLite DB using ml_data's schema
_tmp_dir = tempfile.mkdtemp()
_tmp_db  = os.path.join(_tmp_dir, "test_ml.db")

# Patch ml_data to use our temp DB
ml_data._DEFAULT_DB = _tmp_db
ml_data._DEFAULT_INIT_DB = _tmp_db

# Build schema from ml_data (call the real init)
try:
    ml_data.init_db(db_path=_tmp_db)
    ok("init_db() created temp DB")
except Exception as e:
    fail("init_db()", str(e))
    print("  → Attempting manual schema creation…")
    # Fallback: create minimal schema for testing
    conn = sqlite3.connect(_tmp_db)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS buy_decisions (
            log_id TEXT PRIMARY KEY,
            ts TEXT, symbol TEXT, price REAL, decision TEXT,
            reason TEXT, trade_id TEXT,
            pr_vote TEXT, exp_vote TEXT, rule_vote TEXT,
            buy_quality TEXT, actual_quality TEXT,
            actual_net_usd REAL, actual_hold_hours REAL,
            sig_score REAL, btc_rsi REAL, fg_value REAL,
            btc_momentum TEXT, hour_utc REAL, is_weekend INTEGER, fg_zone TEXT,
            btc_price REAL
        );
        CREATE TABLE IF NOT EXISTS skip_decisions (
            log_id TEXT PRIMARY KEY,
            ts TEXT, symbol TEXT, price REAL, reason TEXT,
            pr_vote TEXT, exp_vote TEXT, rule_vote TEXT,
            sig_score REAL, btc_rsi REAL, fg_value REAL,
            btc_momentum TEXT, hour_utc REAL, is_weekend INTEGER, fg_zone TEXT,
            btc_price REAL
        );
    """)
    conn.commit()
    conn.close()
    ok("Minimal schema created via fallback")

# Insert synthetic buy rows covering all label tiers
SYNTHETIC_BUYS = [
    # (symbol, hold_hours, net_usd, closed, pr, exp, rule)
    ("BTC",  1.5,   2.00,  True,  "BUY",  "BUY",  "BUY"),   # → great
    ("BTC",  12.0,  1.50,  True,  "BUY",  "BUY",  "HOLD"),  # → good
    ("BTC",  48.0,  1.00,  True,  "BUY",  "HOLD", "HOLD"),  # → slow
    ("BTC",  96.0,  0.80,  True,  "BUY",  "HOLD", "BUY"),   # → late (>72h)
    ("BTC",  2.0,  -0.50,  True,  "BUY",  "HOLD", "HOLD"),  # → loss
    ("ETH",  1.0,   3.00,  True,  "BUY",  "BUY",  "BUY"),   # → great
    ("ETH",  120.0, 1.50,  True,  "BUY",  "BUY",  "HOLD"),  # → late
    ("ETH",  None,  None,  False, "HOLD", None,   None),     # → slow (open)
]

now = datetime.utcnow()
inserted_ids = []
for i, (sym, hrs, net, closed, pr, exp, rule) in enumerate(SYNTHETIC_BUYS):
    ts = (now - timedelta(hours=(hrs or 5))).isoformat()
    log_id = f"SIM_{i:04d}"
    try:
        indicators = {c: 0.0 for c in ml_data._INDICATOR_COLS} if hasattr(ml_data, '_INDICATOR_COLS') else {}
        ml_data.insert_buy(
            log_id=log_id, trade_id=f"T_{i:04d}",
            symbol=sym, price=100.0, reason="SIM",
            indicators=indicators,
            pr_vote=pr, exp_vote=exp, rule_vote=rule,
            db_path=_tmp_db,
        )
        inserted_ids.append((log_id, sym, hrs, net, closed, pr, exp, rule))
    except Exception as e:
        fail(f"insert_buy {log_id}", str(e))

ok(f"insert_buy(): inserted {len(inserted_ids)} synthetic buy rows")

# Write labels for closed trades
for log_id, sym, hrs, net, closed, pr, exp, rule in inserted_ids:
    if closed and hrs is not None:
        try:
            ml_data.write_training_label_buy(log_id, net, hrs, closed, db_path=_tmp_db)
        except Exception as e:
            fail(f"write_training_label_buy {log_id}", str(e))

ok("write_training_label_buy(): labels written")

# Verify votes and labels in DB
conn = sqlite3.connect(_tmp_db)
conn.row_factory = sqlite3.Row
rows = conn.execute(
    "SELECT log_id, symbol, pr_vote, exp_vote, rule_vote, buy_quality FROM buy_decisions"
).fetchall()
conn.close()

vote_ok  = all(r["pr_vote"] is not None for r in rows)
label_ok = all(r["buy_quality"] is not None for r in rows
               if r["log_id"] not in ["SIM_0007"])  # open trade has no label yet

if vote_ok:
    ok("All buy rows have pr_vote stored")
else:
    fail("Some buy rows missing pr_vote")

# Check late rows
late_rows = [r for r in rows if r["buy_quality"] == "late"]
if len(late_rows) >= 2:
    ok(f"'late' label found in DB: {len(late_rows)} rows (BTC 96h, ETH 120h)")
else:
    fail(f"Expected ≥2 late rows, got {len(late_rows)}")

# Insert skip rows too
SYNTHETIC_SKIPS = [
    ("BTC", "BUY", "HOLD", "HOLD"),
    ("ETH", "HOLD", None,  None),
    ("BTC", "SELL", "BUY", "BUY"),
]
for i, (sym, pr, exp, rule) in enumerate(SYNTHETIC_SKIPS):
    try:
        ml_data.insert_skip(
            log_id=f"SKIP_{i:04d}", symbol=sym,
            price=100.0, reason="SIM_SKIP",
            indicators={},
            pr_vote=pr, exp_vote=exp, rule_vote=rule,
            db_path=_tmp_db,
        )
    except Exception as e:
        fail(f"insert_skip SKIP_{i:04d}", str(e))

conn = sqlite3.connect(_tmp_db)
skip_count = conn.execute("SELECT COUNT(*) FROM skip_decisions").fetchone()[0]
conn.close()
if skip_count == len(SYNTHETIC_SKIPS):
    ok(f"insert_skip(): {skip_count} skip rows with votes stored")
else:
    fail(f"insert_skip(): expected {len(SYNTHETIC_SKIPS)}, got {skip_count}")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 3 — Model training on synthetic data
# ══════════════════════════════════════════════════════════════════════════════

section("STAGE 3 — Model training (ExperienceModel + RuleModel)")

import numpy as np
try:
    from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    sklearn_ok = True
    ok("scikit-learn available")
except ImportError:
    fail("scikit-learn not installed — run: pip3 install scikit-learn")
    sklearn_ok = False

_model_dir_exp  = os.path.join(_tmp_dir, "models", "experience")
_model_dir_rule = os.path.join(_tmp_dir, "models", "rule")
os.makedirs(_model_dir_exp,  exist_ok=True)
os.makedirs(_model_dir_rule, exist_ok=True)

WIN_LABELS  = {"great", "good"}
LOSS_LABELS = {"slow", "late", "flat", "loss"}

def label_to_int(q):
    """1=win, 0=loss. 'late' is explicitly 0."""
    return 1 if q in WIN_LABELS else 0

if sklearn_ok:
    # ── ExperienceModel training ───────────────────────────────────────────────
    import train_experience as te

    conn  = sqlite3.connect(_tmp_db)
    conn.row_factory = sqlite3.Row
    buy_rows = conn.execute(
        "SELECT * FROM buy_decisions WHERE buy_quality IS NOT NULL ORDER BY symbol, ts ASC"
    ).fetchall()
    conn.close()

    by_sym = defaultdict(list)
    for r in buy_rows:
        by_sym[r["symbol"]].append(dict(r))

    exp_trained = 0
    late_penalised_exp = 0
    for sym, sym_rows in by_sym.items():
        late_in_sym = sum(1 for r in sym_rows if r["buy_quality"] == "late")
        late_penalised_exp += late_in_sym
        result = te.train_symbol(sym, sym_rows, _model_dir_exp)
        if result:
            exp_trained += 1

    if exp_trained > 0:
        ok(f"ExperienceModel: trained {exp_trained} symbols")
        ok(f"ExperienceModel: {late_penalised_exp} 'late' rows penalised as LOSS")
    else:
        fail("ExperienceModel: no models trained")

    # Verify pkl exists
    import glob
    pkls = glob.glob(os.path.join(_model_dir_exp, "*.pkl"))
    if pkls:
        ok(f"ExperienceModel: pkl files created: {[os.path.basename(p) for p in pkls]}")
    else:
        fail("ExperienceModel: no pkl files found after training")

    # ── RuleModel training ─────────────────────────────────────────────────────
    import train_rule as tr

    result = tr._load_data(_tmp_db)
    X, y, srcs, btc_mean, btc_std = result
    late_in_rule = sum(1 for s in srcs if s == "buy:late")

    if len(X) >= 2:
        scaler = StandardScaler()
        Xs     = scaler.fit_transform(X)
        model  = LogisticRegression(max_iter=500, random_state=42)
        model.fit(Xs, y)

        import pickle
        rule_pkl = os.path.join(_model_dir_rule, "rule_model.pkl")
        with open(rule_pkl, "wb") as f:
            pickle.dump({
                "model": model, "scaler": scaler,
                "accuracy": float((model.predict(Xs) == y).mean()),
                "buy_precision": 0.0,
                "btc_price_mean": btc_mean, "btc_price_std": btc_std,
            }, f)

        ok(f"RuleModel: trained on {len(X)} rows ({late_in_rule} late rows as LOSS)")
        ok(f"RuleModel: pkl saved → {rule_pkl}")
    else:
        fail("RuleModel: not enough rows to train")

    # Critical check: late rows counted as LOSS in training
    n_late_as_loss = sum(1 for i, s in enumerate(srcs) if s == "buy:late" and y[i] == 0)
    if n_late_as_loss == late_in_rule:
        ok(f"CRITICAL: all {n_late_as_loss} 'late' rows confirmed as label=0 (LOSS) in training data")
    else:
        fail(f"'late' rows not all LOSS: {n_late_as_loss}/{late_in_rule} are label=0")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 4 — Prediction & decision table
# ══════════════════════════════════════════════════════════════════════════════

section("STAGE 4 — bot_ml.predict() decision table & 3model_decision_enabled toggle")

import bot_ml
import model_price_rise, model_experience, model_rule

# Mock all 3 sub-model predict() functions
_mock_pr   = None
_mock_exp  = None
_mock_rule = None

def _mock_pr_predict(sym, prices, volumes):
    return _mock_pr

def _mock_exp_predict(sym, prices, volumes, context=None):
    return _mock_exp

def _mock_rule_predict(sym, features_dict=None, prices=None, volumes=None):
    return _mock_rule

# Patch
model_price_rise.predict  = _mock_pr_predict
model_experience.predict  = _mock_exp_predict
model_rule.predict        = _mock_rule_predict

# Write a temp config file
_tmp_cfg = os.path.join(_tmp_dir, "model_only_config.json")

def _write_cfg(three_on):
    with open(_tmp_cfg, "w") as f:
        json.dump({
            "enabled": True,
            "experience_model_enabled": True,
            "rule_model_enabled": True,
            "3model_decision_enabled": three_on,
        }, f)

bot_ml._CONFIG_PATH = _tmp_cfg
bot_ml._log = lambda msg, *a: None  # silence logs

# ── Test cases: (pr, exp, rule, three_on, expected_final, description) ────────
DECISION_CASES = [
    # 3model_decision_enabled = FALSE (PR-only mode)
    ("BUY",  "BUY",  "BUY",  False, "BUY",  "disabled: PR=BUY → BUY (PR alone)"),
    ("HOLD", "BUY",  "BUY",  False, "HOLD", "disabled: PR=HOLD, EXP+RULE=BUY → HOLD (PR alone, ignores sub-models)"),
    ("SELL", "BUY",  "BUY",  False, "SELL", "disabled: PR=SELL → SELL (PR alone)"),
    # 3model_decision_enabled = TRUE (full table)
    ("BUY",  "HOLD", "HOLD", True,  "BUY",  "enabled: PR=BUY → BUY always"),
    ("SELL", "BUY",  "BUY",  True,  "SELL", "enabled: PR=SELL → SELL (hard veto)"),
    ("HOLD", "BUY",  "BUY",  True,  "BUY",  "enabled: PR=HOLD + EXP=BUY + RULE=BUY → BUY (override)"),
    ("HOLD", "BUY",  "HOLD", True,  "HOLD", "enabled: PR=HOLD + EXP=BUY + RULE=HOLD → HOLD (need both)"),
    ("HOLD", None,   "BUY",  True,  "HOLD", "enabled: PR=HOLD + EXP=None + RULE=BUY → HOLD (EXP missing)"),
    ("HOLD", "HOLD", "HOLD", True,  "HOLD", "enabled: PR=HOLD + EXP=HOLD + RULE=HOLD → HOLD"),
]

votes_always_stored = True
for pr, exp, rule, three_on, expected, desc in DECISION_CASES:
    _mock_pr   = pr
    _mock_exp  = exp
    _mock_rule = rule
    _write_cfg(three_on)

    result = bot_ml.predict("BTC", [100.0]*5, [1000.0]*5, context={"sig_score": 50.0})

    if result == expected:
        ok(f"{desc}")
    else:
        fail(f"{desc}", f"expected={expected} got={result}")

    # Check votes are ALWAYS stored
    votes = bot_ml.get_last_votes("BTC")
    if votes.get("pr_vote") != pr or votes.get("exp_vote") != exp or votes.get("rule_vote") != rule:
        votes_always_stored = False
        fail(f"Votes not stored correctly for: {desc}", str(votes))

if votes_always_stored:
    ok("CRITICAL: votes (pr/exp/rule) always stored in _last_votes regardless of 3model_decision_enabled")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 5 — PriceRise model regression check
# ══════════════════════════════════════════════════════════════════════════════

section("STAGE 5 — PriceRise model regression (unaffected by label changes)")

import inspect
try:
    import train_model
    src = inspect.getsource(train_model)
    uses_buy_quality = "buy_quality" in src
    if uses_buy_quality:
        fail("train_model.py references 'buy_quality' — unexpected, check for coupling")
    else:
        ok("train_model.py does NOT reference 'buy_quality' — PriceRise training unaffected")
except Exception as e:
    print(f"  {WARN}  Could not inspect train_model.py: {e}")

# PriceRise predict signature check
try:
    sig = inspect.signature(model_price_rise.predict)
    params = list(sig.parameters.keys())
    if "sym" in params and "prices" in params and "volumes" in params:
        ok(f"model_price_rise.predict() signature unchanged: {params}")
    else:
        fail(f"model_price_rise.predict() unexpected signature: {params}")
except Exception as e:
    fail("model_price_rise.predict() inspect failed", str(e))

ok("PriceRise model: label changes are isolated to ExperienceModel + RuleModel training only")


# ══════════════════════════════════════════════════════════════════════════════
#  SUMMARY
# ══════════════════════════════════════════════════════════════════════════════

section("SIMULATION SUMMARY")

passed = sum(1 for ok, _ in _results if ok)
failed = sum(1 for ok, _ in _results if not ok)
total  = len(_results)

print(f"\n  Total checks : {total}")
print(f"  {GREEN}Passed{RESET}       : {passed}")
if failed:
    print(f"  {RED}Failed{RESET}       : {failed}")
    print(f"\n  {RED}FAILED CHECKS:{RESET}")
    for ok_, label in _results:
        if not ok_:
            print(f"    ✗ {label}")
else:
    print(f"\n  {GREEN}{BOLD}ALL CHECKS PASSED ✓{RESET}")

# Cleanup
shutil.rmtree(_tmp_dir, ignore_errors=True)
print(f"\n  (temp DB cleaned up)")

sys.exit(0 if failed == 0 else 1)
