"""
app/services/telemetry/trace_service.py
---------------------------------------
Business logic for the /traces endpoints.

Responsibilities:
  - Fetch raw traces from the Mistral Observability API
  - Apply server-side filters (service_name, status)
  - Map raw dicts → frontend Trace / Span shapes via the pipeline
  - Raise TraceNotFoundError when a specific trace_id is missing

Note: PySpark is NOT used here — trace list and span mapping are simple
field remappings where pure Python is faster than Spark serialisation overhead.

Caching: raw traces are cached in-memory with OVERVIEW_CACHE_TTL_S so that
multiple callers (LiveTicker on the Overview page + the Traces page list)
share a single Mistral API fetch rather than each paginating independently.
A filtered list (service, status, model, hours) is fetched with a server-side
search instead, so the filter sees every matching trace rather than only the newest
MAX_TRACES; those results are cached per filter for the same TTL.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import OVERVIEW_CACHE_TTL_S, TRACE_PAGE_SIZE, TRACES_LIST_SIZE
from app.core.exceptions import TraceNotFoundError
from app.integrations.mistral.observability import (
    fetch_spans_raw,
    fetch_trace_raw,
    fetch_traces_raw,
    trace_search_expression,
)
from app.integrations.spark.pipeline import map_spans, map_trace_list
from app.services.telemetry.filters import filter_by_environment

log = logging.getLogger("mistral_obs.services.trace")

# ── Raw-trace cache (shared across all page_size requests) ────────────────────
_raw_lock = threading.Lock()
_raw_cache: list[dict[str, Any]] = []
_raw_cache_ts: float = 0.0


def _get_raw_cached() -> list[dict[str, Any]] | None:
    with _raw_lock:
        if _raw_cache and (time.time() - _raw_cache_ts) < OVERVIEW_CACHE_TTL_S:
            return list(_raw_cache)
    return None


def _set_raw_cache(data: list[dict[str, Any]]) -> None:
    global _raw_cache_ts
    with _raw_lock:
        _raw_cache.clear()
        _raw_cache.extend(data)
        _raw_cache_ts = time.time()


def _fetch_raw_traces(fresh: bool = False) -> list[dict[str, Any]]:
    """
    Returns cached raw traces, or fetches fresh ones from Mistral API.

    `fresh` skips the cache and refreshes it, for callers that must see traces
    that arrived since the last fetch (the live tail).
    """
    cached = None if fresh else _get_raw_cached()
    if cached is not None:
        log.debug("Returning cached raw traces (%d).", len(cached))
        return cached
    raw = fetch_traces_raw(page_size=TRACE_PAGE_SIZE)
    _set_raw_cache(raw)
    return raw


# Server-side filtered fetches, keyed by (search expression, hours).
_filtered_cache: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
_FILTERED_CACHE_MAX = 32


def _fetch_filtered_traces(
    search_expression: str | None, hours: int | None, fresh: bool = False
) -> list[dict[str, Any]]:
    """Raw traces matching a traces.search expression within the last `hours` (default 30 days)."""
    key = (search_expression or "", hours or 0)
    now = time.time()
    with _raw_lock:
        hit = None if fresh else _filtered_cache.get(key)
    if hit is not None and (now - hit[0]) < OVERVIEW_CACHE_TTL_S:
        return list(hit[1])
    from_ = datetime.now(timezone.utc) - timedelta(hours=hours) if hours else None
    raw = fetch_traces_raw(page_size=TRACE_PAGE_SIZE, search_expression=search_expression, from_=from_)
    with _raw_lock:
        if len(_filtered_cache) >= _FILTERED_CACHE_MAX:
            _filtered_cache.pop(min(_filtered_cache, key=lambda k: _filtered_cache[k][0]))
        _filtered_cache[key] = (now, raw)
    return list(raw)


def get_raw_traces() -> list[dict[str, Any]]:
    """Raw observability traces from the shared cache, for other telemetry services."""
    return _fetch_raw_traces()


def _started_at(trace: dict[str, Any]) -> datetime | None:
    """A mapped trace's start time as an aware datetime (the SDK returns datetime or ISO string)."""
    value = trace.get("started_at")
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def get_traces(
    page_size: int = TRACES_LIST_SIZE,
    service_name: str | None = None,
    status: str | None = None,
    environment: str | None = None,
    hours: int | None = None,
    model: str | None = None,
    q: str | None = None,
    fresh: bool = False,
) -> dict[str, Any]:
    """
    Returns a filtered list of traces from the Mistral Observability API.

    `hours` keeps traces started in the last N hours, `model` those that used
    that model, and `q` those whose trace id or root name contains the text.
    `fresh` bypasses the raw-trace cache and re-fetches from Mistral.

    Raises MistralAPIError on SDK failure.

    Response shape:
    { "total": N, "traces": [ { trace_id, root, duration_ms, nb_spans, status, started_at } ] }
    """
    _origin = "app.services.telemetry.trace_service.get_traces"

    expression = trace_search_expression(service=service_name, status=status, model=model)
    if expression or hours:
        fetched = _fetch_filtered_traces(expression, hours, fresh=fresh)
    else:
        fetched = _fetch_raw_traces(fresh=fresh)
    raw = filter_by_environment(fetched, environment)
    traces = map_trace_list(raw)

    # The filters below repeat the server-side ones exactly, so results keep their meaning.

    if service_name:
        sn_lower = service_name.lower()
        traces = [t for t in traces if sn_lower in str(t.get("root") or "").lower()]

    if status in ("ok", "error"):
        traces = [t for t in traces if t["status"] == status]

    if hours:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        # Traces with no parseable start time are kept, matching the overview pipeline.
        traces = [t for t in traces if (dt := _started_at(t)) is None or dt >= cutoff]

    if model:
        traces = [t for t in traces if model in t["models_used"]]

    if q:
        q_lower = q.strip().lower()
        traces = [t for t in traces if q_lower in t["trace_id"].lower() or q_lower in t["root"].lower()]

    total_count = len(traces)

    # Apply page_size limit after filtering (not before, so filters see all data)
    traces = traces[:page_size]

    log.debug("[%s] Returning %d of %d traces (filters: service=%r status=%r).", _origin, len(traces), total_count, service_name, status)
    return {"total": total_count, "traces": traces}


def get_trace(trace_id: str) -> dict[str, Any]:
    """
    Returns a single trace (fetched by id, so any retained trace is found) with its spans embedded.

    Raises:
        TraceNotFoundError  – if Mistral has no trace with this id
        MistralAPIError     – on SDK failure
    """
    _origin = "app.services.telemetry.trace_service.get_trace"

    raw_trace = fetch_trace_raw(trace_id)
    if raw_trace is None:
        raise TraceNotFoundError(trace_id, origin=_origin)

    mapped = map_trace_list([raw_trace])[0]

    raw_spans = fetch_spans_raw(trace_id)
    mapped["spans"] = map_spans(trace_id, raw_spans)

    log.debug("[%s] Returning trace %r with %d spans.", _origin, trace_id, len(mapped["spans"]))
    return {"trace": mapped}


def get_spans(trace_id: str) -> dict[str, Any]:
    """
    Returns all spans for a trace, shaped for the waterfall view.

    Raises MistralAPIError on SDK failure.

    Response shape:
    { "trace_id": "...", "total_spans": N, "spans": [...] }
    """
    _origin = "app.services.telemetry.trace_service.get_spans"

    raw_spans = fetch_spans_raw(trace_id)
    spans = map_spans(trace_id, raw_spans)

    log.debug("[%s] Returning %d spans for trace %r.", _origin, len(spans), trace_id)
    return {"trace_id": trace_id, "total_spans": len(spans), "spans": spans}


def build_trace_tree(flat_spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Converts a flat list of OpenTelemetry spans into a nested tree hierarchy
    using trace_id, span_id, and parent_span_id.
    """
    nodes: dict[str, dict[str, Any]] = {}
    for span in flat_spans:
        span_copy = dict(span)
        span_copy["children"] = []
        if "start_ms" in span and "duration_ms" in span:
            span_copy["elapsed_ms"] = span["duration_ms"]
        nodes[span["span_id"]] = span_copy

    roots: list[dict[str, Any]] = []
    for node in nodes.values():
        parent_id = node.get("parent_span_id") or node.get("parent_id")
        if parent_id and parent_id in nodes:
            nodes[parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


def _format_node_text(node: dict[str, Any], depth: int = 0) -> str:
    """Recursively formats a span node into readable text for judge reasoning."""
    indent = "  " * depth
    name = node.get("name", "span")
    duration = node.get("duration_ms", 0)
    status = node.get("status", "ok")
    agent = node.get("agent_name") or node.get("attributes", {}).get("gen_ai.agent.name")

    line = f"{indent}- Span: {name} (status={status}, duration={duration}ms"
    if agent:
        line += f", agent={agent}"
    line += ")"

    attrs = node.get("attributes", {})
    if "gen_ai.tool.name" in attrs:
        line += f"\n{indent}  [Tool Call]: {attrs.get('gen_ai.tool.name')} Args: {attrs.get('gen_ai.tool.call.arguments')} => Result: {attrs.get('gen_ai.tool.result')}"
    if "gen_ai.request.model" in attrs:
        line += f"\n{indent}  [LLM Model]: {attrs.get('gen_ai.request.model')}"

    child_texts = [_format_node_text(child, depth + 1) for child in node.get("children", [])]
    if child_texts:
        line += "\n" + "\n".join(child_texts)

    return line


def evaluate_trace_suite(trace_id: str, judge_ids: list[str] | None = None) -> dict[str, Any]:
    """
    Evaluates a single trace run across the entire suite of registered judges.
    Reconstructs the hierarchical span tree from flat spans and formats it into a multi-role payload.
    """
    from app.services.evaluation.judge_service import evaluate_conversation, get_judges_list

    _origin = "app.services.telemetry.trace_service.evaluate_trace_suite"
    log.info("[%s] Running trace evaluation suite for trace %r.", _origin, trace_id)

    raw_spans = fetch_spans_raw(trace_id)
    mapped_spans = map_spans(trace_id, raw_spans)
    if not mapped_spans:
        raise TraceNotFoundError(trace_id, origin=_origin)

    # Build hierarchical tree
    tree = build_trace_tree(mapped_spans)
    tree_text = "\n".join([_format_node_text(r) for r in tree])

    root_span = mapped_spans[0]
    total_tokens = sum((s.get("tokens") or 0) for s in mapped_spans)

    messages = [
        {
            "role": "system",
            "content": (
                f"Trace Telemetry Overview:\n"
                f"Trace ID: {trace_id}\n"
                f"Root Span: {root_span.get('name')}\n"
                f"Total Spans: {len(mapped_spans)}\n"
                f"Total Duration: {root_span.get('duration_ms')} ms\n"
                f"Total Tokens: {total_tokens}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Reconstructed Span Tree & Execution Sequence:\n"
                f"{tree_text}\n\n"
                f"Trace Root Input: {root_span.get('attributes', {}).get('input', 'N/A')}"
            ),
        },
        {
            "role": "assistant",
            "content": (
                f"Trace Execution Terminal State:\n"
                f"Status: {root_span.get('status')}\n"
                f"Trace Root Output: {root_span.get('attributes', {}).get('output', 'N/A')}"
            ),
        },
    ]

    # Resolve target judges
    if not judge_ids:
        all_judges = get_judges_list().get("judges", [])
        judges_to_run = all_judges
    else:
        all_judges = get_judges_list().get("judges", [])
        judges_to_run = [j for j in all_judges if j.get("id") in judge_ids]

    results = []
    for judge in judges_to_run:
        j_id = judge.get("id")
        j_name = judge.get("name")
        j_type = judge.get("output", {}).get("type", "JUDGE")
        try:
            eval_resp = evaluate_conversation(judge_id=j_id, messages=messages)
            results.append({
                "judge_id": j_id,
                "judge_name": j_name,
                "output_type": j_type,
                "evaluation": eval_resp.get("evaluation"),
            })
        except Exception as exc:
            log.warning("[%s] Failed judge %r on trace %r: %s", _origin, j_name, trace_id, exc)
            results.append({
                "judge_id": j_id,
                "judge_name": j_name,
                "output_type": j_type,
                "error": str(exc),
            })

    return {
        "status": "ok",
        "trace_id": trace_id,
        "total_judges_evaluated": len(results),
        "evaluations": results,
    }
