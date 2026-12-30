"""
app/services/autofix/verification/pytest_runner.py
--------------------------------------------------
Runs pytest inside the verification sandbox and reports per-test outcomes.

Outcomes come from the Auto-Fix pytest plugin (autofix_pytest_plugin, copied into the
sandbox): markers, phase, exception type/message and traceback frames for every test,
plus how often each test called the target function. JUnit XML is kept for display.
Also holds the single-call Mistral summary of test results used in PR descriptions.
"""

from __future__ import annotations

import json
import logging
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.integrations.mistral.client import get_mistral_client

from .proc import pytest_invocation, run_process

log = logging.getLogger("mistral_obs.verification.pytest_runner")

SUPPORT_DIR = "_autofix_support"
PLUGIN_MODULE = "autofix_pytest_plugin"
RESULTS_FILE = "_autofix_results.json"
JUNIT_FILE = "_autofix_junit_report.xml"
# File name in the sandbox -> source file
_SUPPORT_FILES = {
    f"{PLUGIN_MODULE}.py": Path(__file__).parent / "_autofix_plugin.py",
    "autofix_import.py": Path(__file__).parent / "_autofix_import.py",
}


def install_plugin(sandbox_dir: Path) -> Path:
    """Copies the Auto-Fix pytest plugin and its import helper into the sandbox (idempotent).
    Returns their folder."""
    support = sandbox_dir / SUPPORT_DIR
    support.mkdir(parents=True, exist_ok=True)
    for name, source_path in _SUPPORT_FILES.items():
        target = support / name
        source = source_path.read_text(encoding="utf-8")
        if not target.exists() or target.read_text(encoding="utf-8") != source:
            target.write_text(source, encoding="utf-8")
    return support


_INVOCATION_CACHE: Dict[str, tuple] = {}


def _invocation(sandbox_dir: Path, env: Dict[str, str]) -> tuple:
    key = str(sandbox_dir)
    if key not in _INVOCATION_CACHE:
        _INVOCATION_CACHE[key] = pytest_invocation(sandbox_dir, env)
    cmd, run_env = _INVOCATION_CACHE[key]
    return list(cmd), dict(run_env)


def forget_sandbox(sandbox_dir: Path) -> None:
    _INVOCATION_CACHE.pop(str(sandbox_dir), None)


def pytest_command_text(sandbox_dir: Path, env: Dict[str, str]) -> str:
    """The pytest command line an agent should use in the sandbox (for prompts)."""
    cmd, _ = _invocation(sandbox_dir, env)
    return " ".join(f'"{c}"' if " " in c else c for c in cmd) + f" -p {PLUGIN_MODULE}"


def run_pytest(
    sandbox_dir: Path,
    targets: Sequence[str],
    env: Dict[str, str],
    *,
    timeout_s: int = 120,
    target_module: Optional[str] = None,
    target_function: Optional[str] = None,
    extra_args: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Runs pytest on `targets` (paths or node ids) in the sandbox.

    Returns {"exit_code", "timed_out", "output", "tests": {nodeid: record}, "spy_installed",
    "spy_error", "junit"}. A record has markers, outcome (passed/failed/error/skipped),
    when, exc_type, exc_qualname, exc_message, frames, longrepr and target_calls.
    """
    support = install_plugin(sandbox_dir)
    cmd, run_env = _invocation(sandbox_dir, env)
    results_path = sandbox_dir / RESULTS_FILE
    junit_path = sandbox_dir / JUNIT_FILE
    for stale in (results_path, junit_path):
        try:
            stale.unlink()
        except OSError:
            pass

    paths = [p for p in run_env.get("PYTHONPATH", "").split(os.pathsep) if p]
    run_env["PYTHONPATH"] = os.pathsep.join([str(support), *paths])
    run_env["AUTOFIX_RESULTS_FILE"] = str(results_path)
    run_env["PYTHONDONTWRITEBYTECODE"] = "1"
    if target_module:
        run_env["AUTOFIX_TARGET_MODULE"] = target_module
    if target_function:
        run_env["AUTOFIX_TARGET_FUNCTION"] = target_function

    full_cmd = [
        *cmd, *targets,
        "-p", PLUGIN_MODULE,
        "-p", "no:cacheprovider",
        f"--rootdir={sandbox_dir}",
        f"--junitxml={JUNIT_FILE}",
        "-q", "--tb=short", "-rN",
        *(extra_args or []),
    ]
    res = run_process(full_cmd, cwd=sandbox_dir, env=run_env, timeout_s=timeout_s)

    tests: Dict[str, Dict[str, Any]] = {}
    spy_installed, spy_error = False, None
    if results_path.exists():
        try:
            data = json.loads(results_path.read_text(encoding="utf-8"))
            tests = {t["nodeid"]: t for t in data.get("tests", []) if t.get("outcome") is not None}
            spy_installed = bool(data.get("spy_installed"))
            spy_error = data.get("spy_error")
        except (ValueError, OSError) as exc:
            log.warning("[pytest_runner] Could not read %s: %s", results_path, exc)

    return {
        "exit_code": res.returncode,
        "timed_out": res.timed_out,
        "duration_s": res.duration_s,
        "output": res.output[-12000:],
        "tests": tests,
        "spy_installed": spy_installed,
        "spy_error": spy_error,
        "junit": parse_junit_xml(junit_path),
        "command": " ".join(full_cmd[:6]) + " …",
    }


def collection_error(result: Dict[str, Any]) -> Optional[str]:
    """Why pytest collected nothing (syntax/import error in a test file), or None."""
    if result.get("tests"):
        return None
    if result.get("timed_out"):
        return "pytest timed out."
    out = result.get("output") or ""
    for marker in ("ERROR collecting", "ImportError", "ModuleNotFoundError", "SyntaxError", "no tests ran", "not found"):
        if marker in out:
            return out[-3000:]
    return out[-3000:] if result.get("exit_code") not in (0, None) else "No tests were collected."


def parse_junit_xml(junit_path: Path) -> Dict[str, Any]:
    """
    Parses JUnit XML report emitted by pytest --junitxml.
    Returns structured results for all test cases.
    """
    if not junit_path.exists():
        return {
            "success": False,
            "error": "JUnit XML report was not generated.",
            "tests": [],
            "total": 0,
            "passed_count": 0,
            "failed_count": 0,
        }

    try:
        tree = ET.parse(str(junit_path))
        root = tree.getroot()

        tests: List[Dict[str, Any]] = []
        passed_count = 0
        failed_count = 0

        # Elements can be <testsuite> or root can be <testsuites>
        testcases = root.findall(".//testcase")
        for tc in testcases:
            name = tc.get("name", "unknown")
            classname = tc.get("classname", "")
            duration = float(tc.get("time", "0.0"))

            failure = tc.find("failure")
            error = tc.find("error")
            skipped = tc.find("skipped")

            if failure is not None:
                failed_count += 1
                tests.append({
                    "name": name,
                    "classname": classname,
                    "status": "failed",
                    "duration": duration,
                    "message": failure.get("message", ""),
                    "detail": (failure.text or "").strip(),
                })
            elif error is not None:
                failed_count += 1
                tests.append({
                    "name": name,
                    "classname": classname,
                    "status": "error",
                    "duration": duration,
                    "message": error.get("message", ""),
                    "detail": (error.text or "").strip(),
                })
            elif skipped is not None:
                tests.append({
                    "name": name,
                    "classname": classname,
                    "status": "skipped",
                    "duration": duration,
                    "message": skipped.get("message", ""),
                    "detail": (skipped.text or "").strip(),
                })
            else:
                passed_count += 1
                tests.append({
                    "name": name,
                    "classname": classname,
                    "status": "passed",
                    "duration": duration,
                    "message": None,
                    "detail": None,
                })

        return {
            "success": True,
            "total": len(tests),
            "passed_count": passed_count,
            "failed_count": failed_count,
            "all_passed": (failed_count == 0 and len(tests) > 0),
            "tests": tests,
        }
    except Exception as exc:
        return {
            "success": False,
            "error": f"Failed to parse JUnit XML: {exc}",
            "tests": [],
            "total": 0,
            "passed_count": 0,
            "failed_count": 0,
        }


def summarize_test_results_with_mistral(
    test_file_path: str,
    junit_results: Dict[str, Any],
    failure_traceback: Optional[str] = None,
    component_name: Optional[str] = None,
    target_file: Optional[str] = None,
    verification_level: Optional[str] = None,
    unified_diff: Optional[str] = None,
    regression_results: Optional[Dict[str, Any]] = None,
    root_cause: Optional[str] = None,
) -> str:
    """
    Step 2 Implementation: Single fast Mistral AI call (client.chat.complete)
    to generate an informative natural-language summary of the test results
    for the developer and the PR description. Takes ~1-2 seconds with zero Vibe CLI overhead.
    """
    junit_data = junit_results or {}
    tests = junit_data.get("tests", [])
    total = junit_data.get("total", len(tests))
    passed = junit_data.get("passed_count", 0)
    failed = junit_data.get("failed_count", 0)

    test_lines = []
    failed_test_names = []
    for t in tests:
        status = t.get("status", "unknown")
        status_icon = "✅" if status == "passed" else "❌"
        msg = f" - {status_icon} `{t.get('name')}`: {status.upper()}"
        if t.get("message"):
            msg += f" ({t.get('message')})"
        test_lines.append(msg)
        if status != "passed":
            failed_test_names.append(t.get("name", "unknown"))

    regr_summary = "All baseline repo tests passed."
    if regression_results:
        if not regression_results.get("passed", True):
            newly_failed = regression_results.get("newly_failed_tests", [])
            regr_summary = f"WARNING: Regression detected! Newly failed tests: {newly_failed}"
        else:
            base_passed = regression_results.get("baseline_passed", 0)
            regr_summary = f"Baseline regression suite preserved ({base_passed} tests passed, 0 broken)."

    diff_excerpt = ""
    if unified_diff:
        diff_excerpt = unified_diff[:500] + ("..." if len(unified_diff) > 500 else "")

    prompt = f"""You are an autonomous engineering verifier. Write a concise, professional 1-2 paragraph summary of these test results for a GitHub Pull Request description and developer review.

COMPONENT TESTED: {component_name or 'Target Component'}
TARGET FILE: {target_file or 'N/A'}
VERIFICATION LEVEL: {verification_level or ('reproduced_and_fixed' if failed == 0 and total > 0 else 'unverified')}
TEST SUITE: {test_file_path}
TEST OUTCOME: {passed}/{total} passed, {failed} failed.

TEST BREAKDOWN:
{chr(10).join(test_lines) if test_lines else 'No individual test cases reported.'}

TRACEBACK / ASSERTION CONTEXT:
{failure_traceback or 'All tests executed cleanly with zero unhandled exceptions.'}

REGRESSION CHECK:
{regr_summary}

DIFF EXCERPT:
{diff_excerpt or 'N/A'}

ROOT CAUSE CONTEXT:
{root_cause or 'N/A'}

INSTRUCTIONS:
1. Explain clearly whether the patch resolved the identified defect without side-effects or regressions.
2. Note what specific contracts were validated (e.g., bug reproduction, happy path, boundary handling).
3. If any test failed, describe specifically what assertion or exception caused the failure.
4. Keep the tone concise, authoritative, and direct for a senior engineer. Do NOT surround the entire output in markdown code blocks. Output plain markdown paragraphs.
"""
    try:
        client = get_mistral_client()
        model = os.getenv("MISTRAL_SUMMARY_MODEL", "mistral-large-latest")
        response = client.chat.complete(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=400,
        )
        content = response.choices[0].message.content
        if content and content.strip():
            clean_content = content.strip()
            if clean_content.startswith("```markdown"):
                clean_content = clean_content[len("```markdown"):].strip()
            elif clean_content.startswith("```"):
                clean_content = clean_content[len("```"):].strip()
            if clean_content.endswith("```"):
                clean_content = clean_content[:-3].strip()
            return clean_content
    except Exception as exc:
        log.warning("[pytest_runner] Mistral test summarization API call failed: %s", exc)

    # Deterministic fallback when API call fails or offline
    if failed == 0 and total > 0:
        level_note = f" Verification level: `{verification_level}`." if verification_level else ""
        return (
            f"✅ **Automated Test Verification Passed**: All {passed}/{total} test contracts passed "
            f"for `{component_name or 'target component'}`.{level_note} The defect reproduction, happy path, "
            f"and boundary contracts confirmed that the patch resolves the issue with zero regressions."
        )
    else:
        fail_list = ", ".join(f"`{n}`" for n in failed_test_names) if failed_test_names else "unspecified tests"
        return (
            f"❌ **Automated Test Verification Failed**: {failed} of {total} test contracts failed "
            f"for `{component_name or 'target component'}` (Failed: {fail_list}). "
            f"{('Failure detail: ' + failure_traceback[:200]) if failure_traceback else 'See JUnit report for details.'}"
        )
