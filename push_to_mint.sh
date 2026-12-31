#!/usr/bin/env bash
# push_to_mint.sh — Mac-side: push new llm/ orchestrator code to Mint
# =====================================================================
# Run this on Mac after any llm/ code changes.
# Does NOT touch simplebot.py or bot_server.py.
#
# Usage:
#   chmod +x push_to_mint.sh
#   ./push_to_mint.sh
# =====================================================================

set -euo pipefail

MINT_USER="pramod"
MINT_IP="192.168.8.122"            # ← Mint LAN IP
MAC_BOT="$HOME/Documents/bot"
MINT_BOT="/home/pramod/Documents/bot"

SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o BatchMode=yes"

echo "🚀 Pushing llm/ to Mint ($MINT_USER@$MINT_IP) ..."

# ── 1. Create dirs on Mint ────────────────────────────────────────────────────
ssh $SSH_OPTS "$MINT_USER@$MINT_IP" "
  mkdir -p $MINT_BOT/llm/rag
  mkdir -p $MINT_BOT/llm/tuning
  mkdir -p $MINT_BOT/llm/orchestrator/tools
  echo '  ✅ dirs created'
"

# ── 2. Sync llm/ (excluding rag_config.json — Mint has its own with Mint paths) ──
echo "  📦 syncing llm/ ..."
rsync -az --compress \
  --exclude="llm/rag/rag_config.json" \
  --exclude="__pycache__/" \
  --exclude="*.pyc" \
  -e "ssh $SSH_OPTS" \
  "$MAC_BOT/llm/" \
  "$MINT_USER@$MINT_IP:$MINT_BOT/llm/"

echo "  ✅ llm/ synced"

# ── 3. Copy rag files from old rag/ to llm/rag/ on Mint (if not done yet) ────
echo "  📦 copying rag/ → llm/rag/ on Mint ..."
ssh $SSH_OPTS "$MINT_USER@$MINT_IP" "
  cd $MINT_BOT
  # Copy files (keep Mint's rag_config.json)
  cp rag/rag_indexer.py  llm/rag/rag_indexer.py 2>/dev/null && echo '    rag_indexer.py' || true
  cp rag/rag_server.py   llm/rag/rag_server.py  2>/dev/null && echo '    rag_server.py'  || true
  cp rag/rag_chat.html   llm/rag/rag_chat.html  2>/dev/null && echo '    rag_chat.html'  || true
  # Keep Mint's rag_config.json (has Mint paths) — copy only if not already there
  [ -f llm/rag/rag_config.json ] || cp rag/rag_config.json llm/rag/rag_config.json && echo '    rag_config.json (Mint)'
  touch llm/rag/__init__.py
  echo '  ✅ rag files in place'
"

# ── 4. Install langgraph if needed ────────────────────────────────────────────
echo "  📦 checking langgraph ..."
ssh $SSH_OPTS "$MINT_USER@$MINT_IP" "
  python3 -c 'import langgraph' 2>/dev/null && echo '  ✅ langgraph already installed' || {
    echo '  Installing langgraph ...'
    pip install langgraph --break-system-packages -q
    echo '  ✅ langgraph installed'
  }
"

# ── 5. Smoke test ─────────────────────────────────────────────────────────────
echo "  🧪 smoke test ..."
ssh $SSH_OPTS "$MINT_USER@$MINT_IP" "
  cd $MINT_BOT
  python3 -c 'from llm.orchestrator.graph import ask; print(\"  ✅ import ok\")'
"

echo ""
echo "✅ Deploy complete. Test on Mint:"
echo "   ssh $MINT_USER@$MINT_IP"
echo "   cd $MINT_BOT"
echo "   python3 -m llm.orchestrator.graph --ask 'What did we trade this week?'"
echo "   python3 -m llm.orchestrator.graph --chat"
