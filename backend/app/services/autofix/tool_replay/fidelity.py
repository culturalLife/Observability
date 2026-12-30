"""
app/services/autofix/tool_replay/fidelity.py
--------------------------------------------
Do the real tools in the sandbox answer as they did in production?

The recorded calls of a trace are replayed in order, with the recorded inputs and the clock of the
trace. This is done twice. A value that differs between the two replays, such as a new booking
number or a time stamp, changes on every call, so only its type is compared with the trace.

A fix may be called proven only when its tools pass this check.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence, Union

from app.integrations.mistral.utils import maybe_json
from app.services.autofix.tool_replay.recorded import RecordedCall
from app.services.autofix.tool_replay.session import ToolBinding, ToolResult, ToolRunnerError, ToolSandbox
from app.services.autofix.verification.redact import redact_text

MATCHED = "matched"
DIFFERENT = "different"  # the answer is not the recorded one
BLOCKED = "blocked"  # the tool tried to use the network, a process or an outside file
ERROR = "error"  # the tool could not be loaded, or gave no answer
NOT_RECORDED = "not_recorded"  # the trace has no complete call of this tool to compare with
SIMULATED = "simulated"  # a person chose not to run the real code
# The worst result of a tool's calls is the tool's status
_WORST_FIRST = (ERROR, BLOCKED, DIFFERENT, MATCHED, NOT_RECORDED)

_MAX_EXCERPT = 600
Answer = Union[ToolResult, str]  # str: why the runner gave no result


def differences(recorded: Any, first: Any, second: Any, path: str = "result") -> List[str]:
    """Where the first replay differs from the trace, leaving out values that change on every call."""
    if isinstance(recorded, dict) and isinstance(first, dict):
        other = second if isinstance(second, dict) else {}
        found = [f"{path}.{k} is missing" for k in recorded if k not in first]
        found += [f"{path}.{k} is new" for k in first if k not in recorded]
        for key in recorded:
            if key in first:
                found += differences(recorded[key], first[key], other.get(key), f"{path}.{key}")
        return found
    if isinstance(recorded, list) and isinstance(first, list):
        if len(recorded) != len(first):
            return [f"{path} has {len(first)} items instead of {len(recorded)}"]
        other = second if isinstance(second, list) and len(second) == len(first) else first
        return [d for i, r in enumerate(recorded) for d in differences(r, first[i], other[i], f"{path}[{i}]")]
    same_type = type(recorded) is type(first) or (
        {type(recorded), type(first)} == {int, float}
    )
    if same_type and (recorded == first or first != second):
        return []
    return [f"{path} is different"]


def compare(call: RecordedCall, first: Answer, second: Answer) -> tuple[str, str]:
    """(status, why) for one recorded call and its two replays."""
    if isinstance(first, str):
        return ERROR, first
    if first.blocked:
        return BLOCKED, "The tool tried to " + "; ".join(first.blocked)
    if not first.ok:
        # Workflows pass a tool's error to the agent in their own form, so look for its text.
        recorded_text = call.result if isinstance(call.result, str) else json.dumps(call.result, ensure_ascii=False)
        message = first.error or ""
        if message:
            escaped = json.dumps(message, ensure_ascii=False)[1:-1]
            same = message in call.error or message in recorded_text or escaped in recorded_text
        else:
            same = bool(call.error_type) and call.error_type.rsplit(".", 1)[-1] == first.error_type
        return (MATCHED, "") if same else (DIFFERENT, "The tool gave an error that is not in the trace")
    if call.error_type:
        return DIFFERENT, "The tool gave a result, but in the trace it raised an error"
    value = maybe_json(first.value)
    if isinstance(call.result, str) and str(value) == call.result:
        return MATCHED, ""
    repeat = maybe_json(second.value) if isinstance(second, ToolResult) and second.ok else None
    found = differences(call.result, value, value if repeat is None else repeat)
    return (DIFFERENT, "; ".join(found[:5])) if found else (MATCHED, "")


def _replay(box: ToolSandbox, bindings: Sequence[ToolBinding], calls: Sequence[RecordedCall],
            clock: Optional[str]) -> List[Answer]:
    answers: List[Answer] = []
    try:
        with box.session(bindings, clock) as tools:
            for call in calls:
                try:
                    answers.append(tools.call(call.tool, call.arguments or {}))
                except ToolRunnerError as exc:
                    answers.append(str(exc))
    except ToolRunnerError as exc:
        answers = [str(exc)] * len(calls)
    return answers


def _excerpt(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return redact_text(text)[:_MAX_EXCERPT]


def check_tools(repo_path: str, tools: Sequence[Dict[str, Any]], calls: Sequence[RecordedCall]) -> Dict[str, Any]:
    """
    Replays the trace's calls on the approved real tools.

    Returns {"trusted", "clock", "tools": [{tool, status, matched, calls, detail}], "calls": [...]}.
    `trusted` is True when at least one real tool was compared and every compared tool matched.
    """
    bindings = [ToolBinding(t["tool"], t["target"], t["style"]) for t in tools if t["kind"] == "real"]
    real = {b.tool for b in bindings}
    usable = [c for c in calls if c.tool in real and c.arguments is not None and (c.result is not None or c.error)]
    clock = usable[0].started_at or None if usable else None

    rows: List[Dict[str, Any]] = []
    if usable:
        with ToolSandbox(repo_path) as box:
            first, second = (_replay(box, bindings, usable, clock) for _ in range(2))
        for call, a, b in zip(usable, first, second, strict=True):
            status, detail = compare(call, a, b)
            answer = a if isinstance(a, str) else a.value if a.ok else f"{a.error_type}: {a.error}"
            rows.append({
                "tool": call.tool,
                "status": status,
                "detail": redact_text(detail),
                "arguments": _excerpt(call.arguments),
                "recorded": _excerpt(call.result if call.result is not None else call.error),
                "replayed": _excerpt(answer),
            })

    summary: List[Dict[str, Any]] = []
    for tool in tools:
        own = [r for r in rows if r["tool"] == tool["tool"]]
        status = SIMULATED if tool["kind"] != "real" else next(
            (s for s in _WORST_FIRST if any(r["status"] == s for r in own)), NOT_RECORDED)
        summary.append({
            "tool": tool["tool"],
            "status": status,
            "calls": len(own),
            "matched": sum(r["status"] == MATCHED for r in own),
            "detail": next((r["detail"] for r in own if r["status"] == status), ""),
        })
    compared = [s["status"] for s in summary if s["status"] not in (SIMULATED, NOT_RECORDED)]
    return {
        "trusted": bool(compared) and all(s == MATCHED for s in compared),
        "clock": clock,
        "tools": summary,
        "calls": rows,
    }
