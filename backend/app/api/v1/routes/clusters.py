"""
app/api/v1/routes/clusters.py
------------------------------
REST endpoints for the v2 trace-level, LLM-first Clusters dashboard.

Endpoints:
  GET  /api/clusters/status          → ClusterStatusResponse (auto-triggers if idle)
  GET  /api/clusters                 → List[ClusterSummary]
  GET  /api/clusters/{id}            → ClusterDetail
  GET  /api/clusters/{id}/traces     → List[TraceSummary]
  GET  /api/clusters/unique-errors   → List[UniqueError]
  GET  /api/clusters/traces          → List[TraceSummary] (paginated, ?error_only=true)
  GET  /api/clusters/traces/{id}     → TraceDetail
  GET  /api/clusters/stats           → ClusterStatsResponse
  GET  /api/clusters/points          → ClusterPointsResponse
  GET  /api/clusters/graph           → ClusterGraphResponse
  POST /api/clusters/refresh         → RefreshResponse (force re-run)
  POST /api/clusters/auto-fix        → ClusterAutoFixBridgeResponse
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, List

from fastapi import APIRouter, HTTPException, Query

from app.schemas.clusters import (
    ClusterAutoFixBridgeRequest,
    ClusterAutoFixBridgeResponse,
    ClusterDetail,
    ClusterGraphResponse,
    ClusterPoint,
    ClusterPointsResponse,
    ClusterStatsResponse,
    ClusterStatusResponse,
    ClusterSummary,
    GraphLink,
    GraphNode,
    RefreshResponse,
    TraceDetail,
    TraceSummary,
    UniqueError,
)
from app.services.clustering.cluster_service import (
    get_cluster,
    get_cluster_graph,
    get_cluster_points,
    get_cluster_state,
    get_cluster_traces,
    get_clusters,
    get_stats,
    get_trace_detail,
    get_traces,
    get_unique_errors,
    invalidate_cluster_cache,
    trigger_pipeline,
)


log = logging.getLogger("mistral_obs.routes.clusters")
router = APIRouter(prefix="/clusters", tags=["Clusters"])


def _format_start_time(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    return str(val)


def _state_to_status_response(state: Any) -> ClusterStatusResponse:
    result = state.result or {}
    stats = result.get("stats") or result.get("triage_report") or {}
    clusters = result.get("clusters") or {}
    unique_errors = result.get("unique_errors") or []

    def _iso(ts: float | None) -> str | None:
        if ts is None:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    total_traces = result.get("total_traces") or stats.get("total_traces") or len(result.get("traces", []))
    error_traces = stats.get("error_traces") or len(result.get("error_traces", []))
    healthy_traces = stats.get("healthy_traces", 0)
    error_rate = stats.get("error_rate_pct", 0.0)

    return ClusterStatusResponse(
        status=state.status,
        stage=state.stage,
        started_at=_iso(state.started_at),
        completed_at=_iso(state.completed_at),
        total_traces=total_traces if state.status == "done" else None,
        error_traces=error_traces if state.status == "done" else None,
        healthy_traces=healthy_traces if state.status == "done" else None,
        error_rate_pct=error_rate if state.status == "done" else None,
        error_clusters_count=len(clusters) if state.status == "done" else None,
        unique_errors_count=len(unique_errors) if state.status == "done" else None,
        caught_by_rules=stats.get("caught_by_rules") if state.status == "done" else None,
        caught_by_autoencoder=stats.get("caught_by_autoencoder") if state.status == "done" else None,
        error=state.error,
        # Legacy shims
        total_spans=result.get("total_spans", total_traces),
        problematic_spans=error_traces,
        macro_cluster_count=len(clusters) if state.status == "done" else None,
    )


def _is_pipeline_ready() -> bool:
    """Returns True if the pipeline has completed and produced a result."""
    state = get_cluster_state()
    return state.status == "done" and state.result is not None


# ── Pipeline Status & Control ─────────────────────────────────────────────────

@router.get("/status", response_model=ClusterStatusResponse)
def get_pipeline_status() -> ClusterStatusResponse:
    """Returns pipeline state; auto-triggers if idle."""
    state = get_cluster_state()
    if state.status == "idle":
        trigger_pipeline(force=False)
        state = get_cluster_state()
    return _state_to_status_response(state)


@router.post("/refresh", response_model=RefreshResponse)
def refresh_clusters() -> RefreshResponse:
    """Forces cache invalidation and kicks off a fresh pipeline execution."""
    state = get_cluster_state()
    if state.status == "running":
        raise HTTPException(status_code=409, detail="Clustering pipeline is already running.")
    invalidate_cluster_cache()
    triggered = trigger_pipeline(force=True)
    return RefreshResponse(
        triggered=triggered,
        message="v2 Clustering pipeline started in background." if triggered else "Pipeline already running.",
        status=get_cluster_state().status,
    )


# ── v2 Endpoints ──────────────────────────────────────────────────────────────

@router.get("", response_model=List[ClusterSummary])
def list_clusters(
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
) -> List[ClusterSummary]:
    """Returns sorted list of multi-trace error clusters."""
    if not _is_pipeline_ready():
        return []
    raw_clusters = get_clusters(hours)
    return [
        ClusterSummary(
            cluster_id=c["cluster_id"],
            label=c.get("label"),
            description=c.get("description"),
            is_unique_error=c.get("is_unique_error", False),
            size=c.get("size", 0),
            dominant_issue_type=c.get("dominant_issue_type", ""),
            dominant_category=c.get("dominant_category"),
            affected_components=c.get("affected_components", []),
            representative_trace_id=c.get("representative_trace_id", ""),
            first_seen=c.get("first_seen"),
            last_seen=c.get("last_seen"),
            affected_workflows=c.get("affected_workflows", []),
        )
        for c in raw_clusters
    ]


@router.get("/unique-errors", response_model=List[UniqueError])
def list_unique_errors(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
) -> List[UniqueError]:
    """Returns isolated singleton anomalies with LLM failure diagnosis."""
    if not _is_pipeline_ready():
        return []
    raw = get_unique_errors(limit=limit, offset=offset, hours=hours)
    return [
        UniqueError(
            trace_id=ue.get("trace_id", ""),
            issue_type=ue.get("issue_type", "Unique Error"),
            summary=ue.get("summary", ""),
            component=ue.get("component", "unknown"),
            root_cause=ue.get("root_cause", ""),
            category=ue.get("category"),
            name=ue.get("name", ""),
            workflow_name=ue.get("workflow_name", ""),
            start_time=_format_start_time(ue.get("start_time")),
        )
        for ue in raw
    ]


@router.get("/stats", response_model=ClusterStatsResponse)
def get_cluster_stats(
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
) -> ClusterStatsResponse:
    """Returns global breakdown of traces, error rates, AE metrics, and distributions."""
    if not _is_pipeline_ready():
        return ClusterStatsResponse()
    s = get_stats(hours)
    return ClusterStatsResponse(
        total_traces=s.get("total_traces", 0),
        error_traces=s.get("error_traces", 0),
        healthy_traces=s.get("healthy_traces", 0),
        error_rate_pct=s.get("error_rate_pct", 0.0),
        caught_by_rules=s.get("caught_by_rules", 0),
        caught_by_autoencoder=s.get("caught_by_autoencoder", 0),
        error_clusters=s.get("error_clusters", 0),
        unique_errors=s.get("unique_errors", 0),
        rule_tag_breakdown=s.get("rule_tag_breakdown", {}),
        model_distribution=s.get("model_distribution", {}),
        operation_distribution=s.get("operation_distribution", {}),
        category_tree=s.get("category_tree", {}),
        window_start=s.get("window_start"),
        window_end=s.get("window_end"),
        analysed_traces=s.get("analysed_traces", 0),
    )


@router.get("/traces", response_model=List[TraceSummary])
def list_traces(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    error_only: bool = Query(False),
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
) -> List[TraceSummary]:
    """Returns paginated trace summaries."""
    if not _is_pipeline_ready():
        return []
    raw = get_traces(limit=limit, offset=offset, error_only=error_only, hours=hours)
    return [
        TraceSummary(
            trace_id=t.get("trace_id", ""),
            span_count=t.get("span_count", 1),
            total_duration_ms=t.get("total_duration_ms", 0.0),
            operations=t.get("operations", []),
            models=t.get("models", []),
            tools_called=t.get("tools_called", []),
            is_error=t.get("is_error", False),
            flagged_by=t.get("flagged_by"),
            rule_tags=t.get("rule_tags", []),
            start_time=_format_start_time(t.get("start_time")),
            input_tokens=t.get("input_tokens", 0),
            output_tokens=t.get("output_tokens", 0),
            name=t.get("name", ""),
            workflow_name=t.get("workflow_name", ""),
        )
        for t in raw
    ]


@router.get("/traces/{trace_id}", response_model=TraceDetail)
def get_trace_by_id(trace_id: str) -> TraceDetail:
    """Returns full trace detail including spans, errors, and LLM extracted facet."""
    if not _is_pipeline_ready():
        raise HTTPException(status_code=503, detail="Pipeline data not ready yet.")
    t = get_trace_detail(trace_id)
    if not t:
        raise HTTPException(status_code=404, detail=f"Trace '{trace_id}' not found.")
    return TraceDetail(
        trace_id=t.get("trace_id", ""),
        span_count=t.get("span_count", 1),
        total_duration_ms=t.get("total_duration_ms", 0.0),
        operations=t.get("operations", []),
        models=t.get("models", []),
        tools_called=t.get("tools_called", []),
        is_error=t.get("is_error", False),
        flagged_by=t.get("flagged_by"),
        rule_tags=t.get("rule_tags", []),
        start_time=_format_start_time(t.get("start_time")),
        input_tokens=t.get("input_tokens", 0),
        output_tokens=t.get("output_tokens", 0),
        name=t.get("name", ""),
        workflow_name=t.get("workflow_name", ""),
        span_ids=t.get("span_ids", []),
        error_messages=t.get("error_messages", []),
        exception_types=t.get("exception_types", []),
        http_errors=t.get("http_errors", []),
        finish_reasons=t.get("finish_reasons", []),
        ae_recon_error=t.get("ae_recon_error"),
        facet=t.get("facet"),
    )


@router.get("/traces/{trace_id}/spans")
def get_trace_spans(trace_id: str) -> dict:
    """Returns all spans for a trace sorted chronologically for waterfall view."""
    from app.integrations.mistral.observability import fetch_spans_raw

    try:
        raw_spans = fetch_spans_raw(trace_id)
    except Exception as exc:
        log.warning("Failed to fetch spans for trace %s: %s", trace_id, exc)
        raw_spans = []

    spans = []
    for s in raw_spans:
        span_start = s.get("start_time") or s.get("created_at") or ""
        if isinstance(span_start, (datetime, date)):
            span_start = span_start.isoformat()

        error_msg = s.get("status_message") or s.get("error_type") or s.get("error_message") or ""
        status_val = str(s.get("status_code") or s.get("status") or "").lower()
        
        spans.append({
            "span_id": s.get("span_id") or s.get("id") or "",
            "parent_span_id": s.get("parent_span_id") or None,
            "operation_name": s.get("operation_name") or s.get("name") or "unknown",
            "service_name": s.get("service_name") or s.get("service") or "",
            "status": "error" if status_val == "error" or bool(error_msg) else "ok",
            "start_time": str(span_start),
            "duration_ms": round((s.get("duration_sec") or 0.0) * 1000, 2),
            "model": s.get("request_model") or s.get("model") or (s.get("span_attributes") or {}).get("request_model") or "",
            "input_tokens": int(s.get("usage_input_tokens") or s.get("input_tokens") or 0),
            "output_tokens": int(s.get("usage_output_tokens") or s.get("output_tokens") or 0),
            "error_message": error_msg,
            "kind": s.get("span_kind") or s.get("kind") or "internal",
            "attributes": {
                k: v for k, v in s.items()
                if k not in {
                    "span_id", "id", "parent_span_id", "operation_name", "name",
                    "service_name", "service", "status", "status_code", "start_time",
                    "created_at", "duration_sec", "duration_ns", "model", "input_tokens",
                    "output_tokens", "usage", "error_message", "exception_message",
                    "kind", "span_kind", "trace_id",
                }
            },
        })

    # Sort chronologically by start_time
    spans.sort(key=lambda sp: sp["start_time"])

    return {"trace_id": trace_id, "spans": spans, "total": len(spans)}


@router.get("/points", response_model=ClusterPointsResponse)
def get_points() -> ClusterPointsResponse:
    """Returns 2D/3D PCA spatial coordinate projection of all traces."""
    if not _is_pipeline_ready():
        return ClusterPointsResponse(points=[], total=0)
    raw_points = get_cluster_points()
    points = [
        ClusterPoint(
            trace_id=p["trace_id"],
            cluster_id=p["cluster_id"],
            cluster_label=p.get("cluster_label"),
            x=p["x"],
            y=p["y"],
            z=p.get("z", 0.0),
            duration_ms=p.get("duration_ms", 0.0),
            input_tokens=p.get("input_tokens", 0),
            output_tokens=p.get("output_tokens", 0),
            span_count=p.get("span_count", 1),
            is_error=p.get("is_error", False),
            flagged_by=p.get("flagged_by"),
            rule_tags=p.get("rule_tags", []),
            ae_recon_error=p.get("ae_recon_error"),
            component=p.get("component", "unknown"),
            issue_type=p.get("issue_type", ""),
            start_time=_format_start_time(p.get("start_time")),
        )
        for p in raw_points
    ]
    return ClusterPointsResponse(points=points, total=len(points))


@router.get("/graph", response_model=ClusterGraphResponse)
def get_graph() -> ClusterGraphResponse:
    """Returns topological node-edge network for Force-Directed visualization."""
    if not _is_pipeline_ready():
        return ClusterGraphResponse(nodes=[], links=[])
    raw_graph = get_cluster_graph()
    nodes = [
        GraphNode(
            id=n["id"],
            label=n["label"],
            type=n["type"],
            cluster_id=n.get("cluster_id"),
            component=n.get("component"),
            size=n.get("size", 10.0),
            is_error=n.get("is_error", False),
            details=n.get("details", {}),
        )
        for n in raw_graph.get("nodes", [])
    ]
    links = [
        GraphLink(
            source=l["source"],
            target=l["target"],
            type=l["type"],
            weight=l.get("weight", 1.0),
        )
        for l in raw_graph.get("links", [])
    ]
    return ClusterGraphResponse(nodes=nodes, links=links)


@router.get("/{cluster_id}", response_model=ClusterDetail)

def get_cluster_by_id(cluster_id: str) -> ClusterDetail:
    """Returns cluster detail with member trace IDs."""
    if not _is_pipeline_ready():
        raise HTTPException(status_code=503, detail="Pipeline data not ready yet.")
    c = get_cluster(cluster_id)
    if not c:
        raise HTTPException(status_code=404, detail=f"Cluster '{cluster_id}' not found.")
    return ClusterDetail(
        cluster_id=c["cluster_id"],
        label=c.get("label"),
        description=c.get("description"),
        is_unique_error=c.get("is_unique_error", False),
        size=c.get("size", 0),
        dominant_issue_type=c.get("dominant_issue_type", ""),
        dominant_category=c.get("dominant_category"),
        affected_components=c.get("affected_components", []),
        representative_trace_id=c.get("representative_trace_id", ""),
        trace_ids=c.get("trace_ids", []),
    )


@router.get("/{cluster_id}/traces", response_model=List[TraceSummary])
def get_traces_for_cluster(
    cluster_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
) -> List[TraceSummary]:
    """Returns trace summaries for a specific cluster."""
    if not _is_pipeline_ready():
        return []
    raw = get_cluster_traces(cluster_id, limit=limit, offset=offset, hours=hours)
    return [
        TraceSummary(
            trace_id=t.get("trace_id", ""),
            span_count=t.get("span_count", 1),
            total_duration_ms=t.get("total_duration_ms", 0.0),
            operations=t.get("operations", []),
            models=t.get("models", []),
            tools_called=t.get("tools_called", []),
            is_error=t.get("is_error", False),
            flagged_by=t.get("flagged_by"),
            rule_tags=t.get("rule_tags", []),
            start_time=_format_start_time(t.get("start_time")),
            input_tokens=t.get("input_tokens", 0),
            output_tokens=t.get("output_tokens", 0),
            name=t.get("name", ""),
            workflow_name=t.get("workflow_name", ""),
        )
        for t in raw
    ]


# ── Cluster AutoFix Bridge ────────────────────────────────────────────────────

@router.post("/auto-fix", response_model=ClusterAutoFixBridgeResponse)
def bridge_cluster_to_autofix(payload: ClusterAutoFixBridgeRequest) -> ClusterAutoFixBridgeResponse:
    """
    Bridges a cluster anomaly finding into the GitOps Auto-Fix pipeline.

    Routes through the in-process Mistral Remediation Agent (`codestral_service` / `mistralai-agents`)
    for diagnosis and prepares a verification/recommendation proposal via `gitops_service.propose_autofix`
    — the same path used by evaluations Auto-Fix Studio and token efficiency bridge.
    Returns a Codestral-enriched proposal ready for the AutoFix page.
    """
    failing_comp = (
        payload.affected_component
        or payload.cluster_label
        or f"cluster_{payload.cluster_id}"
    )

    anomaly_category = (
        payload.issue_type
        or payload.category
        or "CLUSTER_ANOMALY"
    )

    # A cluster anomaly on a Mistral cloud agent goes to the agent instruction route (Route A)
    target_agent_id = payload.target_agent_id
    if not target_agent_id and payload.affected_component:
        from app.services.autofix.agent_instruction_eval.agent_resolution import resolve_agent_id
        target_agent_id = resolve_agent_id(payload.trace_id, payload.affected_component)

    # Determine patch_type from rule_tags signals
    _rule_tags = payload.rule_tags or []
    if any(tag in _rule_tags for tag in ("exception", "explicit_error", "api_error", "http_error")):
        patch_type = "CODE_LOGIC_FIX"
    elif any(tag in _rule_tags for tag in ("truncated_output", "empty_response")):
        patch_type = "PROMPT_INSTRUCTION_FIX"
    else:
        patch_type = "CODE_LOGIC_FIX"

    eval_summary = [
        {
            "judge_name": "ClusterAnomalyAgent",
            "judge_id": anomaly_category,
            "verdict": "FAIL",
            "score": 0.0,
            "reasoning": (
                f"Cluster anomaly detected. "
                f"Category: {payload.category or 'Unknown'}. "
                f"Issue: {payload.issue_type or 'Unknown'}. "
                f"Root cause: {payload.root_cause or 'Not determined'}. "
                f"Detected by: {payload.flagged_by or 'unknown'}. "
                f"Rule tags: {', '.join(_rule_tags) or 'none'}."
            ),
            "category": "cluster_anomaly",
            "severity": "HIGH",
        }
    ]

    prerequisites = {
        "cluster_id": payload.cluster_id,
        "cluster_label": payload.cluster_label,
        "cluster_description": payload.cluster_description,
        "category": payload.category,
        "issue_type": payload.issue_type,
        "root_cause": payload.root_cause,
        "affected_component": payload.affected_component,
        "flagged_by": payload.flagged_by,
        "rule_tags": _rule_tags,
        "diagnosis": {
            "root_cause": payload.root_cause or f"Cluster anomaly: {anomaly_category}",
            "summary": (
                f"{payload.cluster_label or anomaly_category}: "
                f"{payload.root_cause or 'Cluster failure pattern detected.'}"
            ),
            "actionable_suggestion": (
                f"Investigate traces in cluster '{payload.cluster_label}' "
                f"(category: {payload.category}). "
                f"Detection layer: {payload.flagged_by or 'rules'}."
            ),
        },
        "patch_type": patch_type,
        "preventative_measures": [
            f"Add guardrails for {payload.issue_type or 'this failure mode'}",
            f"Monitor {payload.affected_component or 'affected component'} for recurrence",
            "Add structured error handling for this failure pattern",
        ],
        "is_cluster_anomaly": True,
    }

    try:
        from app.core.config import DEFAULT_GITHUB_REPO
        from app.services.autofix.gitops_service import get_gitops_service

        svc = get_gitops_service()
        proposal = svc.propose_autofix(
            trace_id=payload.trace_id,
            failing_component=failing_comp,
            anomaly_category=anomaly_category,
            eval_summary=eval_summary,
            prerequisites=prerequisites,
            target_repo=payload.target_repo or DEFAULT_GITHUB_REPO,
            custom_file_path=payload.custom_file_path,
            target_agent_id=target_agent_id,
        )

        proposal.setdefault("trace_id", payload.trace_id)
        proposal.setdefault("failing_component", failing_comp)
        proposal.setdefault("anomaly_category", anomaly_category)
        proposal["is_cluster_anomaly"] = True
        proposal["cluster_category"] = payload.category
        proposal["cluster_issue_type"] = payload.issue_type
        proposal.setdefault("verbal_diagnosis", payload.root_cause or f"Cluster anomaly: {anomaly_category}")
        proposal.setdefault("verbal_fix", f"Remediate {anomaly_category} in {failing_comp}")

        return ClusterAutoFixBridgeResponse(
            status="SUCCESS",
            trace_id=payload.trace_id,
            failing_component=failing_comp,
            proposal=proposal,
            redirect_url=f"/evaluations?trace_id={payload.trace_id}&source=cluster_anomaly",
        )
    except Exception as exc:
        log.error("Error in cluster autofix bridge for %s: %s", payload.trace_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to propose cluster auto-fix: {exc}") from exc
