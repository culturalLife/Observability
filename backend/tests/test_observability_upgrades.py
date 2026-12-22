"""
Server-side trace filtering, trace lookup by id, aggregate percentiles and live-eval verdict reuse
(app/integrations/mistral/observability.py and the services built on it). The client is faked.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import app.integrations.mistral.observability as OBS
from app.core.exceptions import MistralAPIError, TraceNotFoundError
from app.services.telemetry import overview_service, trace_service


class _NotFound(Exception):
    status_code = 404


def _client(**observability):
    return SimpleNamespace(beta=SimpleNamespace(observability=SimpleNamespace(**observability)))


# ── search expressions ────────────────────────────────────────────────────────

def test_trace_search_expression_maps_the_app_filters():
    assert OBS.trace_search_expression() is None
    assert OBS.trace_search_expression(status="error") == "status_code = 'Error'"
    assert OBS.trace_search_expression(status="ok") == "status_code != 'Error'"
    assert OBS.trace_search_expression(status="other") is None
    assert OBS.trace_search_expression(service=" claims ", model="mistral-small-latest") == (
        "(root_span_name ILIKE '%claims%' OR service_name ILIKE '%claims%') AND "
        "has(models_used, 'mistral-small-latest')"
    )
    # Quotes in user input cannot break out of the literal.
    assert "O\\'Brien" in OBS.trace_search_expression(service="O'Brien")


def test_fetch_traces_raw_sends_the_expression_and_window(monkeypatch):
    calls = []

    def search(**kwargs):
        calls.append(kwargs)
        page = SimpleNamespace(results=[{"trace_id": "t1", "duration_ns": 2_000_000_000}], cursor=None)
        return SimpleNamespace(traces=page)

    monkeypatch.setattr(OBS, "get_mistral_client", lambda: _client(traces=SimpleNamespace(search=search)))
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    traces = OBS.fetch_traces_raw(page_size=10, search_expression="status_code = 'Error'", from_=start)

    assert calls[0]["search_expression"] == "status_code = 'Error'" and calls[0]["from_"] == start
    assert traces[0]["duration_sec"] == 2.0 and traces[0]["status_code"] == "OK"


# ── single trace ──────────────────────────────────────────────────────────────

def test_fetch_trace_raw_normalises_and_maps_404_to_none(monkeypatch):
    found = {"trace_id": "t1", "duration_ns": 500_000_000, "root_span_name": "claims_workflow"}
    monkeypatch.setattr(OBS, "get_mistral_client", lambda: _client(
        traces=SimpleNamespace(get_trace_by_id=lambda trace_id: found if trace_id == "t1" else (_ for _ in ()).throw(_NotFound()))))

    assert OBS.fetch_trace_raw("t1")["duration_sec"] == 0.5
    assert OBS.fetch_trace_raw("gone") is None


def test_get_trace_fetches_by_id_not_from_the_cached_window(monkeypatch):
    monkeypatch.setattr(trace_service, "_fetch_raw_traces", lambda **_: pytest.fail("cache must not be scanned"))
    monkeypatch.setattr(trace_service, "fetch_trace_raw", lambda tid: {"trace_id": tid, "root_span_name": "r"} if tid == "t1" else None)
    monkeypatch.setattr(trace_service, "fetch_spans_raw", lambda tid: [])

    assert trace_service.get_trace("t1")["trace"]["trace_id"] == "t1"
    with pytest.raises(TraceNotFoundError):
        trace_service.get_trace("old-trace")


def test_filtered_trace_list_is_searched_server_side_and_cached(monkeypatch):
    trace_service._filtered_cache.clear()
    calls = []

    def fake_fetch(page_size, search_expression=None, from_=None, **_):
        calls.append((search_expression, from_))
        now = datetime.now(timezone.utc).isoformat()
        return [
            {"trace_id": "a", "root_span_name": "claims_workflow", "status_code": "Error", "start_time": now},
            {"trace_id": "b", "root_span_name": "search", "status_code": "Error", "start_time": now},
        ]

    monkeypatch.setattr(trace_service, "fetch_traces_raw", fake_fetch)
    first = trace_service.get_traces(service_name="claims", status="error", hours=24)
    trace_service.get_traces(service_name="claims", status="error", hours=24)

    assert [t["trace_id"] for t in first["traces"]] == ["a"]  # the Python filters still apply
    assert len(calls) == 1  # second call served from the per-filter cache
    expression, start = calls[0]
    assert "ILIKE '%claims%'" in expression and "status_code = 'Error'" in expression
    assert datetime.now(timezone.utc) - start < timedelta(hours=24, minutes=1)


# ── percentiles ───────────────────────────────────────────────────────────────

def test_trace_duration_percentiles_converts_ns_to_ms(monkeypatch):
    values = {"p50": 1_962_788_100.0, "p95": 9_121_501_680.0, "p99": 12_913_365_432.0}
    sent = []

    def aggregate(metric, from_):
        sent.append(metric)
        return {"data": [{"metric_value": values[metric["aggregation"]]}]}

    monkeypatch.setattr(OBS, "get_mistral_client", lambda: _client(traces=SimpleNamespace(aggregate=aggregate)))
    assert OBS.trace_duration_percentiles(24) == {"p50_ms": 1962.8, "p95_ms": 9121.5, "p99_ms": 12913.4}
    assert [m["measure"] for m in sent] == ["duration_ns"] * 3

    monkeypatch.setattr(OBS, "get_mistral_client", lambda: _client(traces=SimpleNamespace(aggregate=lambda **_: {"data": []})))
    with pytest.raises(MistralAPIError):
        OBS.trace_duration_percentiles(24)


def test_baseline_uses_mistral_aggregate_then_falls_back(monkeypatch):
    overview_service._baseline_cache.clear()
    monkeypatch.setattr(overview_service, "trace_duration_percentiles",
                        lambda hours: {"p50_ms": 2000.0, "p95_ms": 9000.0, "p99_ms": 13000.0})
    base = overview_service.get_baseline_latency_percentiles(24)
    assert base["source"] == "mistral_aggregate" and base["p95_ms"] == 9000.0
    assert base["span_kind_p95_ms"]["llm"] == 7200.0

    overview_service._baseline_cache.clear()

    def unavailable(hours):
        raise MistralAPIError("no data", origin="test")

    monkeypatch.setattr(overview_service, "trace_duration_percentiles", unavailable)
    monkeypatch.setattr(overview_service, "get_overview", lambda hours: (_ for _ in ()).throw(RuntimeError("no spark")))
    fallback = overview_service.get_baseline_latency_percentiles(24)
    assert fallback["source"] == "defaults" and fallback["p95_ms"] == 4000.0
    assert fallback["span_kind_p95_ms"] == {"llm": 3200.0, "tool": 1600.0, "agent": 1000.0, "internal": 400.0}


# ── live evals ────────────────────────────────────────────────────────────────

def _evaluation(slug, label="", value=0.0, explanation="why"):
    return {"score_label": label, "score_value": value, "explanation": explanation,
            "metadata": {"mistral.obs.scorer.slug": slug, "mistral.obs.judge.slug": f"{slug}-cfg"}}


def test_latest_scorer_verdicts_keeps_one_verdict_per_scorer(monkeypatch):
    sent = []
    results = [
        _evaluation("goal-check", label="GOAL_FAILED"),
        _evaluation("helpfulness", value=4.0),
        _evaluation("tool-check", label="VALID"),
        _evaluation("tool-check", label="INVALID"),  # two spans: not a whole-trace verdict
    ]

    def search(**kwargs):
        sent.append(kwargs)
        return {"span_evaluations": {"results": results}}

    monkeypatch.setattr(OBS, "get_mistral_client", lambda: _client(spans=SimpleNamespace(search_latest_span_evaluations=search)))
    verdicts = OBS.latest_scorer_verdicts("4bf92f35")

    assert verdicts == {
        "goal-check": {"verdict": "GOAL_FAILED", "analysis": "why"},
        "helpfulness": {"verdict": 4.0, "analysis": "why"},
    }
    assert sent[0]["search_expression"] == "trace_id = '4bf92f35'"


def test_has_enabled_live_evals(monkeypatch):
    def client_with(count):
        evals = SimpleNamespace(list_pipelines=lambda **_: {"pipelines": {"count": count, "results": []}})
        return _client(evaluations=evals)

    monkeypatch.setattr(OBS, "get_mistral_client", lambda: client_with(0))
    assert OBS.has_enabled_live_evals() is False
    monkeypatch.setattr(OBS, "get_mistral_client", lambda: client_with(2))
    assert OBS.has_enabled_live_evals() is True
