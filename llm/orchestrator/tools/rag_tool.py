"""
rag_tool.py — LangGraph tool node: run_rag_for_token
=====================================================
WHAT IT DOES (step by step):
  1. Receives state + the specific token this fan-out instance handles
  2. Builds a targeted question: "<original question> [token: TOKEN]"
  3. Calls _embed_query() → Ollama nomic-embed-text (local, no quota)
  4. Calls ChromaDB cosine search top_k=20, PRE-FILTERED by:
       - ts_unix >= cutoff_timestamp  (date window, integer comparison)
       - token metadata field = TOKEN  (when token specified)
     Pre-filtering means only in-window chunks enter the cosine search,
     so we always get relevant recent results even with 495k+ total chunks.
  5. Applies ThresholdFilter: drops low-similarity chunks, gets confidence
  6. Stores results under tool_results["rag_{TOKEN}"] in state

v1.2: replaced MetadataFilter post-filter with ChromaDB ts_unix pre-filter.
      Requires backfill_ts_unix.py to have been run on the existing DB.
"""

from pathlib import Path
from datetime import datetime, timezone, timedelta
import sys

# Make bot root importable
_HERE = Path(__file__).resolve().parent          # bot/llm/orchestrator/tools/
_BOT  = _HERE.parent.parent.parent               # bot/
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))


def run_rag_for_token(state: dict, token: str | None = None) -> dict:
    """
    LangGraph tool node — run_rag_for_token.

    Input state keys used:  question, date_range, tool_results, retry_count
    Output state keys set:  tool_results (merges new key), confidence
    """
    from llm.llm_analyst import _load_cfg, _get_collection, _embed_query
    from llm.tuning.threshold_filter import ThresholdFilter

    question   = state.get("question", "")
    date_range = state.get("date_range") or {}
    date_from  = date_range.get("from", "")
    date_to    = date_range.get("to", "")

    # Enrich question with token context
    search_q = question
    if token:
        search_q = f"{question} [token: {token}]"

    # ── 1. Embed ──────────────────────────────────────────────────────────────
    try:
        query_vec = _embed_query(search_q)
    except Exception as e:
        print(f"[rag_tool/{token}] embed error: {e}")
        return _store(state, token, [], "INSUFFICIENT")

    # ── 2. Build ts_unix cutoff for pre-filter ────────────────────────────────
    cutoff_ts = 0
    if date_from:
        try:
            dt_from = datetime.strptime(date_from, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            cutoff_ts = int(dt_from.timestamp())
        except Exception:
            # Fall back to 7 days ago
            cutoff_ts = int((datetime.now(tz=timezone.utc) - timedelta(days=7)).timestamp())
    else:
        cutoff_ts = int((datetime.now(tz=timezone.utc) - timedelta(days=7)).timestamp())

    # ── 3. ChromaDB query with pre-filter ─────────────────────────────────────
    try:
        cfg        = _load_cfg()
        collection = _get_collection(cfg)
        n_stored   = collection.count()
        if n_stored == 0:
            return _store(state, token, [], "INSUFFICIENT")

        # Build where clause: date window + optional token filter
        # ts_unix > 0 ensures we don't match unfilled records from old indexing
        if token and cutoff_ts > 0:
            where = {
                "$and": [
                    {"ts_unix": {"$gt": cutoff_ts}},
                    {"token":   {"$eq": token}},
                ]
            }
        elif cutoff_ts > 0:
            where = {"ts_unix": {"$gt": cutoff_ts}}
        elif token:
            where = {"token": {"$eq": token}}
        else:
            where = None

        query_kwargs = dict(
            query_embeddings=[query_vec],
            n_results=20,           # increased from 10 — pre-filter makes this affordable
            include=["documents", "metadatas", "distances"],
        )
        if where:
            query_kwargs["where"] = where

        # ChromaDB raises if n_results > count of matching docs — guard it
        try:
            hits = collection.query(**query_kwargs)
        except Exception as inner_e:
            err_str = str(inner_e)
            if "n_results" in err_str or "fewer" in err_str.lower() or "results" in err_str.lower():
                # Try with fewer results
                query_kwargs["n_results"] = 5
                hits = collection.query(**query_kwargs)
            else:
                raise

    except Exception as e:
        print(f"[rag_tool/{token}] chromadb error: {e}")
        return _store(state, token, [], "INSUFFICIENT")

    # ── 4. Build chunks list ──────────────────────────────────────────────────
    chunks = []
    for doc, meta, dist in zip(
        hits["documents"][0],
        hits["metadatas"][0],
        hits["distances"][0],
    ):
        chunks.append({
            "text":       doc,
            "meta":       meta,
            "similarity": round(1.0 - float(dist), 4),
        })

    # ── 5. ThresholdFilter — score confidence ─────────────────────────────────
    tf                            = ThresholdFilter(min_similarity=0.55, medium_threshold=0.60)  # lowered: structured log chunks score 0.60-0.65, not 0.70+
    filtered, confidence, avg_sim = tf.filter(chunks)

    if not filtered and chunks:
        # All chunks below threshold — keep top 3 anyway to give synthesizer something
        filtered   = sorted(chunks, key=lambda c: c["similarity"], reverse=True)[:3]
        confidence = "LOW"
        avg_sim    = filtered[0]["similarity"] if filtered else 0.0

    print(f"[rag_tool/{token}] {len(filtered)} chunks (from {len(chunks)} candidates), "
          f"confidence={confidence}, avg_sim={avg_sim:.3f}, cutoff={date_from}")
    return _store(state, token, filtered, confidence)


def _store(state: dict, token: str | None, chunks: list, confidence: str) -> dict:
    """Merge results into tool_results and update confidence."""
    key          = f"rag_{token}" if token else "rag"
    tool_results = dict(state.get("tool_results") or {})
    tool_results[key] = {"chunks": chunks, "confidence": confidence}

    all_confs = [v.get("confidence", "INSUFFICIENT") for v in tool_results.values()
                 if isinstance(v, dict)]
    order     = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "INSUFFICIENT": 0}
    best      = min(all_confs, key=lambda c: order.get(c, 0)) if all_confs else confidence

    return {"tool_results": tool_results, "confidence": best}
