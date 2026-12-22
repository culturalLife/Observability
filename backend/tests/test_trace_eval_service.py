"""Batch scan engine (trace_eval_service): trigger ranking, server-side filters, live-eval reuse."""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app.services.evaluation import trace_eval_service as TE
from app.services.evaluation.trace_eval_service import _resolve_primary_trigger


def test_resolve_primary_trigger_empty():
    is_anomaly, primary_trigger, judge_id = _resolve_primary_trigger([])
    assert is_anomaly is False
    assert primary_trigger == "NONE"
    assert judge_id is None


def test_resolve_primary_trigger_single():
    is_anomaly, primary_trigger, judge_id = _resolve_primary_trigger([("SPAN_EXCEPTION_ERROR", None)])
    assert is_anomaly is True
    assert primary_trigger == "SPAN_EXCEPTION_ERROR"
    assert judge_id is None


def test_resolve_primary_trigger_multiple_ranks():
    # SPAN_EXCEPTION_ERROR (40) vs SCHEMA_OR_GROUNDING_DEFECT (90)
    triggers = [("SPAN_EXCEPTION_ERROR", None), ("SCHEMA_OR_GROUNDING_DEFECT", "judge-123")]
    is_anomaly, primary_trigger, judge_id = _resolve_primary_trigger(triggers)
    assert is_anomaly is True
    assert primary_trigger == "SCHEMA_OR_GROUNDING_DEFECT"
    assert judge_id == "judge-123"


def test_resolve_primary_trigger_multiple_order_independent():
    # GOAL_FAILED (85) vs TOOL_INVALID_ARGUMENTS (75) vs SCHEMA_OR_GROUNDING_DEFECT (90)
    triggers = [
        ("TOOL_INVALID_ARGUMENTS", "judge-A"),
        ("GOAL_FAILED", "judge-B"),
        ("SCHEMA_OR_GROUNDING_DEFECT", "judge-C"),
    ]
    is_anomaly, primary_trigger, judge_id = _resolve_primary_trigger(triggers)
    assert is_anomaly is True
    assert primary_trigger == "SCHEMA_OR_GROUNDING_DEFECT"
    assert judge_id == "judge-C"


def test_resolve_primary_trigger_unknown_trigger():
    # Unknown triggers default to 0 severity, so a known one (even 40) wins.
    triggers = [("UNKNOWN_TRIGGER", "judge-X"), ("SPAN_EXCEPTION_ERROR", None)]
    is_anomaly, primary_trigger, judge_id = _resolve_primary_trigger(triggers)
    assert is_anomaly is True
    assert primary_trigger == "SPAN_EXCEPTION_ERROR"
    assert judge_id is None


# ── the scan itself ───────────────────────────────────────────────────────────

QUALITY_JUDGE = {"id": "answer-quality-1", "name": "Answer Quality", "version": 3,
                 "output": {"type": "CLASSIFICATION", "options": [{"value": "GOOD"}, {"value": "BAD"}]}}
TONE_JUDGE = {"id": "tone-1", "name": "Tone", "version": 1,
              "output": {"type": "CLASSIFICATION", "options": [{"value": "GOOD"}, {"value": "BAD"}]}}


@pytest.fixture
def scan(monkeypatch):
    """Fakes the scan's collaborators; returns a dict recording what the scan asked for."""
    seen: Dict[str, Any] = {"fetch": [], "judged": [], "live": True, "live_verdicts": {}}
    raw = [
        {"trace_id": "t1", "root_span_name": "order_service", "status_code": "Unset"},
        {"trace_id": "t2", "root_span_name": 500, "status_code": "Unset"},
        {"trace_id": "t3", "root_span_name": None, "service_name": None, "status_code": "Error"},
    ]

    def fetch(page_size, search_expression=None, **_):
        seen["fetch"].append({"page_size": page_size, "search_expression": search_expression})
        return raw

    def group(mapped):
        return [{"execution_id": t["trace_id"], "trace_id": t["trace_id"], "root": t["root"],
                 "status": t["status"], "spans": []} for t in mapped]

    def run_judge(judge: Dict[str, Any], payload: str) -> Dict[str, Any]:
        seen["judged"].append(judge["id"])
        return {"verdict": "GOOD", "analysis": "fine"}

    monkeypatch.setattr(TE, "fetch_traces_raw", fetch)
    monkeypatch.setattr(TE, "group_spans_by_execution_id", group)
    monkeypatch.setattr(TE, "get_judges_list", lambda: {"judges": [QUALITY_JUDGE, TONE_JUDGE]})
    monkeypatch.setattr(TE, "list_agents", lambda page_size: {"agents": []})
    monkeypatch.setattr(TE, "get_baseline_latency_percentiles", lambda: {"p50_ms": 1.0, "p95_ms": 2.0, "p99_ms": 3.0})
    monkeypatch.setattr(TE, "prepare_judge_context", lambda unit, baseline: {
        "prereqs": {}, "tool_calls": [], "handoff_steps": [], "total_duration": 0,
        "latency_defects": [], "payload": f"payload of {unit['trace_id']}"})
    monkeypatch.setattr(TE, "run_judge_on_payload", run_judge)
    monkeypatch.setattr(TE, "has_enabled_live_evals", lambda: seen["live"])
    monkeypatch.setattr(TE, "latest_scorer_verdicts", lambda trace_id: seen["live_verdicts"].get(trace_id, {}))
    # Anomalies (t3 has an error status) get a fix card; the real one calls a model.
    monkeypatch.setattr(TE, "generate_remediation_card", lambda **kw: {"trace_id": kw["trace_id"]})
    return seen


def _ids(result: Dict[str, Any]) -> List[str]:
    return [r["trace_id"] for r in result["batch_trace_reports"]]


def test_scan_filters_server_side_and_tolerates_non_string_roots(scan):
    result = TE.scan_and_remediate_trace_batch(count=5, service_name="order")
    assert _ids(result) == ["t1"]
    expr = scan["fetch"][0]["search_expression"]
    assert scan["fetch"][0]["page_size"] == 5 and "ILIKE '%order%'" in expr

    assert _ids(TE.scan_and_remediate_trace_batch(count=5, service_name="500")) == ["t2"]
    assert _ids(TE.scan_and_remediate_trace_batch(count=5, status="error")) == ["t3"]
    assert scan["fetch"][-1]["search_expression"] == "status_code = 'Error'"


def test_scan_reuses_live_eval_verdicts_and_judges_the_rest(scan):
    scan["live_verdicts"] = {"t1": {"answer-quality-1": {"verdict": "BAD", "analysis": "from live eval"}}}
    report = TE.scan_and_remediate_trace_batch(count=5, service_name="order")["batch_trace_reports"][0]
    by_judge = {e["judge_id"]: e for e in report["evaluation_summary"]}

    assert by_judge["answer-quality-1"]["verdict"] == "BAD"
    assert by_judge["answer-quality-1"]["verdict_source"] == "live_eval"
    assert by_judge["answer-quality-1"]["judge_version"] is None
    assert by_judge["tone-1"]["verdict_source"] == "scan" and by_judge["tone-1"]["judge_version"] == 1
    assert scan["judged"] == ["tone-1"]


def test_scan_without_live_evals_judges_everything(scan):
    scan["live"] = False
    scan["live_verdicts"] = {"t1": {"answer-quality-1": {"verdict": "BAD", "analysis": "ignored"}}}
    report = TE.scan_and_remediate_trace_batch(count=5, service_name="order")["batch_trace_reports"][0]

    assert scan["judged"] == ["answer-quality-1", "tone-1"]
    assert {e["verdict_source"] for e in report["evaluation_summary"]} == {"scan"}
    assert report["evaluation_summary"][0]["judge_version"] == 3
