"""
app/schemas/autofix_history.py
------------------------------
Request models for the Auto-Fix history routes (app/api/v1/routes/autofix_history.py).
History records themselves are written by the backend; see app/services/autofix/fix_history.py.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class DismissFixRequest(BaseModel):
    trace_id: str = Field(..., description="Trace or execution ID of the fix")
    failing_component: str = Field(..., description="Component the fix targets")
    anomaly_category: Optional[str] = Field(default=None, description="Anomaly category, when known")
    reason: Optional[str] = Field(default=None, max_length=1000, description="Why the fix was dismissed")
