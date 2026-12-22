"""Tests for the trace replay bundle, span pagination and fixture redaction."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.autofix.verification.redact import redact, redact_text
from app.services.autofix.verification.replay import (
    build_replay_bundle,
    parse_stacktrace,
    replay_summary,
    select_failing_span,
)

TRACE = "0123456789abcdef0123456789abcdef"
STACK = (
    "Traceback (most recent call last):\n"
    '  File "src/examples/claims/activities.py", line 88, in assess_claim\n'
    "    data = json.loads(raw)\n"
    "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)"
)


def _msgs(*turns):
    return json.dumps([{"role": r, "parts": [{"type": "text", "content": t}]} for r, t in turns])


def _spans(with_stack: bool = True):
    agent_attrs = {
        "gen_ai.workflow.execution_id": "exec-42",
        "gen_ai.agent.name": "ClaimsAgent",
        "gen_ai.activity.name": "assess_claim",
        "gen_ai.activity.status": "FAILED",
        "exception.type": "json.decoder.JSONDecodeError",
        "exception.message": "Expecting value: line 1 column 1 (char 0)",
        "input.claim": json.dumps({"claim_id": "C-1", "email": "jane.doe@example.com"}),
    }
    if with_stack:
        agent_attrs["exception.stacktrace"] = STACK
    return [
        {"span_id": "root", "parent_span_id": "", "span_name": "workflow", "status_code": "Error",
         "duration_ns": 900_000_000, "start_time": "2026-11-19T10:00:00",
         "span_attributes": {"gen_ai.workflow.execution_id": "exec-42"}},
        {"span_id": "a1", "parent_span_id": "root", "span_name": "agent_claimsagent_assess_claim",
         "status_code": "Error", "status_message": "JSONDecodeError: Expecting value",
         "duration_ns": 800_000_000, "start_time": "2026-11-19T10:00:01", "span_attributes": agent_attrs},
        {"span_id": "c1", "parent_span_id": "a1", "span_name": "chat mistral-small", "operation_name": "chat",
         "status_code": "Ok", "duration_ns": 600_000_000, "start_time": "2026-11-19T10:00:02",
         "request_model": "mistral-small-latest", "request_max_tokens": 0,
         "input_messages": _msgs(("user", "Assess claim C-1")),
         "output_messages": _msgs(("assistant", "Sure! Here is the JSON: {\"decision\": ")),
         "span_attributes": {}},
        {"span_id": "t1", "parent_span_id": "a1", "span_name": "execute_tool lookup_policy",
         "operation_name": "execute_tool", "tool_name": "lookup_policy", "status_code": "Ok",
         "duration_ns": 150_000_000, "start_time": "2026-11-19T10:00:01.5",
         "tool_call_arguments": json.dumps({"policy_id": "P-9"}), "tool_call_result": json.dumps({"active": True}),
         "span_attributes": {}},
    ]


def test_select_failing_span_prefers_matching_error_span():
    spans = _spans()
    assert select_failing_span(spans, "assess_claim")["span_id"] == "a1"
    # No component match: deepest erroring span wins over the root.
    assert select_failing_span(spans, "unknown")["span_id"] == "a1"


def test_bundle_captures_calls_exception_and_redacts():
    bundle = build_replay_bundle(
        TRACE, "assess_claim", "src/examples/claims/activities.py", "assess_claim",
        fetch_spans=lambda _tid: _spans(), fetch_otel=lambda _eid: {},
    )
    assert bundle["failing_span"]["name"] == "agent_claimsagent_assess_claim"
    assert bundle["execution_id"] == "exec-42"
    exc = bundle["exception"]
    assert exc["type"] == "json.decoder.JSONDecodeError"
    assert exc["frames"][-1] == {"file": "src/examples/claims/activities.py", "line": 88, "function": "assess_claim"}
    assert [c["span_id"] for c in bundle["llm_calls"]] == ["c1"]
    assert bundle["llm_calls"][0]["output_text"].startswith("Sure! Here is the JSON")
    assert bundle["tool_calls"][0]["arguments"] == {"policy_id": "P-9"}
    assert bundle["timing"]["slowest_child"]["name"] == "chat mistral-small"
    # The e-mail inside the recorded input is masked; the claim id is kept.
    assert bundle["failing_span"]["inputs"]["claim"] == {"claim_id": "C-1", "email": "<email>"}
    summary = replay_summary(bundle)
    assert summary["exception"].startswith("json.decoder.JSONDecodeError")
    assert summary["llm_call_count"] == 1 and summary["has_stacktrace"]


def test_bundle_falls_back_to_otel_events_for_stacktrace():
    otel = {"result": {"status": "FAILED"}, "spans": [{
        "span_id": "a1", "name": "agent_claimsagent_assess_claim",
        "events": [{"name": "exception", "attributes": {
            "exception.type": "json.decoder.JSONDecodeError", "exception.message": "Expecting value",
            "exception.stacktrace": STACK}}],
    }]}
    calls = []

    def fetch_otel(eid):
        calls.append(eid)
        return otel

    bundle = build_replay_bundle(TRACE, "assess_claim", fetch_spans=lambda _t: _spans(with_stack=False),
                                 fetch_otel=fetch_otel)
    assert calls == ["exec-42"]
    assert bundle["exception"]["source"] == "otel_event"
    assert bundle["exception"]["frames"][-1]["function"] == "assess_claim"
    assert bundle["workflow_result"] == {"status": "FAILED"}


def test_bundle_never_raises_when_spans_unavailable():
    def boom(_tid):
        raise RuntimeError("network down")

    bundle = build_replay_bundle(TRACE, "x", fetch_spans=boom, fetch_otel=lambda _e: {})
    assert bundle["failing_span"] is None
    assert "network down" in bundle["notes"][0]


def test_parse_stacktrace_frames():
    assert parse_stacktrace(STACK) == [{"file": "src/examples/claims/activities.py", "line": 88, "function": "assess_claim"}]


def test_redaction_masks_personal_data_but_keeps_structure():
    text = (
        'Contact jane.doe@example.com or +44 20 7946 0958, card 4111 1111 1111 1111, '
        'api_key="abcd1234efgh", Bearer eyJhbGciOiJIUzI1NiJ9.abc.def, date 2026-11-19, '
        'amount 1500000000, fn compliance_reasoning_span_for_customer_onboarding_flow'
    )
    out = redact_text(text)
    assert "<email>" in out and "jane.doe" not in out
    assert "<phone>" in out
    assert "<card-number>" in out
    assert 'api_key="<redacted>' in out
    assert "<redacted-token>" in out
    assert "2026-11-19" in out and "1500000000" in out
    assert "compliance_reasoning_span_for_customer_onboarding_flow" in out


def test_redact_keeps_ids_and_records_cuts():
    notes: list[str] = []
    value = {"trace_id": "a" * 32, "body": "x" * 50, "items": list(range(5))}
    out = redact(value, max_string=10, max_items=3, notes=notes)
    assert out["trace_id"] == "a" * 32
    assert out["body"] == "x" * 10
    assert out["items"] == [0, 1, 2]
    assert len(notes) == 2


def test_fetch_spans_raw_follows_cursor():
    from app.integrations.mistral import observability

    pages = [
        SimpleNamespace(spans=SimpleNamespace(results=[SimpleNamespace(span_id="1", duration_ns=1)], cursor="c2")),
        SimpleNamespace(spans=SimpleNamespace(results=[SimpleNamespace(span_id="2", duration_ns=1)], cursor=None)),
    ]
    client = MagicMock()
    client.beta.observability.traces.get_trace_spans.side_effect = pages
    with patch.object(observability, "get_mistral_client", return_value=client):
        spans = observability.fetch_spans_raw(TRACE)
    assert [s["span_id"] for s in spans] == ["1", "2"]
    second_call = client.beta.observability.traces.get_trace_spans.call_args_list[1]
    assert second_call.kwargs["cursor"] == "c2"


def test_fetch_execution_otel_flattens_attributes_and_events():
    from app.integrations.mistral import observability

    raw = {
        "execution_id": "exec-42", "result": {"ok": False},
        "otel_trace_data": {"batches": [{"scope_spans": [{"spans": [{
            "span_id": "a1", "parent_span_id": None, "name": "agent", "start_time_unix_nano": "1",
            "end_time_unix_nano": "5",
            "attributes": [{"key": "gen_ai.agent.name", "value": {"string_value": "ClaimsAgent"}},
                           {"key": "retries", "value": {"int_value": "2"}}],
            "events": [{"name": "exception", "time_unix_nano": "4", "attributes": [
                {"key": "exception.stacktrace", "value": {"string_value": STACK}}]}],
        }]}]}]},
    }
    client = MagicMock()
    client.workflows.executions.get_workflow_execution_trace_otel.return_value = raw
    with patch.object(observability, "get_mistral_client", return_value=client), \
         patch.object(observability, "obj_to_dict", side_effect=lambda o: o):
        out = observability.fetch_execution_otel("exec-42")
    span = out["spans"][0]
    assert span["attributes"] == {"gen_ai.agent.name": "ClaimsAgent", "retries": 2}
    assert span["events"][0]["attributes"]["exception.stacktrace"] == STACK
    assert out["result"] == {"ok": False}
