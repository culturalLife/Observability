"""
app/schemas/tokens.py
---------------------
Pydantic contracts for the Token Efficiency Agent API.
Pure token metrics — strictly no dollar/pricing/cost fields.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class TokenFinding(BaseModel):
    finding_id: str = Field(..., description="Deterministic finding ID across requests")
    finding_type: Literal[
        "RUNAWAY_RETRIES",
        "FAILED_EXECUTIONS",
        "EXPENSIVE_PROMPT",
        "REDUNDANT_CALLS",
        "OVER_PROVISIONED_MODEL",
        "CONTEXT_GROWTH_LEAK",
        "TOOL_CALL_AMPLIFICATION",
        "CACHE_COLLAPSE",
    ]
    subtype: Literal["FINDING", "OBSERVATION"] = "FINDING"
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    title: str
    affected_component: str
    affected_spans: int
    affected_traces: int

    # Pure token metrics
    wasted_tokens: int = Field(default=0, description="Measured token waste")
    # Internal ledger: how much of each span's tokens this finding counts as waste.
    # Used to stop two findings counting the same tokens and to attribute waste to
    # workflows span by span. Not part of the API response.
    waste_by_span: Dict[str, int] = Field(default_factory=dict, exclude=True)
    total_tokens_consumed: Optional[int] = Field(
        default=None, description="Total tokens consumed on flagged spans (for observations)"
    )

    # Prompt percentile metrics (D4)
    token_p50: Optional[int] = None
    token_p90: Optional[int] = None
    token_p95: Optional[int] = None
    token_p99: Optional[int] = None
    p95_p50_ratio: Optional[float] = None
    token_role_breakdown: Optional[Dict[str, int]] = None

    projection_basis: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    remediation_hint: str
    related_findings: List[str] = Field(default_factory=list)
    auto_fixable: bool = False
    created_at: str


class WorkflowSummary(BaseModel):
    workflow_name: str
    total_tokens: int
    wasted_tokens: int
    waste_pct: float
    execution_count: int
    finding_count: int
    sample_trace_id: Optional[str] = None
    estimated_wasted_tokens: int = Field(
        default=0, description="Sum of the detectors' waste estimates before capping at the workflow's measured tokens"
    )
    waste_capped: bool = Field(
        default=False, description="True when the estimates exceeded the measured tokens and were capped"
    )


class TokenBreakdownResponse(BaseModel):
    window: str
    total_tokens_analyzed: int
    total_wasted_tokens: int
    efficiency_score_pct: float
    tokens_per_execution_p50: int
    total_spans_analyzed: int
    llm_spans_count: int
    tokens_by_model: Dict[str, int]
    tokens_by_agent: Dict[str, int]
    tokens_by_workflow: Dict[str, int]
    top_workflows_by_waste: List[WorkflowSummary] = Field(default_factory=list)
    token_time_series: List[Dict[str, Any]]
    findings_summary: Dict[str, int]
    sampling_notice: str

    # ── Advanced Token Behavior KPIs ──────────────────────────────────────────
    cache_hit_rate_pct: Optional[float] = Field(
        default=None, description="Cache hit rate as % of total input tokens (None if no cache present)"
    )
    cache_read_tokens: int = Field(default=0, description="Tokens read from cache")
    cache_creation_tokens: int = Field(default=0, description="Tokens used to create cache")
    avg_tokens_per_turn: Optional[float] = Field(
        default=None, description="Average tokens consumed per LLM turn"
    )
    subagent_token_ratio_pct: Optional[float] = Field(
        default=None, description="Percentage of tokens consumed by subagents vs orchestrator"
    )
    estimated_wasted_tokens: int = Field(
        default=0, description="Sum of every finding's waste estimate, before capping at measured tokens"
    )
    orchestrator_tokens: int = Field(default=0, description="Tokens consumed by top-level orchestrator agent")
    subagent_tokens: int = Field(default=0, description="Tokens consumed by subagents / delegated workers")


class TokenFindingsListResponse(BaseModel):
    findings: List[TokenFinding]
    total_findings: int
    total_wasted_tokens: int
    sampling_notice: str


class TokenSpanTreeNode(BaseModel):
    span_id: str
    parent_span_id: Optional[str] = None
    trace_id: str
    name: str
    kind: str = "internal"  # "llm" | "tool" | "agent" | "internal"
    status: str = "ok"  # "ok" | "error"
    start_ms: int = 0
    duration_ms: int = 0
    model: Optional[str] = None
    input_tokens: Optional[int] = 0
    output_tokens: Optional[int] = 0
    cache_read_tokens: Optional[int] = 0
    cache_write_tokens: Optional[int] = 0
    wasted_tokens: Optional[int] = 0
    agent_name: Optional[str] = None
    tool_name: Optional[str] = None
    error_message: Optional[str] = None
    prompt_snippet: Optional[str] = None
    finding_ids: List[str] = Field(default_factory=list)
    finding_types: List[str] = Field(default_factory=list)
    attributes: Dict[str, Any] = Field(default_factory=dict)
    children: List[TokenSpanTreeNode] = Field(default_factory=list)


class TraceTokenDeepDiveResponse(BaseModel):
    query_id: str
    resolved_trace_id: str
    execution_id: Optional[str] = None
    workflow_name: str
    status: str
    total_spans: int
    total_duration_ms: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    wasted_tokens: int
    efficiency_score_pct: float
    findings: List[TokenFinding]
    tree: List[TokenSpanTreeNode]
    sampling_notice: str
    # Populated when trace has errors but structural detectors find 0 findings.
    # Contains LLM-generated reasoning about what caused the failure.
    llm_root_cause: Optional[str] = None


class TokenAutoFixBridgeRequest(BaseModel):
    trace_id: str = Field(..., description="Observed Trace or Execution ID")
    finding_id: Optional[str] = Field(default=None, description="Optional Finding ID to bridge")
    failing_component: Optional[str] = Field(default=None, description="Failing component or activity")
    anomaly_category: Optional[str] = Field(default="TOKEN_INEFFICIENCY", description="Anomaly category")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repo")
    custom_file_path: Optional[str] = Field(default=None, description="Optional manual override file path")
    target_agent_id: Optional[str] = Field(default=None, description="Optional target Mistral agent ID")


class TokenAutoFixBridgeResponse(BaseModel):
    status: str
    trace_id: str
    failing_component: str
    proposal: Dict[str, Any]
    redirect_url: str


class PinpointedIssueDetail(BaseModel):
    """A single issue pinpointed to its exact location in the execution tree, with verbal diagnosis and fix."""
    step_index: int = Field(..., description="Chronological order of this issue in the workflow (1-based)")
    finding_id: str
    finding_type: str
    severity: str
    title: str
    affected_component: str
    span_id: Optional[str] = Field(default=None, description="Exact OTel span_id of the offending span")
    span_name: Optional[str] = Field(default=None, description="OTel span operation name")
    agent_name: Optional[str] = Field(default=None, description="Agent name that owns this span")
    offset_ms: Optional[int] = Field(default=None, description="Start offset in ms from workflow start")
    duration_ms: Optional[int] = Field(default=None, description="Duration of the flagged span in ms")
    wasted_tokens: int = 0
    verbal_diagnosis: str = Field(..., description="Plain-English explanation of what went wrong and why")
    verbal_fix: str = Field(..., description="Plain-English instructions for exactly how to fix this issue")
    evidence_summary: Dict[str, Any] = Field(default_factory=dict)


class WorkflowHolisticDiagnosisResponse(BaseModel):
    """
    Aggregated bulk diagnosis for an entire workflow execution.
    Provides verbal diagnoses + verbal fixes for ALL detected issues in a single response,
    with exact execution-tree location data for each issue.
    """
    trace_id: str
    workflow_name: str
    status: str
    total_spans: int
    total_wasted_tokens: int
    efficiency_score_pct: float
    issue_count: int
    executive_summary: str = Field(
        ...,
        description="High-level verbal summary of how the issues chain together in this execution"
    )
    path_narrative: str = Field(
        ...,
        description="Step-by-step description of the workflow path with issue locations annotated"
    )
    pinpointed_issues: List[PinpointedIssueDetail] = Field(
        ...,
        description="Chronologically ordered list of all issues with exact location and verbal fixes"
    )
    unified_verbal_fix: str = Field(
        ...,
        description="Consolidated multi-step action plan to fix all issues together for a clean next run"
    )
    markdown_report: str = Field(
        ...,
        description="Pre-formatted Markdown report ready for clipboard copy — complete developer spec"
    )


TokenSpanTreeNode.model_rebuild()
