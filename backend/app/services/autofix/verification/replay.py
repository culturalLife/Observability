"""
app/services/autofix/verification/replay.py
-------------------------------------------
Trace replay bundle: everything a reproduction test needs from the failing trace.

Built from two sources:
  * the observability span API (all pages): inputs/outputs of every LLM and tool call
    (`input_messages`, `output_messages`, `tool_call_arguments`, `tool_call_result`),
    model parameters, durations, `error_type` / `status_message`, and `span_attributes`
    (`exception.*`, `gen_ai.activity.result`, `gen_ai.latency.type`, …);
  * the workflow-execution OTel export, only when the span attributes carry no stack trace:
    it has span events, where `exception.stacktrace` normally lives.

The bundle is redacted (see redact.py) because it is saved next to the regression test in
the target repository. `replay_summary()` is the short form shown on a proposal card.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional

from .redact import redact

log = logging.getLogger("mistral_obs.verification.replay")

SCHEMA = "autofix-replay/1"

_FRAME_RE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<function>[^\s]+)')
_EXC_LINE_RE = re.compile(r"^(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Timeout\w*))\s*:\s*(?P<message>.*)$")
_EXECUTION_ID_KEY = "gen_ai.workflow.execution_id"
_OTEL_TRACE_ID = re.compile(r"^[0-9a-fA-F]{32}$")


# ── Small helpers ─────────────────────────────────────────────────────────────

def _status(span: Dict[str, Any]) -> str:
    raw = span.get("status_code")
    raw = getattr(raw, "value", raw)
    return str(raw or "").strip().lower()


def _is_error(span: Dict[str, Any]) -> bool:
    attrs = span.get("span_attributes") or {}
    return (
        _status(span) == "error"
        or bool(attrs.get("exception.type"))
        or str(attrs.get("gen_ai.activity.status", "")).upper() == "FAILED"
    )


def _name(span: Dict[str, Any]) -> str:
    return str(span.get("span_name") or span.get("operation_name") or span.get("name") or "")


def _ms(span: Dict[str, Any]) -> float:
    try:
        return round(float(span.get("duration_ns") or 0) / 1e6, 1)
    except (TypeError, ValueError):
        return 0.0


def _start_key(span: Dict[str, Any]) -> str:
    return str(span.get("start_time") or "")


def _maybe_json(value: Any) -> Any:
    """Parses JSON-encoded strings (message lists, tool arguments); returns others unchanged."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in ("[", "{"):
            try:
                return json.loads(text)
            except (ValueError, TypeError):
                return value
    return value


def _message_text(messages: Any) -> str:
    """Flattens GenAI message lists ([{role, parts:[{type, content}]}] or [{role, content}]) to text."""
    messages = _maybe_json(messages)
    if isinstance(messages, str):
        return messages
    chunks: List[str] = []
    for msg in messages if isinstance(messages, list) else [messages]:
        if not isinstance(msg, dict):
            chunks.append(str(msg))
            continue
        if isinstance(msg.get("parts"), list):
            for part in msg["parts"]:
                if isinstance(part, dict) and part.get("content") is not None:
                    chunks.append(str(part["content"]))
        elif msg.get("content") is not None:
            chunks.append(str(msg["content"]))
    return "\n".join(chunks)


def parse_stacktrace(stacktrace: str) -> List[Dict[str, Any]]:
    """Frames of a Python traceback, outermost first: [{file, line, function}]."""
    return [
        {"file": m.group("file").replace("\\", "/"), "line": int(m.group("line")), "function": m.group("function")}
        for m in _FRAME_RE.finditer(stacktrace or "")
    ]


def _split_exception(text: str) -> tuple[str, str]:
    """'ValueError: bad input' → ('ValueError', 'bad input'); otherwise ('', text)."""
    for line in reversed([ln.strip() for ln in (text or "").splitlines() if ln.strip()]):
        m = _EXC_LINE_RE.match(line)
        if m:
            return m.group("type"), m.group("message").strip()
    return "", (text or "").strip()


# ── Span selection ────────────────────────────────────────────────────────────

def _component_matches(span: Dict[str, Any], component: str) -> bool:
    if not component:
        return False
    needle = component.lower().replace("tool:", "").replace("agent::", "").strip()
    attrs = span.get("span_attributes") or {}
    haystack = [
        _name(span),
        str(attrs.get("gen_ai.activity.name", "")),
        str(attrs.get("gen_ai.agent.name", "") or span.get("agent_name") or ""),
        str(attrs.get("gen_ai.tool.name", "") or span.get("tool_name") or ""),
    ]
    return any(needle and needle in h.lower() for h in haystack if h)


def select_failing_span(spans: List[Dict[str, Any]], failing_component: str) -> Optional[Dict[str, Any]]:
    """
    The span the fix is about: a span matching the component that errored, else any span
    matching the component, else the deepest erroring span, else the root.
    """
    if not spans:
        return None
    matching = [s for s in spans if _component_matches(s, failing_component)]
    erroring_matches = [s for s in matching if _is_error(s)]
    if erroring_matches:
        return erroring_matches[0]
    if matching:
        # The outermost matching span covers the whole activity.
        ids = {s.get("span_id") for s in matching}
        outer = [s for s in matching if s.get("parent_span_id") not in ids]
        return (outer or matching)[0]
    by_id = {s.get("span_id"): s for s in spans}
    errors = [s for s in spans if _is_error(s)]
    if errors:
        def depth(span: Dict[str, Any]) -> int:
            d, cur, seen = 0, span, set()
            while cur and cur.get("parent_span_id") in by_id and cur.get("span_id") not in seen:
                seen.add(cur.get("span_id"))
                cur = by_id[cur.get("parent_span_id")]
                d += 1
            return d
        return max(errors, key=depth)
    roots = [s for s in spans if s.get("parent_span_id") not in by_id]
    return (roots or spans)[0]


def _descendants(span: Dict[str, Any], spans: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    children: Dict[Any, List[Dict[str, Any]]] = {}
    for s in spans:
        children.setdefault(s.get("parent_span_id"), []).append(s)
    out: List[Dict[str, Any]] = []
    stack = [span.get("span_id")]
    seen = set()
    while stack:
        sid = stack.pop()
        if sid in seen:
            continue
        seen.add(sid)
        for child in children.get(sid, []):
            out.append(child)
            stack.append(child.get("span_id"))
    return sorted(out, key=_start_key)


# ── Bundle parts ──────────────────────────────────────────────────────────────

def _llm_call(span: Dict[str, Any]) -> Dict[str, Any]:
    attrs = span.get("span_attributes") or {}
    return {
        "span_id": span.get("span_id"),
        "name": _name(span),
        "model": span.get("request_model") or attrs.get("gen_ai.request.model"),
        "max_tokens": span.get("request_max_tokens") or attrs.get("gen_ai.request.max_tokens") or None,
        "temperature": span.get("request_temperature", attrs.get("gen_ai.request.temperature")),
        "system_instructions": _maybe_json(span.get("system_instructions")) or None,
        "input_messages": _maybe_json(span.get("input_messages") or attrs.get("gen_ai.input.messages")),
        "output_messages": _maybe_json(span.get("output_messages") or attrs.get("gen_ai.output.messages")),
        "output_text": _message_text(span.get("output_messages") or attrs.get("gen_ai.output.messages")),
        "finish_reasons": span.get("response_finish_reasons") or attrs.get("gen_ai.response.finish_reasons"),
        "usage": {
            "input_tokens": span.get("usage_input_tokens") or attrs.get("gen_ai.usage.input_tokens"),
            "output_tokens": span.get("usage_output_tokens") or attrs.get("gen_ai.usage.output_tokens"),
        },
        "duration_ms": _ms(span),
        "status": _status(span) or "unset",
    }


def _tool_call(span: Dict[str, Any]) -> Dict[str, Any]:
    attrs = span.get("span_attributes") or {}
    return {
        "span_id": span.get("span_id"),
        "name": _name(span),
        "tool_name": span.get("tool_name") or attrs.get("gen_ai.tool.name"),
        "arguments": _maybe_json(span.get("tool_call_arguments") or attrs.get("gen_ai.tool.call.arguments")),
        "result": _maybe_json(span.get("tool_call_result") or attrs.get("gen_ai.tool.result")),
        "duration_ms": _ms(span),
        "status": _status(span) or "unset",
        "error": span.get("status_message") if _is_error(span) else None,
        "retry_attempt": attrs.get("gen_ai.agent.retry_attempt"),
    }


def _is_llm(span: Dict[str, Any]) -> bool:
    attrs = span.get("span_attributes") or {}
    op = str(span.get("operation_name") or attrs.get("gen_ai.operation.name") or "").lower()
    return op in ("chat", "text_completion", "generate_content") or bool(span.get("output_messages"))


def _is_tool(span: Dict[str, Any]) -> bool:
    attrs = span.get("span_attributes") or {}
    op = str(span.get("operation_name") or attrs.get("gen_ai.operation.name") or "").lower()
    return op == "execute_tool" or bool(span.get("tool_name") or attrs.get("gen_ai.tool.name"))


def _span_inputs(span: Dict[str, Any]) -> Dict[str, Any]:
    """Recorded call inputs of the failing span: `input.*` / `*.input*` attributes, parsed."""
    attrs = span.get("span_attributes") or {}
    inputs: Dict[str, Any] = {}
    for key, value in attrs.items():
        k = str(key)
        if k.startswith("input."):
            inputs[k[len("input."):]] = _maybe_json(value)
        elif k in ("gen_ai.activity.input", "gen_ai.activity.args", "gen_ai.activity.arguments"):
            inputs[k.rsplit(".", 1)[-1]] = _maybe_json(value)
    return inputs


def _exception_from_attrs(span: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    attrs = span.get("span_attributes") or {}
    exc_type = attrs.get("exception.type") or ""
    message = attrs.get("exception.message") or ""
    stacktrace = attrs.get("exception.stacktrace") or ""
    if not exc_type and _is_error(span):
        exc_type, message = _split_exception(span.get("status_message") or "")
        exc_type = exc_type or str(span.get("error_type") or "")
    if not (exc_type or message or stacktrace):
        return None
    return {
        "type": str(exc_type),
        "message": str(message),
        "stacktrace": str(stacktrace),
        "frames": parse_stacktrace(stacktrace),
        "span_id": span.get("span_id"),
        "span_name": _name(span),
        "source": "span_attributes" if attrs.get("exception.type") else "status_message",
    }


def _exception_from_otel(otel: Dict[str, Any], span_names: List[str]) -> Optional[Dict[str, Any]]:
    """First exception event in the OTel export, preferring spans named like the failing ones."""
    candidates = []
    for span in otel.get("spans") or []:
        for ev in span.get("events") or []:
            a = ev.get("attributes") or {}
            if ev.get("name") == "exception" or "exception.type" in a:
                preferred = span.get("name") in span_names
                candidates.append((0 if preferred else 1, span, a))
    if not candidates:
        return None
    _, span, a = sorted(candidates, key=lambda c: c[0])[0]
    stacktrace = str(a.get("exception.stacktrace") or "")
    return {
        "type": str(a.get("exception.type") or ""),
        "message": str(a.get("exception.message") or ""),
        "stacktrace": stacktrace,
        "frames": parse_stacktrace(stacktrace),
        "span_id": span.get("span_id"),
        "span_name": span.get("name"),
        "source": "otel_event",
    }


def _latency_type(spans: List[Dict[str, Any]]) -> Optional[str]:
    for s in spans:
        lt = (s.get("span_attributes") or {}).get("gen_ai.latency.type")
        if lt:
            return str(lt)
    return None


# ── Public API ────────────────────────────────────────────────────────────────

def build_replay_bundle(
    trace_id: str,
    failing_component: str,
    target_file: str = "",
    function_name: str = "",
    *,
    fetch_spans: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
    fetch_otel: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Builds the redacted replay bundle for one failing component of one trace.

    `fetch_spans` / `fetch_otel` default to the Mistral integrations and exist so tests can
    pass recorded data. Never raises: problems are listed in bundle["notes"].
    """
    notes: List[str] = []
    if fetch_spans is None:
        from app.integrations.mistral.observability import fetch_spans_raw as fetch_spans
    if fetch_otel is None:
        from app.integrations.mistral.observability import fetch_execution_otel as fetch_otel

    try:
        spans = fetch_spans(trace_id) or []
    except Exception as exc:
        log.warning("[replay] Could not fetch spans for %s: %s", trace_id, exc)
        spans, notes = [], [f"Spans could not be fetched: {exc}"]

    bundle: Dict[str, Any] = {
        "schema": SCHEMA,
        "trace_id": trace_id,
        "execution_id": None,
        "failing_component": failing_component,
        "target": {"file": target_file, "function": function_name},
        "failing_span": None,
        "exception": None,
        "llm_calls": [],
        "tool_calls": [],
        "timing": {},
        "workflow_result": None,
        "notes": notes,
    }
    if not spans:
        if not notes:
            notes.append("The trace has no spans.")
        return bundle

    failing = select_failing_span(spans, failing_component) or spans[0]
    descendants = _descendants(failing, spans)
    attrs = failing.get("span_attributes") or {}

    execution_id = None
    for s in spans:
        execution_id = (s.get("span_attributes") or {}).get(_EXECUTION_ID_KEY)
        if execution_id:
            break
    if not execution_id and trace_id and not _OTEL_TRACE_ID.match(trace_id):
        execution_id = trace_id
    bundle["execution_id"] = execution_id

    bundle["failing_span"] = {
        "span_id": failing.get("span_id"),
        "name": _name(failing),
        "status": _status(failing) or "unset",
        "duration_ms": _ms(failing),
        "error_type": failing.get("error_type") or None,
        "status_message": failing.get("status_message") or None,
        "agent_name": failing.get("agent_name") or attrs.get("gen_ai.agent.name"),
        "activity_name": attrs.get("gen_ai.activity.name"),
        "inputs": _span_inputs(failing),
        "input_messages": _maybe_json(failing.get("input_messages")) or None,
        "output_messages": _maybe_json(failing.get("output_messages")) or None,
        "result": _maybe_json(attrs.get("gen_ai.activity.result")),
    }

    # Exception: the failing span, then any erroring descendant, then OTel events.
    exception = _exception_from_attrs(failing)
    if not exception:
        for s in descendants:
            if _is_error(s):
                exception = _exception_from_attrs(s)
                if exception:
                    break
    if (not exception or not exception.get("stacktrace")) and execution_id:
        try:
            otel = fetch_otel(str(execution_id)) or {}
            names = [_name(failing)] + [_name(s) for s in descendants]
            otel_exc = _exception_from_otel(otel, names)
            if otel_exc and (not exception or otel_exc.get("stacktrace")):
                exception = otel_exc
            if otel.get("result") is not None:
                bundle["workflow_result"] = otel.get("result")
        except Exception as exc:
            notes.append(f"OTel export unavailable for execution {execution_id}: {exc}")
    bundle["exception"] = exception
    if _is_error(failing) and not exception:
        notes.append("The failing span is marked as an error but no exception details were recorded.")

    bundle["llm_calls"] = [_llm_call(s) for s in descendants if _is_llm(s)]
    bundle["tool_calls"] = [_tool_call(s) for s in descendants if _is_tool(s) and not _is_llm(s)]
    if _is_llm(failing) and not bundle["llm_calls"]:
        bundle["llm_calls"] = [_llm_call(failing)]
    if _is_tool(failing) and not bundle["tool_calls"]:
        bundle["tool_calls"] = [_tool_call(failing)]

    children = [
        {"name": _name(s), "kind": "llm" if _is_llm(s) else "tool" if _is_tool(s) else "span",
         "duration_ms": _ms(s), "status": _status(s) or "unset"}
        for s in descendants
    ]
    slowest = max(children, key=lambda c: c["duration_ms"]) if children else None
    bundle["timing"] = {
        "failing_span_ms": _ms(failing),
        "trace_ms": max((_ms(s) for s in spans), default=0.0),
        "children": children[:50],
        "slowest_child": slowest,
        "latency_type": attrs.get("gen_ai.latency.type") or _latency_type(spans),
    }
    if len(children) > 50:
        notes.append(f"Only the first 50 of {len(children)} child spans are listed in timing.")

    return redact(bundle, notes=notes)


def _excerpt(text: Any, limit: int = 240) -> Optional[str]:
    if text is None:
        return None
    s = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def replay_summary(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """Short, UI-friendly view of a replay bundle."""
    failing = bundle.get("failing_span") or {}
    exc = bundle.get("exception") or {}
    llm_calls = bundle.get("llm_calls") or []
    tool_calls = bundle.get("tool_calls") or []
    timing = bundle.get("timing") or {}
    last_llm = llm_calls[-1] if llm_calls else {}
    return {
        "trace_id": bundle.get("trace_id"),
        "failing_span": failing.get("name"),
        "failing_span_ms": timing.get("failing_span_ms"),
        "exception": (f"{exc.get('type')}: {exc.get('message')}".strip(": ") if exc else None),
        "exception_location": (exc.get("frames") or [{}])[-1] if exc.get("frames") else None,
        "has_stacktrace": bool(exc.get("stacktrace")),
        "inputs_excerpt": _excerpt(failing.get("inputs") or failing.get("input_messages")),
        "llm_call_count": len(llm_calls),
        "tool_call_count": len(tool_calls),
        "last_llm_output_excerpt": _excerpt(last_llm.get("output_text")),
        "slowest_child": timing.get("slowest_child"),
        "latency_type": timing.get("latency_type"),
        "notes": bundle.get("notes") or [],
    }
