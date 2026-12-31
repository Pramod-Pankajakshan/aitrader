# LangGraph Production Backend on AWS

Production-ready Python backend for a multi-tenant, multi-user LangGraph agent featuring:
- **Short-term thread persistence** (`AsyncPostgresSaver`) with tenant/user isolation
- **Long-term cross-thread memory** (`AsyncPostgresStore`)
- **Hybrid Vector + Lexical RAG** (`pgvector` + `tsvector` with Reciprocal Rank Fusion)
- **Human-in-the-Loop (HITL) Clarification** via `interrupt()` and `Command(resume=...)`
- **Input & Output Guardrails**
- **Dual Deployment Targets**: Self-hosted **FastAPI (ECS Fargate / EKS)** with SSE streaming AND **Amazon Bedrock AgentCore Runtime** (`BedrockAgentCoreApp`)

## Project Structure

```text
langgraph-aws-backend/
├── app/
│   ├── __init__.py
│   ├── config.py              # Pydantic settings & AWS/DB environment config
│   ├── schemas.py             # API request/response & JWT context models
│   ├── db/
│   │   ├── __init__.py
│   │   ├── pool.py            # AsyncConnectionPool & checkpointer/store lifecycle
│   │   └── vector_store.py    # pgvector + tsvector hybrid RRF search
│   ├── graph/
│   │   ├── __init__.py
│   │   ├── state.py           # TypedDict AgentState with reducers
│   │   ├── nodes.py           # Guardrails, memory, retrieval, HITL, synthesis
│   │   └── builder.py         # StateGraph wiring & compilation
│   └── api/
│       ├── __init__.py
│       ├── auth.py            # Tenant & user JWT verification & thread scoping
│       └── fastapi_app.py     # FastAPI HTTP + SSE streaming endpoints
├── deploy/
│   ├── agentcore_app.py       # Amazon Bedrock AgentCore Runtime entrypoint
│   └── Dockerfile             # Multi-stage production container image
├── tests/
│   └── test_graph_flow.py     # Pytest suite for interrupt & resume flows
├── .env.example
├── pyproject.toml
└── requirements.txt
```

## Quickstart (Local / IntelliJ)

1. Open `langgraph-aws-backend` in IntelliJ IDEA / PyCharm.
2. Create a Python 3.11+ virtualenv and install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill in your PostgreSQL (`pgvector` enabled) and AWS Bedrock credentials.
4. Run FastAPI locally:
   ```bash
   uvicorn app.api.fastapi_app:app --reload --port 8000
   ```
