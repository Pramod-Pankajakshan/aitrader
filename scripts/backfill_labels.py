"""
backfill_labels.py — Label all unlabeled ML decisions older than 6 hours.

Fixes the case where pending_*_checks.json was lost/cleared but DB rows
still have NULL labels. Writes labels based on whatever min/max price data
is already in the DB, or 'neutral' if none.

Run from bot directory:
    python3 backfill_labels.py

Safe: only touches rows where label IS NULL AND ts < 6 hours ago.
"""
import os, sqlite3
from datetime import datetime, timedelta

_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH  = os.path.join(_BOT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
NOW      = datetime.now()
SIX_HRS_AGO = (NOW - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")

NEUTRAL_BAND = 1.0   # 1% — same as ml_data.py

def label_skips(conn):
    rows = conn.execute("""
        SELECT log_id, symbol, price_max_pct, price_min_pct
        FROM skip_decisions
        WHERE market_verdict IS NULL
        AND ts < ?
    """, (SIX_HRS_AGO,)).fetchall()

    n = 0
    for row in rows:
        max_pct = row["price_max_pct"]
        min_pct = row["price_min_pct"]
        # Use default sell_pct of 2.5% if unknown
        sell_pct = 2.5
        if max_pct is None or min_pct is None:
            verdict = "neutral"
        elif max_pct >= sell_pct:
            verdict = "missed"
        elif min_pct < -NEUTRAL_BAND and max_pct < sell_pct:
            verdict = "correct"
        else:
            verdict = "neutral"
        conn.execute("""
            UPDATE skip_decisions
            SET market_verdict=?, bot_caught_it=0, label_ts=?
            WHERE log_id=?
        """, (verdict, NOW.strftime("%Y-%m-%d %H:%M:%S"), row["log_id"]))
        n += 1
    conn.commit()
    print(f"  skip_decisions:  labeled {n} rows")
    return n

def label_holds(conn):
    rows = conn.execute("""
        SELECT log_id, price_max_pct, price_min_pct
        FROM hold_decisions
        WHERE hold_quality IS NULL
        AND ts < ?
    """, (SIX_HRS_AGO,)).fetchall()

    n = 0
    for row in rows:
        max_pct = row["price_max_pct"]
        min_pct = row["price_min_pct"]
        if max_pct is None or min_pct is None:
            quality = "neutral"
        elif max_pct >= NEUTRAL_BAND:
            quality = "correct"
        elif min_pct <= -NEUTRAL_BAND and max_pct < NEUTRAL_BAND:
            quality = "wrong"
        else:
            quality = "neutral"
        conn.execute("""
            UPDATE hold_decisions
            SET hold_quality=?, label_ts=?
            WHERE log_id=?
        """, (quality, NOW.strftime("%Y-%m-%d %H:%M:%S"), row["log_id"]))
        n += 1
    conn.commit()
    print(f"  hold_decisions:  labeled {n} rows")
    return n

def label_sells(conn):
    rows = conn.execute("""
        SELECT log_id, sell_price, price_max_pct, price_min_pct,
               net_usd, peak_pct
        FROM sell_decisions
        WHERE sell_quality IS NULL
        AND ts < ?
    """, (SIX_HRS_AGO,)).fetchall()

    n = 0
    for row in rows:
        max_pct = row["price_max_pct"]
        min_pct = row["price_min_pct"]
        sell_pct = 2.5
        if max_pct is None or min_pct is None:
            quality = "neutral"
        elif max_pct <= 0:
            quality = "great"
        elif max_pct >= sell_pct:
            quality = "early"
        elif min_pct < -NEUTRAL_BAND and max_pct < sell_pct:
            quality = "correct"
        else:
            quality = "neutral"
        conn.execute("""
            UPDATE sell_decisions
            SET sell_quality=?, label_ts=?
            WHERE log_id=?
        """, (quality, NOW.strftime("%Y-%m-%d %H:%M:%S"), row["log_id"]))
        n += 1
    conn.commit()
    print(f"  sell_decisions:  labeled {n} rows")
    return n

def label_buys(conn):
    rows = conn.execute("""
        SELECT log_id, actual_quality, buy_quality, actual_net_usd, actual_hold_hours
        FROM buy_decisions
        WHERE buy_quality IS NULL AND actual_quality IS NULL
        AND ts < ?
    """, (SIX_HRS_AGO,)).fetchall()

    n = 0
    for row in rows:
        # No price data — mark as slow (open past 6h with no outcome)
        quality = "slow"
        conn.execute("""
            UPDATE buy_decisions
            SET buy_quality=?, label_ts=?
            WHERE log_id=?
        """, (quality, NOW.strftime("%Y-%m-%d %H:%M:%S"), row["log_id"]))
        n += 1
    conn.commit()
    print(f"  buy_decisions:   labeled {n} rows")
    return n

if __name__ == "__main__":
    print(f"\n🔧 backfill_labels.py")
    print(f"   DB:  {DB_PATH}")
    print(f"   Cutoff: {SIX_HRS_AGO}\n")

    if not os.path.exists(DB_PATH):
        print(f"❌ DB not found: {DB_PATH}")
        exit(1)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    total = 0
    total += label_skips(conn)
    total += label_holds(conn)
    total += label_sells(conn)
    total += label_buys(conn)

    conn.close()
    print(f"\n✅ Done — {total} rows labeled.")
    print("   Refresh the ML Data tab to see updated counts.\n")
