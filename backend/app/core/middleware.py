"""
app/core/middleware.py
-----------------------
Custom ASGI middleware for the Mistral Observability backend.

RequestLoggingMiddleware: logs method, path, status code, and duration
for every HTTP request in a compact, readable format.
"""

from __future__ import annotations

import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

log = logging.getLogger("mistral_obs.request")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs each request with method, path, status, and wall-clock duration."""

    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        log.info(
            "%-6s %s -> %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response
