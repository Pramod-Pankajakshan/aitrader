from typing import Any
from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    tenant_id: str = Field(..., examples=["acme-corp"])
    user_id: str = Field(..., examples=["u-1042"])
    thread_id: str = Field(..., examples=["thread-9981"])
    user_roles: list[str] = Field(default_factory=lambda: ["employee"])
    message: str = Field(..., examples=["Summarize our Q4 incident response policy."])


class ResumeRequest(BaseModel):
    tenant_id: str
    user_id: str
    thread_id: str
    user_roles: list[str] = Field(default_factory=lambda: ["employee"])
    resume_value: str


class ChatResponse(BaseModel):
    status: str  # "completed" | "interrupted"
    thread_id: str
    answer: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    grounding_passed: bool = True


class IngestDocumentRequest(BaseModel):
    tenant_id: str
    source_uri: str
    title: str
    allowed_roles: list[str] = Field(default_factory=lambda: ["employee"])
    chunks: list[str]
