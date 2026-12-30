"""
app/api/v1/routes/filters.py
------------------------------
GET /api/filters  —  Values for the dashboard's global filter controls.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.services.telemetry.filters import filter_options
from app.services.telemetry.trace_service import get_raw_traces

router = APIRouter()


@router.get("/filters", tags=["Filters"])
def filters() -> dict[str, Any]:
    """
    Returns the environments and models seen on recent traces.

    Response:
    { "status": "ok", "environments": ["unset", ...], "models": ["mistral-small-latest", ...] }
    """
    try:
        return {"status": "ok", **filter_options(get_raw_traces())}
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing filters: {exc}") from exc
