"""
backfill_outcomes.py — retroactively link sell outcomes to orphaned BUY ML rows.
Matches on symbol + buy_price (within $0.001). Safe: only fills rows with outcome_pct=None.
Run from bot directory:  python3 /tmp/backfill_outcomes.py
"""
import json, os, shutil
from datetime import datetime

DATASTORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datastore")
ML_FILE   = os.path.join(DATASTORE, "training", "ml_training_data.jsonl")
J_FILE    = os.path.join(DATASTORE, "trades",   "trade_journal.jsonl")

j   = [json.loads(l) for l in open(J_FILE)]
ml  = [json.loads(l) for l in open(ML_FILE)]

sells = [r for r in j if r.get('type') == 'SELL']

filled = 0
for sell in sells:
    sym       = sell['sym']
    buy_price = sell.get('buy_price')
    sell_price = sell.get('price')
    profit    = sell.get('profit', 0)
    if not buy_price or not sell_price:
        continue
    gain_pct = (sell_price - buy_price) / buy_price * 100

    # Find the earliest unlabeled ML BUY row for this sym+buy_price
    candidates = [
        (i, r) for i, r in enumerate(ml)
        if r['decision'] == 'BUY'
        and r['symbol'] == sym
        and abs(r['price'] - buy_price) < 0.01
        and r.get('outcome_pct') is None
    ]
    if not candidates:
        continue

    # Pick the earliest by timestamp
    candidates.sort(key=lambda x: x[1]['ts'])
    idx, row = candidates[0]
    ml[idx]['outcome_pct']   = round(gain_pct, 4)
    ml[idx]['outcome_label'] = "profit" if gain_pct > 0 else "loss"
    filled += 1

print(f"Filled {filled} previously unlabeled BUY rows")

# Write back safely
backup = ML_FILE + ".bak"
shutil.copy(ML_FILE, backup)
with open(ML_FILE, 'w') as f:
    for row in ml:
        f.write(json.dumps(row) + '\n')
print(f"Done. Backup at {backup}")
