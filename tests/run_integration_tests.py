#!/usr/bin/env python3
"""
run_integration_tests.py — Run SimpleBot INTEGRATION tests separately from unit tests.

Integration tests replay real market data through actual bot functions.
They require data files to be present and may take longer to run.

Usage (from bot folder):
  SIMPLEBOT_TEST_MODE=1 python3 tests/run_integration_tests.py
  SIMPLEBOT_TEST_MODE=1 python3 tests/run_integration_tests.py -v
  SIMPLEBOT_TEST_MODE=1 python3 tests/run_integration_tests.py -k xrp

All args are forwarded to pytest unchanged.

Add new integration tests here (NOT in run_tests.py).
"""

import sys, os, subprocess

os.environ.setdefault("SIMPLEBOT_TEST_MODE", "1")

BOT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BOT_ROOT)

BOT_VERSION = "4.9.9"

# ── Integration test registry ─────────────────────────────────────────────────
# Each entry: (file, required_data_file_or_None, description)
INTEGRATION_TESTS = [
    (
        "tests/test_xrp_backtest.py",
        "data/xrp_aug18_26_minutely.csv",
        "XRP Aug 18–26 minutely replay — detect_falling_knife + stabilization + score + sell",
    ),
    # Add future integration tests here, e.g.:
    # (
    #     "tests/test_sol_backtest.py",
    #     "data/sol_aug18_26_minutely.csv",
    #     "SOL Aug 18–26 minutely replay",
    # ),
]

# ── Pre-flight: check which tests can run ─────────────────────────────────────
runnable  = []
skipped   = []

for test_file, data_dep, desc in INTEGRATION_TESTS:
    if data_dep and not os.path.exists(os.path.join(BOT_ROOT, data_dep)):
        skipped.append((test_file, data_dep, desc))
    else:
        runnable.append((test_file, data_dep, desc))

# ── Banner ────────────────────────────────────────────────────────────────────
print()
print("╔══════════════════════════════════════════════════════════╗")
print(f"║  SimpleBot v{BOT_VERSION} — Integration Test Suite             ║")
print(f"║  {len(runnable)} runnable  |  {len(skipped)} skipped (missing data)          ║")
print("╚══════════════════════════════════════════════════════════╝")
print()

for test_file, _, desc in runnable:
    print(f"  ✅  {os.path.basename(test_file)}")
    print(f"      {desc}")
    print()

for test_file, data_dep, desc in skipped:
    print(f"  ⏭️   SKIP  {os.path.basename(test_file)}")
    print(f"      Missing: {data_dep}")
    print(f"      Run the fetch script first to generate this data file.")
    print()

if not runnable:
    print("  No integration tests can run — fetch the required data files first.")
    print()
    sys.exit(0)

# ── Run ───────────────────────────────────────────────────────────────────────
extra_args  = sys.argv[1:]
test_files  = [t[0] for t in runnable]

cmd = [sys.executable, "-m", "pytest", "-s"] + test_files + extra_args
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
