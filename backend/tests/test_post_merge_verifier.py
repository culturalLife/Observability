"""
Unit tests for post-merge production verification (Improvement 7).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.core.config as config
import app.integrations.mistral.observability as obs
from app.main import app
from app.repositories import autofix_history_repository as repo
from app.services.autofix import post_merge_verifier as pmv
from app.services.autofix.verification import runs as runs_module


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    monkeypatch.setattr(repo, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(repo, "_HISTORY_FILE", tmp_path / "autofix_history.json")
    monkeypatch.setattr(repo, "_ARCHIVE_DIR", tmp_path / "archive")
    return tmp_path


def _make_pr_open_record(component: str = "assess_claim", pr_number: int = 42, run_id: str = "20261228T000000-abcdef12"):
    rec = repo.create_record(
        trace_id="trace-orig",
        failing_component=component,
        anomaly_category="EXECUTION_DEFECT",
        route="code",
        source="scan",
        actor="user 1",
    )
    rec = repo.transition(
        rec["id"],
        "committed",
        event="committed",
        actor="user 1",
        fields={"commit": {"repo": "acme/shop", "branch": "dev", "sha": "abc1234", "verification_run_id": run_id}},
    )
    rec = repo.transition(
        rec["id"],
        "pr_open",
        event="pr_opened",
        actor="user 1",
        fields={"pr": {"url": f"https://github.com/acme/shop/pull/{pr_number}", "number": pr_number, "title": "fix"}},
    )
    return rec


NOW = datetime.now(timezone.utc)
MERGED = NOW - timedelta(hours=10)


def _span(trace_id: str, hours_after_merge: float = 5, *, name: str = "step assess_claim", status: str = "Ok",
          exc_type: str = "", message: str = "", error_type: str = "") -> dict:
    """A span with the field names the Mistral SDK returns (GetSpan)."""
    return {
        "trace_id": trace_id, "span_id": f"s-{trace_id}", "span_name": name, "tool_name": "", "agent_name": "",
        "start_time": MERGED + timedelta(hours=hours_after_merge), "status_code": status,
        "status_message": message, "error_type": error_type,
        "span_attributes": {"exception.type": exc_type} if exc_type else {},
    }


@pytest.fixture
def prod(monkeypatch):
    """Fakes GitHub, the stored run and the Mistral client; returns a setter and the span searches made."""
    calls: list[dict] = []

    def setup(spans=(), kind="crash", exc_type="JSONDecodeError", merged_at=MERGED, exc_message=None, pages=None):
        monkeypatch.setattr(config, "AUTOFIX_PROD_WAIT_MINUTES", 60)
        monkeypatch.setattr(pmv, "get_pr_merge_info", lambda *a: {
            "merged": merged_at is not None, "state": "closed" if merged_at else "open",
            "merged_at": merged_at.isoformat().replace("+00:00", "Z") if merged_at else None})
        monkeypatch.setattr(runs_module, "load_run", lambda _id: {"result": {"calibration": {"expected": {
            "kind": kind, "exc_type": exc_type, "exc_message": exc_message}}}})
        remaining = list(pages or [list(spans)])

        def search_spans(**kwargs):
            calls.append(kwargs)
            page = remaining.pop(0)
            return SimpleNamespace(spans=SimpleNamespace(results=page, cursor=f"c{len(calls)}" if remaining else None))

        client = SimpleNamespace(beta=SimpleNamespace(observability=SimpleNamespace(
            spans=SimpleNamespace(search_spans=search_spans))))
        monkeypatch.setattr(obs, "get_mistral_client", lambda: client)
        return calls

    return setup


def _check(**kwargs):
    rec = _make_pr_open_record()
    out = pmv.verify_record(rec, **kwargs)
    return out, repo.get_record(rec["id"])


def test_unmerged_pr_stays_pr_open(prod):
    calls = prod(merged_at=None)
    out, saved = _check()
    assert out["outcome"] == "pending_merge"
    assert saved["status"] == "pr_open"
    assert saved["prod_verification"]["pr_merged"] is False
    assert calls == []


def test_query_uses_span_fields_quotes_and_the_wait(prod):
    calls = prod([])
    _check()
    expr = calls[0]["search_expression"]
    assert "span_name ILIKE '%assess_claim%'" in expr and "tool_name ILIKE '%assess_claim%'" in expr
    assert calls[0]["from_"] == MERGED + timedelta(minutes=60)


def test_waiting_for_traces_stays_pr_open(prod):
    prod([_span("t1")])
    out, saved = _check()
    assert out["outcome"] == "waiting_for_traces"
    assert saved["status"] == "pr_open"


def test_verified_in_prod_after_clean_traces(prod):
    prod([
        _span("t1"), _span("t2"),
        # A different exception does not match this crash.
        _span("t3", status="Error", exc_type="TimeoutError"),
        # Another component whose name contains this one is not counted.
        _span("other", name="step reassess_claim", status="Error", exc_type="JSONDecodeError"),
    ])
    out, saved = _check()
    assert out["outcome"] == "verified_in_prod"
    assert saved["status"] == "verified_in_prod"
    assert saved["prod_verification"]["traces_checked"] == 3
    assert saved["prod_verification"]["matching_failures"] == 0


@pytest.mark.parametrize("failure", [
    {"exc_type": "json.decoder.JSONDecodeError"},
    {"message": "JSONDecodeError: Expecting value: line 1 column 1 (char 0)", "error_type": "step_failed"},
    {"message": "Expecting value: line 9 column 2 (char 44)", "error_type": "step_failed"},
])
def test_same_crash_marks_regressed(prod, failure):
    prod([_span("t1"), _span("t2"), _span("t3"), _span("t-bad", status="Error", **failure)],
         exc_message="Expecting value: line 1 column 1 (char 0)")
    out, saved = _check()
    assert out["outcome"] == "regressed"
    assert saved["status"] == "regressed"
    assert saved["prod_verification"]["sample_trace_ids"] == ["t-bad"]


def test_unidentified_failure_is_not_called_verified(prod):
    prod([_span("t1"), _span("t2"), _span("t3"), _span("t4", status="Error", error_type="step_failed", message="boom")])
    out, saved = _check()
    assert out["outcome"] == "cannot_confirm"
    assert saved["status"] == "pr_open"
    assert saved["prod_verification"]["sample_trace_ids"] == ["t4"]


@pytest.mark.parametrize("kind", ["logic", "latency", ""])
def test_defects_without_a_known_exception_cannot_be_confirmed(prod, kind):
    calls = prod([_span("t1"), _span("t2"), _span("t3")], kind=kind, exc_type=None)
    out, saved = _check()
    assert out["outcome"] == "cannot_confirm"
    assert saved["status"] == "pr_open"
    assert calls == []


def test_traces_inside_the_wait_do_not_count(prod):
    # Old code still running 30 minutes after the merge: neither a regression nor evidence of a fix.
    spans = [_span("old", 0.5, status="Error", exc_type="JSONDecodeError"), _span("t1"), _span("t2"), _span("t3")]
    prod(spans)
    out, _ = _check()
    assert out["outcome"] == "verified_in_prod"
    assert out["prod_verification"]["traces_checked"] == 3

    prod(spans)
    out, _ = _check(wait_minutes=0)
    assert out["outcome"] == "regressed"


def test_check_during_the_wait_reports_waiting_for_deploy(prod):
    calls = prod([_span("t1")], merged_at=NOW - timedelta(minutes=10))
    out, saved = _check()
    assert out["outcome"] == "waiting_for_deploy"
    assert saved["status"] == "pr_open"
    assert calls == []


def test_failure_on_a_later_page_is_found(prod):
    calls = prod(pages=[[_span("t1"), _span("t2"), _span("t3")], [_span("t-bad", status="Error", exc_type="JSONDecodeError")]])
    out, _ = _check()
    assert out["outcome"] == "regressed"
    assert len(calls) == 2 and calls[1]["cursor"] == "c1"


def test_check_prod_endpoint(prod):
    prod([_span("t1", 0.5), _span("t2")])
    rec = _make_pr_open_record()
    res = TestClient(app).post("/api/autofix/history/check-prod",
                               json={"record_id": rec["id"], "min_traces": 2, "wait_minutes": 15})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["checked"] == 1 and body["verified_in_prod"] == 1 and body["regressed"] == 0
    assert body["results"][0]["prod_verification"]["wait_minutes"] == 15
