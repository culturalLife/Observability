"""
app/schemas/annotations.py
--------------------------
Request models for the annotation routes (app/api/v1/routes/annotations.py).
"""

from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator


class VerdictContext(BaseModel):
    """The verdict being rated, as the reviewer saw it."""

    judge_name: str = Field(..., max_length=300)
    verdict: Union[float, str] = Field(..., description="The judge's label or score")
    analysis: Optional[str] = Field(default=None, max_length=20_000)
    trace_id: Optional[str] = Field(
        default=None,
        description="Raw trace id, used to rebuild the judge input when the scan's copy is gone "
        "(the execution id can be a business id such as a claim id).",
    )
    judge_version: Optional[int] = Field(
        default=None, ge=1, description="Scorer version that gave the verdict; re-runs use the same version"
    )


class CardContext(BaseModel):
    """The fix card being rated, as the reviewer saw it."""

    failing_component: str = Field(..., min_length=1, max_length=500)
    anomaly_category: Optional[str] = Field(default=None, max_length=200)
    diagnosis: Optional[str] = Field(default=None, max_length=8000)
    suggested_fix: Optional[str] = Field(default=None, max_length=8000)
    target: Optional[str] = Field(default=None, max_length=1000, description="Target file or agent")
    history_id: Optional[str] = Field(default=None, description="Auto-Fix history record of this fix")


class SaveAnnotationRequest(BaseModel):
    target_type: Literal["judge_verdict", "fix_card"]
    target_id: str = Field(..., min_length=1, max_length=500, description="Execution id (verdict) or trace id (fix card)")
    sub_id: Optional[str] = Field(default=None, max_length=500, description="Judge id; fix cards derive it from `card`")
    rating: Literal["agree", "partial", "disagree"]
    comment: Optional[str] = Field(default=None, max_length=4000)
    corrected_verdict: Optional[Union[float, str]] = Field(
        default=None, description="The verdict the reviewer thinks is right (Partial or Disagree only)"
    )
    verdict: Optional[VerdictContext] = Field(default=None, description="Required the first time a verdict is rated")
    card: Optional[CardContext] = Field(default=None, description="Required for fix cards")

    @model_validator(mode="after")
    def _target_fields(self) -> "SaveAnnotationRequest":
        if self.target_type == "judge_verdict" and not self.sub_id:
            raise ValueError("sub_id (the judge id) is required for a judge verdict")
        if self.target_type == "fix_card" and self.card is None:
            raise ValueError("card is required for a fix card")
        return self
