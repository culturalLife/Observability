"""
Calibration of targets whose files import each other by bare name (`from helpers import x`),
as in a repo that is run with `python folder/main.py`. Uses real pytest subprocesses, no network.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

import pytest

import app.core.config as config
from app.services.autofix.verification.calibration import calibrate_test_file, calibration_feedback
from app.services.autofix.verification.pytest_runner import forget_sandbox
from app.services.autofix.verification.static_checks import import_check

EXPECTED = {"kind": "crash", "exc_type": "WorkflowError", "exc_message": "not booked",
            "function": "book", "file": "flows/main.py", "latency_type": None}
MAIN = '''from helpers import LIMIT


class WorkflowError(Exception):
    pass


def book(n):
    if n > LIMIT:
        raise WorkflowError("not booked")
    return n
'''
TESTS = '''import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "flows"))
from flows.main import book


@pytest.mark.autofix_repro
def test_repro():
    assert book(5)


@pytest.mark.autofix_context
def test_context():
    assert book(1) == 1
'''


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "AUTOFIX_TARGET_PYTHON", sys.executable)
    for rel, text in {"flows/main.py": MAIN, "flows/helpers.py": "LIMIT = 2\n", "tests/test_book.py": TESTS}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    yield tmp_path
    forget_sandbox(tmp_path)


def _env(sandbox: Path) -> Dict[str, str]:
    import os
    return {**os.environ, "PYTHONPATH": str(sandbox)}


def _calibrate(sandbox: Path, module: str = "flows.main") -> Dict[str, Any]:
    return calibrate_test_file(sandbox, "tests/test_book.py", _env(sandbox), EXPECTED,
                               target_module=module, target_function="book", timeout_s=60)


def test_target_with_bare_sibling_imports_is_reproduced(sandbox: Path) -> None:
    cal = _calibrate(sandbox)
    assert cal["spy_installed"], cal["spy_error"]
    assert cal["status"] == "reproduced"
    assert len(cal["repro_ids"]) == 1 and len(cal["context_ids"]) == 1


def test_import_check_accepts_bare_sibling_imports_but_not_missing_modules(sandbox: Path) -> None:
    assert import_check(sandbox, "flows.main", _env(sandbox))["passed"]
    (sandbox / "flows" / "main.py").write_text("import no_such_module_xyz\n", encoding="utf-8")
    result = import_check(sandbox, "flows.main", _env(sandbox))
    assert not result["passed"] and "no_such_module_xyz" in result["output"]


def test_sibling_file_wins_over_an_installed_package_with_the_same_name(sandbox: Path) -> None:
    """As with `python flows/main.py`: the file next to the target is the one it means."""
    installed = sandbox / "site" / "helpers"
    installed.mkdir(parents=True)
    (installed / "__init__.py").write_text("OTHER = 1\n", encoding="utf-8")
    env = _env(sandbox)
    env["PYTHONPATH"] += f"{__import__('os').pathsep}{sandbox / 'site'}"
    assert import_check(sandbox, "flows.main", env)["passed"]


def test_crash_through_the_target_counts_without_the_call_counter(sandbox: Path) -> None:
    cal = _calibrate(sandbox, module="flows.wrong_name")
    assert not cal["spy_installed"]
    assert len(cal["repro_ids"]) == 1  # the traceback goes through book()
    context = next(d for d in cal["details"] if d["role"] == "context")
    assert "not a fault in the test" in context["reason"]


def test_harness_import_failure_is_not_blamed_on_the_test(sandbox: Path) -> None:
    """A wrong-result test has no traceback through the target, so only the counter can prove the call."""
    logic = {**EXPECTED, "kind": "logic", "exc_type": None, "exc_message": None}
    test = sandbox / "tests" / "test_book.py"
    test.write_text(TESTS.replace("assert book(5)", "assert book(1) == 99"), encoding="utf-8")
    cal = calibrate_test_file(sandbox, "tests/test_book.py", _env(sandbox), logic,
                              target_module="flows.wrong_name", target_function="book", timeout_s=60)
    assert cal["harness_blocked"] is True and cal["status"] == "not_reproduced"
    assert "never called" not in calibration_feedback(cal)

    # A test that is wrong for its own reasons still hears that reason.
    test.write_text(TESTS.replace("assert book(5)", "undefined_name"), encoding="utf-8")
    cal = calibrate_test_file(sandbox, "tests/test_book.py", _env(sandbox), logic,
                              target_module="flows.wrong_name", target_function="book", timeout_s=60)
    assert cal["harness_blocked"] is False
    assert "NameError" in calibration_feedback(cal)
