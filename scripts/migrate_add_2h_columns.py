"""
migrate_add_2h_columns.py — One-time migration for v4.9.3

Adds three new columns to skip_decisions:
  future_price_2h     REAL   — spot price ~2h after the skip
  future_price_low_2h REAL   — lowest price seen in that 2h window
  entry_quality       TEXT   — CLEAN_BULL / RECOVERY / DOWN / FLAT

Safe to run multiple times — uses ALTER TABLE which is a no-op if the column
already exists (caught and reported, not raised).

Usage:
  cd /Users/pramod/Documents/bot
  python3 migrate_add_2h_columns.py
"""

import sqlite3, os

DB = os.path.expanduser(
    "~/Documents/bot/datastore/BINANCE.US/training/ml_decisions.db")

if not os.path.exists(DB):
    print(f"ERROR: db not found at {DB}")
    raise SystemExit(1)

conn = sqlite3.connect(DB)

NEW_COLS = [
    ("future_price_2h",     "REAL"),
    ("future_price_low_2h", "REAL"),
    ("entry_quality",       "TEXT"),
]

for col, typ in NEW_COLS:
    try:
        conn.execute(f"ALTER TABLE skip_decisions ADD COLUMN {col} {typ}")
        print(f"  ✅ Added {col} ({typ})")
    except Exception as e:
        print(f"  ⏭  Skipped {col}: {e}")

conn.commit()

# Verify
cols = [row[1] for row in conn.execute("PRAGMA table_info(skip_decisions)")]
print()
for col, _ in NEW_COLS:
    status = "✅ present" if col in cols else "❌ MISSING"
    print(f"  {col}: {status}")

conn.close()
print("\nMigration complete.")
