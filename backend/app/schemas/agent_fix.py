"""
app/schemas/agent_fix.py
------------------------
Request models for the agent instruction fix routes (app/api/v1/routes/agent_fix.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ProposeAgentFixRequest(BaseModel):
    trace_id: str = Field(..., description="Trace whose evaluation flagged the agent")
    agent_id: str = Field(..., description="Mistral Platform agent id ('/v2/agents' UUID)")
    failing_component: str = Field(..., description="Span or agent name that failed")
    anomaly_category: str = Field(default="OTHER")
    eval_summary: List[Dict[str, Any]] = Field(default_factory=list, description="Judge verdicts for the trace")
    prerequisites: Optional[Dict[str, Any]] = Field(
        default=None, description="Card context: diagnosis, failing span payload, etc."
    )


class EvaluateAgentFixRequest(BaseModel):
    mode: Literal["matrix", "dspy"] = Field(default="matrix", description="'matrix' scores A/B; 'dspy' adds a GEPA-optimized variant D")
    metric_groups: Optional[List[str]] = Field(
        default=None,
        description="quality (always on), agentic, robustness, efficiency, safety. Default: quality only.",
    )
    variant_overrides: Optional[Dict[str, str]] = Field(
        default=None, description="Reviewer-edited instructions keyed by variant id ('A', 'B'); re-scored in this run"
    )


class ToolChoice(BaseModel):
    tool: str = Field(..., description="Name of the tool as the agent sees it")
    kind: Literal["real", "simulated"] = Field(
        ..., description="'real' runs the repository's code in the sandbox; 'simulated' does not"
    )
    target: Optional[str] = Field(
        default=None, description="'package.module:function' or 'package.module:Class.method'. Default: the drafted one"
    )
    style: Optional[Literal["kwargs", "name_and_args"]] = Field(
        default=None, description="'kwargs': fn(**arguments); 'name_and_args': fn(tool, arguments). Default: the drafted one"
    )


class ApproveToolListRequest(BaseModel):
    tools: List[ToolChoice] = Field(..., description="One choice for each tool of the drafted list")


class ApplyAgentFixRequest(BaseModel):
    variant_id: str = Field(..., description="Evaluated variant to upload ('A', 'B' or 'D')")
