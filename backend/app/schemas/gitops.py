"""
app/schemas/gitops.py
---------------------
Request and data models for Auto-Fix and GitOps routes (app/api/v1/routes/gitops.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

_SOURCE_DESCRIPTION = (
    "Where the finding came from, recorded in Auto-Fix history: "
    "'scan' (judge scan), 'token_efficiency' or 'cluster'"
)


class ProposeFixRequest(BaseModel):
    trace_id: str = Field(..., description="Observed Trace or Execution ID")
    failing_component: str = Field(..., description="Component or agent that failed evaluation")
    anomaly_category: Optional[str] = Field(default="OTHER", description="Anomaly category from diagnosis")
    eval_summary: Optional[List[Dict[str, Any]]] = Field(default_factory=list, description="Judge evaluations")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repo")
    custom_file_path: Optional[str] = Field(default=None, description="Manual override path to target file")
    custom_function: Optional[str] = Field(
        default=None, description="Function (or Class.method) to fix in custom_file_path; default: its first public function",
    )
    prerequisites: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Full trace evaluation bundle: diagnosis, prerequisites, remediation proposal, etc.",
    )
    target_agent_id: Optional[str] = Field(
        default=None,
        description=(
            "Mistral Platform Agent ID ('/v2/agents' UUID). When provided, routes to the agent "
            "instruction fix path (Route A) instead of the code fix path."
        ),
    )
    source: Optional[str] = Field(default="scan", description=_SOURCE_DESCRIPTION)


class VerifyFixRequest(BaseModel):
    """Verify a proposed code fix with the pytest engine (Route B)."""

    target_file: str = Field(..., description="Repo-relative path of the file to fix")
    failing_component: str = Field(..., description="Failing span / component name")
    trace_id: str = Field(default="", description="Trace or workflow execution id the replay data is taken from")
    root_cause: Optional[str] = Field(default="", description="Diagnosis from the proposal")
    actionable_fix: Optional[str] = Field(default="", description="Recommended fix in words, from the proposal")
    verbal_diagnosis: Optional[str] = Field(default="", description="Alternative diagnosis text (used when root_cause is empty)")
    anomaly_category: Optional[str] = Field(default=None, description="Anomaly category (also finds the history record)")
    patch_type: Optional[str] = Field(default="CODE_LOGIC_FIX", description="Patch category from the proposal")
    callable_metadata: Optional[Dict[str, Any]] = Field(
        default=None, description="function_name / module_path of the target, from the proposal",
    )
    custom_repo_path: Optional[str] = Field(default=None, description="Local checkout to verify against (default LOCAL_REPO_PATH)")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repo for pre-flight remote base check")
    check_remote_base: Optional[bool] = Field(
        default=None, description="Check remote base_sha256 before Vibe runs (defaults to AUTOFIX_CHECK_REMOTE_BASE)",
    )
    allow_multi_target: bool = Field(
        default=False, description="Opt in to editing multiple allowlisted functions/files derived from the trace or allowed_targets",
    )
    allowed_targets: List[Dict[str, str]] = Field(
        default_factory=list, description="Explicit allowlist of {'file': ..., 'function': ...} targets when allow_multi_target is true",
    )
    stack_on_run_id: Optional[str] = Field(
        default=None,
        description="Verify on top of an earlier, not yet applied run (another fix in the same file)",
    )
    target_agent_id: Optional[str] = Field(
        default=None, description="Rejected: agent instruction fixes are evaluated in the agent fix card (Route A)",
    )
    code_fix: Optional[Dict[str, Any]] = Field(default_factory=dict, description="The proposal's code_fix (history only)")
    source: Optional[str] = Field(default=None, description=_SOURCE_DESCRIPTION)


class ApplyFixRequest(BaseModel):
    trace_id: str = Field(..., description="Observed Trace or Execution ID")
    failing_component: str = Field(..., description="Component that failed evaluation")
    verification_run_id: str = Field(..., description="run_id returned by verify-fix: the files committed come from it")
    reviewed_unverified: bool = Field(
        default=False,
        description="Required for runs at level unverified_patch: a person reviewed the diff",
    )
    proposal: Dict[str, Any] = Field(default_factory=dict, description="The proposal (commit title and history)")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repository. Defaults to .env setting.")
    anomaly_category: Optional[str] = Field(default=None, description="Anomaly category, used to find the fix's history record")
    source: Optional[str] = Field(default=None, description=_SOURCE_DESCRIPTION)


class GeneratePrRequest(BaseModel):
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repository. Defaults to .env setting.")
    pr_title: str = Field(..., description="Title of the PR")
    pr_body: str = Field(..., description="Body/description of the PR")
    verification_run_ids: List[str] = Field(
        default_factory=list, description="Verified runs whose evidence (tests, gates) is appended to the body",
    )


class BulkFixItem(BaseModel):
    trace_id: str = Field(..., description="Trace or Execution ID for this fix")
    failing_component: str = Field(..., description="Component that failed evaluation")
    verification_run_id: str = Field(..., description="run_id returned by verify-fix for this fix")
    reviewed_unverified: bool = Field(default=False, description="See ApplyFixRequest.reviewed_unverified")
    proposal: Dict[str, Any] = Field(default_factory=dict, description="The proposal (commit title and history)")
    anomaly_category: Optional[str] = Field(default=None, description="Anomaly category, used to find the fix's history record")


class BulkApplyFixRequest(BaseModel):
    fixes: List[BulkFixItem] = Field(..., description="Ordered list of verified fixes to commit and bundle into one PR")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repository. Defaults to .env setting.")
    pr_title: Optional[str] = Field(default=None, description="Optional PR title override")


# ===========================================================================
# BATCH PROPOSE
# ===========================================================================

class BatchErrorSpec(BaseModel):
    trace_id: str = Field(..., description="Unique trace identifier for this error")
    failing_component: str = Field(..., description="Span or function component that failed")
    anomaly_category: Optional[str] = Field(default="OTHER", description="Category of anomaly observed")
    eval_summary: Optional[List[Dict[str, Any]]] = Field(default_factory=list, description="Scorecard from evaluator judges")
    prerequisites: Optional[Dict[str, Any]] = Field(default=None, description="Span telemetry or trace context")
    custom_file_path: Optional[str] = Field(default=None, description="Explicit target file path if known")
    target_agent_id: Optional[str] = Field(default=None, description="Agent ID if this is a cloud agent error (/v2/agents UUID)")


class BatchProposeFixRequest(BaseModel):
    errors: List[BatchErrorSpec] = Field(..., min_length=1, max_length=20, description="List of errors to diagnose")
    target_repo: Optional[str] = Field(default=None, description="Target GitHub repository (owner/repo). Defaults to .env setting.")
    batch_size: Optional[int] = Field(default=None, description="Override AUTOFIX_BATCH_SIZE for this request")
    source: Optional[str] = Field(default="scan", description=_SOURCE_DESCRIPTION)


class BatchProposeFixResponse(BaseModel):
    status: str = Field(..., description="'completed' | 'partial' | 'failed'")
    total_errors: int = Field(..., description="Number of input errors")
    batch_count: int = Field(..., description="Number of sub-batches executed")
    proposals: List[Dict[str, Any]] = Field(
        ..., description="One proposal per input error, in input order; error_index is the 1-based input position",
    )
