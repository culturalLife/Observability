"""
app/schemas/evaluations.py
--------------------------
Request models for the batch trace evaluation routes (app/api/v1/routes/evaluations.py).
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class BatchEvaluationRequest(BaseModel):
    count: int = Field(default=10, ge=1, le=50, description="Number of recent traces to fetch and evaluate")
    service_name: Optional[str] = Field(default=None, description="Optional service/root span name filter")
    status: Optional[str] = Field(default=None, description="Optional status filter ('ok' or 'error')")
    target_trace_id: Optional[str] = Field(default=None, description="Optional specific trace ID to evaluate")
    selected_judge_ids: Optional[List[str]] = Field(default=None, description="Optional specific judge IDs/names to run")
    selected_detector_ids: Optional[List[str]] = Field(default=None, description="Optional specific token detector IDs to run")
    evaluation_packages: Optional[List[str]] = Field(default=None, description="Optional evaluation packages: 'generic_quality', 'token_efficiency'")
