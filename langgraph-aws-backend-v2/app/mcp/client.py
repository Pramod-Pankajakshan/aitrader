import json
from typing import Any
from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from app.core.config import settings
from app.core.logging import logger
from app.resilience.exceptions import ResourceNotFoundFeedbackError
from app.resilience.retry import map_404_to_llm_feedback, with_transient_retry


def _wrap_mcp_tool(tool: BaseTool) -> BaseTool:
    """Wraps MCP tools/call with tenacity transient retries + 404 LLM feedback."""

    @with_transient_retry
    async def _resilient_invoke(**kwargs: Any) -> Any:
        try:
            return await tool.ainvoke(kwargs)
        except Exception as exc:
            identifier = str(kwargs.get("id") or kwargs.get("resource_id") or kwargs)
            try:
                map_404_to_llm_feedback(exc, resource_type=f"MCPTool:{tool.name}", identifier=identifier)
            except ResourceNotFoundFeedbackError as not_found_err:
                return str(not_found_err)
            raise

    return StructuredTool(
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema,
        coroutine=_resilient_invoke,
    )


class MCPToolRegistry:
    """Discovers MCP tools (tools/list) and exposes resilient tools/call wrappers."""

    def __init__(self) -> None:
        self._tools: list[BaseTool] = []

    async def refresh_tools(self) -> list[BaseTool]:
        raw_cfg = settings.mcp_servers_json.strip()
        if not raw_cfg or raw_cfg == "{}":
            self._tools = []
            return self._tools

        server_config = json.loads(raw_cfg)
        try:
            client = MultiServerMCPClient(server_config)
            discovered = await client.get_tools()
            self._tools = [_wrap_mcp_tool(t) for t in discovered]
            logger.info("mcp_tools_discovered", count=len(self._tools), names=[t.name for t in self._tools])
        except Exception as exc:
            logger.warning("mcp_discovery_failed", error=str(exc))
            self._tools = []
        return self._tools

    def get_tools(self) -> list[BaseTool]:
        return self._tools


mcp_registry = MCPToolRegistry()
