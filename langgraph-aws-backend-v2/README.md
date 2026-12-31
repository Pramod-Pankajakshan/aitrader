# Enterprise LangGraph AWS Bedrock Backend (v2.0)

Production-ready FastAPI + LangGraph + PostgreSQL (`pgvector`) + AWS Bedrock + MCP backend configured for IntelliJ IDEA / PyCharm.

## What's New in v2.0
- **Amazon Nova Micro (`amazon.nova-micro-v1:0`)**: Fast query rewriting (`query_rewrite_node`) and faithfulness verification (`grounding_check_node`).
- **MCP Integration (`langchain-mcp-adapters`)**: Dynamic `tools/list` discovery and resilient `tools/call` execution via `MultiServerMCPClient`.
- **3-Layer Resilience Wrappers (`app/resilience/retry.py`)**:
  - `botocore` adaptive retries and strict connect/read timeouts.
  - `tenacity` exponential backoff with full jitter for transient `429`, `502`, `503`, `504`, and socket timeouts.
  - Deterministic `ResourceNotFoundFeedbackError` mapping HTTP/AWS `404` responses into actionable LLM `ToolMessage` feedback.
- **Full Architecture Diagram**: Saved at `docs/architecture_diagram_v2.png` alongside `docs/ARCHITECTURE.md`.

## Quickstart (IntelliJ IDEA / Local)
1. Start PostgreSQL with `pgvector`:
   ```bash
   docker compose up -d
   ```
2. Create a Python 3.11+ virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   ```
3. Copy `.env.example` to `.env` and configure AWS credentials and `MCP_SERVERS_JSON`.
4. Run the FastAPI server (or select **Run FastAPI Server** in IntelliJ Run Configurations):
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```
