"""
app/api/v1/routes/logs.py
--------------------------
GET /api/logs — Log search & stream endpoint.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.services.telemetry.log_service import get_logs

router = APIRouter()


@router.get("/logs", tags=["Logs"])
def logs(
    page_size: int = Query(50, ge=1, le=200, description="Max logs to return"),
    severity: str | None = Query(None, description="Filter by log severity (info, debug, warn, error)"),
    service_name: str | None = Query(None, description="Filter by service name"),
) -> dict[str, Any]:
    """
    Returns filtered logs from Mistral Observability API.
    """
    try:
        result = get_logs(page_size=page_size, severity=severity, service_name=service_name)
        return {"status": "success", **result}
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error in logs route: {exc}") from exc
