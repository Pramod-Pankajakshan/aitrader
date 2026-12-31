#!/usr/bin/env python3
"""
run_tests.py — Run ALL SimpleBot test suites via pytest and print a summary.

Usage (from bot folder):
  python3 tests/run_tests.py          # run everything
  python3 tests/run_tests.py -v       # verbose (show each test name)
  python3 tests/run_tests.py -k dca   # filter by keyword

All args are forwarded to pytest unchanged.
"""

import sys, os, subprocess

# Ensure we run from the bot root regardless of where this script is invoked from
BOT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BOT_ROOT)

BOT_VERSION = "4.9.20"

# ── Excluded: standalone scripts with sys.exit() at module level ──────────────
# test_signals.py, test_v4238.py, test_v4311.py — crash pytest collection
# test_dca_ladder.py — imports simplebot directly (triggers keystore prompt)
# Run them standalone: python3 tests/test_signals.py

# ── Known pre-existing failures (unrelated to v4.9.9) ─────────────────────────
# test_token_refactor.py::TestTokensConfig::test_new_tier2_extended_tokens_present
# test_token_refactor.py::TestExchangeBinance::test_new_tokens_in_pairs
# test_token_refactor.py::TestSimblebotApprovedTokens::test_all_new_tokens_in_tradeable
# Reason: XTZ was removed from Binance.US (confirmed v4.9.7); tests not yet updated.

# ── All pytest-compatible test modules (37 files as of v4.9.9) ────────────────
# NOTE: test_token_refactor.py MUST run before test_manual_override.py to avoid
# exchange_binance module contamination (test_manual_override.py installs a stub
# that persists across subsequent test files in the same pytest session).
TEST_FILES = [
    # v4.9.9 regression tests (Bug 1/2/3 fixes) — run first
    "tests/test_v499.py",
    "tests/test_v4915.py",
    "tests/test_v4916.py",
    "tests/test_rally_detector.py",
    "tests/test_v4918.py",
    "tests/test_model_only.py",  # v4.9.19 — model_only mode regression guard
    "tests/test_v4920.py",       # v4.9.20 — ML data logging fixes (_uuid scoping + score-gate skips)
    "tests/test_force_sell.py",  # v4.9.22 — Force Sell UI + /api/override endpoint
    # token smoke tests — run early, needs fresh exchange_binance import
    "tests/test_v451.py",
    # exchange_binance contract tests — must be before manual_override (stub contamination)
    "tests/test_token_refactor.py",
    # core signal / scoring
    "tests/test_indicators.py",
    "tests/test_exchange.py",
    "tests/test_strategy.py",
    "tests/test_loss_prevention.py",
    "tests/test_bear_market.py",
    "tests/test_bull_reallocation.py",
    "tests/test_bug_fixes.py",
    "tests/test_dynamic_score_floor.py",
    "tests/test_manual_override.py",
    "tests/test_ml_data.py",
    "tests/test_phantom_and_score.py",
    "tests/test_real_data.py",
    "tests/test_bot_server_alert.py",
    # versioned regression suites
    "tests/test_v4310.py",
    "tests/test_v439.py",
    "tests/test_v440.py",
    "tests/test_v450.py",
    "tests/test_v453.py",
    "tests/test_v470_ml_data.py",
    "tests/test_v474.py",
    "tests/test_v475.py",
    "tests/test_v477.py",
    "tests/test_v478.py",
    "tests/test_v479.py",
    "tests/test_v480.py",
    "tests/test_v483.py",
    # risk mode (v4.9.0)
    "tests/test_risk_mode.py",
    # DCA stabilization (v4.9.2)
    "tests/test_dca_stabilization.py",
    "tests/test_dca_stabilization_scenario.py",
    # 2h entry quality labeling (v4.9.3)
    "tests/test_entry_quality.py",
    # market pulse / spike trail / profit override (v4.9.5–4.9.6)
    "tests/test_market_pulse.py",
    "tests/test_spike_trail.py",
    "tests/test_profit_override.py",
    # token decimal precision (v4.9.7)
    "tests/test_token_decimals.py",
    # train_model v4.4.1 — token health check + Binance.US fetcher
    "tests/test_train_model.py",
    # capital_manager v4.9.14 — streak-based capital allocation
    "tests/test_capital_manager.py",
    # scenario testing platform — 16 controlled market scenarios
    "tests/test_scenarios.py",
]

print()
print("╔══════════════════════════════════════════════════════════╗")
print(f"║    SimpleBot v{BOT_VERSION} — Full Test Suite ({len(TEST_FILES)} files)     ║")
print("╚══════════════════════════════════════════════════════════╝")
print()

# Forward any extra args (e.g. -v, -k keyword) to pytest
extra_args = sys.argv[1:]

cmd = [sys.executable, "-m", "pytest"] + TEST_FILES + extra_args

result = subprocess.run(cmd, cwd=BOT_ROOT)

print()
if result.returncode == 0:
    print("╔══════════════════════════════════════════════════════════╗")
    print("║  Status:  ALL PASS ✅                                    ║")
    print("╚══════════════════════════════════════════════════════════╝")
else:
    print("╔══════════════════════════════════════════════════════════╗")
    print("║  Status:  FAILURES ❌  — see output above               ║")
    print("╚══════════════════════════════════════════════════════════╝")
print()

sys.exit(result.returncode)
