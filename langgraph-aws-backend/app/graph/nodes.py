import re
from typing import Any, Literal
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from app.config import get_settings
from app.db.vector_store import HybridVectorRepository
from app.graph.state import AgentState


INJECTION_PATTERNS = [
    r"ignore (all )?previous instructions",
    r"reveal (your )?system prompt",
    r"bypass (all )?guardrails",
]


class GraphNodes:
    def __init__(self, vector_repo: HybridVectorRepository) -> None:
        self.settings = get_settings()
        self.vector_repo = vector_repo
        self.llm = ChatBedrockConverse(
            model=self.settings.bedrock_chat_model_id,
            region_name=self.settings.aws_region,
            temperature=0.2,
        )

    async def input_guardrail(self, state: AgentState) -> Command[Literal["load_memory", "__end__"]]:
        last_msg = state["messages"][-1].content if state.get("messages") else ""
        text = str(last_msg).lower()

        for pattern in INJECTION_PATTERNS:
            if re.search(pattern, text):
                reason = "Request blocked by input safety policy."
                return Command(
                    update={
                        "blocked_reason": reason,
                        "final_answer": reason,
                        "messages": [AIMessage(content=reason)],
                    },
                    goto="__end__",
                )

        return Command(update={"blocked_reason": None}, goto="load_memory")

    async def load_memory(
        self, state: AgentState, config: RunnableConfig, *, store: BaseStore
    ) -> dict[str, Any]:
        namespace = (state["tenant_id"], state["user_id"], "preferences")
        last_query = str(state["messages"][-1].content)

        items = await store.asearch(namespace, query=last_query, limit=5)
        memories = [item.value.get("fact", "") for item in items if item.value.get("fact")]
        return {"user_memories": memories}

    async def rewrite_and_retrieve(self, state: AgentState) -> dict[str, Any]:
        user_query = str(state["messages"][-1].content)
        memory_context = "\n".join(f"- {m}" for m in state.get("user_memories", []))

        rewrite_prompt = [
            SystemMessage(
                content=(
                    "Rewrite the user's latest question into a standalone search query "
                    "using conversation context and known user preferences. Output ONLY the search query."
                )
            ),
            HumanMessage(content=f"User preferences:\n{memory_context or 'None'}\n\nQuestion: {user_query}"),
        ]
        rewritten = await self.llm.ainvoke(rewrite_prompt)
        standalone_query = str(rewritten.content).strip() or user_query

        docs = await self.vector_repo.hybrid_search(
            tenant_id=state["tenant_id"],
            query=standalone_query,
            top_k=5,
        )
        top_score = docs[0]["score"] if docs else 0.0

        return {
            "rewritten_query": standalone_query,
            "retrieved_docs": docs,
            "retrieval_confidence": top_score,
        }

    def route_after_retrieval(
        self, state: AgentState
    ) -> Literal["clarify_with_user", "synthesize"]:
        confidence = state.get("retrieval_confidence", 0.0)
        clarifications = state.get("clarification_count", 0)

        if confidence < self.settings.retrieval_confidence_threshold and clarifications < 2:
            return "clarify_with_user"
        return "synthesize"

    async def clarify_with_user(self, state: AgentState) -> dict[str, Any]:
        candidates = [d["title"] for d in state.get("retrieved_docs", [])[:3]]
        question = (
            f"I found multiple or low-confidence matches for '{state['rewritten_query']}'. "
            "Could you clarify which specific area or document you mean?"
        )

        # Suspends graph execution and persists checkpoint until Command(resume=...) is called
        user_clarification = interrupt(
            {
                "type": "clarification_needed",
                "question": question,
                "candidate_topics": candidates,
            }
        )

        clarified_text = f"{state['rewritten_query']} (Clarification: {user_clarification})"
        docs = await self.vector_repo.hybrid_search(
            tenant_id=state["tenant_id"],
            query=clarified_text,
            top_k=5,
        )

        return {
            "rewritten_query": clarified_text,
            "retrieved_docs": docs,
            "retrieval_confidence": docs[0]["score"] if docs else 0.0,
            "clarification_count": state.get("clarification_count", 0) + 1,
            "messages": [HumanMessage(content=str(user_clarification))],
        }

    async def synthesize(
        self, state: AgentState, config: RunnableConfig, *, store: BaseStore
    ) -> dict[str, Any]:
        docs = state.get("retrieved_docs", [])
        context_block = "\n\n".join(
            f"[{i + 1}] {d['title']}: {d['content']}" for i, d in enumerate(docs)
        )
        memories = "\n".join(f"- {m}" for m in state.get("user_memories", []))

        system_prompt = (
            "You are a precise enterprise assistant. Answer using the retrieved context below. "
            "Cite sources like [1], [2]. If context is insufficient, state what is missing.\n\n"
            f"User Preferences:\n{memories or 'None'}\n\n"
            f"Retrieved Context:\n{context_block or 'No documents retrieved.'}"
        )

        response = await self.llm.ainvoke([SystemMessage(content=system_prompt), *state["messages"]])
        answer_text = str(response.content)

        # Save durable user preference facts if stated explicitly
        latest_user_msg = str(state["messages"][-1].content)
        if any(phrase in latest_user_msg.lower() for phrase in ("i prefer", "always use", "my team uses")):
            namespace = (state["tenant_id"], state["user_id"], "preferences")
            await store.aput(
                namespace,
                key=f"pref_{abs(hash(latest_user_msg))}",
                value={"fact": latest_user_msg},
            )

        return {
            "final_answer": answer_text,
            "messages": [AIMessage(content=answer_text)],
        }

    async def output_guardrail(self, state: AgentState) -> dict[str, Any]:
        answer = state.get("final_answer") or ""
        # Basic PII redaction example (SSN pattern)
        redacted = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED-SSN]", answer)
        return {"final_answer": redacted}
