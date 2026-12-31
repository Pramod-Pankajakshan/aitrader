#!/bin/bash
# fetch_dashboard.sh — run on Mac to pull live bot data for Claude to analyse
# Usage:
#   bash fetch_dashboard.sh        → quick (state + journal, ~1s)
#   bash fetch_dashboard.sh full   → full zip with trades.log (~10s)

BOT_DIR="/Users/pramod/Documents/bot"
IP="192.168.8.122:8080"
MODE="${1:-quick}"

echo "📡 Fetching bot data from $IP..."

curl -s http://$IP/api/status > $BOT_DIR/state_snapshot.json && echo "  ✅ state_snapshot.json"
curl -s http://$IP/download/journal > $BOT_DIR/journal_snapshot.jsonl && echo "  ✅ journal_snapshot.jsonl"

if [ "$MODE" = "full" ]; then
    curl -s -L http://$IP/download/all -o $BOT_DIR/live_snapshot.zip && echo "  ✅ live_snapshot.zip"
fi

echo "Done - $(date)"
