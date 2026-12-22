"""
Auto-Fix history: one record per fix, written by the backend as each step runs.

Route tests drive the real GitOps routes with a fake GitOps service, so nothing here talks
to Mistral, GitHub or the Vibe CLI. History and Route A stores live in a temporary folder.
"""

import json
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import agent_fix_repository
from app.repositories import autofix_history_repository as repo
from app.services.autofix import fix_history

TRACE = "exec-123"
COMPONENT = "process_claim"
CATEGORY = "RUNAWAY_RETRIES"


@pytest.fixture(autouse=True)
def isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(repo, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(repo, "_HISTORY_FILE", tmp_path / "autofix_history.json")
    monkeypatch.setattr(repo, "_ARCHIVE_DIR", tmp_path / "archive")
    monkeypatch.setattr(agent_fix_repository, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_fix_repository, "_STORE_FILE", tmp_path / "agent_fix_runs.json")
    return tmp_path


def _verify_result(passed: bool, level: str = "") -> Dict[str, Any]:
    level = level or ("reproduced_and_fixed" if passed else "failed")
    return {
        "run_id": "20261119T101500-abcdef12",
        "overall_passed": passed,
        "verification_level": level,
        "duration_ms": 1200,
        "calibration": {"status": "reproduced" if level != "unverified_patch" else "not_reproduced"},
        "gates": [
            {"gate": "compile", "name": "Compiles", "passed": True, "detail": "ok"},
            {"gate": "tests", "name": "Tests pass", "passed": passed or level == "unverified_patch",
             "detail": "All pass" if passed else "test_repro still fails"},
        ],
        "tests": [
            {"nodeid": "t::repro", "role": "repro", "before": "failed", "after": "passed"},
            {"nodeid": "t::ctx1", "role": "context", "before": "passed", "after": "passed" if passed else "failed (KeyError)"},
            {"nodeid": "t::ctx2", "role": "context", "before": "passed", "after": "passed"},
        ],
    }


class FakeGitOpsService:
    default_repo = "acme/shop"

    def __init__(self) -> None:
        self.verify_passed = True
        self.verify_level = ""
        self.apply_refusal: str = ""
        self.events: List[Dict[str, Any]] = []

    def propose_autofix(self, **kw: Any) -> Dict[str, Any]:
        return {
            "trace_id": kw["trace_id"],
            "failing_component": kw["failing_component"],
            "anomaly_category": kw["anomaly_category"],
            "target_file": "src/claims.py",
            "root_cause": "Retries without backoff",
            "patch_type": "CODE_LOGIC_FIX",
            "code_fix": {"before": "retry()", "after": "retry(backoff=2)", "description": "Add backoff"},
        }

    def verify_autofix(self, **kw: Any) -> Dict[str, Any]:
        result = _verify_result(self.verify_passed, self.verify_level)
        callback = kw.get("event_callback")
        if callback:
            callback({"type": "step", "step": 1, "title": "Bootstrap"})
            callback({"type": "done", "result": result})  # the real verifier emits its own done
        return result

    def apply_autofix(self, **kw: Any) -> Dict[str, Any]:
        if self.apply_refusal:
            from app.services.autofix.apply_service import ApplyRefused
            raise ApplyRefused(self.apply_refusal)
        assert kw["verification_run_id"]
        return {"phase": "applied", "branch": "dev", "target_file": "src/claims.py",
                "commit_sha": "abc1234def", "trace_id": kw["trace_id"], "failing_component": kw["failing_component"]}

    def apply_bulk_autofix(self, fixes: List[Dict[str, Any]], **kw: Any) -> Dict[str, Any]:
        return {
            "phase": "bulk_applied",
            "commits": [
                {"branch": "dev", "commit_sha": "1111111aaa", "trace_id": fixes[0]["trace_id"],
                 "failing_component": fixes[0]["failing_component"]},
                {"error": "409 conflict", "failing_component": fixes[1]["failing_component"]},
            ],
            "pr_url": "https://github.com/acme/shop/pull/9",
            "pr_number": 9,
        }

    def generate_pr(self, **kw: Any) -> Dict[str, Any]:
        return {"pr_url": "https://github.com/acme/shop/pull/7", "pr_number": 7, "pr_title": kw["pr_title"]}


@pytest.fixture
def service(monkeypatch):
    svc = FakeGitOpsService()
    monkeypatch.setattr("app.api.v1.routes.gitops.get_gitops_service", lambda: svc)
    return svc


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


def _propose(client, component=COMPONENT, category=CATEGORY, source="scan"):
    res = client.post("/api/gitops/propose-fix", json={
        "trace_id": TRACE, "failing_component": component, "anomaly_category": category, "source": source,
    })
    assert res.status_code == 200, res.text
    return res.json()


def _verify(client, component=COMPONENT):
    res = client.post("/api/gitops/verify-fix", json={
        "trace_id": TRACE, "failing_component": component, "anomaly_category": CATEGORY,
        "target_file": "src/claims.py", "code_fix": {"before": "retry()", "after": "retry(backoff=2)"},
    })
    assert res.status_code == 200, res.text
    return res.json()


# ── Lifecycle through the routes ──────────────────────────────────────────────

def test_full_lifecycle_is_one_record_with_a_timeline(client, service):
    first = _propose(client)
    again = _propose(client)
    assert first["history_id"] == again["history_id"]  # proposing again adds an attempt, not a record

    service.verify_passed = False
    _verify(client)
    record = repo.get_record(first["history_id"])
    # The old browser code saved verification_passed=true no matter what; a failed run must say so.
    assert record["status"] == "verification_failed" and record["verification"]["passed"] is False
    assert record["verification"]["scenarios_passed"] == 2 and record["verification"]["scenarios_total"] == 3

    service.verify_passed = True
    _verify(client)

    applied = client.post("/api/gitops/apply-fix", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY,
        "proposal": {"target_file": "src/claims.py", "code_fix": {}}, "verification_run_id": "20261119T101500-abcdef12",
    }).json()
    assert applied["history_id"] == first["history_id"]

    pr = client.post("/api/gitops/generate-pr", json={"pr_title": "fix", "pr_body": "body"}).json()
    assert pr["history_ids"] == [first["history_id"]]

    record = repo.get_record(first["history_id"])
    assert record["status"] == "pr_open" and record["attempts"] == 2
    assert record["commit"]["repo"] == "acme/shop" and record["commit"]["sha"] == "abc1234def"
    assert record["pr"]["number"] == 7
    assert [e["event"] for e in record["events"]] == [
        "proposed", "re_proposed", "verification_failed", "verification_passed", "committed", "pr_opened",
    ]
    assert {e["actor"] for e in record["events"]} == {"user 1"}
    assert len(repo.list_records()) == 1

    # The fix shipped, so a new proposal for the same defect starts a new record.
    assert _propose(client)["history_id"] != first["history_id"]
    assert len(repo.list_records()) == 2


def test_stream_sends_one_done_after_history_is_recorded(client, service):
    _propose(client)
    res = client.post("/api/gitops/verify-fix-stream", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY, "target_file": "src/claims.py",
    })
    events = [json.loads(line) for line in res.text.splitlines() if line.strip()]
    assert [e["type"] for e in events].count("done") == 1
    assert repo.find_latest(TRACE, COMPONENT, CATEGORY)["status"] == "verification_passed"


def test_verify_without_a_proposal_creates_the_record(client, service):
    # Proposals handed over from the Token Efficiency page reach verify without a propose call.
    res = client.post("/api/gitops/verify-fix", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY,
        "source": "token_efficiency", "target_file": "src/claims.py",
        "code_fix": {"before": "a", "after": "b", "description": "d"},
    })
    assert res.status_code == 200
    record = repo.find_latest(TRACE, COMPONENT, CATEGORY)
    assert record["source"] == "token_efficiency" and record["status"] == "verification_passed"
    assert record["proposal"]["after"] == "b"


def test_verification_crash_marks_error(client, service, monkeypatch):
    _propose(client)
    monkeypatch.setattr(service, "verify_autofix", lambda **kw: (_ for _ in ()).throw(RuntimeError("vibe not found")))
    res = client.post("/api/gitops/verify-fix", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "target_file": "src/claims.py"})
    assert res.status_code == 500
    record = repo.find_latest(TRACE, COMPONENT)
    assert record["status"] == "error" and record["events"][-1]["event"] == "verification_error"
    assert "vibe not found" in record["events"][-1]["detail"]


def test_bulk_apply_records_each_commit_and_the_shared_pr(client, service):
    _propose(client, component="a")
    _propose(client, component="b")
    res = client.post("/api/gitops/bulk-apply-fix", json={"fixes": [
        {"trace_id": TRACE, "failing_component": "a", "anomaly_category": CATEGORY, "verification_run_id": "r-a"},
        {"trace_id": TRACE, "failing_component": "b", "anomaly_category": CATEGORY, "verification_run_id": "r-b"},
    ]})
    assert res.status_code == 200
    a = repo.find_latest(TRACE, "a", CATEGORY)
    b = repo.find_latest(TRACE, "b", CATEGORY)
    assert a["status"] == "pr_open" and a["pr"]["number"] == 9
    assert b["status"] == "error" and "409 conflict" in b["events"][-1]["detail"]


def test_batch_propose_skips_agent_errors(client, monkeypatch):
    import app.services.autofix.batch_fix_service as batch

    monkeypatch.setattr(batch, "propose_fix_batch", lambda sb, target_repo=None: [
        {"trace_id": TRACE, "failing_component": "code_step", "anomaly_category": CATEGORY, "target_file": "x.py"},
        {"trace_id": TRACE, "failing_component": "Agent", "anomaly_category": CATEGORY, "target_agent_id": "00000000-0000-4000-8000-000000000001"},
    ])
    res = client.post("/api/gitops/batch-propose", json={"errors": [
        {"trace_id": TRACE, "failing_component": "code_step", "anomaly_category": CATEGORY},
    ]})
    assert res.status_code == 200, res.text
    proposals = res.json()["proposals"]
    assert proposals[0]["history_id"] and "history_id" not in proposals[1]
    assert [r["failing_component"] for r in repo.list_records()] == ["code_step"]


def test_unverified_patch_gets_its_own_status_and_apply_refusal_is_409(client, service):
    first = _propose(client)
    service.verify_passed, service.verify_level = False, "unverified_patch"
    _verify(client)
    record = repo.get_record(first["history_id"])
    assert record["status"] == "verification_unverified"
    assert record["verification"]["level"] == "unverified_patch" and record["verification"]["reproduced"] is False

    service.apply_refusal = "This patch was not reproduced by a test. Confirm you reviewed the diff to commit it."
    res = client.post("/api/gitops/apply-fix", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY,
        "verification_run_id": "20261119T101500-abcdef12"})
    assert res.status_code == 409 and "reviewed" in res.json()["detail"]
    assert repo.get_record(first["history_id"])["status"] == "verification_unverified"


def test_verify_rejects_agent_ids(client, service):
    res = client.post("/api/gitops/verify-fix", json={
        "trace_id": TRACE, "failing_component": "Agent", "target_file": "x.py", "target_agent_id": "00000000-0000-4000-8000-000000000001"})
    assert res.status_code == 400 and "Route A" in res.json()["detail"]


# ── Dismiss route ─────────────────────────────────────────────────────────────

def test_dismiss_route(client, service):
    assert client.post("/api/autofix/history/dismiss", json={
        "trace_id": TRACE, "failing_component": COMPONENT}).status_code == 404

    _propose(client)
    res = client.post("/api/autofix/history/dismiss", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY, "reason": "false positive"})
    assert res.status_code == 200
    assert res.json()["status"] == "dismissed" and res.json()["dismiss_reason"] == "false positive"

    _propose(client)  # reopens the dismissed record
    client.post("/api/gitops/apply-fix", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY, "verification_run_id": "r-1"})
    res = client.post("/api/autofix/history/dismiss", json={
        "trace_id": TRACE, "failing_component": COMPONENT, "anomaly_category": CATEGORY})
    assert res.status_code == 409  # a committed fix cannot be dismissed
    assert len(repo.list_records()) == 1


# ── Store rules ───────────────────────────────────────────────────────────────

def test_transitions_are_enforced():
    rec = repo.create_record(trace_id="t", failing_component="c", anomaly_category="X",
                             route="code", source="scan", actor="user 1")
    repo.transition(rec["id"], "committed", event="committed", actor="user 1")
    with pytest.raises(repo.InvalidTransitionError):
        repo.transition(rec["id"], "proposed", event="re_proposed", actor="user 1")
    with pytest.raises(repo.InvalidTransitionError):
        repo.transition(rec["id"], "nonsense", event="x", actor="user 1")


def test_pr_only_moves_committed_fixes_of_the_same_repo():
    for comp, repo_name in (("a", "https://github.com/acme/shop/tree/dev"), ("b", "other/repo")):
        fix_history.record_proposal(trace_id="t", failing_component=comp, anomaly_category="X", proposal={})
        fix_history.record_commit(trace_id="t", failing_component=comp, anomaly_category="X",
                                  result={"commit_sha": "s"}, repo_name=repo_name)
    fix_history.record_proposal(trace_id="t", failing_component="c", anomaly_category="X", proposal={})

    moved = fix_history.record_pr(repo_name="acme/shop", result={"pr_url": "u", "pr_number": 1})
    assert [r["failing_component"] for r in moved] == ["a"]
    statuses = {r["failing_component"]: r["status"] for r in repo.list_records()}
    assert statuses == {"a": "pr_open", "b": "committed", "c": "proposed"}


def test_record_error_never_creates_records():
    assert fix_history.record_error(trace_id="t", failing_component="c", step="apply", error="boom") is None
    assert repo.list_records() == []


def test_long_snippets_are_flagged_not_silently_cut():
    proposal = repo.make_proposal(before="x" * (repo.MAX_SNIPPET_CHARS + 5), after="y")
    assert proposal["truncated"] is True and len(proposal["before"]) == repo.MAX_SNIPPET_CHARS


# ── Migration from the v1 file ────────────────────────────────────────────────

def test_v1_file_is_archived_and_route_a_entries_rebuilt(isolated_stores):
    v1 = [
        {"id": "h-agent", "timestamp": "2026-10-29T05:55:19+00:00", "trace_id": TRACE, "source": "agent_instruction_eval",
         "failing_component": "CareIntakeAgent", "anomaly_category": "SCHEMA_OR_GROUNDING_DEFECT", "status": "verified",
         "verification_passed": True},
        {"id": "h-browser", "timestamp": "2026-10-01T00:00:00+00:00", "trace_id": TRACE, "source": "manual",
         "failing_component": COMPONENT, "anomaly_category": CATEGORY, "status": "verified", "verification_passed": True},
    ]
    repo._HISTORY_FILE.write_text(json.dumps(v1), encoding="utf-8")
    agent_fix_repository._save([{
        "id": "run-1", "history_entry_id": "h-agent", "status": "evaluated", "trace_id": TRACE,
        "agent_id": "00000000-0000-4000-8000-000000000009", "agent_name": "CareIntakeAgent", "failing_component": "CareIntakeAgent",
        "anomaly_category": "SCHEMA_OR_GROUNDING_DEFECT", "root_cause": "drops ids",
        "variants": [{}, {}, {}], "created_at": "2026-10-29T05:55:19+00:00",
        "evaluation": {"decision": {"decision": "KEEP_ORIGINAL", "reasons": ["No candidate passed every gate."]},
                       "finished_at": "2026-10-29T06:10:00+00:00", "duration_ms": 9000},
    }])

    records = repo.list_records()
    assert [r["id"] for r in records] == ["h-agent"]
    # v1 said "verified"; the run record shows no candidate beat the original.
    assert records[0]["status"] == "verification_failed" and records[0]["agent_fix_id"] == "run-1"
    assert records[0]["events"][-1]["event"] == "migrated"

    archive = json.loads((isolated_stores / "archive" / "autofix_history_v1.json").read_text(encoding="utf-8"))
    assert {e["id"]: e["migration"] for e in archive["entries"]} == {"h-agent": "kept", "h-browser": "archived"}
    assert json.loads(repo._HISTORY_FILE.read_text(encoding="utf-8"))["version"] == 2

    repo.list_records()  # loading again does not migrate or archive again
    assert len(list((isolated_stores / "archive").iterdir())) == 1


def test_unreadable_file_is_moved_aside_not_overwritten(isolated_stores):
    repo._HISTORY_FILE.write_text("{not json", encoding="utf-8")
    assert repo.list_records() == []
    moved = list((isolated_stores / "archive").glob("autofix_history.unreadable*.json"))
    assert len(moved) == 1 and moved[0].read_text(encoding="utf-8") == "{not json"

    repo.create_record(trace_id="t", failing_component="c", anomaly_category="X",
                       route="code", source="scan", actor="user 1")
    assert len(repo.list_records()) == 1
