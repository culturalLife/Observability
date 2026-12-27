"""
End-to-end tests of the Auto-Fix pytest engine, without LLMs or network.

A sample target repository (tests/fixtures/autofix_target_repo) has three planted defects:
  assess_claim     crashes when the LLM wraps its JSON answer in prose      (crash)
  compute_payout   adds the deductible instead of subtracting it            (logic)
  fetch_documents  awaits independent fetches one after another           (latency)
A scripted stand-in for the Vibe CLI (tests/fixtures/fake_vibe.py) plays the test author and
the fixer, so each test controls exactly what the agents write.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

import app.core.config as config
from app.services.autofix.verification import runs as runs_module
from app.services.autofix.verification import static_checks
from app.services.autofix.verification.engine import VerifyRequest, prune_test_functions, run_verification

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_REPO = FIXTURES / "autofix_target_repo"
FAKE_VIBE = FIXTURES / "fake_vibe.py"
TARGET = "src/claims/activities.py"

CRASH_BUNDLE = {
    "schema": "autofix-replay/1",
    "trace_id": "c0ffee00c0ffee00c0ffee00c0ffee00",
    "failing_span": {"name": "agent_claims_assess_claim", "inputs": {"claim": {"claim_id": "C-1", "amount": 120}}},
    "exception": {
        "type": "json.decoder.JSONDecodeError",
        "message": "Expecting value: line 1 column 1 (char 0)",
        "stacktrace": "",
        "frames": [{"file": TARGET, "line": 15, "function": "assess_claim"}],
    },
    "llm_calls": [{"output_text": 'Sure! Here is the decision: {"decision": "approve"}'}],
    "tool_calls": [],
    "timing": {},
    "notes": [],
}
LOGIC_BUNDLE = {"schema": "autofix-replay/1", "trace_id": "logic000", "failing_span": {"name": "payout"},
                "exception": None, "llm_calls": [], "tool_calls": [], "timing": {}, "notes": []}
LATENCY_BUNDLE = {"schema": "autofix-replay/1", "trace_id": "slow0000", "failing_span": {"name": "fetch"},
                  "exception": None, "llm_calls": [], "tool_calls": [],
                  "timing": {"latency_type": "SEQUENTIAL_IO_WATERFALL"}, "notes": []}

CRASH_TEST = '''import pytest
from claims.activities import assess_claim


@pytest.mark.autofix_repro
def test_prose_wrapped_json_does_not_crash(load_replay, recorded_llm):
    client = recorded_llm(load_replay("{fixture}"))
    result = assess_claim({"claim_id": "C-1", "amount": 120}, client)
    assert result["decision"] == "approve"


@pytest.mark.autofix_context
def test_plain_json_decision(recorded_llm):
    client = recorded_llm(['{"decision": "deny"}'])
    assert assess_claim({"claim_id": "C-2", "amount": 10}, client)["decision"] == "deny"
'''
CRASH_TEST_WRONG_INPUT = CRASH_TEST.replace('{"claim_id": "C-1", "amount": 120}', '{"claim_id": "C-1"}')
CRASH_FIX = {"op": "replace", "path": TARGET, "old": "    decision = json.loads(raw)\n",
             "new": ('    start, end = raw.find("{"), raw.rfind("}")\n'
                     '    decision = json.loads(raw[start:end + 1]) if start != -1 and end > start else {}\n')}

LOGIC_TEST = '''import pytest
from claims.activities import compute_payout


@pytest.mark.autofix_repro
def test_deductible_is_subtracted():
    assert compute_payout(100, 30) == 70


@pytest.mark.autofix_context
def test_zero_deductible():
    assert compute_payout(40, 0) == 40
'''
LOGIC_FIX = {"op": "replace", "path": TARGET, "old": "    return amount + deductible",
             "new": "    return max(amount - deductible, 0)"}

LATENCY_TEST = '''import asyncio

import pytest
from claims.activities import fetch_documents


@pytest.mark.autofix_repro
def test_documents_are_fetched_concurrently(concurrency_probe):
    probe = concurrency_probe(delay=0.05)
    fetch = probe.async_fn(result=lambda doc_id: {"id": doc_id})
    docs = asyncio.run(fetch_documents(["a", "b", "c"], fetch))
    assert [d["id"] for d in docs] == ["a", "b", "c"]
    assert probe.max_in_flight > 1


@pytest.mark.autofix_context
def test_no_documents(concurrency_probe):
    probe = concurrency_probe(delay=0.01)
    assert asyncio.run(fetch_documents([], probe.async_fn())) == []
'''
LATENCY_FIX = {"op": "replace", "path": TARGET,
               "old": ("    results = []\n    for doc_id in doc_ids:\n"
                       "        results.append(await fetch(doc_id))\n    return results\n"),
               "new": "    return list(await asyncio.gather(*(fetch(doc_id) for doc_id in doc_ids)))\n"}


def _write(path: str, content: str) -> dict:
    return {"op": "write", "path": path, "content": content}


@pytest.fixture
def engine_env(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE_REPO, repo)
    monkeypatch.setattr(config, "AUTOFIX_VIBE_BIN", str(FAKE_VIBE))
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)
    monkeypatch.setattr(config, "AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(config, "AUTOFIX_LLM_SUMMARY", False)
    monkeypatch.setattr(config, "AUTOFIX_MAX_TEST_ROUNDS", 2)
    monkeypatch.setattr(config, "AUTOFIX_MAX_FIX_ATTEMPTS", 2)
    monkeypatch.setattr(config, "AUTOFIX_VIBE_TIMEOUT_S", 60)
    monkeypatch.setattr(config, "AUTOFIX_CHECK_REMOTE_BASE", False)
    monkeypatch.setattr(static_checks, "_ruff_command", lambda: None)
    script = tmp_path / "script.json"
    prompts = tmp_path / "prompts.jsonl"
    monkeypatch.setenv("FAKE_VIBE_SCRIPT", str(script))
    monkeypatch.setenv("FAKE_VIBE_LOG", str(prompts))

    def run(function: str, bundle: dict, author: list, fixer: list, category: str = "EXECUTION_DEFECT"):
        script.write_text(json.dumps({"test_author": author, "fixer": fixer}), encoding="utf-8")
        before = (repo / TARGET).read_text(encoding="utf-8")
        result = run_verification(VerifyRequest(
            target_file=TARGET, failing_component=function, trace_id=bundle.get("trace_id", ""),
            root_cause="planted defect", actionable_fix="fix it", anomaly_category=category,
            callable_metadata={"function_name": function, "module_path": "claims.activities"},
            custom_repo_path=str(repo), replay_bundle=bundle,
        ))
        assert (repo / TARGET).read_text(encoding="utf-8") == before, "verification must not touch the real repo"
        logged = [json.loads(line) for line in prompts.read_text(encoding="utf-8").splitlines()] if prompts.exists() else []
        return result, logged

    return run


def _gate(result: dict, name: str) -> dict:
    return next(g for g in result["gates"] if g["gate"] == name)


def test_crash_is_reproduced_then_fixed_and_stored(engine_env):
    result, _ = engine_env("assess_claim", CRASH_BUNDLE, [[_write("{test_file}", CRASH_TEST)]], [[CRASH_FIX]])
    assert result["verification_level"] == "reproduced_and_fixed", result["gates"]
    assert result["overall_passed"] and result["patch_ready"]
    assert result["calibration"]["kind"] == "crash"
    roles = {t["role"]: t for t in result["tests"]}
    assert roles["repro"]["before"].startswith("failed (JSONDecodeError")
    assert roles["repro"]["after"] == "passed" and roles["context"]["after"] == "passed"
    assert _gate(result, "regression")["passed"] and not _gate(result, "regression")["skipped"]

    run = runs_module.load_run(result["run_id"])
    assert run["verification_level"] == "reproduced_and_fixed"
    files = set(run["files"])
    assert TARGET in files and result["test_file"] in files and "tests/autofix/conftest.py" in files
    assert any(f.startswith("tests/autofix/fixtures/") for f in files)
    patched = runs_module.read_repo_file(result["run_id"], TARGET)
    assert "raw.find" in patched


def test_wrong_failure_reason_is_fed_back_to_the_author(engine_env):
    result, prompts = engine_env(
        "assess_claim", CRASH_BUNDLE,
        [[_write("{test_file}", CRASH_TEST_WRONG_INPUT)], [_write("{test_file}", CRASH_TEST)]],
        [[CRASH_FIX]],
    )
    assert result["verification_level"] == "reproduced_and_fixed"
    author_prompts = [p["prompt"] for p in prompts if p["role"] == "test_author"]
    assert len(author_prompts) == 2
    assert "Expected the trace's JSONDecodeError" in author_prompts[1]


def test_logic_defect(engine_env):
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]], [[LOGIC_FIX]])
    assert result["verification_level"] == "reproduced_and_fixed", result["gates"]
    assert result["calibration"]["kind"] == "logic"
    assert result["warnings"] == [] and result["verification_label"] == "Reproduced and fixed"


def test_latency_defect(engine_env):
    result, _ = engine_env("fetch_documents", LATENCY_BUNDLE, [[_write("{test_file}", LATENCY_TEST)]],
                           [[LATENCY_FIX]], category="LATENCY_SLA_BREACH")
    assert result["verification_level"] == "reproduced_and_fixed", result["gates"]
    assert result["calibration"]["kind"] == "latency"


def test_not_reproduced_still_patched_but_flagged(engine_env):
    passing_repro = LOGIC_TEST.replace("assert compute_payout(100, 30) == 70", "assert compute_payout(0, 0) == 0")
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", passing_repro)]], [[LOGIC_FIX]])
    assert result["verification_level"] == "unverified_patch"
    assert not result["overall_passed"] and result["patch_ready"] and result["needs_review"]
    # The non-reproducing test is dropped from the saved file; the context test stays.
    assert "test_deductible_is_subtracted" not in result["test_code"]
    assert "test_zero_deductible" in result["test_code"]


def test_scope_gate_rejects_extra_files(engine_env):
    sneaky = [LOGIC_FIX, _write("src/claims/helper.py", "X = 1\n")]
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]], [sneaky])
    assert result["verification_level"] == "failed"
    assert not _gate(result, "scope")["passed"]
    assert "helper.py" in _gate(result, "scope")["detail"]


def test_signature_gate_rejects_new_parameter(engine_env):
    sig = {"op": "replace", "path": TARGET,
           "old": "def compute_payout(amount: float, deductible: float) -> float:",
           "new": "def compute_payout(amount: float, deductible: float, clamp: bool = True) -> float:"}
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]], [[LOGIC_FIX, sig]])
    assert result["verification_level"] == "failed"
    assert not _gate(result, "signature")["passed"]


def test_regression_gate_catches_broken_existing_test(engine_env):
    breaking = {"op": "replace", "path": TARGET, "old": "    return amount + deductible",
                "new": "    return int(max(amount - deductible, 0))"}
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]], [[breaking]])
    assert result["verification_level"] == "failed"
    reg = _gate(result, "regression")
    assert not reg["passed"] and "test_payout_without_deductible" in reg["detail"]


def test_fixer_timeout_is_killed(engine_env, monkeypatch):
    monkeypatch.setattr(config, "AUTOFIX_VIBE_TIMEOUT_S", 3)
    monkeypatch.setattr(config, "AUTOFIX_MAX_FIX_ATTEMPTS", 1)
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]],
                           [[{"op": "sleep", "seconds": 60}, LOGIC_FIX]])
    assert result["verification_level"] == "failed"
    assert "timed out" in _gate(result, "changed")["detail"]
    assert result["duration_ms"] < 55_000


def test_report_files_written_by_the_repos_own_tests_do_not_fail_the_scope_gate(engine_env, tmp_path):
    (tmp_path / "repo/tests/test_writes_report.py").write_text(
        "from pathlib import Path\n\n\ndef test_report():\n    Path('report.json').write_text('{}')\n", encoding="utf-8")
    result, _ = engine_env("compute_payout", LOGIC_BUNDLE, [[_write("{test_file}", LOGIC_TEST)]], [[LOGIC_FIX]])
    assert result["verification_level"] == "reproduced_and_fixed", result["gates"]
    assert _gate(result, "scope")["passed"]


def test_unknown_target_function_stops_the_run_before_any_agent_runs(engine_env):
    result, prompts = engine_env("no_such_function", LOGIC_BUNDLE, [], [])
    assert result["verification_level"] == "failed"
    assert "not defined" in result["error"] and not prompts


def test_prune_test_functions_removes_decorated_tests():
    src = "import pytest\n\n\n@pytest.mark.autofix_repro\ndef test_a():\n    assert 1\n\n\ndef test_b():\n    assert 2\n"
    out = prune_test_functions(src, {"test_a"})
    assert "test_a" not in out and "autofix_repro" not in out and "def test_b" in out


def test_remote_base_mismatch_stops_before_vibe_runs(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE_REPO, repo)
    monkeypatch.setattr(config, "AUTOFIX_VIBE_BIN", str(FAKE_VIBE))
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)
    monkeypatch.setattr(config, "AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(config, "AUTOFIX_CHECK_REMOTE_BASE", True)
    prompts = tmp_path / "prompts.jsonl"
    monkeypatch.setenv("FAKE_VIBE_LOG", str(prompts))

    monkeypatch.setattr(
        "app.services.autofix.apply_service.check_remote_base_match",
        lambda repo_name, rel, code: {"status": "mismatch", "detail": f"{rel} differs from dev"},
    )
    result = run_verification(VerifyRequest(
        target_file=TARGET, failing_component="compute_payout", trace_id="t1",
        target_repo="acme/shop", custom_repo_path=str(repo), replay_bundle=LOGIC_BUNDLE,
    ))
    assert result["verification_level"] == "failed"
    assert "differs from dev" in result["error"]
    assert result["checks"][0]["check"] == "remote_base"
    assert not prompts.exists()


def test_multi_function_allowlist_in_one_file(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE_REPO, repo)
    monkeypatch.setattr(config, "AUTOFIX_VIBE_BIN", str(FAKE_VIBE))
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)
    monkeypatch.setattr(config, "AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(config, "AUTOFIX_LLM_SUMMARY", False)
    monkeypatch.setattr(config, "AUTOFIX_MAX_TEST_ROUNDS", 1)
    monkeypatch.setattr(config, "AUTOFIX_MAX_FIX_ATTEMPTS", 1)
    monkeypatch.setattr(config, "AUTOFIX_CHECK_REMOTE_BASE", False)
    monkeypatch.setattr(static_checks, "_ruff_command", lambda: None)

    script = tmp_path / "script.json"
    prompts = tmp_path / "prompts.jsonl"
    monkeypatch.setenv("FAKE_VIBE_SCRIPT", str(script))
    monkeypatch.setenv("FAKE_VIBE_LOG", str(prompts))
    helper_edit = {"op": "replace", "path": TARGET, "old": "    decision = json.loads(raw)\n",
                   "new": "    decision = json.loads(raw.strip())\n"}
    script.write_text(json.dumps({"test_author": [[_write("{test_file}", LOGIC_TEST)]], "fixer": [[LOGIC_FIX, helper_edit]]}),
                      encoding="utf-8")

    # Without allow_multi_target, editing assess_claim fails rest_of_file.
    denied = run_verification(VerifyRequest(
        target_file=TARGET, failing_component="compute_payout", trace_id="logic001",
        callable_metadata={"function_name": "compute_payout", "module_path": "claims.activities"},
        custom_repo_path=str(repo), replay_bundle=LOGIC_BUNDLE,
    ))
    assert denied["verification_level"] == "failed"
    assert not _gate(denied, "rest_of_file")["passed"]

    # With allow_multi_target and both functions allowlisted, verification passes.
    allowed = run_verification(VerifyRequest(
        target_file=TARGET, failing_component="compute_payout", trace_id="logic002",
        callable_metadata={"function_name": "compute_payout", "module_path": "claims.activities"},
        allow_multi_target=True,
        allowed_targets=[
            {"file": TARGET, "function": "compute_payout"},
            {"file": TARGET, "function": "assess_claim"},
        ],
        custom_repo_path=str(repo), replay_bundle=LOGIC_BUNDLE,
    ))
    assert allowed["verification_level"] == "reproduced_and_fixed", allowed["gates"]
    assert _gate(allowed, "rest_of_file")["passed"]


def test_multi_file_allowlist_permits_listed_file_and_blocks_other(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE_REPO, repo)
    extra = "src/claims/helper.py"
    (repo / extra).write_text("def clamp(value: float) -> float:\n    return value\n", encoding="utf-8")

    monkeypatch.setattr(config, "AUTOFIX_VIBE_BIN", str(FAKE_VIBE))
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)
    monkeypatch.setattr(config, "AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(config, "AUTOFIX_LLM_SUMMARY", False)
    monkeypatch.setattr(config, "AUTOFIX_MAX_TEST_ROUNDS", 1)
    monkeypatch.setattr(config, "AUTOFIX_MAX_FIX_ATTEMPTS", 1)
    monkeypatch.setattr(config, "AUTOFIX_CHECK_REMOTE_BASE", False)
    monkeypatch.setattr(static_checks, "_ruff_command", lambda: None)

    script = tmp_path / "script.json"
    monkeypatch.setenv("FAKE_VIBE_SCRIPT", str(script))
    monkeypatch.setenv("FAKE_VIBE_LOG", str(tmp_path / "prompts.jsonl"))
    extra_fix = {"op": "replace", "path": extra, "old": "    return value", "new": "    return max(value, 0.0)"}
    script.write_text(json.dumps({"test_author": [[_write("{test_file}", LOGIC_TEST)]], "fixer": [[LOGIC_FIX, extra_fix]]}),
                      encoding="utf-8")

    ok = run_verification(VerifyRequest(
        target_file=TARGET, failing_component="compute_payout", trace_id="mf0001",
        callable_metadata={"function_name": "compute_payout", "module_path": "claims.activities"},
        allow_multi_target=True,
        allowed_targets=[{"file": TARGET, "function": "compute_payout"}, {"file": extra, "function": "clamp"}],
        custom_repo_path=str(repo), replay_bundle=LOGIC_BUNDLE,
    ))
    assert ok["verification_level"] == "reproduced_and_fixed", ok["gates"]
    stored = runs_module.load_run(ok["run_id"])
    assert extra in stored["files"] and TARGET in stored["files"]
    assert set(stored["base_sha256s"]) == {TARGET, extra}

    # Editing an unapproved third file still fails scope.
    rogue = _write("src/claims/rogue.py", "X = 1\n")
    script.write_text(json.dumps({"test_author": [[_write("{test_file}", LOGIC_TEST)]], "fixer": [[LOGIC_FIX, rogue]]}),
                      encoding="utf-8")
    bad = run_verification(VerifyRequest(
        target_file=TARGET, failing_component="compute_payout", trace_id="mf0002",
        callable_metadata={"function_name": "compute_payout", "module_path": "claims.activities"},
        allow_multi_target=True,
        allowed_targets=[{"file": TARGET, "function": "compute_payout"}, {"file": extra, "function": "clamp"}],
        custom_repo_path=str(repo), replay_bundle=LOGIC_BUNDLE,
    ))
    assert bad["verification_level"] == "failed"
    assert not _gate(bad, "scope")["passed"]


def test_type_regressions_differential():
    existing = [{"tool": "mypy", "code": "arg-type", "message": "old error", "line": 10}]
    added = [{"tool": "mypy", "code": "return-value", "message": "bad return", "line": 20}]

    assert static_checks.type_regressions(None, added)["skipped"] is True
    same = static_checks.type_regressions(existing, [{"tool": "mypy", "code": "arg-type", "message": "old error", "line": 14}])
    assert same["passed"] is True and same["new"] == []

    blocked = static_checks.type_regressions(existing, existing + added, blocking=True)
    assert blocked["passed"] is False and len(blocked["blocking"]) == 1

    warn_only = static_checks.type_regressions(existing, existing + added, blocking=False)
    assert warn_only["passed"] is True and len(warn_only["new"]) == 1
