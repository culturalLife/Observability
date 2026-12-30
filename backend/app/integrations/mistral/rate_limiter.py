"""
app/integrations/mistral/rate_limiter.py
----------------------------------------
Shared in-process concurrency limit, cooldown and retry logic for Mistral API calls.

All Mistral gateway calls (traces, judges, datasets, workflows and agents) share one limiter
configured by MISTRAL_MAX_CONCURRENCY, MISTRAL_MAX_RETRIES and MISTRAL_MAX_WAIT_S.
When Mistral keeps returning HTTP 429 after retries or the wait limit, this raises
MistralRateLimitError ("Mistral is busy. Try again later.").
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable, Optional, TypeVar

from app.core.exceptions import MISTRAL_BUSY_MESSAGE, MistralRateLimitError

log = logging.getLogger("mistral_obs.mistral.rate_limiter")

T = TypeVar("T")

_DEFAULT_BASE_DELAY_S = 0.5
_MAX_SINGLE_DELAY_S = 15.0


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Parses an HTTP Retry-After header (seconds or HTTP-date) into non-negative seconds."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def retry_after_from_response(response: Any) -> Optional[float]:
    """Reads Retry-After (or retry-after-ms) from an httpx/httpx2 response object."""
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    ms_val = headers.get("retry-after-ms")
    if ms_val is not None:
        ms = parse_retry_after(ms_val)
        if ms is not None:
            return ms / 1000.0
    return parse_retry_after(headers.get("retry-after"))


def retry_after_from_error(exc: BaseException) -> Optional[float]:
    """Extracts Retry-After seconds from an exception if it carries one."""
    direct = getattr(exc, "retry_after_s", None)
    if isinstance(direct, (int, float)) and direct >= 0:
        return float(direct)
    resp = getattr(exc, "response", None)
    if resp is not None:
        return retry_after_from_response(resp)
    return None


def is_rate_limit_error(exc: BaseException) -> bool:
    """True when an exception represents HTTP 429 or a Mistral rate-limit response."""
    if isinstance(exc, MistralRateLimitError):
        return True
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    if isinstance(status_code, int):
        return status_code == 429
    if getattr(exc, "code", None) == "completion_rate_limited":
        return True
    if getattr(exc, "error_code", None) == "completion_rate_limited":
        return True
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "completion_rate_limited",
            "status 429",
            "http 429",
            "429 too many",
            "rate limit",
            "rate_limit",
            "too many requests",
        )
    )


def _retry_header_int(delay_s: Optional[float]) -> Optional[int]:
    if delay_s is None:
        return None
    return max(1, math.ceil(delay_s))


class RateLimiter:
    """Thread-safe shared concurrency gate, cooldown tracker and bounded 429 retrier."""

    def __init__(
        self,
        max_concurrency: int = 5,
        max_retries: int = 3,
        max_wait_s: float = 30.0,
        *,
        base_delay_s: float = _DEFAULT_BASE_DELAY_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.max_concurrency = max(1, int(max_concurrency))
        self.max_retries = max(0, int(max_retries))
        self.max_wait_s = max(0.0, float(max_wait_s))
        self.base_delay_s = max(0.0, float(base_delay_s))
        self._clock = clock
        self._sleep = sleep
        self._semaphore = threading.BoundedSemaphore(self.max_concurrency)
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self.active = 0
        self.peak_active = 0

    def _backoff_delay(self, attempt: int, retry_after: Optional[float]) -> float:
        if retry_after is not None:
            return min(retry_after, _MAX_SINGLE_DELAY_S) if self.max_wait_s == 0 else retry_after
        return min(self.base_delay_s * (2 ** attempt), _MAX_SINGLE_DELAY_S)

    def _record_cooldown(self, delay_s: float) -> None:
        if delay_s <= 0:
            return
        until = self._clock() + delay_s
        with self._lock:
            if until > self._cooldown_until:
                self._cooldown_until = until

    def _pending_cooldown(self) -> float:
        with self._lock:
            return max(0.0, self._cooldown_until - self._clock())

    def _enter_slot(self) -> None:
        with self._lock:
            self.active += 1
            if self.active > self.peak_active:
                self.peak_active = self.active

    def _leave_slot(self) -> None:
        with self._lock:
            self.active = max(0, self.active - 1)

    def _raise_busy(self, origin: str, retry_after: Optional[float] = None) -> None:
        raise MistralRateLimitError(
            MISTRAL_BUSY_MESSAGE,
            origin=origin,
            retry_after_s=_retry_header_int(retry_after),
        )

    def _wait_cooldown_sync(self, deadline: float, origin: str) -> None:
        wait_s = self._pending_cooldown()
        if wait_s <= 0:
            return
        remaining = deadline - self._clock()
        if wait_s > remaining:
            self._raise_busy(origin, wait_s)
        self._sleep(wait_s)

    def _acquire_sync(self, deadline: float, origin: str) -> None:
        if self.max_wait_s <= 0:
            if not self._semaphore.acquire(blocking=False):
                self._raise_busy(origin)
        else:
            remaining = deadline - self._clock()
            if remaining <= 0 or not self._semaphore.acquire(timeout=remaining):
                self._raise_busy(origin)
        self._enter_slot()

    def _release_sync(self) -> None:
        self._leave_slot()
        self._semaphore.release()

    def call(
        self,
        fn: Callable[..., T],
        *args: Any,
        origin: str = "rate_limiter.call",
        **kwargs: Any,
    ) -> T:
        """Runs a synchronous Mistral call inside the shared limiter and retries HTTP 429."""
        deadline = self._clock() + self.max_wait_s
        for attempt in range(self.max_retries + 1):
            self._wait_cooldown_sync(deadline, origin)
            self._acquire_sync(deadline, origin)
            try:
                return fn(*args, **kwargs)
            except BaseException as exc:
                if not is_rate_limit_error(exc):
                    raise
                retry_after = retry_after_from_error(exc)
                if attempt >= self.max_retries:
                    self._raise_busy(origin, retry_after)
                delay_s = self._backoff_delay(attempt, retry_after)
                self._record_cooldown(delay_s)
                if self._clock() + delay_s > deadline:
                    self._raise_busy(origin, delay_s)
                log.warning(
                    "[%s] Mistral returned 429 (attempt %d/%d); waiting %.2fs",
                    origin, attempt + 1, self.max_retries + 1, delay_s,
                )
            finally:
                self._release_sync()
            # Sleep outside the slot so other calls do not hold a slot idle.
            self._sleep(delay_s)
        self._raise_busy(origin)
        raise AssertionError("unreachable")

    def run_http_sync(
        self,
        send: Callable[[], Any],
        *,
        origin: str = "rate_limiter.http",
    ) -> Any:
        """Sends one HTTP request via `send()`, retrying HTTP 429 responses within limits."""
        deadline = self._clock() + self.max_wait_s
        for attempt in range(self.max_retries + 1):
            self._wait_cooldown_sync(deadline, origin)
            self._acquire_sync(deadline, origin)
            try:
                response = send()
                status_code = getattr(response, "status_code", None)
                if status_code != 429:
                    return response
                retry_after = retry_after_from_response(response)
                close = getattr(response, "close", None)
                if callable(close):
                    close()
                if attempt >= self.max_retries:
                    self._raise_busy(origin, retry_after)
                delay_s = self._backoff_delay(attempt, retry_after)
                self._record_cooldown(delay_s)
                if self._clock() + delay_s > deadline:
                    self._raise_busy(origin, delay_s)
                log.warning(
                    "[%s] Mistral HTTP 429 (attempt %d/%d); waiting %.2fs",
                    origin, attempt + 1, self.max_retries + 1, delay_s,
                )
            finally:
                self._release_sync()
            self._sleep(delay_s)
        self._raise_busy(origin)
        raise AssertionError("unreachable")

    async def _wait_cooldown_async(self, deadline: float, origin: str) -> None:
        wait_s = self._pending_cooldown()
        if wait_s <= 0:
            return
        remaining = deadline - self._clock()
        if wait_s > remaining:
            self._raise_busy(origin, wait_s)
        await asyncio.sleep(wait_s)

    async def _acquire_async(self, deadline: float, origin: str) -> None:
        while True:
            if self._semaphore.acquire(blocking=False):
                self._enter_slot()
                return
            if self._clock() >= deadline:
                self._raise_busy(origin)
            await asyncio.sleep(0.02)

    async def call_async(
        self,
        coro_factory: Callable[[], Awaitable[T]],
        *,
        origin: str = "rate_limiter.call_async",
        is_rate_limited_result: Optional[Callable[[T], bool]] = None,
    ) -> T:
        """Runs an async Mistral call inside the shared limiter and retries HTTP 429."""
        deadline = self._clock() + self.max_wait_s
        for attempt in range(self.max_retries + 1):
            await self._wait_cooldown_async(deadline, origin)
            await self._acquire_async(deadline, origin)
            try:
                result = await coro_factory()
                if is_rate_limited_result and is_rate_limited_result(result):
                    if attempt >= self.max_retries:
                        self._raise_busy(origin)
                    delay_s = self._backoff_delay(attempt, None)
                    self._record_cooldown(delay_s)
                    if self._clock() + delay_s > deadline:
                        self._raise_busy(origin, delay_s)
                    log.warning(
                        "[%s] Mistral agent rate-limited (attempt %d/%d); waiting %.2fs",
                        origin, attempt + 1, self.max_retries + 1, delay_s,
                    )
                else:
                    return result
            except BaseException as exc:
                if not is_rate_limit_error(exc):
                    raise
                retry_after = retry_after_from_error(exc)
                if attempt >= self.max_retries:
                    self._raise_busy(origin, retry_after)
                delay_s = self._backoff_delay(attempt, retry_after)
                self._record_cooldown(delay_s)
                if self._clock() + delay_s > deadline:
                    self._raise_busy(origin, delay_s)
                log.warning(
                    "[%s] Mistral async call 429 (attempt %d/%d); waiting %.2fs",
                    origin, attempt + 1, self.max_retries + 1, delay_s,
                )
            finally:
                self._release_sync()
            await asyncio.sleep(delay_s)
        self._raise_busy(origin)
        raise AssertionError("unreachable")


class RateLimitedSyncTransport:
    """Wraps an httpx/httpx2 sync transport so every request goes through `RateLimiter`."""

    def __init__(self, inner: Any, limiter: RateLimiter) -> None:
        self._inner = inner
        self._limiter = limiter

    def handle_request(self, request: Any) -> Any:
        target = str(getattr(request, "url", "mistral"))
        return self._limiter.run_http_sync(
            lambda: self._inner.handle_request(request),
            origin=f"mistral:{target}",
        )

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()


_limiter_lock = threading.Lock()
_default_limiter: Optional[RateLimiter] = None


def get_mistral_limiter() -> RateLimiter:
    """Returns the process-wide Mistral RateLimiter configured from app.core.config."""
    global _default_limiter
    if _default_limiter is not None:
        return _default_limiter
    with _limiter_lock:
        if _default_limiter is not None:
            return _default_limiter
        from app.core.config import (
            MISTRAL_MAX_CONCURRENCY,
            MISTRAL_MAX_RETRIES,
            MISTRAL_MAX_WAIT_S,
        )

        _default_limiter = RateLimiter(
            max_concurrency=MISTRAL_MAX_CONCURRENCY,
            max_retries=MISTRAL_MAX_RETRIES,
            max_wait_s=MISTRAL_MAX_WAIT_S,
        )
        return _default_limiter


def reset_mistral_limiter(limiter: Optional[RateLimiter] = None) -> None:
    """Replaces or clears the shared limiter (used by tests)."""
    global _default_limiter
    with _limiter_lock:
        _default_limiter = limiter
