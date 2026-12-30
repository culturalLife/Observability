"""
app/integrations/mistral/observability.py
------------------------------------------
Fetches trace and span data from the Mistral Observability API.

Public functions:
  fetch_traces_raw(page_size, days_back, search_expression, from_) → list of normalised trace dicts
  trace_search_expression(service, status, model) → server-side filter for fetch_traces_raw
  fetch_trace_raw(trace_id)               → one normalised trace (traces.get_trace_by_id) or None
  trace_duration_percentiles(hours)       → p50/p95/p99 trace duration (traces.aggregate)
  has_enabled_live_evals()                → whether any live eval (pipeline) is enabled
  latest_scorer_verdicts(trace_id)        → live-eval verdicts on a trace, by scorer slug
  fetch_spans_raw(trace_id)               → list of raw span dicts for one trace (all pages)
  fetch_execution_otel(execution_id)      → OTel spans with events for one workflow execution
  search_spans_raw(search_expression)     → spans matching a span-attribute search
  resolve_trace_id(trace_or_execution_id) → OTel trace id for a workflow execution id

All exceptions from the SDK are caught and re-raised as MistralAPIError
with the originating function included in the error message.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.core.exceptions import APIKeyMissingError, MistralAPIError
from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.utils import is_not_found_error, obj_to_dict

log = logging.getLogger("mistral_obs.mistral.observability")


def _normalise_trace(t: Any) -> dict[str, Any]:
    """A trace from traces.search or traces.get_trace_by_id as a dict with the app's defaults."""
    d = obj_to_dict(t)
    d["duration_sec"] = float(d.get("duration_ns") or 0) / 1e9
    d.setdefault("models_used", [])
    d.setdefault("tools_used", [])
    d.setdefault("service_name", "default_service")
    d.setdefault("agent_name", "unnamed_agent")
    d.setdefault("status_code", "OK")
    return d


def trace_search_expression(
    service: Optional[str] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
) -> Optional[str]:
    """
    A traces.search expression for the app's trace filters, or None when there is none.

      service  substring of the root span name or service name (the app's "root" column)
      status   "ok" or "error"
      model    a model the trace used

    The server narrows the fetch with it; callers keep applying their own filters afterwards,
    so results mean exactly what they did when filtering happened only in Python.
    """
    parts: list[str] = []
    if service and service.strip():
        like = quote_search_value(f"%{service.strip()}%")
        parts.append(f"(root_span_name ILIKE '{like}' OR service_name ILIKE '{like}')")
    if status == "error":
        parts.append("status_code = 'Error'")
    elif status == "ok":
        parts.append("status_code != 'Error'")
    if model and model.strip():
        parts.append(f"has(models_used, '{quote_search_value(model.strip())}')")
    return " AND ".join(parts) or None


def fetch_traces_raw(
    page_size: int = 100,
    days_back: int = 30,
    limit: Optional[int] = None,
    search_expression: Optional[str] = None,
    from_: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """
    Fetches traces from the Mistral Observability API using cursor-based pagination.
    Stops when:
      - Requested `limit` (or `page_size` if < 100) traces are retrieved,
      - The API returns no cursor (last page reached), or
      - The total trace count exceeds MAX_TRACES (safety ceiling).

    `search_expression` (see trace_search_expression) filters server-side, so a limit counts
    matching traces; `from_` overrides `days_back` as the window start.
    Mistral's API hard-caps page_size at 100. Any higher value is clamped automatically.
    """
    from app.core.config import MAX_TRACES

    _origin = "app.integrations.mistral.observability.fetch_traces_raw"
    target_limit = limit if limit is not None else (page_size if page_size < 100 else MAX_TRACES)
    _page_size = min(100, page_size if page_size >= 20 else 20)  # Fetch in chunks of at least 20 for efficiency

    try:
        client = get_mistral_client()
        from_time = from_ or (datetime.now(timezone.utc) - timedelta(days=days_back))
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(
            f"Failed to initialise Mistral client: {exc}", origin=_origin
        ) from exc

    all_traces: list[dict[str, Any]] = []
    cursor: str | None = None
    page = 1

    while True:
        if target_limit > 0 and len(all_traces) >= target_limit:
            log.info("[%s] Reached target limit (%d). Stopping pagination.", _origin, target_limit)
            all_traces = all_traces[:target_limit]
            break

        if MAX_TRACES > 0 and len(all_traces) >= MAX_TRACES:
            log.info("[%s] Reached MAX_TRACES limit (%d). Stopping pagination.", _origin, MAX_TRACES)
            break

        try:
            kwargs: dict[str, Any] = {"page_size": _page_size, "from_": from_time}
            if search_expression:
                kwargs["search_expression"] = search_expression
            if cursor:
                kwargs["cursor"] = cursor

            response = client.beta.observability.traces.search(**kwargs)
            trace_objs = response.traces.results if (response and response.traces) else []
            next_cursor = response.traces.cursor if (response and response.traces) else None

        except (APIKeyMissingError, MistralAPIError):
            raise
        except Exception as exc:
            raise MistralAPIError(
                f"Mistral traces.search() failed on page {page}: {exc}", origin=_origin
            ) from exc

        if not trace_objs:
            break

        for t in trace_objs:
            try:
                all_traces.append(_normalise_trace(t))
            except Exception as exc:
                log.warning("[%s] Failed to normalise trace on page %d: %s", _origin, page, exc)

        log.debug(
            "[%s] Page %d: fetched %d traces (total so far: %d), cursor=%s",
            _origin, page, len(trace_objs), len(all_traces), next_cursor
        )

        cursor = next_cursor
        if not cursor:
            break  # Last page — no more data
        page += 1

    log.info("[%s] Pagination complete: %d traces fetched across %d page(s).", _origin, len(all_traces), page)
    return all_traces


def fetch_trace_raw(trace_id: str) -> Optional[dict[str, Any]]:
    """One trace by id (traces.get_trace_by_id), normalised like fetch_traces_raw; None when unknown."""
    _origin = "app.integrations.mistral.observability.fetch_trace_raw"
    try:
        res = get_mistral_client().beta.observability.traces.get_trace_by_id(trace_id=trace_id)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            return None
        raise MistralAPIError(f"Mistral traces.get_trace_by_id({trace_id!r}) failed: {exc}", origin=_origin) from exc
    return _normalise_trace(res) if res is not None else None


def trace_duration_percentiles(hours: int = 24) -> dict[str, float]:
    """
    p50/p95/p99 of trace duration over the last `hours`, computed by Mistral (traces.aggregate),
    in milliseconds: {"p50_ms", "p95_ms", "p99_ms"}. Raises MistralAPIError when unavailable.
    """
    _origin = "app.integrations.mistral.observability.trace_duration_percentiles"
    client = get_mistral_client()
    from_time = datetime.now(timezone.utc) - timedelta(hours=hours)
    out: dict[str, float] = {}
    for pct in ("p50", "p95", "p99"):
        try:
            res = client.beta.observability.traces.aggregate(
                metric={"measure": "duration_ns", "aggregation": pct}, from_=from_time
            )
        except (APIKeyMissingError, MistralAPIError):
            raise
        except Exception as exc:
            raise MistralAPIError(f"Mistral traces.aggregate({pct}) failed: {exc}", origin=_origin) from exc
        rows = obj_to_dict(res).get("data") or []
        value = obj_to_dict(rows[0]).get("metric_value") if rows else None
        if value is None:
            raise MistralAPIError(f"traces.aggregate({pct}) returned no value", origin=_origin)
        out[f"{pct}_ms"] = round(float(value) / 1e6, 1)
    return out


def has_enabled_live_evals() -> bool:
    """True when the workspace has at least one enabled live eval (evaluation pipeline)."""
    try:
        res = get_mistral_client().beta.observability.evaluations.list_pipelines(enabled=True, page_size=1)
    except Exception as exc:
        log.debug("list_pipelines failed, treating as no live evals: %s", exc)
        return False
    page = obj_to_dict(obj_to_dict(res).get("pipelines"))
    return bool(page.get("count") or page.get("results"))


def latest_scorer_verdicts(trace_id: str, hours_back: int = 720) -> dict[str, dict[str, Any]]:
    """
    Verdicts live evals already gave on a trace, by scorer slug: {slug: {"verdict", "analysis"}}.

    Live evals score individual spans. A scorer that scored exactly one span of the trace gives
    that verdict; a scorer with several span verdicts is left out (the caller judges the trace
    itself), since one span's verdict may not speak for the whole execution.
    """
    _origin = "app.integrations.mistral.observability.latest_scorer_verdicts"
    try:
        res = get_mistral_client().beta.observability.spans.search_latest_span_evaluations(
            page_size=100,
            from_=datetime.now(timezone.utc) - timedelta(hours=min(hours_back, 750)),
            search_expression=f"trace_id = '{quote_search_value(trace_id)}'",
        )
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"search_latest_span_evaluations({trace_id!r}) failed: {exc}", origin=_origin) from exc

    by_scorer: dict[str, list[dict[str, Any]]] = {}
    for ev in obj_to_dict(obj_to_dict(res).get("span_evaluations")).get("results") or []:
        e = obj_to_dict(ev)
        slug = (e.get("metadata") or {}).get("mistral.obs.scorer.slug")
        if slug:
            by_scorer.setdefault(slug, []).append(e)

    verdicts: dict[str, dict[str, Any]] = {}
    for slug, evs in by_scorer.items():
        if len(evs) != 1:
            continue
        e = evs[0]
        label = e.get("score_label")
        verdict = label if label not in (None, "") else e.get("score_value")
        if verdict is not None:
            verdicts[slug] = {"verdict": verdict, "analysis": e.get("explanation") or ""}
    return verdicts



def search_spans_raw(
    search_expression: str,
    page_size: int = 100,
    days_back: int = 30,
    *,
    from_: Optional[datetime] = None,
    max_pages: int = 1,
) -> list[dict[str, Any]]:
    """
    Spans matching a search expression (e.g. "span_attributes['gen_ai.agent.id'] = '<agent uuid>'"),
    newest first, as raw span dicts. `from_` overrides `days_back`; one page unless `max_pages` is raised.
    """
    _origin = "app.integrations.mistral.observability.search_spans_raw"
    try:
        client = get_mistral_client()
        kwargs: dict[str, Any] = {
            "page_size": min(100, page_size),
            "from_": from_ or datetime.now(timezone.utc) - timedelta(days=days_back),
            "search_expression": search_expression,
        }
        found: list[Any] = []
        for _ in range(max(1, max_pages)):
            res = client.beta.observability.spans.search_spans(**kwargs)
            page = list(res.spans.results or []) if (res and res.spans) else []
            found.extend(page)
            cursor = getattr(res.spans, "cursor", None) if (res and res.spans) else None
            if not page or not isinstance(cursor, str) or not cursor or cursor == kwargs.get("cursor"):
                break
            kwargs["cursor"] = cursor
        else:
            if max_pages > 1:
                log.warning("search_spans_raw stopped at %d pages; older spans were not read", max_pages)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral spans.search_spans() failed: {exc}", origin=_origin) from exc
    return [obj_to_dict(s) for s in found]


def quote_search_value(value: str) -> str:
    """Escapes a value for a single-quoted search_expression literal. The caller adds the quotes."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


_OTEL_TRACE_ID = re.compile(r"^[0-9a-fA-F]{32}$")
_trace_id_cache: dict[str, str] = {}


def resolve_trace_id(trace_or_execution_id: str, days_back: int = 30) -> str:
    """
    Returns the OTel trace id for an id that may be a workflow execution id.

    The judges' cards and Auto-Fix records carry the workflow execution id
    (span attribute `gen_ai.workflow.execution_id`) when a trace has one, but spans are
    fetched by OTel trace id. A 32-hex id is returned unchanged; anything else is looked
    up with one span search. Returns the input unchanged when no span matches.
    """
    key = (trace_or_execution_id or "").strip()
    if not key or _OTEL_TRACE_ID.match(key):
        return key
    if key in _trace_id_cache:
        return _trace_id_cache[key]
    try:
        results = search_spans_raw(
            f"span_attributes['gen_ai.workflow.execution_id'] = '{quote_search_value(key)}'",
            page_size=1,
            days_back=days_back,
        )
        trace_id = results[0].get("trace_id") if results else None
        if trace_id:
            _trace_id_cache[key] = str(trace_id)
            log.info("Resolved execution id %s to trace %s", key, trace_id)
            return str(trace_id)
    except Exception as exc:
        log.warning("Could not resolve execution id %s to a trace id: %s", key, exc)
    return key


_SPAN_PAGE_SIZE = 100
_MAX_SPANS_PER_TRACE = 5000


def fetch_spans_raw(trace_id: str) -> list[dict[str, Any]]:
    """
    Fetches all spans for a single trace from the Mistral Observability API, following the
    cursor until the last page (capped at _MAX_SPANS_PER_TRACE).
    `trace_id` may also be a workflow execution id (see resolve_trace_id).

    Raises:
        APIKeyMissingError  – MISTRAL_API_KEY not set
        MistralAPIError     – SDK call failed
    """
    _origin = "app.integrations.mistral.observability.fetch_spans_raw"
    trace_id = resolve_trace_id(trace_id)
    span_objs: list[Any] = []
    cursor: Optional[str] = None
    try:
        client = get_mistral_client()
        while True:
            kwargs: dict[str, Any] = {"trace_id": trace_id, "page_size": _SPAN_PAGE_SIZE}
            if cursor:
                kwargs["cursor"] = cursor
            res = client.beta.observability.traces.get_trace_spans(**kwargs)
            page = list(res.spans.results or []) if (res and res.spans) else []
            span_objs.extend(page)
            next_cursor = getattr(res.spans, "cursor", None) if (res and res.spans) else None
            if not page or not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                break
            if len(span_objs) >= _MAX_SPANS_PER_TRACE:
                break
            cursor = next_cursor
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(
            f"Mistral traces.get_trace_spans(trace_id={trace_id!r}) failed: {exc}",
            origin=_origin,
        ) from exc
    if len(span_objs) >= _MAX_SPANS_PER_TRACE:
        log.warning("[%s] Trace %s has more than %d spans; the rest were not fetched.",
                    _origin, trace_id, _MAX_SPANS_PER_TRACE)

    spans: list[dict[str, Any]] = []
    for s in span_objs:
        try:
            sd = obj_to_dict(s)
            sd["duration_sec"] = float(sd.get("duration_ns") or 0) / 1e9
            sd["trace_id"] = trace_id
            spans.append(sd)
        except Exception as exc:
            log.warning("[%s] Failed to normalise span object: %s", _origin, exc)

    return spans


def _otel_attr_value(value: Any) -> Any:
    """Unwraps one OTel attribute value ({"string_value": …} / {"int_value": …} / arrays)."""
    if not isinstance(value, dict):
        return value
    if "string_value" in value:
        return value["string_value"]
    if "int_value" in value:
        try:
            return int(value["int_value"])
        except (TypeError, ValueError):
            return value["int_value"]
    if "double_value" in value:
        return value["double_value"]
    if "bool_value" in value:
        return value["bool_value"]
    if "array_value" in value:
        items = (value.get("array_value") or {}).get("values") or []
        return [_otel_attr_value(v) for v in items]
    return value


def _otel_attrs(attributes: Any) -> dict[str, Any]:
    """[{"key": k, "value": {...}}, ...] → {k: plain value}."""
    out: dict[str, Any] = {}
    for item in attributes or []:
        if isinstance(item, dict) and "key" in item:
            out[item["key"]] = _otel_attr_value(item.get("value"))
    return out


def fetch_execution_otel(execution_id: str) -> dict[str, Any]:
    """
    Full OpenTelemetry data for one workflow execution, including span events.

    The observability span API has no events, so exception events (with their
    `exception.stacktrace`) are only available here. Returns
    {"execution_id", "result", "spans": [{span_id, parent_span_id, name, start_ns, end_ns,
    attributes: {…}, events: [{name, time_ns, attributes: {…}}]}]}.

    Raises MistralAPIError when the call fails (for example 404 for traces that were not
    produced by a workflow execution).
    """
    _origin = "app.integrations.mistral.observability.fetch_execution_otel"
    try:
        client = get_mistral_client()
        res = client.workflows.executions.get_workflow_execution_trace_otel(execution_id=execution_id)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(
            f"Mistral get_workflow_execution_trace_otel(execution_id={execution_id!r}) failed: {exc}",
            origin=_origin,
        ) from exc

    data = obj_to_dict(res)
    spans: list[dict[str, Any]] = []
    otel = data.get("otel_trace_data") or {}
    for batch in otel.get("batches") or []:
        for scope_span in batch.get("scope_spans") or []:
            for span in scope_span.get("spans") or []:
                spans.append({
                    "span_id": span.get("span_id"),
                    "parent_span_id": span.get("parent_span_id"),
                    "name": span.get("name"),
                    "start_ns": int(span.get("start_time_unix_nano") or 0),
                    "end_ns": int(span.get("end_time_unix_nano") or 0),
                    "attributes": _otel_attrs(span.get("attributes")),
                    "events": [
                        {
                            "name": ev.get("name"),
                            "time_ns": int(ev.get("time_unix_nano") or 0),
                            "attributes": _otel_attrs(ev.get("attributes")),
                        }
                        for ev in (span.get("events") or [])
                    ],
                })
    return {
        "execution_id": data.get("execution_id") or execution_id,
        "result": data.get("result"),
        "spans": spans,
    }


def fetch_logs_raw(page_size: int = 50) -> list[dict[str, Any]]:
    """
    Fetches raw logs from the Mistral Observability API (POST /v1/observability/logs/search).

    Raises:
        APIKeyMissingError  – MISTRAL_API_KEY not set
        MistralAPIError     – SDK call failed
    """
    _origin = "app.integrations.mistral.observability.fetch_logs_raw"
    try:
        client = get_mistral_client()
        res = client.beta.observability.logs.search(page_size=page_size, order="desc")
        log_objs = list(res.logs.results or []) if (res and res.logs) else []
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        log.warning("[%s] SDK logs.search call failed: %s. Returning no logs.", _origin, exc)
        log_objs = []

    logs: list[dict[str, Any]] = []
    for l in log_objs:
        try:
            ld = obj_to_dict(l)
            logs.append(ld)
        except Exception as exc:
            log.warning("[%s] Failed to normalise log object: %s", _origin, exc)

    return logs

