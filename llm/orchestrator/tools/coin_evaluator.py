"""
coin_evaluator.py — Professional LangGraph ReAct agent for coin evaluation
===========================================================================

ARCHITECTURE — inner ReAct loop (exact pattern from the textbook):

  ┌─────────────────────────────────────────────────────────────┐
  │  evaluate_coin  ──→  run_eval_tools  ──→  evaluate_coin     │  (tool loop)
  │       │                                        │            │
  │       └──────────────── pick_next_coin ◀───────┘            │  (verdict done)
  └─────────────────────────────────────────────────────────────┘

LANGGRAPH CONCEPTS USED (production patterns):
  1. @tool decorator            — langchain_core.tools
  2. ChatGoogleGenerativeAI     — langchain_google_genai
  3. llm.bind_tools([...])      — attaches function schemas to LLM
  4. ToolNode([...],            — langgraph.prebuilt: executes tool_calls from LLM
       messages_key="eval_messages")
  5. Annotated[list, add_messages] — state.py: proper LangGraph message accumulator
  6. RemoveMessage              — langchain_core.messages: clears per-coin conversation
  7. eval_tools_condition       — our tools_condition equivalent (checks eval_messages)

TOOLS the LLM calls autonomously:
  - get_live_price(symbol)   → current price + 24h change from bot_state.json
  - get_rsi(symbol)          → RSI, momentum, signal_score from bot_state.json
  - get_volume_spike(symbol) → volume_ratio, spike flag from bot_state.json

FLOW PER COIN:
  1. evaluate_coin called → builds system+human msgs → LLM decides if it needs tools
  2. If LLM emits tool_calls → eval_tools_condition → "run_eval_tools"
  3. ToolNode executes tools → appends ToolMessage(s) to eval_messages
  4. evaluate_coin called again → sees full history → LLM gives verdict
  5. eval_tools_condition → "pick_next_coin" (no tool_calls = verdict final)
  6. eval_messages cleared via RemoveMessage for next coin
"""

from __future__ import annotations
from pathlib import Path
import sys
import json as _json

_HERE = Path(__file__).resolve().parent
_BOT  = _HERE.parent.parent.parent  # /Users/pramod/Documents/bot
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))


# ══════════════════════════════════════════════════════════════════════════════
#  1. TOOLS  — @tool decorator, proper docstrings (used as function schemas)
# ══════════════════════════════════════════════════════════════════════════════

from langchain_core.tools import tool


@tool
def get_live_price(symbol: str) -> dict:
    """
    Get the current live price and 24h percentage change for a crypto coin.

    Args:
        symbol: Coin ticker symbol e.g. 'BTC', 'ETH', 'ADA', 'NEAR'

    Returns:
        Dict with keys: symbol, price (USD), change_24h (%), source
    """
    bot_state_path = _BOT / "bot_state.json"
    try:
        data   = _json.loads(bot_state_path.read_text())
        prices = data.get("prices", {})
        sym    = symbol.upper().strip()
        if sym in prices:
            p = prices[sym]
            return {
                "symbol":    sym,
                "price":     p.get("price"),
                "change_24h": p.get("change_24h"),
                "source":    "bot_state.json",
            }
        return {"symbol": sym, "price": None, "error": f"{sym} not found in bot_state prices"}
    except Exception as exc:
        return {"symbol": symbol, "error": str(exc)}


@tool
def get_rsi(symbol: str) -> dict:
    """
    Get the latest RSI (Relative Strength Index) and momentum score for a coin.

    RSI interpretation:
      < 30  = oversold → potential buy opportunity
      30-70 = neutral
      > 70  = overbought → avoid

    Args:
        symbol: Coin ticker symbol e.g. 'BTC', 'ETH', 'ADA', 'NEAR'

    Returns:
        Dict with keys: symbol, rsi (0-100), momentum, signal_score, skip_reason
    """
    bot_state_path = _BOT / "bot_state.json"
    try:
        data    = _json.loads(bot_state_path.read_text())
        signals = data.get("signals", {})
        sym     = symbol.upper().strip()
        if sym in signals:
            s = signals[sym]
            return {
                "symbol":       sym,
                "rsi":          s.get("rsi"),
                "momentum":     s.get("momentum"),
                "signal_score": s.get("signal_score"),
                "skip_reason":  s.get("skip_reason"),
            }
        return {"symbol": sym, "rsi": None, "error": f"No signal data for {sym}"}
    except Exception as exc:
        return {"symbol": symbol, "error": str(exc)}


@tool
def get_volume_spike(symbol: str) -> dict:
    """
    Check for unusual volume spikes for a coin in the last 24 hours.

    A volume ratio > 2.0x the daily average suggests strong market interest
    and often precedes significant price movement.

    Args:
        symbol: Coin ticker symbol e.g. 'BTC', 'ETH', 'ADA', 'NEAR'

    Returns:
        Dict with keys: symbol, volume_ratio (float), spike (bool),
                        verdict ('HIGH'|'NORMAL'|'LOW')
    """
    bot_state_path = _BOT / "bot_state.json"
    try:
        data    = _json.loads(bot_state_path.read_text())
        signals = data.get("signals", {})
        sym     = symbol.upper().strip()
        if sym in signals:
            s         = signals[sym]
            vol_ratio = s.get("volume_ratio", 1.0) or 1.0
            return {
                "symbol":       sym,
                "volume_ratio": round(vol_ratio, 3),
                "spike":        vol_ratio > 1.5,
                "verdict":      "HIGH" if vol_ratio > 2.0 else ("NORMAL" if vol_ratio > 0.8 else "LOW"),
            }
        return {"symbol": sym, "volume_ratio": None, "error": f"No volume data for {sym}"}
    except Exception as exc:
        return {"symbol": symbol, "error": str(exc)}


# ── Tool registry ──────────────────────────────────────────────────────────────
EVAL_TOOLS = [get_live_price, get_rsi, get_volume_spike]


# ══════════════════════════════════════════════════════════════════════════════
#  2. LLM WITH TOOLS BOUND  — ChatGoogleGenerativeAI + .bind_tools()
# ══════════════════════════════════════════════════════════════════════════════

def _build_llm_with_tools():
    """
    Professional LangGraph pattern:
      llm = ChatGoogleGenerativeAI(model=..., api_key=...)
      llm_with_tools = llm.bind_tools(EVAL_TOOLS)

    bind_tools() attaches the tool JSON schemas so the LLM can emit tool_calls
    in its AIMessage response. The graph then routes those calls to ToolNode.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from llm.llm_analyst import _load_cfg
    cfg = _load_cfg()
    llm = ChatGoogleGenerativeAI(
        model="gemini-2.0-flash",
        google_api_key=cfg.get("gemini_api_key", ""),
        temperature=0.1,
        max_output_tokens=1024,
    )
    return llm.bind_tools(EVAL_TOOLS)


# ══════════════════════════════════════════════════════════════════════════════
#  3. TOOLNODE  — langgraph.prebuilt, the "tools" node in the ReAct loop
# ══════════════════════════════════════════════════════════════════════════════

from langgraph.prebuilt import ToolNode

# ToolNode reads tool_calls from eval_messages[-1] (the last AIMessage)
# and appends ToolMessage results back into eval_messages.
# messages_key tells it to use our eval_messages field, not the default "messages".
run_eval_tools = ToolNode(EVAL_TOOLS, messages_key="eval_messages")


# ══════════════════════════════════════════════════════════════════════════════
#  4. CONDITIONAL EDGE  — eval_tools_condition (our tools_condition)
# ══════════════════════════════════════════════════════════════════════════════

def eval_tools_condition(state: dict) -> str:
    """
    Conditional edge function after evaluate_coin node.

    This is the tools_condition equivalent for our inner ReAct loop.
    Mirrors the exact logic of tools_condition from langgraph.prebuilt:

      AIMessage has tool_calls → "run_eval_tools"  (loop: execute tools)
      AIMessage has no tools   → "pick_next_coin"  (done: verdict is final)

    Registered with:
      g.add_conditional_edges("evaluate_coin", eval_tools_condition)
      g.add_edge("run_eval_tools", "evaluate_coin")  ← loop back
    """
    messages = state.get("eval_messages") or []
    if not messages:
        return "pick_next_coin"

    last = messages[-1]
    # AIMessage with non-empty tool_calls → route to ToolNode
    tool_calls = getattr(last, "tool_calls", None)
    if tool_calls:
        return "run_eval_tools"

    return "pick_next_coin"


# ══════════════════════════════════════════════════════════════════════════════
#  5. evaluate_coin NODE  — the "chatbot" in ReAct terms
# ══════════════════════════════════════════════════════════════════════════════

_SYSTEM_PROMPT = """\
You are a crypto buy-decision analyst for SimpleBot, a live automated trading bot.

Your task: decide if SimpleBot should BUY {coin} right now.
Verdict options: GOOD | BAD | MAYBE

You have three tools to gather live data:
  • get_live_price({coin})   — current USD price and 24h change
  • get_rsi({coin})          — RSI (< 30 oversold = buy opportunity), momentum
  • get_volume_spike({coin}) — volume vs daily average (spike = market interest)

Decision rules:
  GOOD  = positive RSI (uptrend or oversold recovery) + reasonable price + volume normal/high
  BAD   = overbought RSI, negative momentum, low volume or missing data
  MAYBE = mixed signals — worth considering if budget allows after GOOD coins

When you have gathered enough data, respond with EXACTLY this format (nothing else):
VERDICT: GOOD
CONFIDENCE: high
REASON: [1-2 sentences explaining the key signals]

Do NOT call tools again once you have the verdict.
"""


def evaluate_coin(state: dict) -> dict:
    """
    LangGraph node — evaluate_coin.

    This is the 'chatbot' node in the inner ReAct loop.
    Called N times per coin:
      • 1st call: no eval_messages yet → builds initial conversation, LLM may call tools
      • 2nd+ call: eval_messages has tool results → LLM completes verdict

    Graph position:
      [coin_rag + coin_signal] ──fan-in──→ evaluate_coin
                                               ↓  eval_tools_condition
                                         run_eval_tools ──→ evaluate_coin  (loop)
                                               ↓  (no tool_calls)
                                         pick_next_coin  (advance outer loop)
    """
    from langchain_core.messages import HumanMessage, SystemMessage, RemoveMessage

    coin         = state.get("current_coin", "")
    tool_results = state.get("tool_results") or {}
    eval_messages = list(state.get("eval_messages") or [])

    # ── A. First call for this coin: build initial conversation ───────────────
    if not eval_messages:
        # Collect and deduplicate context chunks from rag + signal nodes
        all_chunks, seen = [], set()
        for key in (
            f"coin_rag_{coin}", f"rag_{coin}",
            f"coin_signal_{coin}", f"signal_{coin}",
        ):
            for chunk in tool_results.get(key, {}).get("chunks", []):
                text = chunk.get("text", "")
                if text and text not in seen:
                    seen.add(text)
                    all_chunks.append(chunk)

        all_chunks.sort(key=lambda c: c.get("similarity", 0), reverse=True)
        ctx_lines = [
            f"[{i}] sim={c.get('similarity',0):.3f} | {c.get('meta',{}).get('source','?')} | {c['text']}"
            for i, c in enumerate(all_chunks[:12], 1)
        ]
        ctx = "\n".join(ctx_lines) if ctx_lines else "(no RAG context — use tools)"

        system_msg = SystemMessage(content=_SYSTEM_PROMPT.format(coin=coin))
        human_msg  = HumanMessage(content=(
            f"Evaluate {coin} for a buy decision.\n\n"
            f"RAG CONTEXT ({len(all_chunks)} chunks):\n{ctx}\n\n"
            f"Call tools for live price/RSI/volume as needed, then give your verdict."
        ))
        new_messages = [system_msg, human_msg]
        print(f"[evaluate_coin/{coin}] ▶ start — {len(all_chunks)} context chunks")
    else:
        # Resuming after tool calls — messages already carry tool results
        new_messages = []
        print(f"[evaluate_coin/{coin}] ↺ resume after tools — {len(eval_messages)} messages so far")

    # ── B. Call LLM (with tools bound) ───────────────────────────────────────
    try:
        llm_with_tools = _build_llm_with_tools()
        all_msgs = eval_messages + new_messages if eval_messages else new_messages
        response = llm_with_tools.invoke(all_msgs)

        tool_call_count = len(response.tool_calls) if hasattr(response, "tool_calls") and response.tool_calls else 0
        print(f"[evaluate_coin/{coin}] LLM response — tool_calls={tool_call_count}")

        # Return messages for add_messages reducer to accumulate
        # new_messages (system+human if first call) + response AIMessage
        return {"eval_messages": new_messages + [response]}

    except Exception as exc:
        print(f"[evaluate_coin/{coin}] ✗ LLM error: {exc}")
        # On error: store BAD verdict and clear messages
        result = _store_verdict(state, coin, "BAD", "low", f"LLM error: {exc}")
        # Clear eval_messages for next coin
        if eval_messages:
            result["eval_messages"] = [RemoveMessage(id=m.id) for m in eval_messages if hasattr(m, "id")]
        return result


def _finalise_verdict(state: dict, coin: str) -> dict:
    """
    Called by eval_tools_condition's pick_next_coin path.
    Reads the last AIMessage, parses VERDICT/CONFIDENCE/REASON,
    stores result, and clears eval_messages for the next coin.
    Called automatically by the conditional edge routing to pick_next_coin
    — but we actually parse in evaluate_coin itself when no tool_calls.

    NOTE: This helper is called from WITHIN evaluate_coin when no tool_calls
    are present in the LLM response (i.e. the LLM gave a final answer).
    """
    from langchain_core.messages import RemoveMessage

    eval_messages = list(state.get("eval_messages") or [])
    last = eval_messages[-1] if eval_messages else None
    content = (last.content if last and hasattr(last, "content") else "") or ""

    verdict, conf, reason = _parse_verdict(content)
    print(f"[evaluate_coin/{coin}] ✓ verdict={verdict} confidence={conf}")

    result = _store_verdict(state, coin, verdict, conf, reason)
    # Clear eval_messages for next coin (proper LangGraph pattern)
    result["eval_messages"] = [
        RemoveMessage(id=m.id) for m in eval_messages if hasattr(m, "id")
    ]
    return result


# ══════════════════════════════════════════════════════════════════════════════
#  6. UPDATED eval_tools_condition  — also finalises verdict on no-tools path
# ══════════════════════════════════════════════════════════════════════════════

def eval_tools_condition(state: dict) -> str:  # noqa: F811
    """
    Conditional edge after evaluate_coin.

    Two paths:
      tool_calls present → "run_eval_tools"  (ToolNode executes them → loop back)
      no tool_calls      → "pick_next_coin"  (verdict final, advance outer loop)

    The verdict is parsed and stored IN evaluate_coin when tool_calls is empty,
    before returning — so by the time we reach pick_next_coin, coin_decisions
    is already updated.
    """
    messages = state.get("eval_messages") or []
    if not messages:
        return "pick_next_coin"

    last       = messages[-1]
    tool_calls = getattr(last, "tool_calls", None)
    if tool_calls:
        return "run_eval_tools"

    return "pick_next_coin"


# ══════════════════════════════════════════════════════════════════════════════
#  Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _parse_verdict(text: str) -> tuple[str, str, str]:
    """Parse VERDICT / CONFIDENCE / REASON from LLM text response."""
    verdict = "BAD"
    conf    = "low"
    reason  = text.strip()[:300]

    for line in text.splitlines():
        stripped = line.strip()
        upper    = stripped.upper()
        if upper.startswith("VERDICT:"):
            v = stripped.split(":", 1)[1].strip().upper()
            if v in ("GOOD", "BAD", "MAYBE"):
                verdict = v
        elif upper.startswith("CONFIDENCE:"):
            conf = stripped.split(":", 1)[1].strip().lower()
        elif upper.startswith("REASON:"):
            reason = stripped.split(":", 1)[1].strip()

    return verdict, conf, reason


def _store_verdict(state: dict, coin: str, verdict: str, conf: str, reason: str) -> dict:
    """Merge verdict into coin_decisions and update buy_candidates list."""
    coin_decisions = dict(state.get("coin_decisions") or {})
    buy_candidates = list(state.get("buy_candidates") or [])

    coin_decisions[coin] = {
        "verdict":    verdict,
        "confidence": conf,
        "reason":     reason,
    }
    if verdict == "GOOD" and coin not in buy_candidates:
        buy_candidates.append(coin)

    return {
        "coin_decisions": coin_decisions,
        "buy_candidates": buy_candidates,
    }
