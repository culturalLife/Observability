"""
app/api/v1/routes/traces.py
------------------------------
GET /api/traces                    — paginated trace list
GET /api/traces/{trace_id}         — single trace with embedded spans
GET /api/traces/{trace_id}/spans   — waterfall span list

Route contract:
  - 503 on API key missing / Mistral unreachable
  - 404 on trace_id not found
  - 500 on unexpected errors
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.config import TRACES_LIST_SIZE
from app.core.exceptions import MistralAPIError, MistralRateLimitError, TraceNotFoundError
from app.services.telemetry.trace_service import get_spans, get_trace, get_traces

router = APIRouter()


@router.get("/traces", tags=["Traces & Spans"])
def list_traces(
    page_size: int = Query(default=TRACES_LIST_SIZE, ge=1, le=200, description="Number of traces to return"),
    service_name: str | None = Query(default=None, description="Filter by service name (substring match)"),
    status: str | None = Query(default=None, description="Filter by status: 'ok' or 'error'"),
    environment: str | None = Query(default=None, description="Filter by environment (see GET /api/filters)"),
    hours: int | None = Query(default=None, ge=1, le=720, description="Only traces started in the last N hours"),
    model: str | None = Query(default=None, description="Only traces that used this model"),
    q: str | None = Query(default=None, description="Substring match on trace id or root name"),
    fresh: bool = Query(default=False, description="Bypass the trace cache and re-fetch from Mistral (live tail)"),
) -> dict[str, Any]:
    """
    Returns a list of recent traces from the Mistral Observability API.

    Response:
    { "status": "success", "total": N, "traces": [ { trace_id, root, duration_ms, nb_spans, status, started_at } ] }
    """
    try:
        result = get_traces(
            page_size=page_size, service_name=service_name, status=status,
            environment=environment, hours=hours, model=model, q=q, fresh=fresh,
        )
        return {"status": "success", **result}

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing traces: {exc}") from exc


@router.get("/traces/{trace_id}", tags=["Traces & Spans"])
def get_trace_detail(trace_id: str) -> dict[str, Any]:
    """
    Returns a single trace with its full span waterfall embedded.

    Response:
    { "status": "success", "trace": { trace_id, root, duration_ms, nb_spans, status, started_at, spans: [...] } }
    """
    try:
        result = get_trace(trace_id)
        return {"status": "success", **result}

    except TraceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching trace {trace_id!r}: {exc}") from exc


@router.get("/traces/{trace_id}/spans", tags=["Traces & Spans"])
def get_trace_spans(trace_id: str) -> dict[str, Any]:
    """
    Returns all spans for a trace, shaped for the waterfall component.
    """
    try:
        result = get_spans(trace_id)
        return {"status": "success", **result}

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching spans for {trace_id!r}: {exc}") from exc


@router.post("/traces/{trace_id}/eval", tags=["Traces & Spans"])
def evaluate_trace(
    trace_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Evaluates a single trace run across the entire registered suite of judges.
    Reconstructs the hierarchical span tree and runs all active judges.
    """
    from app.services.telemetry.trace_service import evaluate_trace_suite

    judge_ids = payload.get("judge_ids") if payload else None

    try:
        return evaluate_trace_suite(trace_id=trace_id, judge_ids=judge_ids)

    except TraceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error evaluating trace {trace_id!r}: {exc}") from exc

