"""
app/services/telemetry/overview_service.py
------------------------------------------
Business logic for the /overview endpoint.

Responsibilities:
  - Fetch raw traces via the Mistral integration (always 30-day window)
  - Run the PySpark aggregation pipeline scoped to [hours] + optional [model]
  - Cache results per (hours, model) combination with TTL

Design:
  - Raw trace cache: one shared list, refreshed on TTL expiry (no per-filter
    Mistral API calls — all filtering happens in PySpark, which is cheap).
  - Aggregated result cache: one dict keyed by (hours, model), so switching
    time ranges uses the cached raw data without re-hitting the API.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.core.config import OVERVIEW_CACHE_TTL_S, TRACE_PAGE_SIZE
from app.core.exceptions import MistralAPIError
from app.integrations.mistral.observability import fetch_traces_raw, trace_duration_percentiles
from app.integrations.spark.pipeline import compute_overview
from app.services.telemetry.filters import filter_by_environment
from app.integrations.spark.session import get_spark

log = logging.getLogger("mistral_obs.services.overview")

# ── Raw-trace cache (always 30-day scope, shared across all filter combos) ──────
_raw_lock = threading.Lock()
_raw_traces: list[dict[str, Any]] = []
_raw_cache_ts: float = 0.0

# ── Aggregated result cache (keyed by (hours, model)) ───────────────────────────
_agg_lock = threading.Lock()
_AggKey = tuple[int, str | None, str | None]
_agg_cache: dict[_AggKey, dict[str, Any]] = {}
_agg_cache_ts: dict[_AggKey, float] = {}


def _get_raw_cached() -> list[dict[str, Any]] | None:
    with _raw_lock:
        if _raw_traces and (time.time() - _raw_cache_ts) < OVERVIEW_CACHE_TTL_S:
            return list(_raw_traces)
    return None


def _set_raw_cache(data: list[dict[str, Any]]) -> None:
    global _raw_cache_ts
    with _raw_lock:
        _raw_traces.clear()
        _raw_traces.extend(data)
        _raw_cache_ts = time.time()


def _get_agg_cached(key: _AggKey) -> dict[str, Any] | None:
    with _agg_lock:
        if key in _agg_cache and (time.time() - _agg_cache_ts.get(key, 0)) < OVERVIEW_CACHE_TTL_S:
            return dict(_agg_cache[key])
    return None


def _set_agg_cache(key: _AggKey, data: dict[str, Any]) -> None:
    with _agg_lock:
        _agg_cache[key] = dict(data)
        _agg_cache_ts[key] = time.time()


def get_overview(
    hours: int = 24,
    model: str | None = None,
    force_refresh: bool = False,
    environment: str | None = None,
) -> dict[str, Any]:
    """
    Returns aggregated KPIs and chart data scoped to the given [hours] window
    and optional [model] / [environment] filters.

    Strategy:
      - Raw traces are fetched once (30-day window) and cached in _raw_traces.
      - PySpark filters the cached DataFrame to [hours] + [model] — no extra
        Mistral API calls per time-range change.
      - Aggregated results are also cached per (hours, model) key.

    Raises MistralAPIError or SparkPipelineError on failure.
    """
    _origin = "app.services.telemetry.overview_service.get_overview"
    cache_key = (hours, model, environment)

    if not force_refresh:
        cached_agg = _get_agg_cached(cache_key)
        if cached_agg:
            log.debug("[%s] Returning cached overview for key=%r.", _origin, cache_key)
            return {"cached": True, **cached_agg}

    log.info("[%s] Running PySpark overview pipeline (hours=%d, model=%r) …", _origin, hours, model)

    # Always use the shared raw trace cache (30-day data)
    raw_traces = _get_raw_cached()
    if raw_traces is None or force_refresh:
        raw_traces = fetch_traces_raw(page_size=TRACE_PAGE_SIZE)
        if not raw_traces:
            raise MistralAPIError(
                "Mistral API returned zero traces. "
                "Verify MISTRAL_API_KEY and that traces exist for the configured time window.",
                origin=_origin,
            )
        _set_raw_cache(raw_traces)

    spark = get_spark()
    result = compute_overview(spark, filter_by_environment(raw_traces, environment), hours=hours, model=model)
    _set_agg_cache(cache_key, result)

    log.info("[%s] Overview pipeline complete (%d raw traces, key=%r).", _origin, len(raw_traces), cache_key)
    return {"cached": False, **result}


_BASELINE_TTL_S = 300
_baseline_cache: dict[int, tuple[float, dict[str, Any]]] = {}


def _with_span_kind_thresholds(p50_ms: float, p95_ms: float, p99_ms: float, source: str) -> dict[str, Any]:
    return {
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        "p99_ms": p99_ms,
        "span_kind_p95_ms": {
            "llm": round(max(1000.0, p95_ms * 0.8), 1),
            "tool": round(max(500.0, p95_ms * 0.4), 1),
            "agent": round(max(300.0, p95_ms * 0.25), 1),
            "internal": round(max(100.0, p95_ms * 0.1), 1),
        },
        "source": source,
    }


def get_baseline_latency_percentiles(hours: int = 24) -> dict[str, Any]:
    """
    Returns fleet-wide baseline latency percentiles (p50_ms, p95_ms, p99_ms) of trace duration
    over the last `hours`, and per-operation kind p95 thresholds derived from p95.

    Mistral computes the percentiles (traces.aggregate on duration_ns, three small calls); when
    that fails, the cached PySpark overview is used, then fixed defaults. Results are cached for
    five minutes per window. `source` says which one answered.
    """
    hit = _baseline_cache.get(hours)
    if hit is not None and (time.time() - hit[0]) < _BASELINE_TTL_S:
        return dict(hit[1])
    try:
        pct = trace_duration_percentiles(hours)
        result = _with_span_kind_thresholds(pct["p50_ms"], pct["p95_ms"], pct["p99_ms"], "mistral_aggregate")
    except Exception as exc:
        log.info("traces.aggregate percentiles unavailable (%s); using the PySpark overview.", exc)
        result = _baseline_from_overview(hours)
    _baseline_cache[hours] = (time.time(), result)
    return dict(result)


def _baseline_from_overview(hours: int) -> dict[str, Any]:
    """Percentiles from the cached PySpark overview, or fixed defaults when that fails too."""
    try:
        overview_data = get_overview(hours=hours)
        kpis = overview_data.get("kpis", {})
        p50_sec = kpis.get("p50_duration_sec")
        if p50_sec is None:
            p50_sec = kpis.get("avg_duration_sec") or 1.5

        p95_sec = kpis.get("p95_duration_sec")
        if p95_sec is None:
            p95_sec = float(p50_sec) * 2.5

        p99_sec = kpis.get("p99_duration_sec")
        if p99_sec is None:
            p99_sec = float(p95_sec) * 1.4

        p50_ms = round(float(p50_sec) * 1000, 1)
        p95_ms = round(float(p95_sec) * 1000, 1)
        p99_ms = round(float(p99_sec) * 1000, 1)

        buckets = overview_data.get("latency_buckets", [])
        if buckets and kpis.get("p99_duration_sec") is None:
            for b in reversed(buckets):
                if b.get("count", 0) > 0 and b.get("band") == "p99":
                    p99_ms = max(p99_ms, float(b.get("ms", 0)))
                    break

        return _with_span_kind_thresholds(p50_ms, p95_ms, p99_ms, "pyspark_overview")
    except Exception as exc:
        log.warning("Could not compute live baseline latency percentiles: %s. Using standard defaults.", exc)
        return _with_span_kind_thresholds(1500.0, 4000.0, 6500.0, "defaults")


