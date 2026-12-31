#!/bin/bash
# ═══════════════════════════════════════════════════════════════
#  SimpleBot — Linux Mint Startup Script
#
#  Usage:
#    ./start_bot.sh        ← Binance.US (default)
#    ./start_bot.sh G      ← Gemini
# ═══════════════════════════════════════════════════════════════

EXCHANGE="${1:-B}"
BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="python3"

if [ "$EXCHANGE" = "G" ]; then
    EXCH_NAME="Gemini"
else
    EXCH_NAME="Binance.US"
    EXCHANGE="B"
fi

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  🤖 SimpleBot — $EXCH_NAME"
echo "═══════════════════════════════════════════════════════════"
echo ""

# ── 1. Disable sleep / suspend / hibernate ─────────────────────
echo "⚙️  Disabling sleep and suspend..."
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target 2>/dev/null
echo "   ✅ Sleep targets masked"

# ── 2. Lid close does nothing (laptop) ─────────────────────────
echo "⚙️  Configuring lid-close behaviour..."
sudo sed -i 's/^#*HandleLidSwitch=.*/HandleLidSwitch=ignore/' /etc/systemd/logind.conf
sudo sed -i 's/^#*HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
grep -q "^HandleLidSwitch=" /etc/systemd/logind.conf || echo "HandleLidSwitch=ignore" | sudo tee -a /etc/systemd/logind.conf > /dev/null
sudo systemctl restart systemd-logind 2>/dev/null
echo "   ✅ Lid-close set to ignore"

# ── 3. Disable screensaver / screen lock ───────────────────────
echo "⚙️  Disabling screensaver..."
gsettings set org.cinnamon.desktop.screensaver lock-enabled false 2>/dev/null
gsettings set org.cinnamon.desktop.screensaver idle-activation-enabled false 2>/dev/null
gsettings set org.cinnamon.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' 2>/dev/null
gsettings set org.cinnamon.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing' 2>/dev/null
gsettings set org.cinnamon.settings-daemon.plugins.power idle-dim false 2>/dev/null
echo "   ✅ Screensaver disabled"

# ── 4. Keep display on ─────────────────────────────────────────
xset s off 2>/dev/null
xset -dpms 2>/dev/null
xset s noblank 2>/dev/null
echo "   ✅ Display blanking disabled"

# ── 5. Python dependencies ─────────────────────────────────────
echo ""
echo "⚙️  Checking Python dependencies..."
$PYTHON -c "import requests"     2>/dev/null || pip3 install requests     --break-system-packages -q
$PYTHON -c "import cryptography" 2>/dev/null || pip3 install cryptography --break-system-packages -q
$PYTHON -c "import xgboost"      2>/dev/null || pip3 install xgboost      --break-system-packages -q
$PYTHON -c "import sklearn"      2>/dev/null || pip3 install scikit-learn  --break-system-packages -q
$PYTHON -c "import numpy"        2>/dev/null || pip3 install numpy        --break-system-packages -q
echo "   ✅ Dependencies OK"

# ── 6. Check keystore ──────────────────────────────────────────
echo ""
if [ ! -f "$BOT_DIR/trading.keystore" ]; then
    echo "❌ trading.keystore not found!"
    echo "   Run: python3 create_keystore.py"
    exit 1
fi
echo "   ✅ Keystore found"

# ── 7. Check bot script ────────────────────────────────────────
if [ ! -f "$BOT_DIR/simplebot.py" ]; then
    echo "❌ simplebot.py not found in $BOT_DIR"
    exit 1
fi
echo "   ✅ simplebot.py found"

# ── 8. Launch ──────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  🚀 Starting SimpleBot [$EXCH_NAME] — Ctrl+C to stop"
echo "═══════════════════════════════════════════════════════════"
echo ""

cd "$BOT_DIR"
$PYTHON simplebot.py $EXCHANGE
