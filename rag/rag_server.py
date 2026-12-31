#!/usr/bin/env python3
"""
SimpleBot RAG Server — v1.0
Flask API on port 5001.  Serves the RAG chat UI.

Endpoints:
  GET  /health     — indexer status, chunk count, last indexed time
  POST /ask        — RAG query → streamed answer + source citations
  GET  /stats      — breakdown by symbol/type

Run:
  python3 rag_server.py

Install deps:
  pip install flask flask-cors chromadb google-generativeai --break-system-packages
"""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, request, jsonify, Response, stream_with_context
from flask_cors import CORS

# ─── config ───────────────────────────────────────────────────────────────────
CONFIG_PATH = Path(__file__).parent / "rag_config.json"

def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)

CFG = load_config()
API_KEY    = CFG["gemini_api_key"]
CHROMA_DIR = CFG["chroma_dir"]
STATE_FILE = CFG["index"]["state_file"]
TOP_K      = CFG["query"]["top_k"]
PORT       = CFG["server_port"]
HOST       = CFG.get("server_host", "0.0.0.0")

if API_KEY == "PASTE_YOUR_GEMINI_KEY_HERE":
    print("ERROR: Set gemini_api_key in rag_config.json first.")
    sys.exit(1)

# ─── Gemini ───────────────────────────────────────────────────────────────────
import google.generativeai as genai
genai.configure(api_key=API_KEY)

def embed_question(text: str) -> list[float]:
    result = genai.embed_content(
        model="models/text-embedding-004",
        content=text,
        task_type="RETRIEVAL_QUERY",
    )
    return result["embedding"]

def stream_answer(prompt: str):
    """Stream Gemini 1.5 Flash response, yield text chunks."""
    model = genai.GenerativeModel("gemini-1.5-flash")
    response = model.generate_content(
        prompt,
        stream=True,
        generation_config={
            "temperature": 0.2,
            "max_output_tokens": 1024,
        },
    )
    for chunk in response:
        if chunk.text:
            yield chunk.text

# ─── ChromaDB ─────────────────────────────────────────────────────────────────
import chromadb

_chroma_client = None
_collection    = None

def get_collection():
    global _chroma_client, _collection
    if _collection is None:
        _chroma_client = chromadb.PersistentClient(path=CHROMA_DIR)
        _collection = _chroma_client.get_or_create_collection(
            name="simplebot_rag",
            metadata={"hnsw:space": "cosine"},
        )
    return _collection

# ─── state / health ───────────────────────────────────────────────────────────
def load_index_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

# ─── prompt builder ───────────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are a trading bot analyst for SimpleBot, an automated crypto trading bot.
You have access to the bot's internal logs, ML decision data, and trade records.
Answer the user's question using ONLY the provided log context.
Be specific — cite actual values (scores, RSI, BTC drop %, dates) from the context.
If the context doesn't contain enough data to answer confidently, say so clearly.
Keep answers concise (3-6 sentences) and actionable.
Format numbers to 2 decimal places. Use plain English, not markdown headers."""

def build_prompt(question: str, chunks: list[str]) -> str:
    context_block = "\n---\n".join(chunks)
    return f"""{SYSTEM_PROMPT}

=== BOT LOG CONTEXT ===
{context_block}
=== END CONTEXT ===

Question: {question}

Answer:"""

# ─── Flask app ────────────────────────────────────────────────────────────────
app = Flask(__name__)
CORS(app, origins=["*"])

@app.route("/health", methods=["GET"])
def health():
    """Health check + indexer status."""
    try:
        col = get_collection()
        count = col.count()
        state = load_index_state()
        return jsonify({
            "status":        "ok",
            "chunk_count":   count,
            "last_indexed":  state.get("last_run", "never"),
            "last_n":        state.get("counts", {}).get("last_indexed", 0),
            "chroma_dir":    CHROMA_DIR,
            "server":        f"rag_server v1.0 on :{PORT}",
        })
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/stats", methods=["GET"])
def stats():
    """Breakdown of what's in the index by type and source."""
    try:
        col = get_collection()
        total = col.count()
        if total == 0:
            return jsonify({"total": 0, "message": "Index is empty. Run rag_indexer.py first."})

        # sample up to 10k records to build stats
        sample = col.get(limit=min(total, 10000), include=["metadatas"])
        metas = sample["metadatas"]

        by_type   = {}
        by_source = {}
        by_sym    = {}

        for m in metas:
            t  = m.get("type", "?")
            s  = m.get("source", "?")
            sy = m.get("sym", "?")
            by_type[t]   = by_type.get(t, 0) + 1
            by_source[s] = by_source.get(s, 0) + 1
            by_sym[sy]   = by_sym.get(sy, 0) + 1

        # top 15 symbols
        top_syms = sorted(by_sym.items(), key=lambda x: -x[1])[:15]

        return jsonify({
            "total":      total,
            "by_type":    dict(sorted(by_type.items(), key=lambda x: -x[1])),
            "by_source":  dict(sorted(by_source.items(), key=lambda x: -x[1])),
            "top_symbols": dict(top_syms),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/ask", methods=["POST"])
def ask():
    """
    RAG query endpoint.  Returns Server-Sent Events stream.

    Request body:
      {"question": "Why no buys on ATOM today?", "sym_filter": "ATOM"}

    Stream events:
      data: {"type": "sources", "chunks": [...]}
      data: {"type": "token", "text": "ATOM was ..."}
      data: {"type": "done"}
      data: {"type": "error", "message": "..."}
    """
    body = request.get_json(silent=True) or {}
    question = (body.get("question") or "").strip()
    sym_filter = (body.get("sym_filter") or "").strip().upper()

    if not question:
        return jsonify({"error": "question is required"}), 400

    def generate():
        try:
            col = get_collection()

            if col.count() == 0:
                yield f'data: {json.dumps({"type": "error", "message": "Index is empty. Run: python3 rag_indexer.py --full"})}\n\n'
                return

            # 1. embed the question
            q_vec = embed_question(question)

            # 2. build optional metadata filter
            where = None
            if sym_filter and sym_filter != "ALL":
                where = {"sym": sym_filter}

            # 3. query ChromaDB
            results = col.query(
                query_embeddings=[q_vec],
                n_results=min(TOP_K, col.count()),
                where=where,
                include=["documents", "metadatas", "distances"],
            )

            docs      = results["documents"][0]
            metas     = results["metadatas"][0]
            distances = results["distances"][0]

            if not docs:
                yield f'data: {json.dumps({"type": "error", "message": "No relevant chunks found."})}\n\n'
                return

            # 4. send source citations to UI
            sources = []
            for doc, meta, dist in zip(docs, metas, distances):
                sources.append({
                    "text":      doc[:200],
                    "sym":       meta.get("sym", "?"),
                    "date":      meta.get("date", "?"),
                    "type":      meta.get("type", "?"),
                    "source":    meta.get("source", "?"),
                    "relevance": round(1 - dist, 3),
                })
            yield f'data: {json.dumps({"type": "sources", "chunks": sources})}\n\n'

            # 5. build prompt and stream Gemini response
            prompt = build_prompt(question, docs)
            for token in stream_answer(prompt):
                yield f'data: {json.dumps({"type": "token", "text": token})}\n\n'

            yield f'data: {json.dumps({"type": "done"})}\n\n'

        except Exception as e:
            yield f'data: {json.dumps({"type": "error", "message": str(e)})}\n\n'

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":  "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ─── startup ──────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"SimpleBot RAG Server v1.0")
    print(f"ChromaDB: {CHROMA_DIR}")

    try:
        col = get_collection()
        count = col.count()
        if count == 0:
            print(f"⚠  Index is empty — run: python3 rag_indexer.py --full")
        else:
            state = load_index_state()
            last  = state.get("last_run", "unknown")
            print(f"✓  {count:,} chunks indexed (last run: {last[:19] if last != 'unknown' else last})")
    except Exception as e:
        print(f"⚠  ChromaDB not ready: {e}")

    print(f"Listening on http://{HOST}:{PORT}")
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
