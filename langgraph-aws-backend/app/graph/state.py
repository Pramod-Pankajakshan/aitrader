from typing import Annotated, Any, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    tenant_id: str
    user_id: str
    rewritten_query: str
    user_memories: list[str]
    retrieved_docs: list[dict[str, Any]]
    retrieval_confidence: float
    clarification_count: int
    blocked_reason: str | None
    final_answer: str | None
