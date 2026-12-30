"""
Which code Auto-Fix targets: stack frames first, names second, never a silent fallback file.
No Vibe, no network.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import app.core.config as config
import app.services.autofix.local_code_reader as reader
from app.services.autofix import fix_agent_service
from app.services.autofix.codestral_service import prerequisites_json
from app.services.autofix.local_code_reader import TargetNotFound, find_file, target_from_frames
from app.services.evaluation import trace_eval_service as TE

TAX_SRC = """\
def calculate_tax_and_shipping(order):
    return _compute_tax(order)


def _compute_tax(order):
    return order["total"] / order["rate"]


class Solver:
    def run(self, data):
        return data["answer"]
"""


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    (tmp_path / "src/shop").mkdir(parents=True)
    (tmp_path / "src/shop/tax.py").write_text(textwrap.dedent(TAX_SRC), encoding="utf-8")
    monkeypatch.setattr(reader, "LOCAL_REPO_PATH", str(tmp_path))
    monkeypatch.setattr(fix_agent_service, "LOCAL_REPO_PATH", str(tmp_path))
    monkeypatch.setattr(config, "MISTRAL_API_KEY", "")  # keep offline
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    return tmp_path


SITE_FRAME = {"file": "/app/.venv/lib/python3.12/site-packages/workflows/activity.py", "line": 9, "function": "_run"}


def _frame(function: str, path: str = "/app/src/shop/tax.py") -> dict:
    return {"file": path, "line": 1, "function": function}


def test_target_is_the_innermost_repo_frame(repo):
    file, meta = target_from_frames([SITE_FRAME, _frame("calculate_tax_and_shipping"), _frame("_compute_tax")])
    assert file == "src/shop/tax.py"
    assert meta["function_name"] == "_compute_tax" and meta["module_path"] == "shop.tax"


def test_method_frame_gets_its_class_name(repo):
    _, meta = target_from_frames([_frame("run")])
    assert meta["function_name"] == "Solver.run"


def test_frames_outside_the_repo_give_no_target(repo):
    assert target_from_frames([SITE_FRAME, _frame("run", "/usr/lib/python3/json/decoder.py")]) is None
    assert target_from_frames([]) is None


def test_ambiguous_frame_path_is_skipped(repo):
    (repo / "src/other").mkdir()
    (repo / "src/other/tax.py").write_text("def _compute_tax():\n    pass\n", encoding="utf-8")
    assert target_from_frames([_frame("_compute_tax", "/app/tax.py")]) is None  # two files end in tax.py


def test_find_file_does_not_fall_back_to_an_unrelated_file(repo):
    with pytest.raises(TargetNotFound):
        find_file(span_name="ecommerce_claims_workflow", repo_path=str(repo))


def test_target_not_found_is_a_validation_error():
    assert issubclass(TargetNotFound, ValueError)  # the route turns ValueError into a clear 400


def test_step_name_code_is_not_a_function_name():
    assert fix_agent_service._extract_step_name({"patch_proposal": {"field_to_modify": "code"}}) is None
    assert fix_agent_service._extract_step_name({"patch_proposal": {"field_to_modify": "build_row"}}) == "build_row"


def test_step_name_prefers_the_failing_handoff_step():
    steps = [{"step_name": "intake", "agent_name": "IntakeAgent", "status": "ok"},
             {"step_name": "generate_resolution", "agent_name": "ResolutionAgent", "status": "error"}]
    prereqs = {"agent_handoff_steps": steps}
    assert fix_agent_service._extract_step_name(prereqs) == "generate_resolution"            # the failed step
    assert fix_agent_service._extract_step_name(prereqs, "IntakeAgent") == "intake"           # the named component
    ok_only = {"agent_handoff_steps": [dict(steps[0]), {"step_name": "other", "status": "ok"}]}
    assert fix_agent_service._extract_step_name(ok_only) == "intake"                          # nothing failed: first step


def test_propose_fix_uses_the_stack_frame_target(repo, monkeypatch):
    import app.services.autofix.verification.replay as replay
    bundle = {"exception": {"type": "ZeroDivisionError", "message": "x",
                            "frames": [SITE_FRAME, _frame("calculate_tax_and_shipping"), _frame("_compute_tax")]}}
    monkeypatch.setattr(replay, "build_replay_bundle", lambda *a, **k: dict(bundle, target={}))
    monkeypatch.setattr(fix_agent_service, "diagnose_code_fix", lambda **k: {"root_cause": "div by zero"})
    proposal = fix_agent_service.propose_fix("trace-1", "calculate_tax_and_shipping", "SPAN_EXCEPTION_ERROR", [])
    assert proposal["target_file"] == "src/shop/tax.py"
    assert proposal["callable_metadata"]["function_name"] == "_compute_tax"
    assert proposal["target_resolved_by"] == "stack_frame"


def test_propose_fix_without_frames_resolves_by_name(repo, monkeypatch):
    import app.services.autofix.verification.replay as replay
    monkeypatch.setattr(replay, "build_replay_bundle", lambda *a, **k: {"exception": None, "target": {}})
    monkeypatch.setattr(fix_agent_service, "diagnose_code_fix", lambda **k: {"root_cause": "bad tax"})
    proposal = fix_agent_service.propose_fix("trace-1", "calculate_tax_and_shipping", "OTHER", [])
    assert proposal["callable_metadata"]["function_name"] == "calculate_tax_and_shipping"
    assert proposal["target_resolved_by"] == "name"


def test_propose_fix_stops_when_the_target_cannot_be_found(repo, monkeypatch):
    import app.services.autofix.verification.replay as replay
    monkeypatch.setattr(replay, "build_replay_bundle", lambda *a, **k: {"exception": None, "target": {}})
    with pytest.raises(TargetNotFound):
        fix_agent_service.propose_fix("trace-1", "some_unknown_workflow", "OTHER", [])


def test_custom_file_with_a_function_names_that_function(repo, monkeypatch):
    import app.services.autofix.verification.replay as replay
    monkeypatch.setattr(replay, "build_replay_bundle", lambda *a, **k: {"exception": None, "target": {}})
    monkeypatch.setattr(fix_agent_service, "diagnose_code_fix", lambda **k: {"root_cause": "bad tax"})
    proposal = fix_agent_service.propose_fix(
        "trace-1", "whatever", "OTHER", [], custom_file_path="src/shop/tax.py", custom_function="_compute_tax")
    assert proposal["callable_metadata"]["function_name"] == "_compute_tax"
    assert proposal["target_resolved_by"] == "manual"


def test_a_code_activity_is_not_routed_to_an_unrelated_agent(monkeypatch):
    monkeypatch.setattr(TE, "fetch_agent_config", lambda agent_id: {"id": agent_id})
    prereqs = {"discovered_agents": [{"id": "00000000-0000-4000-8000-0000000000b1", "name": "IntakeAgent"}]}
    workspace = [{"id": "00000000-0000-4000-8000-0000000000b2", "name": "tax"}]
    assert TE.resolve_target_agent_config("calculate_tax_and_shipping", prereqs, workspace) is None
    assert TE.resolve_target_agent_config("IntakeAgent", prereqs, workspace) == {"id": "00000000-0000-4000-8000-0000000000b1"}
    assert TE.resolve_target_agent_config("intake agent", prereqs, workspace) == {"id": "00000000-0000-4000-8000-0000000000b1"}


def test_prerequisites_keep_failure_details_inside_the_size_limit():
    prereqs = {"filler": "x" * 6000, "failure_details": [{"exception": "ZeroDivisionError at tax.py:6"}]}
    assert "ZeroDivisionError" in prerequisites_json(prereqs, 4000)
    assert len(prerequisites_json(prereqs, 4000)) <= 4000
