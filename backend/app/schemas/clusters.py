"""
app/schemas/clusters.py
-----------------------
Pydantic request / response contracts for the v2 trace-level, LLM-first
observability clusters endpoints (/api/clusters/*).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator

from app.schemas.base import BaseAPIResponse

# ── Pipeline status ───────────────────────────────────────────────────────────

PipelineStatus = Literal["idle", "running", "done", "error"]

PIPELINE_STAGES = [
    "fetching",
    "rolling_up",
    "embedding",
    "triaging",
    "facet_extraction",
    "clustering",
    "done",
]


class ClusterStatusResponse(BaseAPIResponse):
    """Current state of the background clustering pipeline."""

    status: PipelineStatus
    stage: Optional[str] = Field(
        default=None,
        description="Current pipeline stage (fetching | rolling_up | embedding | triaging | facet_extraction | clustering | done)",
    )
    started_at: Optional[str] = Field(default=None, description="ISO-8601 timestamp when pipeline started")
    completed_at: Optional[str] = Field(default=None, description="ISO-8601 timestamp when pipeline finished")
    total_traces: Optional[int] = Field(default=None, description="Total traces processed in the last run")
    error_traces: Optional[int] = Field(default=None, description="Traces classified as anomalous/error")
    healthy_traces: Optional[int] = Field(default=None, description="Traces classified as healthy")
    error_rate_pct: Optional[float] = Field(default=None, description="Error trace percentage")
    error_clusters_count: Optional[int] = Field(default=None, description="Number of multi-trace clusters")
    unique_errors_count: Optional[int] = Field(default=None, description="Number of singleton unique errors")
    caught_by_rules: Optional[int] = Field(default=None, description="Traces caught by deterministic hard rules")
    caught_by_autoencoder: Optional[int] = Field(default=None, description="Traces caught by semi-supervised autoencoder")
    error: Optional[str] = Field(default=None, description="Error message if status == 'error'")

    # Legacy fields for backward compatibility
    total_spans: Optional[int] = None
    problematic_spans: Optional[int] = None
    macro_cluster_count: Optional[int] = None


# ── Trace summaries ───────────────────────────────────────────────────────────

class TraceSummary(BaseModel):
    """Summary record for a single rolled-up trace."""

    trace_id: str
    span_count: int = 1
    total_duration_ms: float = 0.0
    operations: List[str] = Field(default_factory=list)
    models: List[str] = Field(default_factory=list)
    tools_called: List[str] = Field(default_factory=list)
    is_error: bool = False
    flagged_by: Optional[str] = None
    rule_tags: List[str] = Field(default_factory=list)
    start_time: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    name: str = Field(default="", description="Root span name of the trace")
    workflow_name: str = Field(default="", description="Workflow the trace belongs to")

    @field_validator("start_time", mode="before")
    @classmethod
    def coerce_start_time(cls, v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        return str(v)


class TraceDetail(TraceSummary):
    """Full detail for one trace including spans and LLM extracted failure facet."""

    span_ids: List[str] = Field(default_factory=list)
    error_messages: List[str] = Field(default_factory=list)
    exception_types: List[str] = Field(default_factory=list)
    http_errors: List[int] = Field(default_factory=list)
    finish_reasons: List[str] = Field(default_factory=list)
    ae_recon_error: Optional[float] = None
    facet: Optional[Dict[str, Any]] = None


# ── Cluster summaries ─────────────────────────────────────────────────────────

class ClusterSummary(BaseModel):
    """Summary of a single semantic error cluster (multi-trace)."""

    cluster_id: str
    label: Optional[str] = Field(default=None, description="LLM-generated semantic failure label")
    description: Optional[str] = Field(default=None, description="One-sentence description of the failure pattern")
    is_unique_error: bool = False
    size: int = Field(..., description="Total trace count in this cluster")
    dominant_issue_type: str = ""
    dominant_category: Optional[str] = Field(default=None, description="LLM-assigned umbrella category for this cluster")
    affected_components: List[str] = Field(default_factory=list)
    representative_trace_id: str = ""
    first_seen: Optional[str] = Field(default=None, description="Start time of the earliest member trace")
    last_seen: Optional[str] = Field(default=None, description="Start time of the latest member trace")
    affected_workflows: List[str] = Field(default_factory=list, description="Workflows with a member trace")


class ClusterDetail(ClusterSummary):
    """Cluster detail including all member trace IDs."""

    trace_ids: List[str] = Field(default_factory=list)


class UniqueError(BaseModel):
    """A singleton anomaly (an isolated failure mode not meeting minimum cluster size)."""

    trace_id: str
    issue_type: str
    summary: str
    component: str
    root_cause: str
    category: Optional[str] = Field(default=None, description="LLM or heuristic umbrella category")
    name: str = Field(default="", description="Root span name of the trace")
    workflow_name: str = Field(default="", description="Workflow the trace belongs to")
    start_time: str = Field(default="", description="Start time of the trace")


# ── Pipeline Stats & Triage ───────────────────────────────────────────────────

class ClusterStatsResponse(BaseAPIResponse):
    """Statistics and distribution breakdown for the v2 clustering dashboard."""

    total_traces: int = 0
    error_traces: int = 0
    healthy_traces: int = 0
    error_rate_pct: float = 0.0
    caught_by_rules: int = 0
    caught_by_autoencoder: int = 0
    error_clusters: int = 0
    unique_errors: int = 0
    rule_tag_breakdown: Dict[str, int] = Field(default_factory=dict)
    model_distribution: Dict[str, int] = Field(default_factory=dict)
    operation_distribution: Dict[str, int] = Field(default_factory=dict)
    # Dynamic LLM-assigned category tree: { category -> { count, subcategories: { issue_type -> count } } }
    category_tree: Dict[str, Any] = Field(default_factory=dict, description="Hierarchical category breakdown from LLM facet extraction")
    window_start: Optional[str] = Field(default=None, description="Start time of the earliest trace the last run analysed")
    window_end: Optional[str] = Field(default=None, description="Start time of the latest trace the last run analysed")
    analysed_traces: int = Field(default=0, description="Traces the last run analysed, regardless of the requested window")


class RefreshResponse(BaseAPIResponse):
    """Response returned when triggering pipeline re-run."""

    triggered: bool
    message: str
    status: str


# ── Cluster AutoFix Bridge ───────────────────────────────────────────────────────────────

class ClusterAutoFixBridgeRequest(BaseModel):
    """Request to bridge a cluster anomaly into the GitOps AutoFix pipeline."""

    trace_id: str = Field(..., description="Representative trace ID from the cluster")
    cluster_id: Optional[str] = Field(default=None, description="Cluster ID (multi-trace cluster)")
    category: Optional[str] = Field(default=None, description="LLM-assigned umbrella category")
    issue_type: Optional[str] = Field(default=None, description="Specific issue type / subcategory")
    root_cause: Optional[str] = Field(default=None, description="Root cause from facet extraction")
    affected_component: Optional[str] = Field(default=None, description="Affected component: model | tool | api | etc")
    flagged_by: Optional[str] = Field(default=None, description="Detection layer: rules | autoencoder")
    rule_tags: Optional[List[str]] = Field(default=None, description="Rule tags that fired on this trace")
    cluster_label: Optional[str] = Field(default=None, description="Cluster label for remediation context")
    cluster_description: Optional[str] = Field(default=None, description="Cluster description for remediation context")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repo (owner/name)")
    custom_file_path: Optional[str] = Field(default=None, description="Optional manual override for target file")
    target_agent_id: Optional[str] = Field(default=None, description="Optional target Mistral agent ID")


class ClusterAutoFixBridgeResponse(BaseModel):
    """Response from the cluster AutoFix bridge."""

    status: str
    trace_id: str
    failing_component: str
    proposal: Dict[str, Any]
    redirect_url: str


class ClusterPoint(BaseModel):
    trace_id: str
    cluster_id: str
    cluster_label: Optional[str] = None
    x: float
    y: float
    z: float = 0.0
    duration_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    span_count: int = 1
    is_error: bool = False
    flagged_by: Optional[str] = None
    rule_tags: List[str] = Field(default_factory=list)
    ae_recon_error: Optional[float] = None
    component: str = "unknown"
    issue_type: str = ""
    start_time: str = ""


class ClusterPointsResponse(BaseAPIResponse):
    points: List[ClusterPoint]
    total: int


class GraphNode(BaseModel):
    id: str
    label: str
    type: Literal["cluster", "trace", "component"]
    cluster_id: Optional[str] = None
    component: Optional[str] = None
    size: float = 10.0
    is_error: bool = False
    details: Dict[str, Any] = Field(default_factory=dict)


class GraphLink(BaseModel):
    source: str
    target: str
    type: Literal["membership", "dependency", "similarity"]
    weight: float = 1.0


class ClusterGraphResponse(BaseAPIResponse):
    nodes: List[GraphNode]
    links: List[GraphLink]
