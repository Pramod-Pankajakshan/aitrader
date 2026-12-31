from functools import wraps
from typing import Callable, TypeVar
import httpx
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)
import logging
from app.core.config import settings
from app.resilience.exceptions import ResourceNotFoundFeedbackError, TransientUpstreamError

T = TypeVar("T")
std_logger = logging.getLogger("resilience")

RETRYABLE_AWS_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
    "InternalServerException",
    "ModelTimeoutException",
    "RequestTimeout",
}


def is_transient_exception(exc: BaseException) -> bool:
    if isinstance(exc, (TransientUpstreamError, TimeoutError, ReadTimeoutError, EndpointConnectionError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {408, 429, 500, 502, 503, 504}
    if isinstance(exc, httpx.RequestError):
        return True
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        return code in RETRYABLE_AWS_CODES or status in {429, 500, 502, 503, 504}
    return False


def with_transient_retry(fn: Callable[..., T]) -> Callable[..., T]:
    """Exponential backoff + full jitter for transient network/429/5xx failures."""

    @retry(
        reraise=True,
        stop=stop_after_attempt(settings.max_retry_attempts),
        wait=wait_random_exponential(multiplier=0.5, max=10.0),
        retry=retry_if_exception(is_transient_exception),
        before_sleep=before_sleep_log(std_logger, logging.WARNING),
    )
    @wraps(fn)
    async def async_wrapper(*args, **kwargs) -> T:
        return await fn(*args, **kwargs)

    return async_wrapper


def map_404_to_llm_feedback(exc: Exception, resource_type: str, identifier: str) -> None:
    """Translates HTTP/AWS 404 errors into actionable ToolMessage text instead of crashing."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
        raise ResourceNotFoundFeedbackError(
            resource_type=resource_type,
            identifier=identifier,
            suggestion="Verify the ID or list available resources before retrying.",
        ) from exc
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        if status == 404 or code in {"ResourceNotFoundException", "NoSuchKey"}:
            raise ResourceNotFoundFeedbackError(
                resource_type=resource_type,
                identifier=identifier,
                suggestion="Check the resource identifier or query parameters.",
            ) from exc
