"""
app/integrations/mistral/client.py
------------------------------------
Mistral SDK client singleton.

All integration modules obtain the client via get_mistral_client().
The singleton is created lazily on first use and reused across requests.
Raises APIKeyMissingError if MISTRAL_API_KEY is not set.
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

import httpx2
from mistralai.client import Mistral
from mistralai.client.utils import BackoffStrategy, RetryConfig

from app.core.config import MISTRAL_API_KEY, MISTRAL_BASE_URL
from app.core.exceptions import APIKeyMissingError, MistralAPIError
from app.integrations.mistral.rate_limiter import RateLimitedSyncTransport, get_mistral_limiter

log = logging.getLogger("mistral_obs.mistral.client")

# HTTP 429 is handled by the shared RateLimiter transport so all Mistral calls obey one
# concurrency cap and retry budget. The SDK retries only transient 5xx and connection errors.
RETRY_CONFIG = RetryConfig(
    "backoff",
    BackoffStrategy(initial_interval=500, max_interval=8_000, exponent=2.0, max_elapsed_time=15_000),
    retry_connection_errors=True,
    status_codes_override=["500", "502", "503", "504"],
)


class _MistralHttpTransport(httpx2.BaseTransport):
    """httpx2 transport adapter delegating to RateLimitedSyncTransport."""

    def __init__(self, inner: httpx2.BaseTransport) -> None:
        self._wrapped = RateLimitedSyncTransport(inner, get_mistral_limiter())

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        return self._wrapped.handle_request(request)

    def close(self) -> None:
        self._wrapped.close()

_lock = threading.Lock()
_client_instance: Optional[Mistral] = None


def get_mistral_client() -> Mistral:
    """
    Returns the shared Mistral SDK client, creating it on the first call.
    Raises APIKeyMissingError if MISTRAL_API_KEY is not configured.
    Raises MistralAPIError if client creation itself fails.
    """
    global _client_instance

    if _client_instance is not None:
        return _client_instance

    with _lock:
        if _client_instance is not None:
            return _client_instance

        if not MISTRAL_API_KEY:
            raise APIKeyMissingError(origin="app.integrations.mistral.client.get_mistral_client")

        try:
            clean_key = (MISTRAL_API_KEY or "").split("#")[0].strip()
            kwargs: dict = {"api_key": clean_key}
            if MISTRAL_BASE_URL:
                url = MISTRAL_BASE_URL.strip().rstrip("/")
                # The Python SDK internally appends /v1 to all endpoint routes (e.g. /v1/chat/completions)
                # so server_url must NOT include /v1
                if url.endswith("/v1"):
                    url = url[:-3]
                kwargs["server_url"] = url
            kwargs["client"] = httpx2.Client(
                follow_redirects=True,
                transport=_MistralHttpTransport(httpx2.HTTPTransport()),
            )
            kwargs["retry_config"] = RETRY_CONFIG
            _client_instance = Mistral(**kwargs)
            log.debug("Mistral SDK client initialised with server_url: %s", kwargs.get("server_url", "default"))
            return _client_instance
        except Exception as exc:
            raise MistralAPIError(
                f"Failed to create Mistral SDK client: {exc}",
                origin="app.integrations.mistral.client.get_mistral_client",
            ) from exc

