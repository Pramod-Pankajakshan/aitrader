"""
intent_parser.py — LangGraph node: parse_intent
================================================
WHAT IT DOES (step by step):
  1. Takes state["question"] (raw user text)
  2. Builds a short JSON-extraction prompt asking Gemini to identify:
       intent    → history | trade_lookup | buy_signal | portfolio
       tokens    → list of coin symbols (["ADA","HBAR"] or [])
       date_range → {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"} or null
       action_filter → BUY | SELL | SKIP | HOLD | null
  3. Calls Gemini (low temp, small output) to parse
  4. Parses returned JSON safely
  5. Returns updated state slice (intent, tokens, date_range, action_filter)

Intent routing rules (used by graph.py to pick next nodes):
  history       → rag_tool(s) only, date filter applied
  trade_lookup  → rag_tool(s) only, action_filter applied
  buy_signal    → rag_tool(s) + signal_tool(s) in parallel fan-out
  portfolio     → portfolio_tool only (reads bot_state.json)
"""

import json
import os
import re
from datetime import date, timedelta


def parse_intent(state: dict) -> dict:
    """
    LangGraph node — parse_intent.

    Input state keys used:  question
    Output state keys set:  intent, tokens, date_range, action_filter
    """
    question = state.get("question", "").strip()
    if not question:
        return {
            "intent":        "history",
            "tokens":        [],
            "date_range":    None,
            "action_filter": None,
        }

    today = date.today().isoformat()
    week_ago = (date.today() - timedelta(days=7)).isoformat()

    prompt = f"""Extract trading query parameters from the user question below.
Return ONLY a valid JSON object with these exact keys:

{{
  "intent": "history" | "trade_lookup" | "buy_signal" | "portfolio" | "buy_decision" | "chitchat",
  "tokens": ["SYM1", "SYM2"],
  "date_range": {{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}} | null,
  "action_filter": "BUY" | "SELL" | "SKIP" | "HOLD" | null
}}

Intent rules:
- history: questions about what happened, past performance, P&L, activity
- trade_lookup: why did we buy/sell/skip a specific coin
- buy_signal: can we buy X now, should we enter, is X a good buy RIGHT NOW (single coin focus)
- portfolio: balance, positions, how much can we buy, open trades
- buy_decision: comparing multiple coins to decide which to buy (e.g. "should I buy X or Y", "which is better X or Y", "buy X vs Y")
- chitchat: greetings, small talk, help requests, what can you do, hi, hello, thanks, anything unrelated to trading

Today is {today}. If the user says "last X days", compute date_range.from = {week_ago} by default.
If no specific date mentioned, use the last 7 days.
Extract coin symbols (BTC, ETH, ADA, HBAR, UNI, etc) from tokens.
Return [] for tokens if none mentioned.

User question: {question}

JSON:"""

    try:
        from llm.llm_analyst import _load_cfg, _get_genai
        cfg = _load_cfg()
        client = _get_genai(cfg)
        from google.genai import types as gtypes
        response = client.models.generate_content(
            model="gemini-3.8-flash",
            contents=prompt,
            config=gtypes.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=512,
                response_mime_type="application/json",  # forces valid JSON, no preamble/fences
            ),
        )
        raw = (response.text or "").strip()
        # Strip markdown code fences if present (belt-and-suspenders)
        raw = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
        parsed = json.loads(raw)
    except Exception as e:
        print(f"[intent_parser] parse error ({e}) — falling back to defaults")
        # Extract coin symbols from question even on LLM failure
        _stop = {'DID','WE','BUY','SELL','THE','THIS','WEEK','LAST','TODAY',
                 'CAN','NOW','ANY','HOW','WHAT','WHY','WHEN','WAS','ARE','IS'}
        fallback_tokens = [t for t in re.findall(r'\b([A-Z]{2,6})\b', question.upper())
                           if t not in _stop][:3]
        parsed = {"tokens": fallback_tokens}

    # Sanitize + defaults
    valid_intents = {"history", "trade_lookup", "buy_signal", "portfolio", "buy_decision", "chitchat"}
    intent = parsed.get("intent", "chitchat")
    if intent not in valid_intents:
        intent = "chitchat"

    tokens_raw = parsed.get("tokens", [])
    tokens = [t.upper().strip() for t in tokens_raw if isinstance(t, str) and t.strip()]

    date_range = parsed.get("date_range")
    if isinstance(date_range, dict):
        # Validate format
        if "from" not in date_range or "to" not in date_range:
            date_range = {"from": week_ago, "to": today}
    else:
        date_range = {"from": week_ago, "to": today}

    valid_actions = {"BUY", "SELL", "SKIP", "HOLD", None}
    action_filter = parsed.get("action_filter")
    if isinstance(action_filter, str):
        action_filter = action_filter.upper()
    if action_filter not in valid_actions:
        action_filter = None

    print(f"[intent_parser] intent={intent} tokens={tokens} dates={date_range} action={action_filter}")

    return {
        "intent":        intent,
        "tokens":        tokens,
        "date_range":    date_range,
        "action_filter": action_filter,
    }
