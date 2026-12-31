#!/bin/bash
# setup_bot_mac.sh — Bot project Mac setup script
# Run this on a fresh Mac to get the bot dev environment ready
# Usage: chmod +x setup_bot_mac.sh && ./setup_bot_mac.sh

set -e  # exit on any error

echo "========================================"
echo "  Bot Project — Mac Setup"
echo "========================================"

# ── 1. Homebrew ───────────────────────────────────────────────────────────────
echo ""
echo "[1/7] Checking Homebrew..."
if ! command -v brew &>/dev/null; then
    echo "  Installing Homebrew..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    # Apple Silicon path
    if [ -f /opt/homebrew/bin/brew ]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
        echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
    fi
else
    echo "  ✅ Homebrew already installed"
fi

# ── 2. Python 3 ───────────────────────────────────────────────────────────────
echo ""
echo "[2/7] Checking Python 3..."
if ! command -v python3 &>/dev/null; then
    echo "  Installing Python 3..."
    brew install python3
else
    PYVER=$(python3 --version)
    echo "  ✅ $PYVER already installed"
fi

# ── 3. Bot folder ─────────────────────────────────────────────────────────────
echo ""
echo "[3/7] Checking bot folder..."
BOT_DIR="$HOME/Documents/bot"
if [ ! -d "$BOT_DIR" ]; then
    echo "  Creating $BOT_DIR..."
    mkdir -p "$BOT_DIR"
    mkdir -p "$BOT_DIR/tests"
    mkdir -p "$BOT_DIR/models"
    mkdir -p "$BOT_DIR/data"
    mkdir -p "$BOT_DIR/logs"
    mkdir -p "$BOT_DIR/readme"
    echo "  ✅ Bot folder created"
    echo ""
    echo "  ⚠️  Bot folder was empty — you need to pull files from Mint:"
    echo "  scp -r pramod@<MINT_IP>:~/bot/* $BOT_DIR/"
else
    echo "  ✅ Bot folder exists at $BOT_DIR"
    echo "  Contents:"
    ls "$BOT_DIR" | sed 's/^/    /'
fi

# ── 4. Python packages ────────────────────────────────────────────────────────
echo ""
echo "[4/7] Installing Python packages..."

pip3 install --upgrade pip --quiet

PACKAGES=(
    "requests"
    "flask"
    "flask-cors"
    "pandas"
    "numpy"
    "scikit-learn"
    "xgboost"
    "joblib"
    "python-dotenv"
    "pytest"
    "pytest-mock"
    "websocket-client"
    "cryptography"
    "pytz"
    "tabulate"
)

for pkg in "${PACKAGES[@]}"; do
    if python3 -c "import ${pkg//-/_}" &>/dev/null 2>&1 || \
       python3 -c "import $(echo $pkg | tr '-' '_' | cut -d'[' -f1)" &>/dev/null 2>&1; then
        echo "  ✅ $pkg"
    else
        echo "  Installing $pkg..."
        pip3 install "$pkg" --quiet
        echo "  ✅ $pkg installed"
    fi
done

# ── 5. Verify key imports ─────────────────────────────────────────────────────
echo ""
echo "[5/7] Verifying key imports..."

python3 - <<'PYCHECK'
import sys
checks = [
    ("requests",    "requests"),
    ("flask",       "flask"),
    ("pandas",      "pandas"),
    ("numpy",       "numpy"),
    ("sklearn",     "scikit-learn"),
    ("xgboost",     "xgboost"),
    ("joblib",      "joblib"),
    ("pytest",      "pytest"),
]
failed = []
for mod, name in checks:
    try:
        __import__(mod)
        print(f"  ✅ {name}")
    except ImportError:
        print(f"  ❌ {name} MISSING")
        failed.append(name)

if failed:
    print(f"\n  ⚠️  Missing packages: {', '.join(failed)}")
    print("  Run: pip3 install " + " ".join(failed))
    sys.exit(1)
else:
    print("\n  All imports OK")
PYCHECK

# ── 6. Run test suite (if bot files exist) ────────────────────────────────────
echo ""
echo "[6/7] Checking test suite..."
if [ -f "$BOT_DIR/tests/run_tests.py" ]; then
    echo "  Running tests..."
    cd "$BOT_DIR"
    python3 tests/run_tests.py
    echo "  ✅ Test suite passed"
else
    echo "  ⚠️  tests/run_tests.py not found — skipping (pull files from Mint first)"
fi

# ── 7. Summary ────────────────────────────────────────────────────────────────
echo ""
echo "========================================"
echo "  Setup complete!"
echo "========================================"
echo ""
echo "  Bot folder : $BOT_DIR"
echo "  Python     : $(python3 --version)"
echo "  pip        : $(pip3 --version | cut -d' ' -f1-2)"
echo ""

if [ ! -f "$BOT_DIR/simplebot.py" ]; then
    echo "  ⚠️  NEXT STEP: Pull files from Mint:"
    echo ""
    echo "  scp pramod@<MINT_IP>:~/bot/simplebot.py        $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/bot_server.py       $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/capital_manager.py  $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/rally_detector.py   $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/signal_engine.py    $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/ml_data.py          $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/exchange_binance.py $BOT_DIR/"
    echo "  scp pramod@<MINT_IP>:~/bot/tokens_config.py    $BOT_DIR/"
    echo "  scp -r pramod@<MINT_IP>:~/bot/tests/           $BOT_DIR/"
    echo "  scp -r pramod@<MINT_IP>:~/bot/models/          $BOT_DIR/"
    echo ""
    echo "  Then re-run: ./setup_bot_mac.sh"
else
    echo "  ✅ simplebot.py present — you're ready to dev"
    echo ""
    echo "  Run tests : cd $BOT_DIR && python3 tests/run_tests.py"
fi
echo ""
