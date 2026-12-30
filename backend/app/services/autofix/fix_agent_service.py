"""
app/services/autofix/fix_agent_service.py
-----------------------------------------
Code-fix proposals (Auto-Fix Route B) and the dev → main pull request.

  propose_fix()                — diagnosis by the Remediation Agent, target file/function,
                                 trace replay preview. Read-only.
  create_pr_from_dev_to_main() — opens the PR after fixes were committed to dev.

Verification is in services/autofix/verification (pytest engine); committing a verified
run is in services/autofix/apply_service.py.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import (
    AUTOFIX_MAX_ALLOWED_TARGETS,
    DEFAULT_GITHUB_REPO,
    GITHUB_PAT,
    LOCAL_REPO_PATH,
)
from app.core.exceptions import MistralAPIError
from app.services.autofix.codestral_service import diagnose_code_fix

log = logging.getLogger("mistral_obs.services.fix_agent")


# ── Status ────────────────────────────────────────────────────────────────────

def get_fix_agent_status() -> dict[str, Any]:
    """Returns GitOps service configuration and readiness status."""
    return {
        "status": "ready" if GITHUB_PAT else "partial",
        "service_name": "Codestral & GitOps Direct Publisher",
        "target_repo": DEFAULT_GITHUB_REPO,
        "pat_configured": bool(GITHUB_PAT),
        "local_repo_path": LOCAL_REPO_PATH,
    }


# ── Phase 1: Propose Fix (Local Filesystem + Codestral) ──────────────────────

def _extract_step_name(prerequisites: Optional[Dict[str, Any]], failing_component: str = "") -> Optional[str]:
    """
    Extracts the actual Python activity/step name from trace prerequisites.
    This is the real function name (e.g. 'evaluate_compliance_and_policy'),
    as opposed to the span name (e.g. 'compliance_reasoning_span').
    """
    if not prerequisites:
        return None

    # Handoff steps: the step named like the failing component, else a failed step, else the first.
    handoff_steps = prerequisites.get("agent_handoff_steps", [])
    if handoff_steps and isinstance(handoff_steps, list):
        steps = [s for s in handoff_steps if str(s.get("step_name") or "").strip()]
        wanted = failing_component.strip().lower()
        named = [s for s in steps if wanted and wanted in (str(s["step_name"]).strip().lower(), str(s.get("agent_name") or "").lower())]
        failed = [s for s in steps if str(s.get("status") or "").lower() in ("error", "failed", "failure")]
        for step in named or failed or steps:
            return str(step["step_name"]).strip()

    # Check patch_proposal for field_to_modify hints ("code" is the schema's placeholder, not a function)
    patch = prerequisites.get("patch_proposal", {})
    if isinstance(patch, dict):
        field = patch.get("field_to_modify")
        if field and field not in ("instructions", "tools", "model", "temperature", "handoff_logic", "code"):
            return field

    # Check diagnosis for function name references
    diagnosis = prerequisites.get("diagnosis", {})
    if isinstance(diagnosis, dict):
        root_cause = diagnosis.get("root_cause", "")
        fn_match = re.search(r"`(\w+)\(`", root_cause)
        if fn_match:
            return fn_match.group(1)

    return None


def propose_fix(
    trace_id: str,
    failing_component: str,
    anomaly_category: str,
    eval_summary: List[Dict[str, Any]],
    target_repo: Optional[str] = None,
    custom_file_path: Optional[str] = None,
    prerequisites: Optional[Dict[str, Any]] = None,
    custom_function: Optional[str] = None,
) -> dict[str, Any]:
    """
    Phase 1 — Read-only proposal for a code fix (Route B).

    1. Fetches the trace's replay data and resolves the target: the user's file (and function),
       else the innermost repository frame of the production stack trace, else the span/step
       name (find_file). Raises TargetNotFound when none of them points at code.
    2. MistralRemediationAgent (in-process `mistralai-agents`) diagnoses the failure from
       the telemetry and judge scorecard: root cause, fix in words, patch type, preventative measures.
    3. Returns a short view of the replay data the pytest engine will reproduce the defect from.

    No tests are generated here: the verification engine's test author writes and
    calibrates a pytest reproduction test against the real code.
    """
    _origin = "fix_agent_service.propose_fix"
    from app.services.autofix.local_code_reader import (
        _build_fallback_metadata,
        find_file,
        target_from_frames,
        targets_from_frames,
    )
    from app.services.autofix.verification.replay import build_replay_bundle, replay_summary

    bundle: Dict[str, Any] = {}
    if trace_id:
        try:
            bundle = build_replay_bundle(trace_id, failing_component)
        except Exception as replay_err:
            log.warning("[%s] Replay data unavailable for %s: %s", _origin, trace_id, replay_err)
            bundle = {"notes": [f"Trace data unavailable: {replay_err}"]}

    # 1. Resolve target file path and callable metadata
    step_name = _extract_step_name(prerequisites, failing_component)
    log.info("[%s] Resolving file for span='%s' step='%s'", _origin, failing_component, step_name)
    if custom_file_path:
        file_path = custom_file_path
        callable_meta = _build_fallback_metadata(file_path, Path(LOCAL_REPO_PATH).resolve())
        if custom_function:
            callable_meta["function_name"] = custom_function
        resolved_by = "manual"
    elif frame_target := target_from_frames((bundle.get("exception") or {}).get("frames") or []):
        (file_path, callable_meta), resolved_by = frame_target, "stack_frame"
    else:
        file_path, callable_meta = find_file(span_name=failing_component, step_name=step_name)
        resolved_by = "name"
    bundle["target"] = {"file": file_path, "function": str(callable_meta.get("function_name") or "")}

    verbal_diag = ""
    verbal_fix = ""
    patch_type = prerequisites.get("patch_type", "CODE_LOGIC_FIX") if prerequisites else "CODE_LOGIC_FIX"
    preventative_measures = []

    # ── Step A: In-process Remediation Agent — diagnosis, fix directive, preventative measures ──
    try:
        agent_output = diagnose_code_fix(
            trace_id=trace_id,
            failing_component=failing_component,
            anomaly_category=anomaly_category,
            file_path=file_path,
            eval_summary=eval_summary,
            prerequisites=prerequisites,
        )

        verbal_diag = str(agent_output.get("root_cause") or "")
        rec = agent_output.get("recommended_fix", {})
        if isinstance(rec, dict):
            verbal_fix = str(rec.get("summary") or rec.get("rationale") or "")
        elif isinstance(rec, str):
            verbal_fix = rec

        if agent_output.get("patch_type"):
            patch_type = str(agent_output["patch_type"])

        if agent_output.get("preventative_measures") and isinstance(agent_output["preventative_measures"], list):
            preventative_measures = [str(m) for m in agent_output["preventative_measures"]]

        log.info("[%s] MistralRemediationAgent — diagnosis complete", _origin)
    except MistralAPIError:
        raise
    except Exception as agent_err:
        log.warning("[%s] MistralRemediationAgent failed: %s — falling back to telemetry extraction",
                    _origin, agent_err)

    # ── Fallbacks for diagnosis/fix if Remediation Agent was unavailable ──────
    if not verbal_diag and prerequisites:
        raw_diag = prerequisites.get("diagnosis", "")
        if isinstance(raw_diag, dict):
            verbal_diag = str(raw_diag.get("root_cause") or raw_diag.get("summary") or "")
        elif isinstance(raw_diag, str):
            verbal_diag = raw_diag

    if not verbal_fix and prerequisites:
        raw_fix = (
            prerequisites.get("remediation_hint")
            or prerequisites.get("actionable_suggestion")
            or prerequisites.get("patch_proposal", {}).get("rationale", "")
            or prerequisites.get("patch_proposal", {}).get("summary", "")
        )
        if isinstance(raw_fix, dict):
            verbal_fix = str(raw_fix.get("summary") or raw_fix.get("description") or "")
        elif isinstance(raw_fix, str):
            verbal_fix = raw_fix

    if not verbal_diag and eval_summary:
        failing_evals = [e for e in eval_summary if str(e.get("verdict", "")).upper() in ("FAIL", "NO")]
        if failing_evals:
            verbal_diag = str(failing_evals[0].get("reasoning", "") or "")

    if not verbal_diag:
        verbal_diag = f"Anomaly detected in {failing_component}: {anomaly_category.replace('_', ' ').lower()}."
    if not verbal_fix:
        verbal_fix = f"Apply targeted surgical modifications to {failing_component} to eliminate {anomaly_category.lower().replace('_', ' ')}."

    # The verification engine builds its own bundle; this is the short view for the card.
    replay_preview = replay_summary(bundle) if trace_id else {}
    suggested_targets = targets_from_frames((bundle.get("exception") or {}).get("frames") or [])

    proposal = {
        "phase": "proposal",
        "trace_id": trace_id,
        "failing_component": failing_component,
        "anomaly_category": anomaly_category,
        "target_file": file_path,
        "target_resolved_by": resolved_by,
        "suggested_targets": suggested_targets,
        "max_targets": AUTOFIX_MAX_ALLOWED_TARGETS,
        "target_repo": target_repo or DEFAULT_GITHUB_REPO,
        "agent_id": "local:MistralRemediationAgent",
        "root_cause": verbal_diag,
        "verbal_diagnosis": verbal_diag,
        "remediation_recommendation": verbal_fix,
        "verbal_fix": verbal_fix,
        "patch_type": patch_type,
        "pr_title": f"fix({failing_component}): resolve {anomaly_category.lower().replace('_', ' ')}",
        "pr_summary": (
            "## Auto-Fix\n\n"
            f"- **Component**: `{failing_component}`\n"
            f"- **Target**: `{callable_meta.get('module_path', '')}.{callable_meta.get('function_name', '')}` "
            f"in `{file_path}`\n"
            f"- **Diagnosis**: {verbal_diag}\n"
            f"- **Fix**: {verbal_fix}\n"
        ),
        "code_fix": {
            "before": "",
            "after": "",
            "description": verbal_fix,
        },
        "callable_metadata": callable_meta,
        "replay_summary": replay_preview,
        "preventative_measures": preventative_measures,
    }

    log.info("[%s] Directive proposal ready for %s in %s", _origin, failing_component, file_path)
    return proposal


# ── Phase 2: Apply Fix (Direct GitHub REST API) ───────────────────────────────

def _split_repo(repo: Optional[str]) -> tuple[str, str]:
    """Parses 'owner/repo' (or a github.com URL, extra path segments ignored) into (owner, repo)."""
    target = (repo or "").strip().replace("https://github.com/", "").strip("/")
    parts = target.split("/")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise MistralAPIError(
            f"Invalid GitHub repository '{repo}'. Set DEFAULT_GITHUB_REPO to 'owner/repo' in .env.",
            origin="fix_agent_service._split_repo",
        )
    return parts[0], parts[1]


def create_pr_from_dev_to_main(
    target_repo: str,
    pr_title: str,
    pr_body: str,
) -> dict[str, Any]:
    """
    Creates a Pull Request from the dev branch to the main branch.
    """
    _origin = "fix_agent_service.create_pr_from_dev_to_main"
    if not GITHUB_PAT:
        raise MistralAPIError("GITHUB_PAT is not configured.", origin=_origin)

    owner, repo_name = _split_repo(target_repo)
    
    headers = {
        "Authorization": f"Bearer {GITHUB_PAT}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with httpx.Client(timeout=25.0) as client:
        r_pr = client.post(
            f"https://api.github.com/repos/{owner}/{repo_name}/pulls",
            headers=headers,
            json={
                "title": pr_title,
                "head": "dev",
                "base": "main",
                "body": pr_body,
            },
        )
        if r_pr.status_code not in (200, 201):
            if "A pull request already exists" in r_pr.text:
                raise RuntimeError("A Pull Request from dev to main already exists.")
            raise RuntimeError(f"Could not open PR from dev to main: {r_pr.text[:200]}")
        pr_data = r_pr.json()
        
        return {
            "pr_url": pr_data.get("html_url"),
            "pr_number": pr_data.get("number"),
            "pr_title": pr_title,
        }
