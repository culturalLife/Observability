"""
app/services/autofix/verification/calibration.py
------------------------------------------------
Pre-flight calibration of a freshly written test file, on the *unpatched* code.

Roles come from pytest markers, not test names:
  @pytest.mark.autofix_repro    must FAIL, matching the trace's fingerprint (fingerprint.py)
  @pytest.mark.autofix_context  must PASS (unmarked tests are treated as context tests)

Every accepted test must call the target function at least once (the Auto-Fix plugin
counts calls), and is run twice: a test whose result changes between runs is dropped as
flaky. Only the accepted node ids are used later, before and after the patch.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List

from .fingerprint import failure_line, match_failure
from .pytest_runner import collection_error, run_pytest

log = logging.getLogger("mistral_obs.verification.calibration")

REPRO_MARKER = "autofix_repro"
CONTEXT_MARKER = "autofix_context"


def _in_file(nodeid: str, test_file: str) -> bool:
    return nodeid.replace("\\", "/").split("::", 1)[0] == test_file.replace("\\", "/")


def calibrate_test_file(
    sandbox_dir: Path,
    test_file: str,
    env: Dict[str, str],
    expected: Dict[str, Any],
    *,
    target_module: str,
    target_function: str,
    timeout_s: int = 120,
) -> Dict[str, Any]:
    """
    Runs `test_file` on the unpatched sandbox and classifies its tests.

    Returns {"status": "reproduced" | "not_reproduced" | "invalid", "calibrated": bool,
    "repro_ids", "context_ids", "discarded": [{nodeid, role, reason}], "details": [...],
    "output", "spy_error"}. "harness_blocked" is True when a sound reproduction test was
    rejected only because the call counter could not be installed: rewriting it cannot help.
    """
    kwargs = dict(timeout_s=timeout_s, target_module=target_module, target_function=target_function)
    run1 = run_pytest(sandbox_dir, [test_file], env, **kwargs)
    tests = {nid: t for nid, t in run1["tests"].items() if _in_file(nid, test_file)}
    base: Dict[str, Any] = {
        "calibrated": False,
        "repro_ids": [],
        "context_ids": [],
        "discarded": [],
        "details": [],
        "output": run1.get("output", "")[-4000:],
        "spy_installed": run1.get("spy_installed"),
        "spy_error": run1.get("spy_error"),
        "expected": expected,
    }
    if not tests:
        reason = collection_error(run1) or "No tests were collected."
        return {**base, "status": "invalid", "reason": f"The test file could not be run:\n{reason}"}
    if run1.get("spy_error"):
        log.warning("[calibration] target spy not installed: %s", run1["spy_error"])

    details: List[Dict[str, Any]] = []
    discarded: List[Dict[str, str]] = []
    repro_candidates: List[str] = []
    context_candidates: List[str] = []
    # Without the call counter, "never called the target" is unknown, not a fault of the test.
    uncounted = "" if run1.get("spy_installed") else (
        f"Auto-Fix could not check that this test calls `{expected.get('function')}`: its call counter could not "
        f"import `{target_module}` ({run1.get('spy_error') or 'unknown error'}). This is not a fault in the test."
    )
    blocked = 0

    for nid, t in tests.items():
        markers = set(t.get("markers") or [])
        if REPRO_MARKER in markers:
            ok, reason = match_failure(t, expected)
            if not ok and uncounted:
                # Judge the test on its other merits; only a sound test is blocked by the counter.
                sound, reason = match_failure({**t, "target_calls": 1}, expected)
                if sound:
                    reason = uncounted
                    blocked += 1
            details.append({"nodeid": nid, "role": "repro", "before": failure_line(t), "valid": ok, "reason": reason})
            if ok:
                repro_candidates.append(nid)
            else:
                discarded.append({"nodeid": nid, "role": "repro", "reason": reason})
            continue
        role = "context"
        if t.get("outcome") != "passed":
            reason = f"Context tests must pass on the current code, but it {failure_line(t)}."
            details.append({"nodeid": nid, "role": role, "before": failure_line(t), "valid": False, "reason": reason})
            discarded.append({"nodeid": nid, "role": role, "reason": reason})
        elif not t.get("target_calls"):
            reason = uncounted or f"Context test never calls `{expected.get('function')}`."
            details.append({"nodeid": nid, "role": role, "before": "passed", "valid": False, "reason": reason})
            discarded.append({"nodeid": nid, "role": role, "reason": reason})
        else:
            details.append({"nodeid": nid, "role": role, "before": "passed", "valid": True,
                            "reason": "Passes on the current code."})
            context_candidates.append(nid)

    # Second run: results must not change.
    rerun_ids = repro_candidates + context_candidates
    repro_ids, context_ids = list(repro_candidates), list(context_candidates)
    if rerun_ids:
        run2 = run_pytest(sandbox_dir, rerun_ids, env, **kwargs)
        for nid in rerun_ids:
            t2 = run2["tests"].get(nid)
            stable = (
                match_failure(t2, expected)[0] if nid in repro_candidates
                else bool(t2 and t2.get("outcome") == "passed")
            ) if t2 else False
            if not stable:
                role = "repro" if nid in repro_candidates else "context"
                reason = f"Flaky: the second run gave a different result ({failure_line(t2)})."
                discarded.append({"nodeid": nid, "role": role, "reason": reason})
                for d in details:
                    if d["nodeid"] == nid:
                        d.update(valid=False, reason=reason)
                (repro_ids if role == "repro" else context_ids).remove(nid)

    status = "reproduced" if repro_ids else "not_reproduced"
    log.info("[calibration] %s: %d repro, %d context, %d discarded", status, len(repro_ids), len(context_ids), len(discarded))
    return {
        **base,
        "status": status,
        "calibrated": bool(repro_ids),
        "harness_blocked": bool(blocked and not repro_ids),
        "repro_ids": repro_ids,
        "context_ids": context_ids,
        "discarded": discarded,
        "details": details,
    }


def calibration_feedback(cal: Dict[str, Any]) -> str:
    """Plain-language feedback for the test author after a failed calibration round."""
    lines: List[str] = []
    if cal.get("status") == "invalid":
        lines.append(cal.get("reason") or "The test file could not be run.")
    else:
        if not cal.get("repro_ids"):
            lines.append("No @pytest.mark.autofix_repro test reproduced the trace's failure on the current code.")
        for d in cal.get("details", []):
            mark = "OK " if d.get("valid") else "BAD"
            lines.append(f"[{mark}] {d['nodeid']} ({d['role']}): {d['reason']}")
    if cal.get("spy_error"):
        lines.append(f"Note: the target function could not be imported by the test run: {cal['spy_error']}")
    output = (cal.get("output") or "").strip()
    if output:
        lines.append("pytest output (end):\n" + output[-2500:])
    return "\n".join(lines)
