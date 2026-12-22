"""
Accept/reject rules of the pytest verification engine, one small test per confirmed issue
(see docs/autofix-accuracy-audit.md). No Vibe, no network.
"""

from __future__ import annotations

import os
import sys
import textwrap
from pathlib import Path

import pytest

import app.core.config as config
from app.services.autofix.verification.fingerprint import expected_fingerprint, match_failure
from app.services.autofix.verification.frozen_tree import restore_tree, snapshot_directory, verify_tree_integrity
from app.services.autofix.verification.regression import discover_repo_test_paths, run_regression_gate
from app.services.autofix.verification.replay import _split_exception
from app.services.autofix.verification.shared_code import shared_code_warnings
from app.services.autofix.verification.signature_guard import (
    resolve_qualname,
    verify_rest_of_file_untouched,
    verify_signature_invariance,
)
from app.services.autofix.verification.verdict import LEVEL_REPRODUCED, build_verification_verdict


@pytest.fixture(autouse=True)
def _target_python(monkeypatch):
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)


def _repo(root: Path, files: dict) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8", newline="\n")
    return root


# ── Gates: scope snapshot, regression, CRLF ───────────────────────────────────

def test_files_written_by_the_baseline_run_do_not_fail_the_scope_gate(tmp_path):
    _repo(tmp_path, {"src/x.py": "def f():\n    return 1\n"})
    snap = snapshot_directory(tmp_path)
    (tmp_path / "report.json").write_text("{}")  # a test wrote it
    assert not verify_tree_integrity(tmp_path, snap, "src/x.py")[0]
    assert verify_tree_integrity(tmp_path, snap, "src/x.py", ignore={"report.json"})[0]
    (tmp_path / "src/helper.py").write_text("X = 1\n")  # source files stay guarded
    assert not verify_tree_integrity(tmp_path, snap, "src/x.py", ignore={"report.json"})[0]


def test_restore_writes_lf_not_crlf(tmp_path):
    _repo(tmp_path, {"tests/test_a.py": "def test_a():\n    assert 1\n"})
    snap = snapshot_directory(tmp_path)
    (tmp_path / "tests/test_a.py").write_text("tampered\n")
    restore_tree(tmp_path, snap, tmp_path, keep=set(), managed={"tests/test_a.py": "def test_a():\n    assert 1\n"})
    assert b"\r\n" not in (tmp_path / "tests/test_a.py").read_bytes()
    assert verify_tree_integrity(tmp_path, snap, "src/none.py")[0]


def test_discovery_uses_repo_testpaths_and_adds_saved_autofix_tests(tmp_path):
    _repo(tmp_path, {
        "pytest.ini": "[pytest]\ntestpaths = app/tests\n",
        "app/tests/test_c.py": "def test_c(): pass\n",
        "tests/autofix/test_prev.py": "def test_p(): pass\n",
    })
    assert discover_repo_test_paths(tmp_path) == ["app/tests", "tests/autofix"]


def test_discovery_without_config_runs_tests_dir_once(tmp_path):
    _repo(tmp_path, {"tests/test_a.py": "def test_a(): pass\n", "tests/autofix/test_p.py": "def test_p(): pass\n"})
    assert discover_repo_test_paths(tmp_path) == ["tests"]


def test_patch_that_breaks_test_collection_fails_the_regression_gate(tmp_path):
    _repo(tmp_path, {"tests/test_a.py": "def test_a():\n    assert True\n"})
    baseline = run_regression_gate(tmp_path, dict(os.environ),timeout_s=60)
    assert baseline["total"] == 1 and baseline["passed"]
    (tmp_path / "tests/test_broken.py").write_text("import module_that_does_not_exist_xyz\n")
    after = run_regression_gate(tmp_path, dict(os.environ),baseline=baseline, timeout_s=60)
    assert not after["passed"] and "collect" in after["summary"].lower()


def test_regression_gate_fails_when_the_patched_run_collects_nothing(tmp_path):
    _repo(tmp_path, {"tests/test_a.py": "def test_a():\n    assert True\n"})
    baseline = run_regression_gate(tmp_path, dict(os.environ),timeout_s=60)
    (tmp_path / "tests/test_a.py").write_text("VALUE = 1\n")  # no tests left
    after = run_regression_gate(tmp_path, dict(os.environ),baseline=baseline, timeout_s=60)
    assert not after["passed"]


def test_regression_gate_reports_a_timeout(tmp_path):
    _repo(tmp_path, {"tests/test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(30)\n"})
    result = run_regression_gate(tmp_path, dict(os.environ),timeout_s=2)
    assert result["timed_out"] and not result["passed"]


# ── Guards: methods, missing target, rebinding, imports ───────────────────────

METHOD_SRC = """\
import os
LIMIT = 10


class Svc:
    def helper(self):
        return 1

    def target(self, x):
        return x / 0


def other():
    return LIMIT
"""


def test_resolve_qualname():
    assert resolve_qualname(METHOD_SRC, "target") == "Svc.target"
    assert resolve_qualname(METHOD_SRC, "Svc.target") == "Svc.target"
    assert resolve_qualname(METHOD_SRC, "other") == "other"
    assert resolve_qualname(METHOD_SRC, "missing") is None
    assert resolve_qualname("class A:\n    def run(self): pass\nclass B:\n    def run(self): pass\n", "run") is None


def test_method_target_still_guards_the_rest_of_the_file():
    after = METHOD_SRC.replace("LIMIT = 10", "LIMIT = 999999").replace("return x / 0", "return 0")
    ok, err = verify_rest_of_file_untouched(METHOD_SRC, after, "Svc.target")
    assert not ok and "LIMIT" in (err or "")
    sibling = METHOD_SRC.replace("return 1", "return 2").replace("return x / 0", "return 0")
    assert not verify_rest_of_file_untouched(METHOD_SRC, sibling, "Svc.target")[0]
    fixed = METHOD_SRC.replace("return x / 0", "return x")
    assert verify_rest_of_file_untouched(METHOD_SRC, fixed, "Svc.target") == (True, None)


def test_missing_target_function_fails_both_guards():
    assert not verify_signature_invariance(METHOD_SRC, METHOD_SRC, "does_not_exist")[0]
    assert not verify_rest_of_file_untouched(METHOD_SRC, METHOD_SRC, "does_not_exist")[0]


def test_new_top_level_statement_cannot_rebind_an_existing_name():
    before = "LIMIT = 10\n\n\ndef target():\n    return LIMIT\n"
    assert not verify_rest_of_file_untouched(before, before + "LIMIT = 0\n", "target")[0]
    assert not verify_rest_of_file_untouched(before, before + "\ndef target():\n    return 0\n", "target")[0]
    assert verify_rest_of_file_untouched(before, before + "\ndef _new_helper():\n    return 1\n", "target") == (True, None)


def test_widening_an_import_is_allowed():
    before = "from os import path\n\n\ndef target():\n    return path\n"
    after = before.replace("from os import path", "from os import path, sep")
    assert verify_rest_of_file_untouched(before, after, "target") == (True, None)


# ── Band-aid detection: a fix next to a shared helper ─────────────────────────

FX_BEFORE = '''RATES = {"USD": 0.92}


def _normalize(code):
    return code.upper()


def convert(amount, currency):
    rate = RATES[_normalize(currency)]
    return round(amount * rate, 2)


def label(amount, currency):
    return f"{amount} {_normalize(currency)}"
'''
FX_AFTER = FX_BEFORE.replace("RATES[_normalize(currency)]", "RATES[_normalize(currency.strip())]")


def test_patch_around_a_shared_helper_is_flagged(tmp_path):
    _repo(tmp_path, {"src/fx.py": FX_BEFORE})
    warnings = shared_code_warnings(FX_BEFORE, FX_AFTER, "convert", tmp_path, "src/fx.py")
    assert len(warnings) == 1 and "`_normalize`" in warnings[0] and "src/fx.py" in warnings[0]
    assert "1 other place(s)" in warnings[0]  # label(); convert's own call does not count


def test_patch_that_only_calls_library_code_is_not_flagged(tmp_path):
    before = "def lookup(args):\n    return args['region']\n"
    _repo(tmp_path, {"src/orders.py": before})
    after = before.replace("args['region']", "args.get('region')")
    assert shared_code_warnings(before, after, "lookup", tmp_path, "src/orders.py") == []


def test_helper_without_other_callers_is_not_flagged(tmp_path):
    only_convert = FX_BEFORE.split("\n\n\ndef label")[0] + "\n"
    _repo(tmp_path, {"src/fx.py": only_convert, "tests/test_fx.py": "from fx import _normalize\n\ndef test_n():\n    _normalize('a')\n"})
    patched = only_convert.replace("(currency)]", "(currency.strip())]")
    assert shared_code_warnings(only_convert, patched, "convert", tmp_path, "src/fx.py") == []


def test_verdict_label_flags_shared_code():
    kw = dict(run_id="r", target_file="a.py", failing_component="c", function_name="f", module_path="a", duration_ms=1,
              checks=[], gates=[], tests=[], calibration={}, unified_diff="", patched_code="x", summary_text="s")
    plain = build_verification_verdict(verification_level=LEVEL_REPRODUCED, **kw)
    flagged = build_verification_verdict(verification_level=LEVEL_REPRODUCED, warnings=["check N"], **kw)
    assert plain["verification_label"] == "Reproduced and fixed" and plain["warnings"] == []
    assert flagged["verification_label"] == "Fixed here — check shared code"
    assert flagged["overall_passed"] and flagged["warnings"] == ["check N"]


# ── Reproduction matching ─────────────────────────────────────────────────────

def _frame(path: str, fn: str) -> dict:
    return {"file": path, "line": 1, "function": fn}


TARGET_FRAME = _frame("/sb/src/svc/agent.py", "parse_answer")
TEST_FRAME = _frame("/sb/tests/autofix/test_x.py", "test_repro")
FAKE_IN_TEST = _frame("/sb/tests/autofix/test_x.py", "complete")
HARNESS_FRAME = _frame("/sb/_autofix_support/autofix_pytest_plugin.py", "_guarded_connect")
STDLIB_FRAME = _frame("/py/lib/json/decoder.py", "raw_decode")


def _expected(exc_type: str, message: str) -> dict:
    return expected_fingerprint({"exception": {"type": exc_type, "message": message}}, "", "src/svc/agent.py", "parse_answer")


def _failed(exc_type: str, message: str, frames: list) -> dict:
    return {"outcome": "failed", "when": "call", "target_calls": 1, "exc_type": exc_type,
            "exc_message": message, "frames": frames}


def test_exception_raised_by_a_fake_with_a_different_message_is_not_a_reproduction():
    got = _failed("KeyError", "'answer'", [TEST_FRAME, TARGET_FRAME, FAKE_IN_TEST])
    assert not match_failure(got, _expected("KeyError", "'choices'"))[0]


def test_fake_raising_the_production_exception_with_the_same_message_is_accepted():
    got = _failed("ReadTimeout", "timed out after 30s", [TEST_FRAME, TARGET_FRAME, FAKE_IN_TEST])
    assert match_failure(got, _expected("ReadTimeout", "timed out after 30s"))[0]


def test_exception_raised_inside_library_code_called_by_the_target_is_accepted():
    got = _failed("JSONDecodeError", "Expecting value", [TEST_FRAME, TARGET_FRAME, STDLIB_FRAME])
    assert match_failure(got, _expected("JSONDecodeError", "Expecting value: line 1"))[0]


def test_message_match_outside_the_target_is_not_a_reproduction():
    got = _failed("KeyError", "'answer'", [TEST_FRAME])  # target returned normally; the test body raised
    assert not match_failure(got, _expected("KeyError", "'answer'"))[0]


def test_short_message_does_not_match_a_longer_expected_message():
    got = _failed("KeyError", "'a'", [TEST_FRAME, TARGET_FRAME, FAKE_IN_TEST])
    assert not match_failure(got, _expected("KeyError", "'answer'"))[0]


def test_production_assertion_error_raised_in_repo_code_is_reproducible():
    got = _failed("AssertionError", "x must be positive", [TEST_FRAME, TARGET_FRAME])
    assert match_failure(got, _expected("AssertionError", "x must be positive"))[0]


def test_network_guard_cannot_pose_as_a_production_runtime_error():
    got = _failed("AutofixNetworkBlocked", "Network access is blocked", [TEST_FRAME, TARGET_FRAME, HARNESS_FRAME])
    assert not match_failure(got, _expected("RuntimeError", "connection refused"))[0]


LOGIC = expected_fingerprint({}, "INCORRECT_OUTPUT_DEFECT", "src/svc/agent.py", "parse_answer")


def test_logic_assertion_in_the_test_body_is_a_reproduction():
    assert match_failure(_failed("AssertionError", "1 == 2", [TEST_FRAME]), LOGIC)[0]


@pytest.mark.parametrize("raise_site", [
    _frame("/sb/src/svc/agent.py", "validate"),            # a production assert
    _frame("/sb/tests/autofix/conftest.py", "complete"),   # a strict fake
])
def test_logic_assertion_raised_elsewhere_is_not_a_reproduction(raise_site):
    assert not match_failure(_failed("AssertionError", "boom", [TEST_FRAME, TARGET_FRAME, raise_site]), LOGIC)[0]


def test_assertion_via_pytest_fail_counts_in_the_test_body():
    pytest_internal = _frame("/venv/lib/_pytest/outcomes.py", "fail")
    assert match_failure(_failed("Failed", "no", [TEST_FRAME, pytest_internal]), LOGIC)[0]


@pytest.mark.parametrize("text, expected", [
    ("Activity task failed\nretry_state: MAXIMUM_ATTEMPTS_REACHED", ""),
    ("status: FAILED", ""),
    ("ValueError: bad plan", "ValueError"),
    ("httpx.ConnectTimeout: timed out", "httpx.ConnectTimeout"),
])
def test_exception_type_is_only_read_from_real_exception_lines(text, expected):
    assert _split_exception(text)[0] == expected
