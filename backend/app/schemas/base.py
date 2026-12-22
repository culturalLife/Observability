"""
app/schemas/base.py
--------------------
Shared base models and mixins for all API response schemas.

Rules:
  - No domain-specific fields here — only structural patterns.
  - All response schemas may optionally inherit from BaseAPIResponse.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pydantic import BaseModel, Field


class BaseAPIResponse(BaseModel):
    """Minimal base mixin for API responses — adds a server-side ISO timestamp."""

    response_time: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="ISO-8601 timestamp of when this response was generated",
    )
