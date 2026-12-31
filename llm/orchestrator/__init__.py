"""
llm/orchestrator — LangGraph orchestrator for SimpleBot RAG chatbot
====================================================================
Entry point: graph.py  (run with: python3 -m llm.orchestrator.graph --chat)

Modules:
  state.py          — GraphState TypedDict (shared across all nodes)
  intent_parser.py  — parse_intent node: Gemini extracts intent/tokens/date
  tools/
    rag_tool.py     — query ChromaDB + MetadataFilter + ThresholdFilter per token
    signal_tool.py  — fetch market_signals chunks last 2 hours
    portfolio_tool.py — read bot_state.json for balance + open positions
  synthesizer.py    — combine tool results + PromptBuilder + Gemini final call
  graph.py          — StateGraph definition + CLI --chat entrypoint
"""
