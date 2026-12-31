#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# run_all.sh — SimpleBot full validation: unit tests + scenario tests
#
# Usage:
#   ./tests/run_all.sh              # run everything
#   ./tests/run_all.sh --fast       # skip backtest scenarios (Part 1), live bot only
#   ./tests/run_all.sh --unit       # unit tests only  (uses run_tests.py)
#   ./tests/run_all.sh --scenarios  # scenarios only   (test_scenarios.py)
#
# Exit code: 0 = all passed, 1 = any failures
# ─────────────────────────────────────────────────────────────────────────────

cd "$(dirname "$0")/.."   # always run from bot root

# ── Parse flags ───────────────────────────────────────────────────────────────
SKIP_UNIT=false; SKIP_SCENARIOS=false; FAST=false
for arg in "$@"; do
  case "$arg" in
    --fast)      FAST=true ;;
    --unit)      SKIP_SCENARIOS=true ;;
    --scenarios) SKIP_UNIT=true ;;
  esac
done

# ── Colours ───────────────────────────────────────────────────────────────────
G='\033[0;32m'; R='\033[0;31m'; C='\033[0;36m'; N='\033[0m'

echo
printf "${C}╔══════════════════════════════════════════════════════╗\n"
printf "║       SimpleBot — Full Validation Suite              ║\n"
printf "║  Unit Tests + Scenario Tests (backtest + live bot)   ║\n"
printf "╚══════════════════════════════════════════════════════╝${N}\n"

UNIT_EXIT=0; SCENARIO_EXIT=0

# ── PART A: Unit Tests ────────────────────────────────────────────────────────
if ! $SKIP_UNIT; then
  echo
  printf "${C}══  PART A — Unit Tests (run_tests.py)  ══════════════${N}\n"
  python3 tests/run_tests.py
  UNIT_EXIT=$?
fi

# ── PART B: Scenario Tests ─────────────────────────────────────────────────────
if ! $SKIP_SCENARIOS; then
  echo
  if $FAST; then
    printf "${C}══  PART B — Scenario Tests (live bot only)  ═════════${N}\n"
    python3 -m pytest tests/test_scenarios.py -k TestTradingScenarios -v --tb=short
  else
    printf "${C}══  PART B — Scenario Tests (backtest + live bot)  ═══${N}\n"
    python3 -m pytest tests/test_scenarios.py -v --tb=short
  fi
  SCENARIO_EXIT=$?
fi

# ── Summary ───────────────────────────────────────────────────────────────────
echo
printf "${C}══════════════════════════════════════════════════════\n  SUMMARY\n══════════════════════════════════════════════════════${N}\n\n"

OVERALL=0
if ! $SKIP_UNIT; then
  if [ "$UNIT_EXIT" -eq 0 ]; then printf "  Unit tests:      ${G}PASS ✅${N}\n"
  else printf "  Unit tests:      ${R}FAIL ❌${N}\n"; OVERALL=1; fi
fi
if ! $SKIP_SCENARIOS; then
  if [ "$SCENARIO_EXIT" -eq 0 ]; then printf "  Scenario tests:  ${G}PASS ✅${N}\n"
  else printf "  Scenario tests:  ${R}FAIL ❌${N}\n"; OVERALL=1; fi
fi
echo
if [ "$OVERALL" -eq 0 ]; then printf "  ${G}✅  ALL SUITES PASSED${N}\n"
else printf "  ${R}❌  ONE OR MORE SUITES FAILED${N}\n"; fi
echo
exit $OVERALL
