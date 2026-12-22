"""
Project service tests: a project is a workflow, a trace is one of its runs.

Projects come from the `workflow_name` on observability traces merged with the
platform's workflow definitions and executions. The Mistral integration
functions are stubbed, so nothing here hits the network.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.exceptions import ProjectNotFoundError
from app.services.telemetry import project_service

NOW = datetime.now(timezone.utc)


def _definition(name: str, display_name: str = "", archived: bool = False) -> dict:
    return {
        "id": f"wf-{name}",
        "name": name,
        "display_name": display_name or name,
        "type": "workflow",
        "description": None,
        "archived": archived,
        "tags": [],
    }


def _raw_trace(trace_id: str, workflow_name: str, status_code: str, duration_ms: int, age_hours: float, tokens=(100, 50)) -> dict:
    """An observability trace as the Mistral integration returns it."""
    return {
        "trace_id": trace_id,
        "workflow_name": workflow_name,
        "root_span_name": f"root_{trace_id}",
        "service_name": "mistralai_sdk",
        "status_code": status_code,
        "start_time": NOW - timedelta(hours=age_hours),
        "duration_ns": duration_ms * 1_000_000,
        "span_count": 4,
        "error_count": 1 if status_code == "Error" else 0,
        "input_tokens": tokens[0],
        "output_tokens": tokens[1],
        "models_used": ["mistral-small-latest"],
    }


def _run(execution_id: str, workflow_name: str, status: str, duration_ms: int, age_hours: float) -> dict:
    """A platform workflow execution as list_executions returns it."""
    return {
        "execution_id": execution_id,
        "workflow_name": workflow_name,
        "status": status,
        "started_at": (NOW - timedelta(hours=age_hours)).isoformat(),
        "duration_ms": duration_ms,
        "nb_activities": 1,
        "nb_errors": 0,
        "run_id": None,
        "deployment_name": None,
        "trace_id": execution_id,
    }


DEFINITIONS = [_definition("claims", "Claims Pipeline"), _definition("idle"), _definition("old", archived=True)]
RAW_TRACES = [
    _raw_trace("t3", "Claims Pipeline", "Error", 4000, age_hours=2),
    _raw_trace("t2", "claims", "Unset", 2000, age_hours=30),
    _raw_trace("t1", "claims", "Unset", 1000, age_hours=50),
    _raw_trace("s1", "wf_sdk_only", "Unset", 500, age_hours=3, tokens=(10, 5)),
    _raw_trace("u1", "", "Unset", 700, age_hours=4),
]
RUNS = [_run("e1", "claims", "RUNNING", 0, age_hours=1)]


@pytest.fixture
def stub_mistral(monkeypatch):
    calls = []

    def fake_list_executions(**kwargs):
        calls.append(kwargs)
        after = kwargs.get("started_after")
        return [r for r in RUNS if after is None or datetime.fromisoformat(r["started_at"]) >= after]

    monkeypatch.setattr(project_service, "list_workflows", lambda: list(DEFINITIONS))
    monkeypatch.setattr(project_service, "list_executions", fake_list_executions)
    monkeypatch.setattr(project_service, "get_raw_traces", lambda: list(RAW_TRACES))
    return calls


def test_projects_are_built_from_trace_workflow_names_and_definitions(stub_mistral):
    result = project_service.get_projects()
    by_name = {p["name"]: p for p in result["projects"]}

    # One project per definition, per workflow name seen on a trace, plus the unnamed bucket.
    assert set(by_name) == {"claims", "idle", "old", "wf_sdk_only", "unassigned"}
    assert by_name["wf_sdk_only"]["has_definition"] is False
    assert by_name["unassigned"]["display_name"] == "Unassigned"
    assert by_name["unassigned"]["total_traces"] == 1

    claims = by_name["claims"]
    assert claims["display_name"] == "Claims Pipeline"
    # 3 telemetry traces (one named by display name) + 1 platform execution
    assert claims["total_traces"] == 4
    assert (claims["completed_traces"], claims["failed_traces"], claims["running_traces"]) == (2, 1, 1)
    assert claims["error_rate_pct"] == 25.0
    assert claims["avg_duration_ms"] == 2333  # running execution excluded from latency
    assert claims["p95_duration_ms"] == 4000
    assert claims["total_tokens"] == 450
    assert (claims["last_trace_id"], claims["last_status"]) == ("e1", "RUNNING")

    assert by_name["idle"]["total_traces"] == 0
    assert by_name["idle"]["last_trace_at"] is None


def test_projects_summary_and_ordering(stub_mistral):
    result = project_service.get_projects()
    summary = result["summary"]
    assert summary["total_projects"] == 5
    assert summary["active_projects"] == 3
    assert summary["archived_projects"] == 1
    assert summary["total_traces"] == 6
    assert summary["running_traces"] == 1
    assert summary["failed_traces"] == 1
    assert summary["total_tokens"] == 450 + 15 + 150
    assert result["truncated"] is False
    # Most recently active first; projects with no traces last.
    assert [p["name"] for p in result["projects"]][:3] == ["claims", "wf_sdk_only", "unassigned"]


def test_projects_hours_window_filters_traces_but_keeps_every_project(stub_mistral):
    result = project_service.get_projects(hours=24)
    by_name = {p["name"]: p for p in result["projects"]}

    assert stub_mistral[0]["started_after"] is not None
    assert by_name["claims"]["total_traces"] == 2  # t3 and e1; t2 and t1 are older than 24h
    assert result["summary"]["total_traces"] == 4

    result = project_service.get_projects(hours=2)  # only the 1h-old platform execution is inside
    by_name = {p["name"]: p for p in result["projects"]}
    # Nothing drops off the list just because the window excludes its traces.
    assert set(by_name) == {"claims", "idle", "old", "wf_sdk_only", "unassigned"}
    assert by_name["wf_sdk_only"]["total_traces"] == 0
    assert by_name["idle"]["total_traces"] == 0
    assert result["summary"]["active_projects"] == 1


def test_project_detail_resolves_display_name_and_filters_traces(stub_mistral):
    result = project_service.get_project("Claims Pipeline", status="COMPLETED")
    assert result["project"]["name"] == "claims"
    assert result["project"]["total_traces"] == 4  # stats ignore the status filter
    assert [t["trace_id"] for t in result["traces"]] == ["t2", "t1"]
    assert result["total"] == 2


def test_project_detail_traces_are_newest_first_and_say_where_they_came_from(stub_mistral):
    traces = project_service.get_project("claims")["traces"]
    assert [(t["trace_id"], t["source"]) for t in traces] == [
        ("e1", "platform"),
        ("t3", "telemetry"),
        ("t2", "telemetry"),
        ("t1", "telemetry"),
    ]
    assert traces[0]["execution_id"] == "e1"
    assert traces[1]["execution_id"] is None
    assert traces[1]["name"] == "root_t3"
    assert traces[1]["total_tokens"] == 150


def test_project_detail_without_traces_is_still_a_project(stub_mistral):
    result = project_service.get_project("idle")
    assert result["project"]["name"] == "idle"
    assert result["traces"] == []


def test_project_detail_with_no_trace_in_window_is_empty_not_missing(stub_mistral):
    result = project_service.get_project("wf_sdk_only", hours=1)
    assert result["project"]["total_traces"] == 0
    assert result["traces"] == []


def test_project_detail_unknown_name_raises(stub_mistral):
    with pytest.raises(ProjectNotFoundError):
        project_service.get_project("nope")
    with pytest.raises(ProjectNotFoundError):
        project_service.get_project("nope", hours=24)
