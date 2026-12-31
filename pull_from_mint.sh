#!/usr/bin/env bash
# pull_from_mint.sh — Mac-side script: pull live bot data from Mint for analysis
# ================================================================================
# Run this on Mac whenever you want fresh data from Mint.
# Pulls: ml_decisions.db, models/*.pkl, current trades.log, trade_journal.jsonl
#
# One-time setup:
#   1. Set MINT_USER and MINT_IP below
#   2. Make executable: chmod +x pull_from_mint.sh
#   3. Test SSH:  ssh $MINT_USER@$MINT_IP echo ok
#
# Usage:
#   ./pull_from_mint.sh              — pull everything
#   ./pull_from_mint.sh --db-only    — pull ml_decisions.db only (fast)
#   ./pull_from_mint.sh --models     — pull models only
# ================================================================================

set -euo pipefail

# ── CONFIG — set these once ────────────────────────────────────────────────────
MINT_USER="pramod"
MINT_IP="192.168.1.XXX"           # ← set Mint's LAN IP (Mint: hostname -I)
MINT_BOT_DIR="/home/pramod/bot"   # ← bot directory on Mint

MAC_BOT_DIR="$HOME/Documents/bot"
DEST="$MAC_BOT_DIR/frommint_live"  # separate from frommint/ (old stale snapshot)

SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o BatchMode=yes"
RSYNC_OPTS="-az --compress --timeout=30 -e \"ssh $SSH_OPTS\""

MODE="${1:-all}"

mkdir -p "$DEST/training" "$DEST/models" "$DEST/trades" "$DEST/logs"

TIMESTAMP="$(date '+%Y-%m-%d %H:%M:%S')"
echo "[$TIMESTAMP] Pulling from $MINT_USER@$MINT_IP ..."

# ── ml_decisions.db (the training gold mine) ───────────────────────────────────
if [[ "$MODE" == "all" || "$MODE" == "--db-only" ]]; then
    echo "  📊 ml_decisions.db ..."
    # Try BINANCE.US path first (current), fall back to old path
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/BINANCE.US/training/ml_decisions.db" \
        "$DEST/training/ml_decisions.db" 2>/dev/null || \
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/training/ml_decisions.db" \
        "$DEST/training/ml_decisions.db"
    echo "    → $DEST/training/ml_decisions.db ($(du -sh "$DEST/training/ml_decisions.db" | cut -f1))"

    # pending checks (useful to see what labels are being assigned)
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/BINANCE.US/training/pending_buy_checks.json" \
        "$DEST/training/" 2>/dev/null || true
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/BINANCE.US/training/pending_skip_checks.json" \
        "$DEST/training/" 2>/dev/null || true
fi

# ── Models (current .pkl files) ────────────────────────────────────────────────
if [[ "$MODE" == "all" || "$MODE" == "--models" ]]; then
    echo "  🧠 models/*.pkl ..."
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/models/market/" \
        "$DEST/models/"
    echo "    → $DEST/models/ ($(ls "$DEST/models/"*.pkl 2>/dev/null | wc -l | xargs) pkls)"
fi

# ── Trades log + journal ───────────────────────────────────────────────────────
if [[ "$MODE" == "all" ]]; then
    echo "  📝 trades log + journal ..."
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/trades/trade_journal.jsonl" \
        "$DEST/trades/" 2>/dev/null || true

    # Current log only (not the huge archived ones)
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/logs/trades.log" \
        "$DEST/logs/" 2>/dev/null || \
    rsync -az --compress -e "ssh $SSH_OPTS" \
        "$MINT_USER@$MINT_IP:$MINT_BOT_DIR/datastore/trades/trades.log" \
        "$DEST/logs/" 2>/dev/null || true
fi

echo ""
echo "[$TIMESTAMP] ✅ Pull complete → $DEST"
echo ""
echo "Files available for Claude to analyze:"
find "$DEST" -type f | sort | while read f; do
    echo "  $(du -sh "$f" | cut -f1)  $f"
done
