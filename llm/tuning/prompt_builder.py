"""
prompt_builder.py — Structured Prompt Builder
==============================================
Replaces the hardcoded _build_prompt() in llm_analyst.py with a
configurable, reusable class. Each tool (market_sentiment, model_health)
gets its own builder instance with tuned instructions.

Usage:
    from llm.tuning.prompt_builder import PromptBuilder

    builder = PromptBuilder(
        role="crypto trading analyst",
        verdict_options=["GOOD", "OK", "PANIC"],
        max_sentences=2,
        require_confidence=True,
        recency_warning_hours=2,
    )
    prompt = builder.build(chunks, question)
"""


class PromptBuilder:
    """
    Builds structured prompts for RAG-backed LLM calls.

    Args:
        role:                   Who the LLM is acting as.
        verdict_options:        Allowed verdict strings (e.g. ["GOOD","OK","PANIC"]).
        max_sentences:          Max sentences in the reasoning part.
        require_confidence:     If True, output includes HIGH/MEDIUM/LOW/INSUFFICIENT.
        recency_warning_hours:  Warn LLM if context older than N hours.
        min_chunks_for_verdict: Require at least N chunks to issue a verdict.
        system_name:            Name of the system being analysed (for context).
    """

    def __init__(
        self,
        role: str = "crypto trading analyst",
        verdict_options: list[str] | None = None,
        max_sentences: int = 2,
        require_confidence: bool = True,
        recency_warning_hours: int = 2,
        min_chunks_for_verdict: int = 3,
        system_name: str = "SimpleBot",
    ):
        self.role                   = role
        self.verdict_options        = verdict_options or ["GOOD", "OK", "PANIC"]
        self.max_sentences          = max_sentences
        self.require_confidence     = require_confidence
        self.recency_warning_hours  = recency_warning_hours
        self.min_chunks_for_verdict = min_chunks_for_verdict
        self.system_name            = system_name

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _format_context(self, chunks: list[dict]) -> str:
        if not chunks:
            return "(No context available — run rag_indexer.py --full first.)"
        lines = []
        for i, c in enumerate(chunks, 1):
            src  = c["meta"].get("source", "?")
            date = c["meta"].get("date", "")
            sim  = c.get("similarity", 0)
            lines.append(f"[{i}] (src={src} date={date} sim={sim:.3f}) {c['text']}")
        return "\n".join(lines)

    def _verdict_line(self) -> str:
        return " | ".join(self.verdict_options)

    def _format_line(self) -> str:
        if self.require_confidence:
            return (
                f"FORMAT: VERDICT | CONFIDENCE: high/medium/low/insufficient | "
                f"reasoning (max {self.max_sentences} sentence{'s' if self.max_sentences > 1 else ''})"
            )
        return (
            f"FORMAT: VERDICT: reasoning (max {self.max_sentences} sentence{'s' if self.max_sentences > 1 else ''})"
        )

    # ── Public ────────────────────────────────────────────────────────────────

    def build(self, chunks: list[dict], question: str) -> str:
        """
        Build a structured prompt from retrieved chunks and the question.

        Args:
            chunks:   Filtered list of {text, meta, similarity} dicts.
            question: The user/tool question to answer.

        Returns:
            Complete prompt string ready to send to the LLM.
        """
        context = self._format_context(chunks)
        n       = len(chunks)

        rules = [
            f"You are a {self.role} for {self.system_name}.",
            "",
            f"VERDICT OPTIONS: {self._verdict_line()}",
            self._format_line(),
            "",
            "RULES:",
            "- Base verdict ONLY on the context provided below, never on general knowledge.",
            f"- If context is older than {self.recency_warning_hours} hours, set confidence = low.",
            f"- If fewer than {self.min_chunks_for_verdict} chunks support the verdict, set confidence = low.",
            "- If no relevant context exists, respond: UNKNOWN | CONFIDENCE: insufficient | not enough data.",
            "- Never hallucinate values, prices, or dates not present in the context.",
        ]

        if n == 0:
            rules.append("- WARNING: No context was retrieved. Respond with UNKNOWN.")

        prompt_parts = [
            "\n".join(rules),
            "",
            f"CONTEXT ({n} chunk{'s' if n != 1 else ''}):",
            context,
            "",
            f"QUESTION: {question}",
            "ANSWER:",
        ]

        return "\n".join(prompt_parts)
