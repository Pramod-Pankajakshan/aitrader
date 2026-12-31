import httpx
import pytest
from app.resilience.exceptions import ResourceNotFoundFeedbackError
from app.resilience.retry import is_transient_exception, map_404_to_llm_feedback


def test_404_mapped_to_llm_feedback():
    req = httpx.Request("GET", "https://api.example.com/items/999")
    resp = httpx.Response(404, request=req)
    exc = httpx.HTTPStatusError("Not Found", request=req, response=resp)

    with pytest.raises(ResourceNotFoundFeedbackError) as caught:
        map_404_to_llm_feedback(exc, resource_type="Ticket", identifier="999")
    assert "HTTP 404 NOT_FOUND" in str(caught.value)
    assert "999" in str(caught.value)


def test_transient_429_is_retryable():
    req = httpx.Request("POST", "https://bedrock-runtime.us-east-1.amazonaws.com")
    resp = httpx.Response(429, request=req)
    exc = httpx.HTTPStatusError("Too Many Requests", request=req, response=resp)
    assert is_transient_exception(exc) is True
