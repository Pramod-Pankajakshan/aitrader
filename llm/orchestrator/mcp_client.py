"""
mcp_client.py — LangGraph ↔ Binance MCP connector
====================================================
Connects the LangGraph orchestrator to the Binance LLM MCP container
running at http://localhost:8002/sse.

Public API:
    from llm.orchestrator.mcp_client import get_eval_tools, MCPClientError

    tools = get_eval_tools()   # call once at startup or per-graph-build
    # tools is a list of LangChain BaseTool objects, ready for ToolNode

Design:
  - Uses langchain-mcp-adapters MultiServerMCPClient
  - SSE transport (HTTP) — Docker container, same host
  - Cached at module level after first call (tools don't change at runtime)
  - Configurable via MCP_SERVER_URL env var (default localhost:8002)

Dependencies:
    pip install langchain-mcp-adapters  (Mint: pip3 install --break-system-packages)
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import List

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────

MCP_SERVER_URL: str = os.getenv(
    "MCP_SERVER_URL",
    "http://localhost:8002/sse",
)

# ── Tool cache ────────────────────────────────────────────────────────────────
_tool_cache: list | None = None


class MCPClientError(Exception):
    """Raised when MCP server is unreachable or returns no tools."""


# ── Internal async loader ─────────────────────────────────────────────────────

async def _load_tools_async() -> list:
    """
    Connect to the Binance MCP container via SSE and fetch the tool list.
    Returns a list of LangChain BaseTool objects.
    """
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except ImportError as exc:
        raise MCPClientError(
            "langchain-mcp-adapters not installed. "
            "Run: pip3 install langchain-mcp-adapters --break-system-packages"
        ) from exc

    logger.info("[mcp_client] connecting to %s", MCP_SERVER_URL)

    try:
        # langchain-mcp-adapters 0.1.0+: MultiServerMCPClient is NOT a context manager
        client = MultiServerMCPClient(
            {
                "binance": {
                    "url": MCP_SERVER_URL,
                    "transport": "sse",
                },
                "fetch": {
                    "command": "python3",
                    "args": ["-m", "mcp_server_fetch"],
                    "transport": "stdio",
                },
            }
        )
        tools = await client.get_tools()

        if not tools:
            raise MCPClientError(
                f"MCP server at {MCP_SERVER_URL} returned zero tools. "
                "Is the Docker container running?"
            )

        logger.info(
            "[mcp_client] loaded %d tools: %s",
            len(tools),
            [t.name for t in tools],
        )
        return tools

    except MCPClientError:
        raise
    except Exception as exc:
        raise MCPClientError(
            f"Failed to connect to MCP server at {MCP_SERVER_URL}: {exc}. "
            "Start with: docker compose -f llm/mcp/docker-compose.yml up -d"
        ) from exc


# ── Public API ────────────────────────────────────────────────────────────────

def get_eval_tools(force_reload: bool = False) -> list:
    """
    Return LangChain tools fetched from the Binance MCP container.

    Caches the result — subsequent calls return the same list instantly.
    Pass force_reload=True to reconnect (e.g. after container restart).

    These tools are drop-in replacements for the old local @tool functions
    in coin_evaluator.py and are wired into ToolNode(EVAL_TOOLS).

    Tools available:
      From binance MCP:
        - get_live_price
        - get_volume_spike
        - get_rsi
        - get_macd
        - get_portfolio_state
      From fetch MCP:
        - fetch  (fetches any public URL — gold/silver prices, Fear&Greed, etc)

    Raises:
        MCPClientError — if server is unreachable or returns no tools
    """
    global _tool_cache

    if _tool_cache is not None and not force_reload:
        return _tool_cache

    try:
        # asyncio.run() always creates a fresh event loop — safe in any thread
        # including Flask worker threads (Python 3.10+ deprecated get_event_loop
        # in non-main threads, so never use it here).
        _tool_cache = asyncio.run(_load_tools_async())
    except Exception as exc:
        if isinstance(exc, MCPClientError):
            raise
        raise MCPClientError(str(exc)) from exc

    return _tool_cache


def get_tool_names() -> list[str]:
    """Return the names of all MCP tools (for logging/debugging)."""
    return [t.name for t in get_eval_tools()]
