"""
app/services/autofix/verification/verdict.py
--------------------------------------------
Verification levels and the result payload returned to the API, the UI and history.

Levels
  reproduced_and_fixed  a test reproduced the production failure on the old code, passes on
                        the patched code, and every gate passed. Ready to apply.
  unverified_patch      no test could reproduce the failure; the patch passed every other
                        gate (compile, scope, signature, import, lint, existing and saved tests).
                        Applying it needs an explicit "I reviewed this" from a person.
  failed                no attempt passed the gates. Nothing to apply.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

LEVEL_REPRODUCED = "reproduced_and_fixed"
LEVEL_UNVERIFIED = "unverified_patch"
LEVEL_FAILED = "failed"

LEVEL_LABELS = {
    LEVEL_REPRODUCED: "Reproduced and fixed",
    LEVEL_UNVERIFIED: "Patched, not reproduced — needs review",
    LEVEL_FAILED: "Not fixed",
}
LABEL_CHECK_SHARED_CODE = "Fixed here — check shared code"


def determine_verification_level(calibrated: bool, gates_passed: bool) -> str:
    if not gates_passed:
        return LEVEL_FAILED
    return LEVEL_REPRODUCED if calibrated else LEVEL_UNVERIFIED


def build_verification_verdict(
    *,
    run_id: Optional[str],
    target_file: str,
    failing_component: str,
    function_name: str,
    module_path: str,
    verification_level: str,
    duration_ms: int,
    checks: List[Dict[str, Any]],
    gates: List[Dict[str, Any]],
    tests: List[Dict[str, Any]],
    calibration: Dict[str, Any],
    unified_diff: str,
    patched_code: str,
    summary_text: str,
    root_cause: str = "",
    replay_summary: Optional[Dict[str, Any]] = None,
    test_file: Optional[str] = None,
    test_code: Optional[str] = None,
    attempts: int = 0,
    error: Optional[str] = None,
    warnings: Optional[List[str]] = None,
    routing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    The result of one verification run.

    Keeps the fields older consumers read (overall_passed, checks[].input_set_results,
    unified_diff, patched_code, code_patch, combined_logs) next to the new ones.
    `warnings` are notes for the reviewer (for example a fix next to a shared helper); on a
    reproduced fix they change the label, not the level.
    """
    passed = verification_level == LEVEL_REPRODUCED
    patch_ready = verification_level in (LEVEL_REPRODUCED, LEVEL_UNVERIFIED)
    warnings = warnings or []
    label = LABEL_CHECK_SHARED_CODE if (warnings and passed) else LEVEL_LABELS.get(verification_level, verification_level)
    input_set_results = [
        {
            "input_set_id": i,
            "description": t.get("nodeid"),
            "role": t.get("role"),
            "passed": t.get("after") == "passed",
            "error": None if t.get("after") == "passed" else t.get("after"),
            "return_value": t.get("before"),
        }
        for i, t in enumerate(tests, start=1)
    ]
    return {
        "run_id": run_id,
        "overall_passed": passed,
        "patch_ready": patch_ready,
        "needs_review": verification_level == LEVEL_UNVERIFIED,
        "verification_level": verification_level,
        "verification_label": label,
        "warnings": warnings,
        "duration_ms": duration_ms,
        "target_file": target_file,
        "resolved_file": target_file,
        "failing_component": failing_component,
        "function_name": function_name,
        "module_path": module_path,
        "attempts": attempts,
        "unified_diff": unified_diff,
        "patched_code": patched_code if patch_ready else "",
        "summary_text": summary_text,
        "ai_summary": summary_text,
        "code_patch": {
            "before": "",
            "after": "",
            "diff": unified_diff,
            "target_file": target_file,
            "explanation": summary_text,
        },
        "test_file": test_file,
        "test_code": test_code,
        "tests": tests,
        "calibration": calibration,
        "gates": gates,
        "replay_summary": replay_summary or {},
        "toolchain": "mistral-vibe-cli + pytest",
        "toolchain_error": error if error else (None if patch_ready else "One or more verification gates failed."),
        "error": error,
        "checks": [*checks, {
            "check": "pytest_verification",
            "name": "Reproduction and regression tests",
            "passed": passed,
            "detail": label,
            "input_set_results": input_set_results,
        }],
        "input_set_results": input_set_results,
        "combined_logs": summary_text,
        "root_cause": root_cause,
        "auto_committed": False,
        "routing": routing,
    }
