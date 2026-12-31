from typing import Annotated, Any, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    tenant_id: str
    user_id: str
    user_roles: list[str]
    rewritten_query: str
    retrieved_docs: list[dict[str, Any]]
    top_confidence: float
    clarification_needed: bool
    clarification_question: str
    grounding_passed: bool
    grounding_notes: str
    retry_count: int
