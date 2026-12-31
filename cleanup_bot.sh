#!/bin/bash
# cleanup_bot.sh — moves non-core files out of bot root into subfolders
# Run from: /Users/pramod/Documents/bot
# Safe — only moves, never deletes

cd /Users/pramod/Documents/bot

echo "Creating subfolders..."
mkdir -p zips rag scripts archive

echo "Moving zips / archives..."
mv -v Archive\ 2.zip bot.tar.gz crash_data.zip cron.zip \
   simplebot_v4.9.27.zip simplebot_v4.9.28.zip \
   simplebot_v5.0.0.zip simplebot_v5.1.0.zip simplebot_v5.2.0.zip \
   zips/ 2>/dev/null

echo "Moving RAG/LLM files..."
mv -v rag_indexer.py rag_server.py rag_config.json rag_chat.html \
   rag/ 2>/dev/null

echo "Moving one-off scripts..."
mv -v backfill_labels.py diagnose_ml_accuracy.py dip_analysis.py dump_ml_data.py \
   fetch_coingecko.py fetch_dip_windows_180d.py fetch_missing_dip_windows.py \
   fetch_token_hourly.py fetch_token_minutely.py fetch_xrp_aug18_26.py \
   fetch_xrp_debug.py fetch_xrp_long.py label_trades.py migrate_add_2h_columns.py \
   pull_crash_data.py rally_analysis.py run_for_claude.py run_for_claude3.py \
   spike_timing.py simulate.py simulate_capital.py simulate_xrp_crash.py \
   simulate_xrp_win.py dip_windows.txt journal_snapshot.jsonl state_snapshot.json \
   scripts/ 2>/dev/null

echo "Moving old/backup files..."
mv -v bot_ml_backup_pre_3model.py simplebot_backup_pre_ml_refactor.py \
   simplebot-19-broken.py bootstrap_model.py hold_model.py train_model.py \
   weekly_train.py migrate_to_datastore.sh \
   archive/ 2>/dev/null

echo "Moving loose test files into tests/..."
mv -v test_backtest.py test_scenarios.py conftest.py tests/ 2>/dev/null

echo ""
echo "Done! Remaining files in bot root:"
ls *.py *.sh *.html *.json *.txt *.md 2>/dev/null
