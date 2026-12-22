"""Filters applied by trace_service.get_traces and the shared environment helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.telemetry import trace_service
from app.services.telemetry.filters import UNSET_ENVIRONMENT, filter_by_environment, filter_options


def _raw(trace_id, *, hours_ago, environment="", models=(), root="root", as_datetime=False):
    start = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return {
        "trace_id": trace_id,
        "root_span_name": root,
        "start_time": start if as_datetime else start.isoformat().replace("+00:00", "Z"),
        "environment": environment,
        "models_used": list(models),
        "status_code": "OK",
    }


@pytest.fixture
def raw_traces(monkeypatch):
    traces = [
        _raw("aaa", hours_ago=1, environment="prod", models=["mistral-large-latest"], root="checkout"),
        _raw("bbb", hours_ago=30, environment="", models=["mistral-small-latest"], root="search", as_datetime=True),
        _raw("ccc", hours_ago=2, environment="staging", root="checkout"),
    ]
    monkeypatch.setattr(trace_service, "_fetch_raw_traces", lambda fresh=False: traces)
    # Filtered lists are searched server-side; the fake returns everything so the Python filters decide.
    monkeypatch.setattr(trace_service, "_fetch_filtered_traces", lambda expr, hours, fresh=False: traces)
    return traces


def _ids(result):
    return [t["trace_id"] for t in result["traces"]]


def test_no_filters_returns_everything(raw_traces):
    assert _ids(trace_service.get_traces()) == ["aaa", "bbb", "ccc"]


def test_hours_handles_iso_strings_and_datetimes(raw_traces):
    assert _ids(trace_service.get_traces(hours=24)) == ["aaa", "ccc"]
    assert _ids(trace_service.get_traces(hours=48)) == ["aaa", "bbb", "ccc"]


def test_model_and_search_filters(raw_traces):
    assert _ids(trace_service.get_traces(model="mistral-small-latest")) == ["bbb"]
    assert _ids(trace_service.get_traces(q="CHECK")) == ["aaa", "ccc"]
    assert _ids(trace_service.get_traces(q="bb")) == ["bbb"]


def test_environment_filter_treats_empty_as_unset(raw_traces):
    assert _ids(trace_service.get_traces(environment="prod")) == ["aaa"]
    assert _ids(trace_service.get_traces(environment=UNSET_ENVIRONMENT)) == ["bbb"]
    assert trace_service.get_traces(environment="nope") == {"total": 0, "traces": []}


def test_total_counts_matches_before_page_size(raw_traces):
    result = trace_service.get_traces(page_size=1)
    assert result["total"] == 3 and _ids(result) == ["aaa"]


def test_filter_helpers(raw_traces):
    assert filter_by_environment(raw_traces, None) is raw_traces
    assert filter_options(raw_traces) == {
        "environments": ["prod", "staging", UNSET_ENVIRONMENT],
        "models": ["mistral-large-latest", "mistral-small-latest"],
    }
