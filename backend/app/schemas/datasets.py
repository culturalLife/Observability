"""
app/schemas/datasets.py
-----------------------
Request models for the Observability Datasets routes (app/api/v1/routes/datasets.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CreateDatasetRequest(BaseModel):
    name: str = Field(..., description="Dataset name")
    description: str = Field(..., description="Purpose or description of this dataset")


class UpdateDatasetRequest(BaseModel):
    name: Optional[str] = Field(default=None, description="Updated dataset name")
    description: Optional[str] = Field(default=None, description="Updated dataset description")


class CreateRecordRequest(BaseModel):
    messages: List[Dict[str, Any]] = Field(
        ...,
        description="Prompt conversation messages e.g. [{'role': 'user', 'content': '...'}]",
    )
    expected: Optional[str] = Field(default=None, description="Expected response ground truth string")
    difficulty: Optional[str] = Field(default=None, description="Optional difficulty rating or label")
    properties: Optional[Dict[str, Any]] = Field(default=None, description="Additional custom metadata properties")
