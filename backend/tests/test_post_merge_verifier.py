"""
Unit tests for post-merge production verification (Improvement 7).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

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


def test_unmerged_pr_stays_pr_open(monkeypatch):
    rec = _make_pr_open_record()
    monkeypatch.setattr(pmv, "get_pr_merge_info", lambda target_repo, pr_num: {"merged": False, "state": "open"})
    out = pmv.verify_record(rec, min_traces=3)
    assert out["outcome"] == "pending_merge"
    saved = repo.get_record(rec["id"])
    assert saved["status"] == "pr_open"
    assert saved["prod_verification"]["pr_merged"] is False


def test_waiting_for_traces_stays_pr_open(monkeypatch):
    rec = _make_pr_open_record()
    monkeypatch.setattr(pmv, "get_pr_merge_info", lambda *a: {"merged": True, "merged_at": "2026-12-27T10:00:00Z"})
    monkeypatch.setattr(runs_module, "load_run", lambda _id: {"result": {"calibration": {"expected": {"kind": "crash", "exc_type": "JSONDecodeError"}}}})
    monkeypatch.setattr(pmv, "_fetch_post_merge_spans", lambda *a: [
        {"trace_id": "t1", "name": "assess_claim", "start_time": "2026-12-27T11:00:00Z", "status_code": "OK"},
    ])
    out = pmv.verify_record(rec, min_traces=3)
    assert out["outcome"] == "waiting_for_traces"
    assert repo.get_record(rec["id"])["status"] == "pr_open"


def test_verified_in_prod_after_clean_traces(monkeypatch):
    rec = _make_pr_open_record()
    monkeypatch.setattr(pmv, "get_pr_merge_info", lambda *a: {"merged": True, "merged_at": "2026-12-27T10:00:00Z"})
    monkeypatch.setattr(runs_module, "load_run", lambda _id: {"result": {"calibration": {"expected": {"kind": "crash", "exc_type": "JSONDecodeError"}}}})
    monkeypatch.setattr(pmv, "_fetch_post_merge_spans", lambda *a: [
        # Pre-merge failure must be ignored.
        {"trace_id": "old", "name": "assess_claim", "start_time": "2026-12-27T09:00:00Z", "status_code": "ERROR",
         "attributes": {"exception.type": "JSONDecodeError"}},
        {"trace_id": "t1", "name": "assess_claim", "start_time": "2026-12-27T11:00:00Z", "status_code": "OK"},
        {"trace_id": "t2", "name": "assess_claim", "start_time": "2026-12-27T12:00:00Z", "status_code": "OK"},
        # Different exception type does not match this crash fingerprint.
        {"trace_id": "t3", "name": "assess_claim", "start_time": "2026-12-27T13:00:00Z", "status_code": "ERROR",
         "attributes": {"exception.type": "TimeoutError"}},
    ])
    out = pmv.verify_record(rec, min_traces=3)
    assert out["outcome"] == "verified_in_prod"
    saved = repo.get_record(rec["id"])
    assert saved["status"] == "verified_in_prod"
    assert saved["prod_verification"]["traces_checked"] == 3
    assert saved["prod_verification"]["matching_failures"] == 0


def test_matching_post_merge_failure_marks_regressed(monkeypatch):
    rec = _make_pr_open_record()
    monkeypatch.setattr(pmv, "get_pr_merge_info", lambda *a: {"merged": True, "merged_at": "2026-12-27T10:00:00Z"})
    monkeypatch.setattr(runs_module, "load_run", lambda _id: {"result": {"calibration": {"expected": {"kind": "crash", "exc_type": "JSONDecodeError"}}}})
    monkeypatch.setattr(pmv, "_fetch_post_merge_spans", lambda *a: [
        {"trace_id": "t-bad", "name": "assess_claim", "start_time": "2026-12-27T11:00:00Z", "status_code": "ERROR",
         "attributes": {"exception.type": "json.decoder.JSONDecodeError"}},
    ])
    out = pmv.verify_record(rec, min_traces=3)
    assert out["outcome"] == "regressed"
    saved = repo.get_record(rec["id"])
    assert saved["status"] == "regressed"
    assert saved["prod_verification"]["sample_trace_ids"] == ["t-bad"]


def test_check_prod_endpoint(monkeypatch):
    rec = _make_pr_open_record()
    monkeypatch.setattr(pmv, "get_pr_merge_info", lambda *a: {"merged": True, "merged_at": "2026-12-27T10:00:00Z"})
    monkeypatch.setattr(runs_module, "load_run", lambda _id: {"result": {"calibration": {"expected": {"kind": "logic"}}}})
    monkeypatch.setattr(pmv, "_fetch_post_merge_spans", lambda *a: [
        {"trace_id": "t1", "name": "assess_claim", "start_time": "2026-12-27T11:00:00Z", "status_code": "OK"},
        {"trace_id": "t2", "name": "assess_claim", "start_time": "2026-12-27T12:00:00Z", "status_code": "OK"},
    ])
    res = TestClient(app).post("/api/autofix/history/check-prod", json={"record_id": rec["id"], "min_traces": 2})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["checked"] == 1 and body["verified_in_prod"] == 1 and body["regressed"] == 0
