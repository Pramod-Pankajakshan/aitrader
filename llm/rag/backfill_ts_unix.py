#!/usr/bin/env python3
"""
backfill_ts_unix.py — one-time script: add ts_unix int to existing ChromaDB chunks
===================================================================================
No re-embedding needed. Reads each chunk's existing `date` metadata field,
converts to unix timestamp integer, and updates the metadata in-place via
collection.update().

Run ONCE on Mint:
  cd ~/Documents/bot
  python3 llm/rag/backfill_ts_unix.py

Takes ~30-60 min for 495k chunks (no embeddings, just metadata updates).
Shows progress every 10k records.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "rag_config.json"


def date_to_ts_unix(date_str: str) -> int:
    """Convert 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS' to UTC unix timestamp int."""
    if not date_str or date_str == "unknown":
        return 0
    try:
        if len(date_str) == 10:
            dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(date_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return 0


def main():
    print("SimpleBot RAG — backfill ts_unix metadata")
    print("=" * 50)

    cfg = json.load(open(CONFIG_PATH))
    chroma_dir = cfg["chroma_dir"]

    import chromadb
    client = chromadb.PersistentClient(path=chroma_dir)
    col = client.get_collection("simplebot_rag")
    total = col.count()
    print(f"Total chunks in DB: {total:,}")

    BATCH = 2000
    offset = 0
    updated = 0
    skipped = 0

    while offset < total:
        try:
            results = col.get(
                limit=BATCH,
                offset=offset,
                include=["metadatas"],
            )
        except Exception as e:
            print(f"\n[error] get at offset {offset}: {e}")
            offset += BATCH
            continue

        ids   = results["ids"]
        metas = results["metadatas"]

        if not ids:
            break

        # Build updated metadata only for chunks missing ts_unix
        update_ids   = []
        update_metas = []

        for chunk_id, meta in zip(ids, metas):
            if meta.get("ts_unix"):
                skipped += 1
                continue
            ts = date_to_ts_unix(meta.get("date", ""))
            new_meta = dict(meta)
            new_meta["ts_unix"] = ts
            update_ids.append(chunk_id)
            update_metas.append(new_meta)

        if update_ids:
            try:
                col.update(ids=update_ids, metadatas=update_metas)
                updated += len(update_ids)
            except Exception as e:
                print(f"\n[error] update at offset {offset}: {e}")

        offset += len(ids)

        if offset % 10000 < BATCH:
            pct = offset / total * 100
            print(f"  {offset:,}/{total:,} ({pct:.1f}%) — updated={updated:,} skipped(already had ts_unix)={skipped:,}")

        if len(ids) < BATCH:
            break

    print(f"\n✓ Done — updated {updated:,} chunks, {skipped:,} already had ts_unix")
    print(f"  Total in DB: {col.count():,}")


if __name__ == "__main__":
    main()
