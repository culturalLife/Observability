"""
app/api/v1/routes/gitops.py
---------------------------
FastAPI routes for the human-in-the-loop Auto-Fix pipeline.

POST /api/gitops/propose-fix        — Route A: agent instruction candidates; Route B: diagnosis + target
POST /api/gitops/verify-fix         — Route B: pytest engine (reproduce → fix → gates); never commits
POST /api/gitops/verify-fix-stream  — Same verification, streamed as NDJSON progress events
POST /api/gitops/apply-fix          — Human-approved: commits a verified run (fix + test) to dev
POST /api/gitops/bulk-apply-fix     — Commits several verified runs, then opens one bundled PR
POST /api/gitops/generate-pr        — Opens the dev → main PR (with each run's evidence)
GET  /api/gitops/agent-status       — GitHub connectivity status
POST /api/gitops/batch-propose      — Diagnoses N errors in batched agent calls

Each step is recorded in Auto-Fix history (app/services/autofix/fix_history.py) after it runs,
including steps that fail. Route A proposals are recorded by the agent instruction orchestrator.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.core.identity import keep_actor
from app.integrations.mistral.agents_runtime import is_cloud_agent_id
from app.schemas.gitops import (
    ApplyFixRequest,
    BatchProposeFixRequest,
    BatchProposeFixResponse,
    BulkApplyFixRequest,
    GeneratePrRequest,
    ProposeFixRequest,
    VerifyFixRequest,
)
from app.services.autofix import fix_history
from app.services.autofix.apply_service import ApplyRefused
from app.services.evaluation import annotation_service
from app.services.autofix.gitops_service import get_gitops_service

log = logging.getLogger("mistral_obs.routes.gitops")
router = APIRouter(tags=["Auto-Fix & GitOps"])


# ── History helpers ───────────────────────────────────────────────────────────

def _is_agent_id(value: Any) -> bool:
    return is_cloud_agent_id(value)


REVIEWER_NOTE_DETAIL = "Proposed with the reviewer's note on this fix."


def _record_verification(
    payload: VerifyFixRequest, result: Optional[Dict[str, Any]] = None, error: Optional[str] = None
) -> None:
    if not payload.trace_id or not payload.failing_component:
        return
    fix_history.record_verification(
        trace_id=payload.trace_id,
        failing_component=payload.failing_component,
        anomaly_category=payload.anomaly_category,
        result=result,
        error=error,
        source=payload.source,
        code_fix=payload.code_fix,
        target_file=payload.target_file,
    )


def _record_bulk_apply(payload: BulkApplyFixRequest, result: Dict[str, Any], repo_name: str) -> None:
    # A single fix goes through apply_autofix and returns one commit; several return "commits",
    # one entry per fix in request order (an entry with "error" is a fix that failed to commit).
    commits = result.get("commits")
    if commits is None:
        commits = [result]
    for fix, commit in zip(payload.fixes, commits, strict=False):
        category = fix.anomaly_category or fix.proposal.get("anomaly_category")
        if "error" in commit:
            fix_history.record_error(
                trace_id=fix.trace_id, failing_component=fix.failing_component,
                step="apply", error=str(commit["error"]), anomaly_category=category,
            )
        else:
            fix_history.record_commit(
                trace_id=fix.trace_id, failing_component=fix.failing_component, result=commit,
                repo_name=repo_name, anomaly_category=category, proposal=fix.proposal,
            )
    if result.get("pr_url"):
        fix_history.record_pr(repo_name=repo_name, result=result)


@router.post("/gitops/propose-fix")
def propose_gitops_fix(payload: ProposeFixRequest) -> dict[str, Any]:
    """
    Phase 1: Dual-track fix proposal. Route A is not read-only.

    ROUTE A (target_agent_id is a /v2/agents UUID): Updates/evaluates agent config.
    ROUTE B (no agent_id): Reads source from local filesystem, synthesizes patch with Codestral.

    No branches, commits, or PRs are created. Returns a proposal with before/after
    code diff for human review.
    """
    _origin = "app.api.v1.routes.gitops.propose_gitops_fix"
    try:
        service = get_gitops_service()

        # Resolve target_agent_id: prefer top-level field, fallback to prerequisites
        agent_id = payload.target_agent_id
        if not agent_id and payload.prerequisites:
            # The frontend may pass target_agent_id inside prerequisites from the remediation card
            agent_id = payload.prerequisites.get("target_agent_id") or None

        # Reviewer annotations of this trace's verdicts and of this fix go to the fix agents.
        eval_summary, used_note = annotation_service.with_human_review(
            payload.eval_summary, payload.trace_id, payload.failing_component, payload.anomaly_category,
        )
        result = service.propose_autofix(
            trace_id=payload.trace_id,
            failing_component=payload.failing_component,
            anomaly_category=payload.anomaly_category,
            eval_summary=eval_summary,
            prerequisites=payload.prerequisites,
            target_repo=payload.target_repo,
            custom_file_path=payload.custom_file_path,
            custom_function=payload.custom_function,
            target_agent_id=agent_id,
        )
    except Exception as exc:
        fix_history.record_error(
            trace_id=payload.trace_id, failing_component=payload.failing_component,
            step="propose", error=str(exc), anomaly_category=payload.anomaly_category,
        )
        if isinstance(exc, ValueError):
            log.error("[%s] Validation error: %s", _origin, exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if isinstance(exc, MistralRateLimitError):
            raise
        if isinstance(exc, MistralAPIError):
            log.error("[%s] Mistral API error: %s", _origin, exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        log.error("[%s] Propose-fix failed: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"Fix proposal failed: {exc}") from exc

    # Route A proposals (they carry agent_fix_id) are recorded by the orchestrator.
    if not result.get("agent_fix_id"):
        record = fix_history.record_proposal(
            trace_id=payload.trace_id,
            failing_component=payload.failing_component,
            anomaly_category=payload.anomaly_category,
            proposal=result,
            source=payload.source,
            detail=REVIEWER_NOTE_DETAIL if used_note else None,
        )
        if record:
            result["history_id"] = record["id"]
    return result


def _verify_kwargs(payload: VerifyFixRequest) -> Dict[str, Any]:
    if _is_agent_id(payload.target_agent_id):
        raise HTTPException(
            status_code=400,
            detail="Agent instruction fixes are evaluated in the agent fix card (Route A), not by verify-fix.",
        )
    return dict(
        target_file=payload.target_file,
        failing_component=payload.failing_component,
        trace_id=payload.trace_id or "",
        root_cause=payload.root_cause or payload.verbal_diagnosis or "",
        actionable_fix=payload.actionable_fix or "",
        anomaly_category=payload.anomaly_category or "",
        patch_type=payload.patch_type or "CODE_LOGIC_FIX",
        callable_metadata=payload.callable_metadata,
        target_repo=payload.target_repo,
        check_remote_base=payload.check_remote_base,
        allow_multi_target=payload.allow_multi_target,
        allowed_targets=payload.allowed_targets,
        stack_on_run_id=payload.stack_on_run_id,
    )


@router.post("/gitops/verify-fix")
def verify_gitops_fix(payload: VerifyFixRequest) -> dict[str, Any]:
    """
    Route B verification with the pytest engine: a test author writes a reproduction test
    from the trace replay data and it is calibrated on the unpatched code; the fixer patches
    the target function; deterministic gates decide. Never commits — returns run_id for apply.
    """
    _origin = "app.api.v1.routes.gitops.verify_gitops_fix"
    kwargs = _verify_kwargs(payload)
    try:
        result = get_gitops_service().verify_autofix(**kwargs)
        _record_verification(payload, result=result)
        return result
    except Exception as exc:
        log.error("[%s] Verify-fix failed: %s", _origin, exc)
        _record_verification(payload, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Verification failed: {exc}") from exc


@router.post("/gitops/verify-fix-stream")
def verify_gitops_fix_stream(payload: VerifyFixRequest) -> StreamingResponse:
    """
    Same as verify-fix, streamed as NDJSON events: step, log, replay, test_result, code_patch,
    gate, then done (with the result) or error.
    """
    _origin = "app.api.v1.routes.gitops.verify_gitops_fix_stream"
    kwargs = _verify_kwargs(payload)
    service = get_gitops_service()
    event_q: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue()

    def on_event(ev: Dict[str, Any]) -> None:
        # The worker sends the one "done" after history is recorded.
        if ev.get("type") != "done":
            event_q.put(ev)

    def worker() -> None:
        try:
            res = service.verify_autofix(**kwargs, event_callback=on_event)
            # Record before "done" so a client refetching history on "done" sees the result.
            _record_verification(payload, result=res)
            event_q.put({"type": "done", "result": res})
        except Exception as exc:
            log.error("[%s] Stream verification worker error: %s", _origin, exc)
            _record_verification(payload, error=str(exc))
            event_q.put({"type": "error", "error": str(exc)})
        finally:
            event_q.put(None)

    threading.Thread(target=keep_actor(worker), daemon=True).start()

    def stream_generator():
        while True:
            item = event_q.get()
            if item is None:
                break
            yield json.dumps(item, default=str) + "\n"

    return StreamingResponse(stream_generator(), media_type="application/x-ndjson")


@router.post("/gitops/apply-fix")
def apply_gitops_fix(payload: ApplyFixRequest) -> dict[str, Any]:
    """
    Human-approved: commits the files of a verified run (patched file, regression test,
    replay fixture, first-time conftest) to dev in one commit. Refused (409) when the run is
    not applicable: failed, unverified without review, already applied, or dev changed since.
    """
    _origin = "app.api.v1.routes.gitops.apply_gitops_fix"
    category = payload.anomaly_category or payload.proposal.get("anomaly_category")
    service = get_gitops_service()
    try:
        result = service.apply_autofix(
            trace_id=payload.trace_id,
            failing_component=payload.failing_component,
            verification_run_id=payload.verification_run_id,
            target_repo=payload.target_repo,
            reviewed_unverified=payload.reviewed_unverified,
            proposal=payload.proposal,
        )
    except ApplyRefused as exc:
        log.warning("[%s] Apply refused: %s", _origin, exc)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        fix_history.record_error(
            trace_id=payload.trace_id, failing_component=payload.failing_component,
            step="apply", error=str(exc), anomaly_category=category,
        )
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if isinstance(exc, MistralRateLimitError):
            raise
        if isinstance(exc, MistralAPIError):
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        log.error("[%s] Apply-fix failed: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"Fix application failed: {exc}") from exc

    record = fix_history.record_commit(
        trace_id=payload.trace_id,
        failing_component=payload.failing_component,
        result=result,
        repo_name=payload.target_repo or service.default_repo,
        anomaly_category=category,
        source=payload.source,
        proposal=payload.proposal,
    )
    if record:
        result["history_id"] = record["id"]
    return result


@router.post("/gitops/bulk-apply-fix")
def bulk_apply_gitops_fix(payload: BulkApplyFixRequest) -> dict[str, Any]:
    """
    Bulk apply (human-approved): commits each verified run to dev in order, then opens ONE
    dev -> main PR with every fix's evidence. One fix: same as apply-fix (no PR).
    """
    _origin = "app.api.v1.routes.gitops.bulk_apply_gitops_fix"
    try:
        service = get_gitops_service()
        fixes_dicts = [f.model_dump() for f in payload.fixes]
        result = service.apply_bulk_autofix(
            fixes=fixes_dicts,
            target_repo=payload.target_repo,
            pr_title=payload.pr_title,
        )
        try:
            _record_bulk_apply(payload, result, payload.target_repo or service.default_repo)
        except Exception as hist_exc:  # history must not fail a bulk commit that already happened
            log.warning("[%s] Could not record bulk apply in history: %s", _origin, hist_exc)
        return result
    except ValueError as val_err:
        log.error("[%s] Validation error: %s", _origin, val_err)
        raise HTTPException(status_code=400, detail=str(val_err)) from val_err
    except MistralRateLimitError:
        raise
    except MistralAPIError as api_err:
        log.error("[%s] Mistral API error: %s", _origin, api_err)
        raise HTTPException(status_code=502, detail=str(api_err)) from api_err
    except Exception as exc:
        log.error("[%s] Bulk apply-fix failed: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"Bulk fix application failed: {exc}") from exc


@router.post("/gitops/generate-pr")
def generate_gitops_pr(payload: GeneratePrRequest) -> dict[str, Any]:
    """
    Creates a Pull Request from the dev branch to the main branch.
    """
    _origin = "app.api.v1.routes.gitops.generate_gitops_pr"
    try:
        service = get_gitops_service()
        result = service.generate_pr(
            target_repo=payload.target_repo,
            pr_title=payload.pr_title,
            pr_body=payload.pr_body,
            verification_run_ids=payload.verification_run_ids,
        )
        records = fix_history.record_pr(repo_name=payload.target_repo or service.default_repo, result=result) or []
        result["history_ids"] = [r["id"] for r in records]
        return result
    except MistralRateLimitError:
        raise
    except MistralAPIError as api_err:
        log.error("[%s] Mistral API error: %s", _origin, api_err)
        raise HTTPException(status_code=502, detail=str(api_err)) from api_err
    except Exception as exc:
        log.error("[%s] Generate-pr failed: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"PR generation failed: {exc}") from exc


@router.get("/gitops/pr-status")
def get_gitops_pr_status(
    pr_number: Optional[int] = None,
    ref: Optional[str] = None,
    target_repo: Optional[str] = None,
) -> dict[str, Any]:
    """Reads GitHub Check Runs and commit status for an opened Auto-Fix PR or SHA."""
    from app.services.autofix.apply_service import get_pr_ci_status

    try:
        return get_pr_ci_status(target_repo=target_repo, ref=ref, pr_number=pr_number)
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err)) from val_err
    except MistralRateLimitError:
        raise
    except MistralAPIError as api_err:
        raise HTTPException(status_code=502, detail=str(api_err)) from api_err
    except Exception as exc:
        log.error("[gitops.get_gitops_pr_status] Failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"PR status lookup failed: {exc}") from exc


@router.get("/gitops/agent-status")
def get_fix_agent_status() -> dict[str, Any]:
    """Returns the Fix Agent configuration, model, connector ID, and readiness."""
    _origin = "app.api.v1.routes.gitops.get_fix_agent_status"
    try:
        service = get_gitops_service()
        return service.get_status()
    except Exception as exc:
        log.error("[%s] Failed to retrieve agent status: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ===========================================================================
# BATCH AUTO-FIX PIPELINE ENDPOINTS
# ===========================================================================

@router.post("/gitops/batch-propose", response_model=BatchProposeFixResponse)
def batch_propose_fix(payload: BatchProposeFixRequest) -> dict[str, Any]:
    """
    Diagnoses N errors with the batch Remediation Agent (one conversation per sub-batch of
    AUTOFIX_BATCH_SIZE errors sharing a target file; different files in parallel).
    Returns one proposal per error in input order; error_index is the input position.
    Tests are not generated here: each proposal is verified by the pytest engine.
    """
    _origin = "app.api.v1.routes.gitops.batch_propose_fix"
    try:
        from app.services.autofix.batch_fix_service import (
            chunk_file_groups,
            group_errors_by_file,
            propose_fix_batch,
        )

        noted: set = set()
        for err in payload.errors:
            err.eval_summary, used_note = annotation_service.with_human_review(
                err.eval_summary, err.trace_id, err.failing_component, err.anomaly_category,
            )
            if used_note:
                noted.add((err.trace_id, err.failing_component))

        file_groups = group_errors_by_file(payload.errors)

        # Per-file sub-batch map (same structure as run_parallel_batch_pipeline)
        file_sub_batch_map = chunk_file_groups(file_groups, payload.batch_size)

        total_sub_batches = sum(len(v) for v in file_sub_batch_map.values())
        service = get_gitops_service()

        def _propose_for_file(file_path: str, sbs: List[List[Any]]) -> List[Dict[str, Any]]:
            """Proposes fixes for one bucket: Route A per cloud agent item, else batch Route B."""
            props: List[Dict[str, Any]] = []
            if file_path.startswith("cloud_agent://"):
                for sb in sbs:
                    for err in sb:
                        agent_id = err.get("target_agent_id")
                        proposal = service.propose_autofix(
                            trace_id=err.get("trace_id", ""),
                            failing_component=err.get("failing_component", ""),
                            anomaly_category=err.get("anomaly_category") or "OTHER",
                            eval_summary=err.get("eval_summary") or [],
                            prerequisites=err.get("prerequisites") or {},
                            target_repo=payload.target_repo,
                            target_agent_id=agent_id,
                            source=payload.source or "scan",
                        )
                        proposal["error_index"] = int(err.get("error_index") or 0)
                        proposal.setdefault("trace_id", err.get("trace_id", ""))
                        proposal.setdefault("failing_component", err.get("failing_component", ""))
                        proposal.setdefault("anomaly_category", err.get("anomaly_category") or "OTHER")
                        props.append(proposal)
                return props
            for sb in sbs:
                props.extend(propose_fix_batch(sb, target_repo=payload.target_repo))
            return props

        all_proposals: List[Dict[str, Any]] = []
        max_workers = min(4, len(file_sub_batch_map)) if file_sub_batch_map else 1
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(keep_actor(_propose_for_file), fp, sbs): fp
                for fp, sbs in file_sub_batch_map.items()
            }
            for future in as_completed(futures):
                all_proposals.extend(future.result())
        all_proposals.sort(key=lambda prop: int(prop.get("error_index") or 0))

        for proposal in all_proposals:
            # Successful Route A proposals record their own history inside orchestrator.propose().
            if proposal.get("agent_fix_id"):
                continue
            if not proposal.get("trace_id") or not proposal.get("failing_component"):
                continue
            if _is_agent_id(proposal.get("target_agent_id")):
                if proposal.get("error"):
                    fix_history.record_error(
                        trace_id=proposal["trace_id"],
                        failing_component=proposal["failing_component"],
                        step="propose",
                        error=str(proposal["error"]),
                        anomaly_category=proposal.get("anomaly_category"),
                    )
                continue
            record = fix_history.record_proposal(
                trace_id=proposal["trace_id"],
                failing_component=proposal["failing_component"],
                anomaly_category=proposal.get("anomaly_category"),
                proposal=proposal,
                source=payload.source,
                detail=(
                    REVIEWER_NOTE_DETAIL
                    if (proposal["trace_id"], proposal["failing_component"]) in noted else None
                ),
            )
            if record:
                proposal["history_id"] = record["id"]

        return {
            "status": "completed",
            "total_errors": len(payload.errors),
            "batch_count": total_sub_batches,
            "proposals": all_proposals,
        }
    except MistralRateLimitError:
        raise
    except MistralAPIError as api_err:
        log.error("[%s] Batch proposal Mistral API error: %s", _origin, api_err)
        raise HTTPException(status_code=502, detail=str(api_err)) from api_err
    except Exception as exc:
        log.error("[%s] Batch proposal failed: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"Batch propose failed: {exc}") from exc
