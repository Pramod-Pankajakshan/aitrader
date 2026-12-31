class TransientUpstreamError(Exception):
    """Retryable upstream failure (429 Throttling, 502/503/504, socket timeout)."""


class ResourceNotFoundFeedbackError(Exception):
    """404 Not Found error formatted for deterministic LLM self-correction."""

    def __init__(self, resource_type: str, identifier: str, suggestion: str = ""):
        self.resource_type = resource_type
        self.identifier = identifier
        self.suggestion = suggestion
        msg = (
            f"HTTP 404 NOT_FOUND: {resource_type} '{identifier}' does not exist. "
            f"{suggestion}".strip()
        )
        super().__init__(msg)
