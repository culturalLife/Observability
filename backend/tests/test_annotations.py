"""
Reviewer annotations on judge verdicts and fix cards.

Nothing here calls Mistral: the judge lookup, the judge call and the trace rebuild are replaced
with fakes, and the stores live in a temporary folder.
"""

from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from app.core.exceptions import JudgeNotFoundError
from app.main import app
from app.repositories import annotations_repository as annotations_repo
from app.repositories import autofix_history_repository as history_repo
from app.services.evaluation import annotation_service, judge_input, judge_service, trace_eval_service

EXEC = "claim-42"
RAW_TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
JUDGE_ID = "judge-goal"
COMPONENT = "process_claim"
CATEGORY = "GOAL_FAILED"
JUDGE_INPUT = "WORKFLOW_OBJECTIVE:\nApprove claim 42\n\nFINAL_RESULT:\nrejected"

JUDGE = {
    "id": JUDGE_ID,
    "name": "Workflow Goal Attainment",
    "model_name": "mistral-medium-latest",
    "instructions": "Decide whether the workflow reached its goal.",
    "output": {"type": "CLASSIFICATION", "options": [{"value": "GOAL_ACHIEVED"}, {"value": "GOAL_FAILED"}]},
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(annotations_repo, "_STORE_FILE", tmp_path / "annotations.json")
    monkeypatch.setattr(annotations_repo, "_ARCHIVE_DIR", tmp_path / "archive")
    monkeypatch.setattr(history_repo, "_HISTORY_FILE", tmp_path / "autofix_history.json")
    monkeypatch.setattr(history_repo, "_ARCHIVE_DIR", tmp_path / "archive")
    judge_input.clear()
    yield
    judge_input.clear()


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def rebuilds(monkeypatch):
    """Counts trace rebuilds; returns None (trace gone) unless a test sets `result`."""
    calls: Dict[str, Any] = {"count": 0, "result": None}

    def fake(trace_id: str) -> Optional[Dict[str, Any]]:
        calls["count"] += 1
        calls["trace_id"] = trace_id
        return calls["result"]

    monkeypatch.setattr(trace_eval_service, "build_judge_input_for_trace", fake)
    return calls


@pytest.fixture
def judge(monkeypatch):
    """A fake judge: records the payload of each call and answers `answer`."""
    state: Dict[str, Any] = {"payloads": [], "answer": "GOAL_ACHIEVED", "exists": True}

    def detail(judge_id: str) -> Dict[str, Any]:
        if not state["exists"]:
            raise JudgeNotFoundError(judge_id)
        return {"status": "ok", "judge": JUDGE}

    def run(j: Dict[str, Any], payload: str, model: Optional[str] = None) -> Dict[str, Any]:
        state["payloads"].append(payload)
        return {"verdict": state["answer"], "analysis": "The claim was approved on retry."}

    monkeypatch.setattr(judge_service, "get_judge_detail", detail)
    monkeypatch.setattr(judge_service, "run_judge_on_payload", run)
    return state


def _rate_verdict(client, rating="disagree", verdict="GOAL_FAILED", **extra):
    body = {
        "target_type": "judge_verdict",
        "target_id": EXEC,
        "sub_id": JUDGE_ID,
        "rating": rating,
        "verdict": {"judge_name": JUDGE["name"], "verdict": verdict, "analysis": "Final result is rejected.",
                    "trace_id": RAW_TRACE},
        **extra,
    }
    res = client.put("/api/annotations", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _rate_card(client, rating="disagree", comment="Retrying hides the bug; validate the claim id first."):
    res = client.put("/api/annotations", json={
        "target_type": "fix_card",
        "target_id": EXEC,
        "rating": rating,
        "comment": comment,
        "card": {"failing_component": COMPONENT, "anomaly_category": CATEGORY, "diagnosis": "Goal failed"},
    })
    assert res.status_code == 200, res.text
    return res.json()


# ── Saving ─────────────────────────────────────────────────────────────────────

def test_saving_a_verdict_keeps_a_copy_of_the_verdict_and_the_judge_input(client, rebuilds):
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)

    ann = _rate_verdict(client, comment="The claim was approved on the second try.", corrected_verdict="GOAL_ACHIEVED")

    assert ann["author"] == "user 1"
    assert ann["rating"] == "disagree" and ann["corrected_verdict"] == "GOAL_ACHIEVED"
    snap = ann["snapshot"]
    assert snap["verdict"] == "GOAL_FAILED" and snap["judge_name"] == JUDGE["name"]
    assert snap["input"] == JUDGE_INPUT and snap["input_source"] == "scan" and snap["trace_id"] == RAW_TRACE
    assert rebuilds["count"] == 0


def test_one_annotation_per_target_and_agree_drops_the_corrected_verdict(client, rebuilds):
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    first = _rate_verdict(client, corrected_verdict="GOAL_ACHIEVED")
    second = _rate_verdict(client, rating="agree", corrected_verdict="GOAL_ACHIEVED")

    assert second["id"] == first["id"]
    assert second["rating"] == "agree" and second["corrected_verdict"] is None
    assert len(annotations_repo.list_annotations()) == 1


def test_a_newer_verdict_replaces_the_copy_and_clears_the_old_rerun(client, rebuilds, judge):
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    ann = _rate_verdict(client, comment="Approved on retry.")
    assert client.post(f"/api/annotations/{ann['id']}/recheck").status_code == 200

    same = _rate_verdict(client, comment="Approved on retry, see span 3.")
    assert same["snapshot"]["captured_at"] == ann["snapshot"]["captured_at"]
    assert same["recheck"] is not None  # same verdict: the re-run still answers it

    newer = _rate_verdict(client, verdict="LOOP_THRASH_DETECTED")
    assert newer["snapshot"]["verdict"] == "LOOP_THRASH_DETECTED"
    assert newer["recheck"] is None


def test_without_the_scan_copy_the_input_is_rebuilt_from_the_raw_trace(client, rebuilds):
    rebuilds["result"] = {"execution_id": EXEC, "trace_id": RAW_TRACE, "payload": JUDGE_INPUT}

    ann = _rate_verdict(client)

    assert rebuilds["trace_id"] == RAW_TRACE
    assert ann["snapshot"]["input"] == JUDGE_INPUT and ann["snapshot"]["input_source"] == "rebuilt"


def test_saving_still_works_when_the_input_cannot_be_found(client, rebuilds):
    ann = _rate_verdict(client)
    assert ann["snapshot"]["input"] is None and ann["snapshot"]["input_source"] is None


def test_request_validation(client):
    no_judge = {"target_type": "judge_verdict", "target_id": EXEC, "rating": "agree"}
    assert client.put("/api/annotations", json=no_judge).status_code == 422
    no_card = {"target_type": "fix_card", "target_id": EXEC, "rating": "agree"}
    assert client.put("/api/annotations", json=no_card).status_code == 422
    bad_rating = {"target_type": "judge_verdict", "target_id": EXEC, "sub_id": JUDGE_ID, "rating": "maybe"}
    assert client.put("/api/annotations", json=bad_rating).status_code == 422
    first_without_verdict = {"target_type": "judge_verdict", "target_id": EXEC, "sub_id": JUDGE_ID, "rating": "agree"}
    assert client.put("/api/annotations", json=first_without_verdict).status_code == 400


def test_list_filters_and_delete(client, rebuilds):
    verdict = _rate_verdict(client)
    card = _rate_card(client)
    assert card["sub_id"] == f"{COMPONENT}|{CATEGORY}"

    listed = client.get("/api/annotations", params={"target_type": "fix_card"}).json()
    assert [a["id"] for a in listed] == [card["id"]]
    assert len(client.get("/api/annotations", params={"target_id": EXEC}).json()) == 2

    assert client.delete(f"/api/annotations/{verdict['id']}").status_code == 200
    assert client.delete(f"/api/annotations/{verdict['id']}").status_code == 404


def test_an_unreadable_store_is_moved_aside(tmp_path):
    (tmp_path / "annotations.json").write_text("{not json", encoding="utf-8")
    assert annotations_repo.list_annotations() == []
    assert list((tmp_path / "archive").glob("annotations.unreadable.*.json"))


# ── Re-running the judge with the note ─────────────────────────────────────────

def test_rerun_sends_the_saved_input_and_the_note_to_the_same_judge(client, rebuilds, judge):
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    ann = _rate_verdict(client, comment="Approved on the second try.", corrected_verdict="GOAL_ACHIEVED")
    judge_input.clear()  # the saved copy is used, not the cache

    res = client.post(f"/api/annotations/{ann['id']}/recheck")

    assert res.status_code == 200, res.text
    [payload] = judge["payloads"]
    assert payload.startswith(JUDGE_INPUT)
    assert "REVIEWER_NOTE" in payload and "Approved on the second try." in payload
    assert "Earlier verdict: GOAL_FAILED" in payload
    # The reviewer's answer is withheld so the judge takes a second look instead of echoing it.
    assert "GOAL_ACHIEVED" not in payload
    rerun = res.json()["recheck"]
    assert rerun["verdict"] == "GOAL_ACHIEVED" and rerun["with_note"] is True and rerun["changed"] is True
    assert rerun["model"] == "mistral-medium-latest" and rerun["ran_by"] == "user 1"
    # Neither the judge's verdict nor the reviewer's is replaced.
    assert res.json()["snapshot"]["verdict"] == "GOAL_FAILED"
    assert res.json()["corrected_verdict"] == "GOAL_ACHIEVED"
    assert rebuilds["count"] == 0


def test_rerun_uses_the_scorer_version_that_gave_the_verdict(client, rebuilds, judge, monkeypatch):
    from app.integrations.mistral import judges as judges_int

    pinned: List[Any] = []
    used: List[Dict[str, Any]] = []

    def fetch(judge_id: str, version: Optional[int] = None) -> Dict[str, Any]:
        pinned.append((judge_id, version))
        return {**JUDGE, "instructions": "Version 1 instructions.", "version": version}

    def run(j: Dict[str, Any], payload: str, model: Optional[str] = None) -> Dict[str, Any]:
        used.append(j)
        return {"verdict": "GOAL_FAILED", "analysis": "Still rejected."}

    monkeypatch.setattr(judges_int, "fetch_judge", fetch)
    monkeypatch.setattr(judge_service, "run_judge_on_payload", run)
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    res = client.put("/api/annotations", json={
        "target_type": "judge_verdict", "target_id": EXEC, "sub_id": JUDGE_ID, "rating": "agree",
        "verdict": {"judge_name": JUDGE["name"], "verdict": "GOAL_FAILED", "trace_id": RAW_TRACE, "judge_version": 1},
    })
    assert res.status_code == 200, res.text
    assert res.json()["snapshot"]["judge_version"] == 1

    rerun = client.post(f"/api/annotations/{res.json()['id']}/recheck").json()["recheck"]

    assert pinned == [(JUDGE_ID, 1)]
    assert used[0]["instructions"] == "Version 1 instructions."
    assert rerun["judge_version"] == 1


def test_rerun_after_agree_has_no_note(client, rebuilds, judge):
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    ann = _rate_verdict(client, rating="agree")
    judge["answer"] = "GOAL_FAILED"

    rerun = client.post(f"/api/annotations/{ann['id']}/recheck").json()["recheck"]

    assert judge["payloads"] == [JUDGE_INPUT]
    assert rerun["with_note"] is False and rerun["changed"] is False


def test_rerun_rebuilds_a_cut_input_from_the_trace(client, rebuilds, judge, monkeypatch):
    monkeypatch.setattr(annotation_service, "MAX_INPUT_CHARS", 10)
    judge_input.remember(EXEC, RAW_TRACE, JUDGE_INPUT)
    ann = _rate_verdict(client, comment="note")
    assert ann["snapshot"]["input_truncated"] is True
    judge_input.clear()
    rebuilds["result"] = {"execution_id": EXEC, "trace_id": RAW_TRACE, "payload": JUDGE_INPUT}

    rerun = client.post(f"/api/annotations/{ann['id']}/recheck").json()["recheck"]

    assert judge["payloads"][0].startswith(JUDGE_INPUT)
    assert rerun["input_source"] == "rebuilt"


def test_rerun_errors(client, rebuilds, judge):
    assert client.post("/api/annotations/missing/recheck").status_code == 404

    card = _rate_card(client)
    assert client.post(f"/api/annotations/{card['id']}/recheck").status_code == 400

    no_input = _rate_verdict(client)  # nothing cached, rebuild returns None
    assert client.post(f"/api/annotations/{no_input['id']}/recheck").status_code == 409

    judge["exists"] = False
    assert client.post(f"/api/annotations/{no_input['id']}/recheck").status_code == 404
    assert judge["payloads"] == []


# ── Annotations reach fix proposals ────────────────────────────────────────────

def _findings() -> List[Dict[str, Any]]:
    return [
        {"judge_id": JUDGE_ID, "judge_name": JUDGE["name"], "verdict": "GOAL_FAILED", "analysis": "rejected"},
        {"judge_id": "judge-tools", "judge_name": "Tool Selection", "verdict": "CORRECT_CALL"},
    ]


def test_with_human_review_attaches_verdict_reviews_and_puts_the_fix_note_first(client, rebuilds):
    _rate_verdict(client, comment="Approved on retry.", corrected_verdict="GOAL_ACHIEVED")
    _rate_card(client)

    findings, used_note = annotation_service.with_human_review(_findings(), EXEC, COMPONENT, CATEGORY)

    assert used_note is True
    assert findings[0]["judge_id"] == annotation_service.REVIEWER_ENTRY_ID
    assert "validate the claim id first" in findings[0]["analysis"]
    assert findings[0]["verdict"].startswith("N/A")  # scored as not applicable, never as a failing judge
    assert findings[1]["human_review"] == {
        "rating": "disagree", "corrected_verdict": "GOAL_ACHIEVED", "comment": "Approved on retry.", "author": "user 1",
    }
    assert "human_review" not in findings[2]

    # Sending the enriched findings back does not stack a second note.
    again, _ = annotation_service.with_human_review(findings, EXEC, COMPONENT, CATEGORY)
    assert sum(1 for f in again if f["judge_id"] == annotation_service.REVIEWER_ENTRY_ID) == 1


def test_a_plain_agree_on_a_fix_adds_no_note(client):
    _rate_card(client, rating="agree", comment=None)
    findings, used_note = annotation_service.with_human_review(_findings(), EXEC, COMPONENT, CATEGORY)
    assert used_note is False and findings == _findings()


def test_the_note_on_one_fix_does_not_reach_another_fix(client):
    _rate_card(client)
    findings, used_note = annotation_service.with_human_review(_findings(), EXEC, COMPONENT, "TOOL_SELECTION_DEFECT")
    assert used_note is False and findings == _findings()


def test_propose_route_sends_the_note_to_the_fix_agents_and_logs_it(client, monkeypatch):
    seen: Dict[str, Any] = {}

    class Service:
        default_repo = "acme/shop"

        def propose_autofix(self, **kw: Any) -> Dict[str, Any]:
            seen.update(kw)
            return {"trace_id": kw["trace_id"], "failing_component": kw["failing_component"],
                    "target_file": "src/claims.py", "code_fix": {"before": "a", "after": "b"}}

    monkeypatch.setattr("app.api.v1.routes.gitops.get_gitops_service", lambda: Service())
    _rate_card(client)

    res = client.post("/api/gitops/propose-fix", json={
        "trace_id": EXEC, "failing_component": COMPONENT, "anomaly_category": CATEGORY, "eval_summary": _findings(),
    })

    assert res.status_code == 200, res.text
    assert seen["eval_summary"][0]["judge_id"] == annotation_service.REVIEWER_ENTRY_ID
    record = history_repo.get_record(res.json()["history_id"])
    assert record["events"][0]["detail"] == "Proposed with the reviewer's note on this fix."


# ── Scan input cache ───────────────────────────────────────────────────────────

def test_the_scan_input_cache_keeps_the_newest_entries(monkeypatch):
    monkeypatch.setattr(judge_input, "MAX_ENTRIES", 2)
    for i in range(3):
        judge_input.remember(f"exec-{i}", None, f"input {i}")
    assert judge_input.recall("exec-0") is None
    assert judge_input.recall("exec-2")["text"] == "input 2"
