# Enterprise LangGraph AWS Backend Architecture (v2.0)

## End-to-End 4-Stage Pipeline

1. **Stage 1 — Edge Ingress & Multi-Tenant Identity**
   - FastAPI validates `tenant_id`, `user_id`, `user_roles`, and `thread_id`.
   - Composite thread keys (`tenant_id:user_id:thread_id`) isolate conversation state inside `AsyncPostgresSaver`.
2. **Stage 2 — Fast Query Rewriting & Hybrid RBAC Retrieval**
   - **Amazon Nova Micro** (`amazon.nova-micro-v1:0`) normalizes typos and resolves pronouns in sub-second latency.
   - **Cohere Embed v3** (`cohere.embed-english-v3`) produces 1024-d query vectors.
   - **PostgreSQL + pgvector** executes tenant- and ACL-filtered (`allowed_roles && user_roles`) Reciprocal Rank Fusion (Dense HNSW + BM25 `tsvector`).
   - **Cohere Rerank 3.5** (`cohere.rerank-v3-5:0`) scores top candidates and gates confidence.
3. **Stage 3 — Agentic Orchestration, Human-in-the-Loop & MCP Tools**
   - Low-confidence retrieval triggers LangGraph `interrupt()` for clarification (`POST /v1/chat/resume`).
   - **Claude 3.5 Sonnet v2** (`anthropic.claude-3-5-sonnet-20241022-v2:0`) synthesizes answers or calls external tools via `MultiServerMCPClient` (`tools/list` + `tools/call`).
4. **Stage 4 — Grounding Verification & Resilience Wrappers**
   - **Amazon Nova Micro** performs a final faithfulness check (`grounding_check_node`) before returning the response.
   - All Bedrock and MCP calls are wrapped with `botocore` adaptive retries, `tenacity` exponential jitter backoff for 429/5xx/timeouts, and deterministic 404 LLM self-correction feedback.
