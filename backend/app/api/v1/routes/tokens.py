"""
app/api/v1/routes/tokens.py
---------------------------
FastAPI router for the Token Efficiency Agent.

Endpoints:
  GET  /api/tokens/breakdown                 — High-level token KPIs, model/agent/workflow distributions, time-series
  GET  /api/tokens/findings                  — Ranked TokenFinding[] list with filtering
  GET  /api/tokens/findings/{finding_id}     — Single finding detail with evidence payload
  GET  /api/tokens/traces/{trace_id}/findings            — Deep-dive execution tree analysis for a specific trace
  GET  /api/tokens/traces/{trace_id}/bulk-diagnosis       — Holistic bulk diagnosis: all issues + verbal fixes in one response
  GET  /api/tokens/bulk-diagnosis/{trace_id}             — Alias for traces/{trace_id}/bulk-diagnosis
  POST /api/tokens/traces/{trace_id}/auto-fix — Auto-Fix Bridge: bridges token anomaly into GitOps propose-fix
  POST /api/tokens/auto-fix                  — Body-based Auto-Fix Bridge
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.core.config import MAX_TRACES
from app.core.exceptions import MistralAPIError, MistralRateLimitError, TraceNotFoundError
from app.catalog.pricing import get_pricing_catalog
from app.schemas.tokens import (
    TokenAutoFixBridgeRequest,
    TokenAutoFixBridgeResponse,
    TokenBreakdownResponse,
    TokenFinding,
    TokenFindingsListResponse,
    TraceTokenDeepDiveResponse,
    WorkflowHolisticDiagnosisResponse,
)
from app.services.telemetry.spans_cache import get_sampled_spans
from app.services.tokens.token_agent_service import (
    compute_token_breakdown,
    filter_spans_by_window,
    generate_workflow_bulk_diagnosis,
    resolve_and_evaluate_token_deep_dive,
    run_all_token_detectors,
)

log = logging.getLogger("mistral_obs.routes.tokens")

router = APIRouter(prefix="/tokens", tags=["Token Efficiency Agent"])



@router.get("/breakdown", response_model=TokenBreakdownResponse)
def get_token_breakdown(
    window: str = Query(default="7d", description="Time window (24h, 7d, 30d)"),
    limit: int = Query(default=50, ge=1, le=MAX_TRACES, description="Sample trace limit"),
) -> TokenBreakdownResponse:
    """Returns high-level token KPIs, token distributions by model/agent/workflow, and time series."""
    try:
        spans = get_sampled_spans(limit=limit)
        cat = get_pricing_catalog()
        return compute_token_breakdown(flat_spans=spans, window_str=window, catalog=cat)
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        log.error("Error computing token breakdown: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to compute token breakdown: {exc}") from exc


@router.get("/findings", response_model=TokenFindingsListResponse)
def list_token_findings(
    window: str = Query(default="7d", description="Time window (24h, 7d, 30d)"),
    finding_type: Optional[str] = Query(default=None, alias="type", description="Filter by finding type"),
    severity: Optional[str] = Query(default=None, description="Filter by severity: CRITICAL, HIGH, MEDIUM, LOW"),
    workflow: Optional[str] = Query(default=None, description="Filter by workflow name"),
    agent: Optional[str] = Query(default=None, description="Filter by agent name"),
    limit: int = Query(default=50, ge=1, le=MAX_TRACES, description="Sample trace limit"),
) -> TokenFindingsListResponse:
    """Returns ranked list of token efficiency findings detected across sampled traces."""
    try:
        spans = get_sampled_spans(limit=limit)
        cat = get_pricing_catalog()
        # Apply time window filter so the findings reflect the requested period
        windowed = filter_spans_by_window(spans, window)
        all_findings = run_all_token_detectors(flat_spans=windowed, catalog=cat)

        filtered = all_findings
        if finding_type:
            filtered = [f for f in filtered if f.finding_type.upper() == finding_type.upper()]
        if severity:
            filtered = [f for f in filtered if f.severity.upper() == severity.upper()]
        if workflow:
            filtered = [f for f in filtered if workflow.lower() in f.affected_component.lower()]
        if agent:
            filtered = [f for f in filtered if agent.lower() in f.affected_component.lower()]

        # Sort: wasted_tokens desc, then confidence desc
        filtered.sort(key=lambda f: (f.wasted_tokens, f.confidence), reverse=True)

        total_wasted = sum(f.wasted_tokens for f in filtered)
        return TokenFindingsListResponse(
            findings=filtered,
            total_findings=len(filtered),
            total_wasted_tokens=total_wasted,
            sampling_notice=f"Analyzed {len(spans)} spans across recent traces.",
        )
    except Exception as exc:
        log.error("Error listing token findings: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to list token findings: {exc}") from exc


@router.get("/findings/{finding_id}", response_model=TokenFinding)
def get_token_finding_detail(
    finding_id: str,
    limit: int = Query(default=50, ge=1, le=MAX_TRACES),
) -> TokenFinding:
    """Returns a specific token finding by ID with full evidence payload."""
    spans = get_sampled_spans(limit=limit)
    cat = get_pricing_catalog()
    all_findings = run_all_token_detectors(flat_spans=spans, catalog=cat)

    for f in all_findings:
        if f.finding_id == finding_id:
            return f

    raise HTTPException(status_code=404, detail=f"Token finding {finding_id} not found.")


@router.get("/traces/{trace_id}/findings", response_model=TraceTokenDeepDiveResponse)
def get_trace_token_findings(trace_id: str) -> TraceTokenDeepDiveResponse:
    """
    Deep-dive execution analysis: accepts trace_id or execution_id,
    reconstructs hierarchical span tree with exact token counts, and evaluates all 8 token detectors.
    """
    try:
        return resolve_and_evaluate_token_deep_dive(query_id=trace_id)
    except (TraceNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        log.error("Error evaluating trace %s tokens: %s", trace_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to evaluate trace tokens: {exc}") from exc


def _walk_tree(nodes):
    """Recursively traverse a tree node or list of tree nodes."""
    if not nodes:
        return
    if isinstance(nodes, list):
        for node in nodes:
            yield from _walk_tree(node)
        return
    yield nodes
    for child in getattr(nodes, "children", []) or []:
        yield from _walk_tree(child)


@router.post("/traces/{trace_id}/auto-fix", response_model=TokenAutoFixBridgeResponse)
@router.post("/auto-fix", response_model=TokenAutoFixBridgeResponse)
def bridge_token_finding_to_autofix(
    payload: TokenAutoFixBridgeRequest,
    trace_id: Optional[str] = None,
) -> TokenAutoFixBridgeResponse:
    """
    Bridges a token efficiency finding into the GitOps Auto-Fix pipeline.

    Routes through the in-process Mistral Remediation Agent (`codestral_service` / `mistralai-agents`)
    for verbal diagnosis/fix and prepares a verification/recommendation proposal via
    `gitops_service.propose_autofix` — the same route used by the evaluations Auto-Fix Studio.
    """
    target_trace_id = trace_id or payload.trace_id
    if not target_trace_id:
        raise HTTPException(status_code=400, detail="Missing required trace_id")

    failing_comp = payload.failing_component or "unknown_component"
    finding_id = payload.finding_id

    # ── 1. Resolve the best matching TokenFinding ─────────────────────────────
    target_finding: Optional[TokenFinding] = None
    dive: Optional[TraceTokenDeepDiveResponse] = None
    try:
        dive = resolve_and_evaluate_token_deep_dive(query_id=target_trace_id)
        if finding_id:
            target_finding = next((f for f in dive.findings if f.finding_id == finding_id), None)
        elif dive.findings:
            target_finding = max(dive.findings, key=lambda f: f.wasted_tokens)
        if target_finding and failing_comp == "unknown_component":
            failing_comp = target_finding.affected_component
    except Exception as exc:
        log.warning("Could not evaluate deep dive for autofix bridge on %s: %s", target_trace_id, exc)

    anomaly_category = payload.anomaly_category or (
        target_finding.finding_type if target_finding else "TOKEN_INEFFICIENCY"
    )

    # A finding on a Mistral cloud agent goes to the agent instruction route (Route A).
    # Resolved from the component name before it is rewritten to a span name below.
    target_agent_id = payload.target_agent_id
    if not target_agent_id:
        from app.services.autofix.agent_instruction_eval.agent_resolution import resolve_agent_id
        target_agent_id = resolve_agent_id(target_trace_id, failing_comp)

    # ── 2. Resolve the real span/activity name from the tree ──────────────────
    if failing_comp and "::" in failing_comp:
        parts = failing_comp.split("::", 1)
        agent_prefix = parts[0].strip()
        sub_comp = parts[1].strip()
        if "chat " in sub_comp.lower():
            try:
                if dive and dive.tree:
                    for node in _walk_tree(dive.tree):
                        node_agent = getattr(node, "agent_name", "") or ""
                        node_name = getattr(node, "name", "") or ""
                        if node_agent and agent_prefix.lower() in node_agent.lower() and "_span" in node_name:
                            failing_comp = node_name
                            break
            except Exception as exc:
                log.debug("Could not resolve parent activity for %s: %s", failing_comp, exc)
        else:
            failing_comp = sub_comp
    elif failing_comp and "chat " in failing_comp.lower():
        try:
            if dive and dive.tree:
                for node in _walk_tree(dive.tree):
                    node_name = getattr(node, "name", "") or ""
                    if "_span" in node_name:
                        failing_comp = node_name
                        break
        except Exception as exc:
            log.debug("Could not resolve parent activity for %s: %s", failing_comp, exc)

    # ── 3. Build eval_summary + prerequisites for the real agent pipeline ────
    eval_summary = [
        {
            "judge_name": "TokenEfficiencyAgent",
            "judge_id": anomaly_category,
            "verdict": "FAIL",
            "score": 0.0,
            "reasoning": (
                f"{target_finding.title}. {target_finding.remediation_hint}"
                if target_finding
                else f"Token waste detected in {failing_comp}"
            ),
            "category": "token_efficiency",
            "severity": target_finding.severity if target_finding else "HIGH",
            "wasted_tokens": target_finding.wasted_tokens if target_finding else 0,
        }
    ]

    prerequisites = {
        "finding_id": target_finding.finding_id if target_finding else finding_id,
        "finding_type": anomaly_category,
        "wasted_tokens": target_finding.wasted_tokens if target_finding else 0,
        "confidence": target_finding.confidence if target_finding else 0.85,
        "diagnosis": (
            f"{target_finding.title}. {target_finding.projection_basis}"
            if target_finding
            else f"Token inefficiency detected in {failing_comp}"
        ),
        "remediation_hint": (
            target_finding.remediation_hint if target_finding else "Optimize prompt tokens and retry policy"
        ),
        "patch_type": (
            "CODE_LOGIC_FIX"
            if "retry" in anomaly_category.lower() or "redundant" in anomaly_category.lower()
            else "PROMPT_INSTRUCTION_FIX"
        ),
        "preventative_measures": [
            target_finding.remediation_hint if target_finding else "Audit token consumption"
        ],
        "evidence": target_finding.evidence if target_finding else {},
        "is_token_efficiency": True,
    }

    # ── 4. Route through the real agents via GitOps propose pipeline ──────────
    try:
        from app.core.config import DEFAULT_GITHUB_REPO
        from app.services.autofix.gitops_service import get_gitops_service

        svc = get_gitops_service()
        proposal = svc.propose_autofix(
            trace_id=target_trace_id,
            failing_component=failing_comp,
            anomaly_category=anomaly_category,
            eval_summary=eval_summary,
            prerequisites=prerequisites,
            target_repo=payload.target_repo or DEFAULT_GITHUB_REPO,
            custom_file_path=payload.custom_file_path,
            target_agent_id=target_agent_id,
        )

        # Ensure token-efficiency metadata is preserved in the proposal
        proposal.setdefault("trace_id", target_trace_id)
        proposal.setdefault("failing_component", failing_comp)
        proposal.setdefault("anomaly_category", anomaly_category)
        proposal["is_token_efficiency"] = True
        proposal["wasted_tokens"] = target_finding.wasted_tokens if target_finding else 0
        if target_finding:
            proposal.setdefault("verbal_diagnosis", target_finding.projection_basis or target_finding.title)
            proposal.setdefault("verbal_fix", target_finding.remediation_hint)

        return TokenAutoFixBridgeResponse(
            status="SUCCESS",
            trace_id=target_trace_id,
            failing_component=failing_comp,
            proposal=proposal,
            redirect_url=f"/evaluations?trace_id={target_trace_id}&source=token_efficiency",
        )
    except MistralRateLimitError:
        raise
    except Exception as exc:
        log.error("Error in autofix bridge for %s: %s", target_trace_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to propose auto-fix: {exc}") from exc




@router.get("/traces/{trace_id}/bulk-diagnosis", response_model=WorkflowHolisticDiagnosisResponse)
@router.get("/bulk-diagnosis/{trace_id}", response_model=WorkflowHolisticDiagnosisResponse)
def get_workflow_bulk_diagnosis(trace_id: str) -> WorkflowHolisticDiagnosisResponse:
    """
    Holistic bulk diagnosis for a single workflow execution.

    Returns all detected token inefficiencies aggregated into one response:
    - Verbal diagnosis explaining what went wrong in plain English for each issue
    - Verbal fix with exact remediation steps
    - Pinpoint location: span_id, span_name, agent_name, offset_ms, duration_ms
    - Consolidated evidence (error types, attempt counts, duplicate hashes, etc.)
    - Executive summary (Mistral-small enhanced with deterministic fallback)
    - Unified remediation blueprint combining all fixes
    - Pre-formatted Markdown report ready for clipboard copy

    This is additive — individual per-finding Auto-Fix Patch endpoints remain unchanged.
    """
    try:
        return generate_workflow_bulk_diagnosis(query_id=trace_id)
    except (TraceNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        log.error("Error generating bulk diagnosis for %s: %s", trace_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to generate bulk diagnosis: {exc}") from exc
