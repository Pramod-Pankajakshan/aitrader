#!/bin/bash
# setup_cron.sh — Install SimpleBot weekly retraining cron jobs
# Run this once on Linux Mint after deploying the bot.
#
# Usage:
#   bash ~/Documents/bot/cron/setup_cron.sh

BOT_DIR="$HOME/Documents/bot"
PYTHON="python3"
LOG="$BOT_DIR/train.log"

echo "═══════════════════════════════════════════"
echo "  SimpleBot — Cron Setup"
echo "═══════════════════════════════════════════"

# Verify bot directory exists
if [ ! -f "$BOT_DIR/simplebot.py" ]; then
    echo "❌ Bot not found at $BOT_DIR — check path and try again"
    exit 1
fi
echo "✅ Bot directory found: $BOT_DIR"

# Verify python3 exists
if ! command -v $PYTHON &>/dev/null; then
    echo "❌ python3 not found — install it first"
    exit 1
fi
echo "✅ python3 found: $(which $PYTHON)"

# Verify scripts exist
for script in label_trades.py weekly_train.py; do
    if [ ! -f "$BOT_DIR/$script" ]; then
        echo "❌ Missing: $BOT_DIR/$script"
        exit 1
    fi
    echo "✅ Found: $script"
done

echo ""
echo "── Installing cron jobs ──────────────────"

# Build the two cron lines
CRON_LABEL="# SimpleBot retraining (every 2 days)"
CRON_1="0 1 */2 * * cd $BOT_DIR && $PYTHON label_trades.py --apply >> $LOG 2>&1"
CRON_2="0 2 */2 * * cd $BOT_DIR && $PYTHON weekly_train.py >> $LOG 2>&1"

# Remove any existing SimpleBot cron entries, then add fresh ones
(
    crontab -l 2>/dev/null | grep -v "label_trades\|weekly_train\|SimpleBot weekly"
    echo ""
    echo "$CRON_LABEL"
    echo "$CRON_1"
    echo "$CRON_2"
) | crontab -

echo "✅ Cron jobs installed"
echo ""
echo "── Schedule ──────────────────────────────"
echo "  Every 2 days 1:00am  →  label_trades.py --apply"
echo "  Every 2 days 2:00am  →  weekly_train.py"
echo "  Log output     →  $LOG"
echo ""
echo "── Verify with: crontab -l ───────────────"
crontab -l | grep -A3 "SimpleBot"
echo ""
echo "── Test run (optional) ───────────────────"
echo "  To test label_trades now:"
echo "    cd $BOT_DIR && python3 label_trades.py"
echo ""
echo "  To test weekly_train now:"
echo "    cd $BOT_DIR && python3 weekly_train.py --no-reload"
echo ""
echo "═══════════════════════════════════════════"
echo "  Done — cron is active"
echo "═══════════════════════════════════════════"
