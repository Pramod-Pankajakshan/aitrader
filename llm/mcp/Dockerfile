# Dockerfile — Binance LLM MCP server
# =====================================
# Runs FastMCP over SSE transport on port 8002.
# The LangGraph orchestrator (Mint) connects to http://localhost:8002/sse.
#
# Build:
#   docker build -t binance-llm-mcp .
#
# Run:
#   docker run --env-file .env -p 127.0.0.1:8002:8002 \
#     -v /home/pramod/bot/datastore/trades/bot_persist.json:/data/bot_persist.json:ro \
#     binance-llm-mcp

FROM python:3.11-slim

# Metadata
LABEL maintainer="pramodp3@gmail.com"
LABEL description="Binance.US read-only MCP server for LLM orchestrator"
LABEL version="1.0.0"

# Security: run as non-root
RUN addgroup --system mcp && adduser --system --ingroup mcp mcp

WORKDIR /app

# Install dependencies first (layer cached until requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Bot persist.json is mounted read-only at /data/
RUN mkdir -p /data && chown mcp:mcp /data

# Switch to non-root user
USER mcp

# Expose SSE port
EXPOSE 8002

# Health check (calls /health route on the MCP server)
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import httpx; r=httpx.get('http://localhost:8002/health',timeout=5); exit(0 if r.status_code<500 else 1)"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8002

# Run as module so relative imports resolve correctly
CMD ["python", "-m", "llm.mcp.server"]
