"""
app/services/autofix/verification/regression.py
-----------------------------------------------
Differential regression gate (PASS_TO_PASS).

Runs the repository's own tests *and every test saved by earlier Auto-Fix runs*
(tests/autofix/test_*.py) before and after the patch. Only tests that newly fail block
the fix; tests that were already failing before the patch are reported but ignored.
The test written for the current fix is excluded here (it is checked on its own).
A patch that stops pytest from collecting or running the suite also blocks the fix.
"""

from __future__ import annotations

import configparser
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .pytest_runner import run_pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

log = logging.getLogger("mistral_obs.verification.regression")

SAVED_TESTS = "tests/autofix"
_BROKEN_EXIT_CODES = (2, 3, 4)  # interrupted (e.g. collection error), internal error, usage error


def _configured_testpaths(sandbox_dir: Path) -> Optional[List[str]]:
    """The repo's own `testpaths` setting as existing relative paths, or None when it has none."""
    raw: Any = None
    for name, section in (("pytest.ini", "pytest"), ("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        f = sandbox_dir / name
        if not f.is_file():
            continue
        parser = configparser.ConfigParser()
        try:
            parser.read(f, encoding="utf-8")
        except configparser.Error:
            continue
        if parser.has_option(section, "testpaths"):
            raw = parser.get(section, "testpaths")
            break
    pyproject = sandbox_dir / "pyproject.toml"
    if raw is None and tomllib and pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            raw = data.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("testpaths")
        except (OSError, ValueError):
            pass
    if isinstance(raw, list):
        raw = " ".join(str(p) for p in raw)
    if not raw:
        return None
    paths: List[str] = []
    for pattern in str(raw).split():
        found = sorted(sandbox_dir.glob(pattern)) if any(c in pattern for c in "*?[") else [sandbox_dir / pattern]
        paths += [p.relative_to(sandbox_dir).as_posix() for p in found if p.exists()]
    return paths or None


def _has_tests(folder: Path) -> bool:
    return folder.is_dir() and (any(folder.rglob("test_*.py")) or any(folder.rglob("*_test.py")))


def discover_repo_test_paths(sandbox_dir: Path) -> List[str]:
    """Folders (or ".") holding the repo's tests, plus the saved Auto-Fix tests if they sit elsewhere."""
    paths = _configured_testpaths(sandbox_dir)
    if paths is None:
        paths = [cand for cand in ("tests", "test") if _has_tests(sandbox_dir / cand)]
    if not paths:
        pyproject = sandbox_dir / "pyproject.toml"
        has_config = (sandbox_dir / "pytest.ini").exists() or (
            pyproject.exists() and "[tool.pytest" in pyproject.read_text(encoding="utf-8", errors="ignore"))
        paths = ["."] if has_config else []
    covered = any(p == "." or SAVED_TESTS == p or SAVED_TESTS.startswith(p.rstrip("/") + "/") for p in paths)
    if paths and not covered and _has_tests(sandbox_dir / SAVED_TESTS):
        paths.append(SAVED_TESTS)
    return paths


def run_regression_gate(
    sandbox_dir: Path,
    env: Dict[str, str],
    *,
    exclude: Iterable[str] = (),
    baseline: Optional[Dict[str, Any]] = None,
    timeout_s: int = 300,
) -> Dict[str, Any]:
    """
    Runs the repo's tests. With `baseline` (this function's result before the patch) the gate
    passes only when no other test fails now and pytest could still collect and run the suite.

    Returns {"ran", "passed", "failed_ids", "newly_failed", "total", "summary", "output",
    "exit_code", "timed_out"}.
    """
    targets = discover_repo_test_paths(sandbox_dir)
    if not targets:
        return {"ran": False, "passed": True, "failed_ids": [], "newly_failed": [], "total": 0,
                "summary": "The repository has no tests yet.", "output": "", "exit_code": None, "timed_out": False}

    ignore_args = [f"--ignore={p}" for p in exclude]
    ignore_args += ["--ignore=_autofix_support", "--ignore=.autofix"]
    res = run_pytest(sandbox_dir, targets, env, timeout_s=timeout_s, extra_args=ignore_args)
    tests = res["tests"]
    failed = sorted(nid for nid, t in tests.items() if t.get("outcome") in ("failed", "error"))
    exit_code = res.get("exit_code")
    result: Dict[str, Any] = {
        "ran": True, "passed": True, "failed_ids": failed, "newly_failed": [], "total": len(tests),
        "output": res["output"][-3000:], "exit_code": exit_code, "timed_out": bool(res.get("timed_out")),
    }

    if res.get("timed_out"):
        return {**result, "passed": False, "summary": f"The test suite timed out after {timeout_s}s."}

    broken = exit_code in _BROKEN_EXIT_CODES
    if baseline is None:
        summary = f"Baseline: {len(tests)} tests, {len(failed)} already failing before the patch."
        if broken:
            summary += " pytest reported a collection or internal error (exit code %s)." % exit_code
        return {**result, "summary": summary}

    newly = sorted(set(failed) - set(baseline.get("failed_ids", [])))
    if broken and baseline.get("exit_code") not in _BROKEN_EXIT_CODES:
        summary = (f"After the patch pytest could not collect or run the suite (exit code {exit_code}): "
                   "a test module or fixture no longer imports.")
    elif baseline.get("total") and not tests:
        summary = f"The suite ran {baseline['total']} tests before the patch and none after it."
    elif newly:
        shown = ", ".join(newly[:5]) + (f" and {len(newly) - 5} more" if len(newly) > 5 else "")
        summary = f"{len(newly)} test(s) that passed before the patch now fail: {shown}"
    else:
        log.info("[regression] %d tests ran; none newly failing", len(tests))
        return {**result, "newly_failed": newly,
                "summary": f"{len(tests)} tests ran; no test that passed before the patch fails now."}
    log.info("[regression] %s", summary)
    return {**result, "passed": False, "newly_failed": newly, "summary": summary,
            "failures": {nid: tests[nid].get("longrepr") for nid in newly}}
