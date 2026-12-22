"""
Route-level tests.

They exercise the HTTP layer (routing, parameter parsing, response shape, error
mapping) through FastAPI's TestClient. Service functions are stubbed in the route
modules, so nothing here talks to Mistral, GitHub, Spark or the Vibe CLI.
"""

import re
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import MistralAPIError, ProjectNotFoundError, TraceNotFoundError
from app.main import app
from app.schemas.tokens import TokenFinding


@pytest.fixture
def client():
    # No `with`: the lifespan (Spark session, cloud agent provisioning) is not started.
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def no_live_sdk(monkeypatch):
    """Any attempt to build a real Mistral client fails the test instead of hitting the network."""

    def _blocked(*args, **kwargs):
        raise AssertionError("route tests must not create a live Mistral client")

    for name, module in list(sys.modules.items()):
        if not name.startswith("app."):
            continue
        for attr in ("get_mistral_client", "get_agents_client", "run_agent_turn", "run_agent_turn_async"):
            if hasattr(module, attr):
                monkeypatch.setattr(module, attr, _blocked)


def _finding(finding_id: str, finding_type: str, severity: str, wasted: int, component: str = "claims_workflow") -> TokenFinding:
    return TokenFinding(
        finding_id=finding_id,
        finding_type=finding_type,
        severity=severity,
        confidence=0.9,
        title=f"{finding_type} in {component}",
        affected_component=component,
        affected_spans=3,
        affected_traces=1,
        wasted_tokens=wasted,
        projection_basis="measured",
        remediation_hint="fix it",
        created_at="2026-10-01T00:00:00Z",
    )


# ── Schema and routing table ──────────────────────────────────────────────────

def test_openapi_schema_builds(client):
    """Every route's annotations must resolve; an undefined type name breaks the whole spec."""
    res = client.get("/openapi.json")
    assert res.status_code == 200
    assert len(res.json()["paths"]) > 50


def _shadowed_paths(openapi_paths: dict) -> list[tuple[str, str, str]]:
    """
    (method, literal path, earlier parametrised path) for every literal path that an
    earlier-registered parametrised path would capture. OpenAPI lists paths in
    registration order, which is the order the router matches them in.
    """
    seen: list[tuple[str, re.Pattern, set[str]]] = []
    shadowed = []
    for path, operations in openapi_paths.items():
        methods = set(operations)
        if "{" not in path:
            for earlier, pattern, earlier_methods in seen:
                for method in sorted(methods & earlier_methods):
                    if pattern.fullmatch(path):
                        shadowed.append((method, path, earlier))
        else:
            seen.append((path, re.compile(re.sub(r"\{[^/}]+\}", "[^/]+", path)), methods))
    return shadowed


def test_no_route_is_shadowed(client):
    assert _shadowed_paths(client.get("/openapi.json").json()["paths"]) == []


def test_shadow_check_flags_parametrised_route_registered_first():
    """The check itself: a `/{id}` route declared before `/macro` captures it."""
    demo = FastAPI()

    @demo.get("/clusters/{cluster_id}")
    def by_id(cluster_id: str):
        return {"cluster_id": cluster_id}

    @demo.get("/clusters/macro")
    def macro():
        return {"macro": True}

    demo_client = TestClient(demo)
    assert demo_client.get("/clusters/macro").json() == {"cluster_id": "macro"}
    assert _shadowed_paths(demo_client.get("/openapi.json").json()["paths"]) == [
        ("get", "/clusters/macro", "/clusters/{cluster_id}")
    ]


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert "status" in res.json()


# ── Judges ────────────────────────────────────────────────────────────────────

def test_judges_list_passes_filters_to_service(client, monkeypatch):
    calls = []

    def fake_get_judges_list(**kwargs):
        calls.append(kwargs)
        return {"judges": [], "count": 0}

    monkeypatch.setattr("app.api.v1.routes.judges.get_judges_list", fake_get_judges_list)
    res = client.get("/api/judges?type_filter=REGRESSION&type_filter=CLASSIFICATION&provider_filter=mistral&q=tool&page_size=10")
    assert res.status_code == 200
    assert calls == [{
        "type_filter": ["REGRESSION", "CLASSIFICATION"],
        "model_filter": None,
        "provider_filter": ["mistral"],
        "q": "tool",
        "page_size": 10,
        "page": 1,
    }]


def test_judges_list_maps_api_error_to_503(client, monkeypatch):
    def failing(**kwargs):
        raise MistralAPIError("upstream down", origin="test")

    monkeypatch.setattr("app.api.v1.routes.judges.get_judges_list", failing)
    res = client.get("/api/judges")
    assert res.status_code == 503
    assert "upstream down" in res.json()["detail"]


def test_judges_list_rejects_out_of_range_page_size(client):
    assert client.get("/api/judges?page_size=0").status_code == 422


def test_judge_detectors_catalog(client):
    res = client.get("/api/judges/detectors")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == len(body["detectors"]) == 8
    assert {d["code"] for d in body["detectors"]} == {f"D{i}" for i in range(1, 9)}
    assert all("color" not in d for d in body["detectors"])


# ── Auto-fix history ──────────────────────────────────────────────────────────

def test_autofix_history_passes_filters(client, monkeypatch):
    calls = []

    def fake_list_records(**kwargs):
        calls.append(kwargs)
        return [{"id": "h1", "source": kwargs["source"]}]

    monkeypatch.setattr("app.api.v1.routes.autofix_history.repo.list_records", fake_list_records)
    res = client.get("/api/autofix/history?source=cluster&status=committed&limit=5")
    assert res.status_code == 200
    assert res.json() == [{"id": "h1", "source": "cluster"}]
    assert calls == [{"limit": 5, "status": "committed", "route": None, "source": "cluster", "trace_id": None}]


# ── Traces ────────────────────────────────────────────────────────────────────

def test_trace_detail_maps_not_found_to_404(client, monkeypatch):
    def missing(trace_id):
        raise TraceNotFoundError(trace_id, origin="test")

    monkeypatch.setattr("app.api.v1.routes.traces.get_trace", missing)
    assert client.get("/api/traces/does-not-exist").status_code == 404


def test_trace_detail_maps_api_error_to_503(client, monkeypatch):
    def failing(trace_id):
        raise MistralAPIError("upstream down", origin="test")

    monkeypatch.setattr("app.api.v1.routes.traces.get_trace", failing)
    assert client.get("/api/traces/t-1").status_code == 503


# ── Token efficiency ──────────────────────────────────────────────────────────

VALID_FINDING_TYPES = {
    "RUNAWAY_RETRIES",
    "FAILED_EXECUTIONS",
    "EXPENSIVE_PROMPT",
    "REDUNDANT_CALLS",
    "OVER_PROVISIONED_MODEL",
    "CONTEXT_GROWTH_LEAK",
    "TOOL_CALL_AMPLIFICATION",
    "CACHE_COLLAPSE",
}


def test_token_breakdown_shape(client, monkeypatch):
    monkeypatch.setattr("app.api.v1.routes.tokens.get_sampled_spans", lambda limit: [])
    res = client.get("/api/tokens/breakdown?window=7d")
    assert res.status_code == 200
    data = res.json()
    for key in [
        "total_tokens_analyzed",
        "total_wasted_tokens",
        "cache_hit_rate_pct",
        "cache_read_tokens",
        "cache_creation_tokens",
        "avg_tokens_per_turn",
        "subagent_token_ratio_pct",
        "orchestrator_tokens",
        "subagent_tokens",
    ]:
        assert key in data, f"Missing key in breakdown: {key}"


def test_token_findings_filtered_and_ranked(client, monkeypatch):
    findings = [
        _finding("f-small", "RUNAWAY_RETRIES", "HIGH", wasted=100),
        _finding("f-big", "RUNAWAY_RETRIES", "HIGH", wasted=900),
        _finding("f-other", "CACHE_COLLAPSE", "LOW", wasted=5000),
    ]
    monkeypatch.setattr("app.api.v1.routes.tokens.get_sampled_spans", lambda limit: [])
    monkeypatch.setattr("app.api.v1.routes.tokens.run_all_token_detectors", lambda flat_spans, catalog: list(findings))

    everything = client.get("/api/tokens/findings").json()
    assert everything["total_findings"] == 3
    assert {f["finding_type"] for f in everything["findings"]} <= VALID_FINDING_TYPES
    assert all("wasted_tokens" in f and "evidence" in f for f in everything["findings"])

    res = client.get("/api/tokens/findings?type=runaway_retries&severity=high")
    assert res.status_code == 200
    body = res.json()
    assert [f["finding_id"] for f in body["findings"]] == ["f-big", "f-small"]
    assert body["total_findings"] == 2
    assert body["total_wasted_tokens"] == 1000


def test_token_finding_detail_unknown_id_is_404(client, monkeypatch):
    monkeypatch.setattr("app.api.v1.routes.tokens.get_sampled_spans", lambda limit: [])
    monkeypatch.setattr("app.api.v1.routes.tokens.run_all_token_detectors", lambda flat_spans, catalog: [])
    assert client.get("/api/tokens/findings/nope").status_code == 404


def test_token_deep_dive_maps_not_found_to_404(client, monkeypatch):
    def missing(query_id):
        raise TraceNotFoundError(query_id, origin="test")

    monkeypatch.setattr("app.api.v1.routes.tokens.resolve_and_evaluate_token_deep_dive", missing)
    assert client.get("/api/tokens/traces/unknown/findings").status_code == 404


# ── Projects ──────────────────────────────────────────────────────────────────

def test_projects_list_passes_hours_to_service(client, monkeypatch):
    calls = []

    def fake_get_projects(hours, environment=None):
        calls.append(hours)
        return {"summary": {"total_projects": 0}, "projects": [], "truncated": False}

    monkeypatch.setattr("app.api.v1.routes.projects.get_projects", fake_get_projects)
    res = client.get("/api/projects?hours=24")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "summary": {"total_projects": 0}, "projects": [], "truncated": False}
    assert calls == [24]


def test_project_detail_maps_not_found_to_404(client, monkeypatch):
    def missing(project_name, **kwargs):
        raise ProjectNotFoundError(project_name, origin="test")

    monkeypatch.setattr("app.api.v1.routes.projects.get_project", missing)
    assert client.get("/api/projects/does-not-exist").status_code == 404


def test_project_detail_maps_api_error_to_503(client, monkeypatch):
    def failing(project_name, **kwargs):
        raise MistralAPIError("upstream down", origin="test")

    monkeypatch.setattr("app.api.v1.routes.projects.get_project", failing)
    assert client.get("/api/projects/claims").status_code == 503


# ── Agents (read-only /v2/agents routes) ──────────────────────────────────────

def test_agents_routes_are_read_only(client, monkeypatch):
    from app.core.exceptions import AgentNotFoundError

    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    monkeypatch.setattr(
        "app.api.v1.routes.agents.list_agents",
        lambda **_: {"count": 1, "next_page_token": None, "agents": [{"id": v2_id, "name": "WorkerV2"}]},
    )
    res = client.get("/api/agents")
    assert res.status_code == 200
    assert res.json()["agents"][0]["id"] == v2_id

    monkeypatch.setattr("app.api.v1.routes.agents.fetch_agent_config", lambda aid: {"id": aid, "name": "WorkerV2"})
    assert client.get(f"/api/agents/{v2_id}").json()["name"] == "WorkerV2"

    def _missing(aid):
        raise AgentNotFoundError(aid, origin="test")

    monkeypatch.setattr("app.api.v1.routes.agents.fetch_agent_config", _missing)
    assert client.get(f"/api/agents/{v2_id}").status_code == 404

    # Remote mutation and rollback routes were removed with the legacy Agents API.
    assert client.patch(f"/api/agents/{v2_id}", json={"instructions": "new"}).status_code == 405
    assert client.post(f"/api/agents/{v2_id}/rollback", json={"target_version": 1}).status_code == 404


def test_campaign_routes_are_gone(client):
    assert client.get("/api/campaigns").status_code == 404


def test_agent_fix_apply_and_rollback_return_410_recommendation_only(client, monkeypatch):
    from app.services.autofix.agent_instruction_eval import orchestrator

    monkeypatch.setattr(
        "app.api.v1.routes.agent_fix.orchestrator.apply",
        lambda *_a, **_k: (_ for _ in ()).throw(orchestrator.RecommendationOnlyError("Recommendation only")),
    )
    monkeypatch.setattr(
        "app.api.v1.routes.agent_fix.orchestrator.rollback",
        lambda *_a, **_k: (_ for _ in ()).throw(orchestrator.RecommendationOnlyError("Recommendation only")),
    )
    assert client.post("/api/agent-fix/fix-1/apply", json={"variant_id": "A"}).status_code == 410
    assert client.post("/api/agent-fix/fix-1/rollback").status_code == 410
