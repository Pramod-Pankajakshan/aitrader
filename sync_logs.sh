#!/usr/bin/env bash
# sync_logs.sh — Rsync bot logs + state from Mint → Mac
# ======================================================
# Runs on Mint. Pushes datastore (logs, journal, state) to Mac.
#
# SETUP (one-time, run on Mint):
#   1. Find Mint's SSH public key:      cat ~/.ssh/id_rsa.pub
#   2. On Mac: System Settings → Sharing → Remote Login → ON
#   3. On Mac: add Mint's key to:       ~/.ssh/authorized_keys
#   4. Test:                            ssh pramod@<MAC_IP> echo ok
#   5. Set your MAC_IP below, then:     chmod +x sync_logs.sh
#   6. Add to crontab (crontab -e):
#        */5 * * * * /home/pramod/bot/sync_logs.sh >> /tmp/sync_logs.log 2>&1
#
# What gets synced:
#   Mint: ~/bot/datastore/trades/   →  Mac: ~/Documents/bot/mint_logs/trades/
#   Mint: ~/bot/datastore/models/   →  Mac: ~/Documents/bot/mint_logs/models/
#   Mint: ~/bot/datastore/reports/  →  Mac: ~/Documents/bot/mint_logs/reports/
# ======================================================

set -euo pipefail

# ── CONFIG — edit these ───────────────────────────────────────────────────────
MAC_USER="pramod"
MAC_IP="192.168.1.XXX"          # ← set your Mac's LAN IP (check: Mac → System Settings → Network)
MAC_DEST_BASE="~/Documents/bot/mint_logs"

BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DS_DIR="$BOT_DIR/datastore"

RSYNC_OPTS="-az --delete --compress --timeout=15"
SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o BatchMode=yes"

# ── Sync ──────────────────────────────────────────────────────────────────────
TIMESTAMP="$(date '+%Y-%m-%d %H:%M:%S')"

echo "[$TIMESTAMP] Syncing to $MAC_USER@$MAC_IP:$MAC_DEST_BASE"

# Trades + journal + state
rsync $RSYNC_OPTS -e "ssh $SSH_OPTS" \
    "$DS_DIR/trades/" \
    "$MAC_USER@$MAC_IP:$MAC_DEST_BASE/trades/"

# Reports (optional — comment out if not needed)
if [ -d "$DS_DIR/reports" ]; then
    rsync $RSYNC_OPTS -e "ssh $SSH_OPTS" \
        "$DS_DIR/reports/" \
        "$MAC_USER@$MAC_IP:$MAC_DEST_BASE/reports/"
fi

echo "[$TIMESTAMP] Sync complete ✓"
