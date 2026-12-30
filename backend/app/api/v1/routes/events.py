"""
app/api/v1/routes/events.py
----------------------------
FastAPI route module for Mistral Chat Completion Events.

POST /api/events/search                                  — Search events
POST /api/v1/observability/chat-completion-events/search — Alias for standard endpoint
GET  /api/events/{event_id}                              — Get event details
"""

from __future__ import annotations

from typing import Any, Optional
from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.schemas.events import SearchEventsRequest
from app.services.telemetry.event_service import get_event_detail, get_events_search

router = APIRouter()


@router.post("/events/search", tags=["Events"])
@router.post("/v1/observability/chat-completion-events/search", tags=["Events"])
def search_events_route(
    payload: Optional[SearchEventsRequest] = None,
    page_size: int = Query(50, ge=1, le=200),
    environment: str | None = Query(None, description="Filter by environment (see GET /api/filters)"),
) -> dict[str, Any]:
    """
    Searches chat completion events.
    """
    try:
        search_params = payload.search_params if payload else None
        cursor = payload.cursor if payload else None
        return get_events_search(
            search_params=search_params,
            page_size=page_size,
            cursor=cursor,
            environment=environment,
        )
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error searching events: {exc}") from exc


@router.get("/events/{event_id}", tags=["Events"])
def get_event_route(event_id: str) -> dict[str, Any]:
    """
    Returns single event details by ID.
    """
    try:
        return get_event_detail(event_id)
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching event {event_id!r}: {exc}") from exc
