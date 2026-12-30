"""
app/integrations/mistral/events.py
-----------------------------------
ChatCompletionEvent payloads for the live feed, built from Mistral Observability traces and spans.

Public functions:
  search_events(search_params, page_size, cursor)  → dict with events list & pagination cursor
  fetch_event(event_id)                            → normalised single event dict

Fields the trace does not carry are left empty/None — nothing is synthesised.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from app.core.exceptions import APIKeyMissingError, MistralAPIError
from app.integrations.mistral.observability import fetch_spans_raw, fetch_traces_raw
from app.services.telemetry.filters import environment_of, filter_by_environment

log = logging.getLogger("mistral_obs.mistral.events")


def _trace_to_event(trace: dict[str, Any]) -> dict[str, Any]:
    """
    Transforms a raw trace dict into a normalised ChatCompletionEvent dict
    compatible with the Frontend ChatCompletionEvent schema.
    """
    trace_id = trace.get("trace_id") or trace.get("id") or "evt_unknown"
    created_at = trace.get("start_time") or trace.get("created_at") or ""

    models_used = trace.get("models_used") or []
    model_name = models_used[0] if models_used else None

    tools_used = trace.get("tools_used") or []

    # Messages fallback
    last_input = trace.get("last_turn_last_input_message") or trace.get("first_turn_last_input_message") or ""
    last_output = trace.get("last_turn_last_output_message") or trace.get("first_turn_last_output_message") or ""

    request_messages = [{"role": "user", "content": last_input}] if last_input else []
    response_messages = [{"role": "assistant", "content": last_output}] if last_output else []

    inp_tokens = int(trace.get("input_tokens") or 0)
    out_tokens = int(trace.get("output_tokens") or 0)
    total_tokens = inp_tokens + out_tokens

    duration_sec = float(trace.get("duration_sec") or 0)
    status_code = str(trace.get("status_code") or "OK").lower()
    status = "completed" if status_code in ("ok", "success") else ("failed" if status_code in ("error", "failed") else "running")

    return {
        "event_id": f"evt_{trace_id}",
        "trace_id": trace_id,
        "correlation_id": trace.get("conversation_id") or f"corr_{trace_id[:8]}",
        "created_at": created_at,
        "completed_at": trace.get("end_time"),
        "model": model_name,
        "status": status,
        "duration_sec": duration_sec,
        "duration_ms": round(duration_sec * 1000, 1),
        "nb_input_tokens": inp_tokens,
        "nb_output_tokens": out_tokens,
        "total_tokens": total_tokens,
        "usage": {
            "prompt_tokens": inp_tokens,
            "completion_tokens": out_tokens,
            "total_tokens": total_tokens,
        },
        "request_messages": request_messages,
        "response_messages": response_messages,
        "tools_used": tools_used,
        "service_name": trace.get("service_name") or None,
        "environment": environment_of(trace),
    }


def _parse_messages(raw: Any) -> list[dict[str, Any]]:
    """
    Normalises a span's input_messages / output_messages into [{role, content}].

    Spans store them as a JSON string of {role, parts: [{type, content}]} items.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []

    messages: list[dict[str, Any]] = []
    for m in raw:
        if not isinstance(m, dict) or not m.get("role"):
            continue
        content = m.get("content")
        if content is None:
            parts = [p for p in (m.get("parts") or []) if isinstance(p, dict)]
            content = "\n".join(
                p["content"] if isinstance(p.get("content"), str) else json.dumps(p, ensure_ascii=False)
                for p in parts
            )
        elif not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        if content:
            messages.append({"role": str(m["role"]), "content": content})
    return messages


def search_events(
    search_params: Optional[Dict[str, Any]] = None,
    page_size: int = 50,
    cursor: Optional[str] = None,
    environment: Optional[str] = None,
) -> dict[str, Any]:
    """
    Returns the most recent traces as ChatCompletionEvent dicts.

    Mistral no longer has a chat-completion-events API, so events are built from traces.
    Only `page_size` and `environment` are applied; `search_params` and `cursor` are
    accepted for the route's contract but not used yet.
    """
    del search_params, cursor
    _origin = "app.integrations.mistral.events.search_events"
    try:
        traces = filter_by_environment(fetch_traces_raw(page_size=page_size), environment)
        events = [_trace_to_event(t) for t in traces]
        return {"events": events, "cursor": None, "source": "traces"}
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Failed to fetch event search data: {exc}", origin=_origin) from exc


def fetch_event(event_id: str) -> dict[str, Any]:
    """
    Details of one event (`evt_<trace_id>` or a trace id), built from the trace's spans.
    """
    _origin = "app.integrations.mistral.events.fetch_event"
    clean_id = event_id.removeprefix("evt_")
    try:
        spans = fetch_spans_raw(clean_id)
        # The latest LLM call holds the fullest conversation for the trace.
        llm_span = next(
            (s for s in sorted(spans, key=lambda s: str(s.get("start_time") or ""), reverse=True)
             if _parse_messages(s.get("input_messages"))),
            None,
        ) or {}
        return {
            "event_id": event_id,
            "trace_id": clean_id,
            "model": llm_span.get("request_model") or llm_span.get("response_model") or None,
            "request_messages": _parse_messages(llm_span.get("input_messages")),
            "response_messages": _parse_messages(llm_span.get("output_messages")),
            "system_instructions": llm_span.get("system_instructions"),
            "tool_definitions": llm_span.get("tool_definitions"),
            "spans": spans,
        }
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Failed to fetch event detail {event_id!r}: {exc}", origin=_origin) from exc
