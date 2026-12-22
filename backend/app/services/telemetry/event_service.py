"""
app/services/telemetry/event_service.py
---------------------------------------
Business logic layer for Mistral Chat Completion Events.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.integrations.mistral import events as events_integration

log = logging.getLogger("mistral_obs.services.event")


def get_events_search(
    search_params: Optional[Dict[str, Any]] = None,
    page_size: int = 50,
    cursor: Optional[str] = None,
    environment: Optional[str] = None,
) -> dict[str, Any]:
    """
    Returns searched chat completion events.
    """
    _origin = "app.services.telemetry.event_service.get_events_search"
    res = events_integration.search_events(
        search_params=search_params,
        page_size=page_size,
        cursor=cursor,
        environment=environment,
    )
    events = res.get("events", [])
    log.debug("[%s] Returned %d events (source=%s).", _origin, len(events), res.get("source"))
    return {
        "status": "ok",
        "count": len(events),
        "events": events,
        "cursor": res.get("cursor"),
        "source": res.get("source"),
    }


def get_event_detail(event_id: str) -> dict[str, Any]:
    """
    Returns single event details by ID.
    """
    _origin = "app.services.telemetry.event_service.get_event_detail"
    event = events_integration.fetch_event(event_id)
    log.debug("[%s] Fetched event detail for %r.", _origin, event_id)
    return {"status": "ok", "event": event}
