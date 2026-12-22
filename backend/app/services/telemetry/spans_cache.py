"""
app/services/telemetry/spans_cache.py
-------------------------------------
Shared in-memory span cache for analysis routes.

One shared cache of sampled spans, so analysis routes (currently the token
routes) share a single fetch budget instead of each fetching on their own.

TTL: 60 seconds. Concurrent fetch: ThreadPoolExecutor(max_workers=10).
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List

from app.integrations.mistral.observability import fetch_spans_raw
from app.services.telemetry.trace_service import _fetch_raw_traces

log = logging.getLogger("mistral_obs.services.spans_cache")

_lock = threading.Lock()
_cache: List[Dict[str, Any]] = []
_cache_ts: float = 0.0
_CACHE_TTL_S: int = 60


def get_sampled_spans(limit: int = 50) -> List[Dict[str, Any]]:
    """
    Returns a flat list of spans sampled across the most recent `limit` traces.
    Results are cached for _CACHE_TTL_S seconds and shared across all callers.
    """
    global _cache_ts

    with _lock:
        if _cache and (time.time() - _cache_ts) < _CACHE_TTL_S:
            return list(_cache)

    traces = _fetch_raw_traces()
    sample_traces = traces[:limit]
    all_spans: List[Dict[str, Any]] = []

    def _fetch_one(t: Dict[str, Any]) -> List[Dict[str, Any]]:
        t_id = t.get("trace_id")
        if not t_id:
            return []
        try:
            spans = fetch_spans_raw(t_id)
            for s in spans:
                if not s.get("trace_id"):
                    s["trace_id"] = t_id
                if not s.get("workflow_name") and t.get("workflow_name"):
                    s["workflow_name"] = t["workflow_name"]
            return spans
        except Exception as exc:
            log.warning("Could not fetch spans for trace %s: %s", t_id, exc)
            return []

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(_fetch_one, t) for t in sample_traces]
        for f in as_completed(futures):
            all_spans.extend(f.result())

    with _lock:
        _cache.clear()
        _cache.extend(all_spans)
        _cache_ts = time.time()

    log.debug("spans_cache: loaded %d spans from %d traces", len(all_spans), len(sample_traces))
    return all_spans
