"""
state.py — LangGraph GraphState for SimpleBot orchestrator
==========================================================
Single TypedDict carried through every node in the graph.
Every field has a default so nodes can be called independently.

Fields set by the USER at start:
  question      — raw natural-language question

Fields set by parse_intent node:
  intent        — routing key
  tokens        — list of coin symbols extracted
  date_range    — {from, to} ISO date strings or None
  action_filter — BUY | SELL | SKIP | HOLD | None

Fields set by tool nodes (parallel fan-out):
  tool_results  — dict keyed by tool+token e.g. {"rag_ADA": [...], "signal_ADA": {...}}

Fields set by feedback_check node:
  confidence    — HIGH | MEDIUM | LOW | INSUFFICIENT
  retry_count   — how many feedback retries so far
  retry_widen   — days added to date_range on each retry

Fields set by buy_decision agentic loop:
  coin_queue     — coins still waiting to be evaluated (popped one at a time)
  current_coin   — the coin being evaluated in the current loop iteration
  coin_decisions — {NEAR: {verdict, confidence, reason}, ADA: {...}, ...}
  buy_candidates — coins that got GOOD verdict (ranked buy list)

Fields set by evaluate_coin inner ReAct loop:
  eval_messages  — LangChain message list for the current coin's LLM conversation.
                   Uses add_messages reducer so ToolNode outputs are merged correctly.
                   Cleared via RemoveMessage when a coin's verdict is finalised.
                   Pattern: evaluate_coin ↔ run_eval_tools (ToolNode) ↔ evaluate_coin

Fields set by synthesizer node:
  answer        — final human-readable answer string
  sources       — list of source tags used
"""

from __future__ import annotations
from typing import Annotated, Optional, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages  # proper LangGraph reducer


def _merge_dicts(a: dict, b: dict) -> dict:
    """Reducer for tool_results — merges parallel fan-out writes into one dict."""
    return {**(a or {}), **(b or {})}


class GraphState(TypedDict, total=False):
    # ── Input ─────────────────────────────────────────────────────────────────
    question:      str                          # raw user question

    # ── Parsed intent ─────────────────────────────────────────────────────────
    intent:        str                          # history | trade_lookup | buy_signal | portfolio | buy_decision
    tokens:        list[str]                    # ["ADA", "HBAR"]
    date_range:    Optional[dict]               # {"from": "2026-09-20", "to": "2026-09-30"} or None
    action_filter: Optional[str]               # BUY | SELL | SKIP | HOLD | None

    # ── Tool results ──────────────────────────────────────────────────────────
    # Annotated with _merge_dicts so parallel fan-out nodes can all write without conflict
    tool_results:  Annotated[dict, _merge_dicts]  # {"rag_ADA": chunks, "signal_ADA": {...}, ...}

    # ── Feedback loop ─────────────────────────────────────────────────────────
    confidence:    str                          # HIGH | MEDIUM | LOW | INSUFFICIENT
    retry_count:   int                          # 0, 1, 2
    retry_widen:   int                          # extra days added per retry

    # ── Buy-decision agentic loop (buy_decision intent) ───────────────────────
    coin_queue:    list[str]                    # coins still to evaluate e.g. ["ADA", "HBAR"]
    current_coin:  Optional[str]               # coin being evaluated now e.g. "NEAR"
    coin_decisions: dict                        # {coin: {verdict, confidence, reason}}
    buy_candidates: list[str]                  # coins with GOOD verdict, in order found

    # ── evaluate_coin inner ReAct loop ────────────────────────────────────────
    # PROPER LANGGRAPH PATTERN: Annotated with add_messages reducer
    #   - ToolNode(EVAL_TOOLS, messages_key="eval_messages") appends ToolMessages here
    #   - evaluate_coin appends AIMessage responses here
    #   - RemoveMessage clears between coins (see coin_evaluator.py)
    eval_messages: Annotated[list[BaseMessage], add_messages]

    # ── Output ────────────────────────────────────────────────────────────────
    answer:        str                          # final synthesized answer
    sources:       list[str]                    # ["ml_training/2026-09-29", ...]
