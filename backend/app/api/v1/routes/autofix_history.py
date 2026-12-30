"""
app/api/v1/routes/autofix_history.py
--------------------------------------
REST endpoints for Auto-Fix history: one record per fix, with a timeline of its steps.

The backend writes records itself as fixes are proposed, verified, committed and opened as PRs
(app/services/autofix/fix_history.py). The only changes a client can make are dismissing a
fix and deleting a record.

GET    /api/autofix/history               — list records (most recently updated first)
GET    /api/autofix/history/{id}          — one record
POST   /api/autofix/history/dismiss       — dismiss the latest record of a fix
DELETE /api/autofix/history/{id}          — delete one record
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from pydantic import BaseModel, Field

from app.repositories import autofix_history_repository as repo
from app.repositories.autofix_history_repository import InvalidTransitionError
from app.schemas.autofix_history import DismissFixRequest
from app.services.autofix import fix_history
from app.services.autofix.post_merge_verifier import verify_open_records

log = logging.getLogger("mistral_obs.routes.autofix_history")
router = APIRouter(prefix="/autofix/history", tags=["Auto-Fix History"])


class CheckProdRequest(BaseModel):
    record_id: Optional[str] = Field(default=None, description="Optional single history record id to check")
    min_traces: int = Field(default=3, ge=1, le=100, description="Minimum post-merge traces before verified_in_prod")
    lookback_hours: int = Field(default=72, ge=1, le=720, description="Hours of spans to search")
    wait_minutes: Optional[int] = Field(
        default=None, ge=0, le=10080,
        description="Minutes after the merge before traces count (default AUTOFIX_PROD_WAIT_MINUTES)",
    )


@router.get("", response_model=List[Dict[str, Any]])
def list_history(
    limit: int = Query(default=500, ge=1, le=5000),
    status: Optional[str] = Query(default=None, description="Filter by status"),
    route: Optional[str] = Query(default=None, description="'code' or 'agent'"),
    source: Optional[str] = Query(default=None, description="'scan', 'token_efficiency' or 'cluster'"),
    trace_id: Optional[str] = Query(default=None, description="Filter by trace ID"),
):
    """History records, most recently updated first."""
    return repo.list_records(limit=limit, status=status, route=route, source=source, trace_id=trace_id)


@router.post("/dismiss", response_model=Dict[str, Any])
def dismiss_fix(body: DismissFixRequest):
    """Dismisses a fix. 404 when it has no record, 409 when it already shipped."""
    try:
        record = fix_history.dismiss(
            trace_id=body.trace_id,
            failing_component=body.failing_component,
            anomaly_category=body.anomaly_category,
            reason=body.reason,
        )
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not record:
        raise HTTPException(status_code=404, detail="This fix has no history record.")
    return record


@router.post("/check-prod", response_model=Dict[str, Any])
def check_prod_verification(body: CheckProdRequest):
    """Checks merged Auto-Fix PRs against post-merge traces and marks verified_in_prod or regressed."""
    try:
        return verify_open_records(
            record_id=body.record_id,
            min_traces=body.min_traces,
            lookback_hours=body.lookback_hours,
            wait_minutes=body.wait_minutes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        log.error("[autofix_history] check-prod failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Post-merge check failed: {exc}") from exc


@router.get("/{record_id}", response_model=Dict[str, Any])
def get_history_record(record_id: str):
    record = repo.get_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"History record {record_id!r} not found")
    return record


@router.delete("/{record_id}", response_model=Dict[str, Any])
def delete_history_record(record_id: str):
    if not repo.delete_record(record_id):
        raise HTTPException(status_code=404, detail=f"History record {record_id!r} not found")
    return {"deleted": record_id}
