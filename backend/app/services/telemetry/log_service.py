"""
app/services/telemetry/log_service.py
-------------------------------------
Business logic for the /logs endpoints.

Responsibilities:
  - Fetch raw logs from the Mistral Observability API (POST /v1/observability/logs/search)
  - Cache raw logs in-memory with OVERVIEW_CACHE_TTL_S
  - Apply server-side filters (severity, service_name)
  - Map raw dicts → frontend Log shape
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.core.config import OVERVIEW_CACHE_TTL_S
from app.integrations.mistral.observability import fetch_logs_raw

log = logging.getLogger("mistral_obs.services.log")

_lock = threading.Lock()
_cache: list[dict[str, Any]] = []
_cache_ts: float = 0.0


def _get_cached() -> list[dict[str, Any]] | None:
    with _lock:
        if _cache and (time.time() - _cache_ts) < OVERVIEW_CACHE_TTL_S:
            return list(_cache)
    return None


def _set_cache(data: list[dict[str, Any]]) -> None:
    global _cache_ts
    with _lock:
        _cache.clear()
        _cache.extend(data)
        _cache_ts = time.time()


def get_logs(
    page_size: int = 50,
    severity: str | None = None,
    service_name: str | None = None,
) -> dict[str, Any]:
    """
    Returns a filtered list of real logs from Mistral API.
    """
    _origin = "app.services.telemetry.log_service.get_logs"

    raw = _get_cached()
    if raw is None:
        try:
            raw = fetch_logs_raw(page_size=100)
        except Exception as exc:
            log.warning("[%s] fetch_logs_raw failed: %s.", _origin, exc)
            raw = []

        _set_cache(raw)

    logs = list(raw)

    if severity and severity != "all":
        sev_lower = severity.lower()
        logs = [l for l in logs if str(l.get("severity", "")).lower() == sev_lower]

    if service_name:
        sn_lower = service_name.lower()
        logs = [l for l in logs if sn_lower in str(l.get("service", "")).lower()]

    total_count = len(logs)
    logs = logs[:page_size]

    log.debug("[%s] Returning %d of %d logs.", _origin, len(logs), total_count)
    return {"total": total_count, "logs": logs}
