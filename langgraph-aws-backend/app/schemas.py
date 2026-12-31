from typing import Any, Literal
from pydantic import BaseModel, Field


class UserContext(BaseModel):
    tenant_id: str
    user_id: str
    roles: list[str] = Field(default_factory=list)


class ChatRequest(BaseModel):
    thread_id: str = Field(..., description="Client conversation session ID")
    message: str | None = Field(default=None, description="New user message")
    resume_payload: Any | None = Field(
        default=None,
        description="Value passed back to LangGraph Command(resume=...) after an interrupt",
    )


class ChatResponse(BaseModel):
    status: Literal["completed", "interrupted", "blocked"]
    thread_id: str
    answer: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
