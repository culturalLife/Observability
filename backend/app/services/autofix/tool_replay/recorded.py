"""
app/services/autofix/tool_replay/recorded.py
--------------------------------------------
The tool calls a production trace recorded, in the order they happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.integrations.mistral.agents_runtime import strip_tool_namespace
from app.integrations.mistral.utils import maybe_json

_ARGUMENT_KEYS = ("gen_ai.tool.call.arguments", "gen_ai.tool.arguments", "tool.arguments")
_RESULT_KEYS = ("gen_ai.tool.call.result", "gen_ai.tool.result", "tool.output", "output")


@dataclass
class RecordedCall:
    tool: str
    arguments: Optional[Dict[str, Any]]  # None: not recorded, or not a JSON object
    result: Any  # parsed when it is JSON; None: not recorded
    error: str = ""  # the error on the span, e.g. "422 Unprocessable Entity: ..."
    error_type: str = ""
    started_at: str = ""  # ISO time


def _first(values: List[Any]) -> Any:
    return maybe_json(next((v for v in values if v not in (None, "")), None))


def recorded_calls(spans: List[Dict[str, Any]]) -> List[RecordedCall]:
    """
    One entry per tool call. A call can have two spans (the SDK's and the app's own), which share
    the call id; the first one with a result is kept.
    """
    calls: List[RecordedCall] = []
    position: Dict[str, int] = {}
    for span in sorted(spans, key=lambda s: str(s.get("start_time") or "")):
        attrs = span.get("span_attributes") or span.get("attributes") or {}
        name = span.get("tool_name") or attrs.get("gen_ai.tool.name") or attrs.get("tool_name")
        if not name:
            continue

        arguments = _first([span.get("tool_call_arguments"), *(attrs.get(k) for k in _ARGUMENT_KEYS)])
        failed = str(span.get("status_code") or "").lower() == "error" or bool(attrs.get("exception.type"))
        call = RecordedCall(
            tool=strip_tool_namespace(str(name)),
            arguments=arguments if isinstance(arguments, dict) else None,
            result=_first([span.get("tool_call_result"), *(attrs.get(k) for k in _RESULT_KEYS)]),
            error=str(attrs.get("exception.message") or span.get("status_message") or "") if failed else "",
            error_type=str(attrs.get("exception.type") or "") if failed else "",
            started_at=str(span.get("start_time") or ""),
        )
        call_id = str(span.get("tool_call_id") or attrs.get("gen_ai.tool.call.id") or "")
        if call_id and call_id in position:
            if calls[position[call_id]].result is None:
                calls[position[call_id]] = call
            continue
        if call_id:
            position[call_id] = len(calls)
        calls.append(call)
    return calls
