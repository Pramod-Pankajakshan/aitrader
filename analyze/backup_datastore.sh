#!/bin/bash
# backup_datastore.sh
# Copies the entire datastore/ to a backup folder.
# Run manually or add to cron: 0 3 * * * bash ~/Documents/bot/backup_datastore.sh

BOT="$HOME/Documents/bot"
DS="$BOT/datastore"
BACKUP_ROOT="$HOME/Documents/bot_backup"   # ← change this to wherever you want

TIMESTAMP=$(date +%Y%m%d_%H%M)
DEST="$BACKUP_ROOT/$TIMESTAMP"

mkdir -p "$DEST"
cp -r "$DS/"* "$DEST/"

echo "✅ Backup done → $DEST"
echo "   Files: $(find "$DEST" -type f | wc -l)"
echo "   Size:  $(du -sh "$DEST" | cut -f1)"

# Keep only last 7 backups
ls -dt "$BACKUP_ROOT"/*/ 2>/dev/null | tail -n +8 | xargs rm -rf
echo "   Old backups pruned (keeping last 7)"
