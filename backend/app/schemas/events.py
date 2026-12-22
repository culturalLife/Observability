"""
app/schemas/events.py
---------------------
Request models for the Chat Completion Events routes (app/api/v1/routes/events.py).
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class SearchEventsRequest(BaseModel):
    search_params: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional filter criteria dict",
    )
    cursor: Optional[str] = Field(default=None, description="Pagination cursor")
