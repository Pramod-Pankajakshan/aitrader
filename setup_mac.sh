#!/bin/bash
# ═══════════════════════════════════════════════════════════════
#  SimpleBot — Mac Setup Script (new machine)
#
#  Run once after cloning/copying the bot folder to Mac.
#  Usage:  cd /Users/pramod/Documents/bot && bash setup_mac.sh
# ═══════════════════════════════════════════════════════════════

set -e

BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="python3"

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  🛠  SimpleBot — Mac Setup"
echo "  Bot dir: $BOT_DIR"
echo "═══════════════════════════════════════════════════════════"
echo ""

# ── 1. Check Python 3 ──────────────────────────────────────────
echo "⚙️  Checking Python 3..."
if ! command -v python3 &>/dev/null; then
    echo "❌ python3 not found."
    echo "   Install via: brew install python3"
    echo "   Or download from: https://www.python.org/downloads/"
    exit 1
fi
PY_VER=$($PYTHON --version 2>&1)
echo "   ✅ $PY_VER"

# ── 2. Check pip3 ──────────────────────────────────────────────
echo "⚙️  Checking pip3..."
if ! command -v pip3 &>/dev/null; then
    echo "   pip3 not found — installing via ensurepip..."
    $PYTHON -m ensurepip --upgrade
fi
echo "   ✅ pip3 found"

# ── 3. Install bot runtime dependencies ────────────────────────
echo ""
echo "⚙️  Installing bot runtime dependencies..."

RUNTIME_DEPS=(
    "requests"
    "cryptography"
    "xgboost"
    "scikit-learn"
    "numpy"
    "pandas"
    "ta"
    "scipy"
    "flask"
    "python-binance"
)

for dep in "${RUNTIME_DEPS[@]}"; do
    import_name="${dep//-/_}"
    import_name="${import_name//python_binance/binance}"
    import_name="${import_name//scikit_learn/sklearn}"
    if $PYTHON -c "import $import_name" 2>/dev/null; then
        echo "   ✅ $dep (already installed)"
    else
        echo "   📦 Installing $dep..."
        pip3 install "$dep" --break-system-packages -q
        echo "   ✅ $dep installed"
    fi
done

# ── 4. Install test dependencies ───────────────────────────────
echo ""
echo "⚙️  Installing test dependencies..."

TEST_DEPS=(
    "pytest"
    "pytest-timeout"
)

for dep in "${TEST_DEPS[@]}"; do
    import_name="${dep//-/_}"
    if $PYTHON -c "import $import_name" 2>/dev/null; then
        echo "   ✅ $dep (already installed)"
    else
        echo "   📦 Installing $dep..."
        pip3 install "$dep" --break-system-packages -q
        echo "   ✅ $dep installed"
    fi
done

# ── 5. Verify key bot files exist ──────────────────────────────
echo ""
echo "⚙️  Checking bot files..."

REQUIRED_FILES=(
    "simplebot.py"
    "bot_server.py"
    "capital_manager.py"
    "rally_detector.py"
    "model_only_config.json"
    "tokens_config.py"
    "signals.py"
    "exchange_binance.py"
    "conftest.py"
    "tests/run_tests.py"
    "tests/test_signals.py"
    "PROCEDURE.md"
    "CHANGELOG.md"
)

ALL_OK=true
for f in "${REQUIRED_FILES[@]}"; do
    if [ -f "$BOT_DIR/$f" ]; then
        echo "   ✅ $f"
    else
        echo "   ❌ MISSING: $f"
        ALL_OK=false
    fi
done

if [ "$ALL_OK" = false ]; then
    echo ""
    echo "⚠️  Some files are missing. Copy them from Mint:"
    echo "   scp pramod@<mint-ip>:~/bot/<filename> $BOT_DIR/"
    echo ""
fi

# ── 6. Check keystore ──────────────────────────────────────────
echo ""
echo "⚙️  Checking keystore..."
if [ -f "$BOT_DIR/trading.keystore" ]; then
    echo "   ✅ trading.keystore found"
else
    echo "   ⚠️  trading.keystore NOT found"
    echo "   This is needed to run the bot (not needed for tests)."
    echo "   Create it with: python3 create_keystore.py"
fi

# ── 7. Quick import check ──────────────────────────────────────
echo ""
echo "⚙️  Verifying simplebot.py imports (dry run)..."
cd "$BOT_DIR"
$PYTHON -c "
import sys, types

def stub(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m

for m in ['binance','binance.client','binance.exceptions',
          'requests','sklearn','sklearn.ensemble','sklearn.tree',
          'xgboost','pandas','numpy','ta','ta.momentum','ta.trend','ta.volatility',
          'scipy','scipy.stats','bootstrap_model','capital_manager','tokens_config',
          'exchanges','exchanges.aggregator','signal_engine','ml_data']:
    if m not in sys.modules: stub(m)

tc = sys.modules['tokens_config']
tc.TRADEABLE_SYMBOLS = ['XRP']
tc.TOKEN_REGISTRY = {'XRP': ('XRPUSD','XRPUSD',2,4,1.5,1.0)}
tc.TOKEN_DATA = tc.TOKEN_REGISTRY
tc.ANALYSIS_ONLY = set()

cm = sys.modules['capital_manager']
class CM:
    def __init__(self,*a,**k): pass
    def get_trade_size(self,*a,**k): return 20.0
    def record_trade(self,*a,**k): pass
    def record_sell(self,*a,**k): pass
cm.CapitalManager = CM

import builtins, getpass
builtins.input = lambda *a,**k: 'test'
getpass.getpass = lambda *a,**k: 'test'
import simplebot
print('   ✅ simplebot.py imports OK — version:', getattr(simplebot,'BOT_VERSION','unknown'))
" 2>&1 || echo "   ⚠️  Import check failed — check output above"

# ── 8. Done ────────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  ✅ Setup complete!"
echo ""
echo "  Next steps:"
echo "    1. Run tests:  python3 tests/run_tests.py"
echo "    2. Bot runs on Mint — not on Mac"
echo "    3. To deploy to Mint: follow PROCEDURE.md"
echo "═══════════════════════════════════════════════════════════"
echo ""
