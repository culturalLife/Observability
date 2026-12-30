"""
app/api/v1/routes/workflows.py
---------------------------------
GET /api/workflows                         — workflow definitions + execution list
GET /api/workflows/{execution_id}          — single execution detail
GET /api/workflows/metrics/{workflow_name} — per-workflow metrics

IMPORTANT: The metrics route MUST be registered before the {execution_id} route.
FastAPI matches paths top-to-bottom, so if {execution_id} were first, the literal
path /metrics/... would be captured as an execution_id parameter.

Route contract:
  - 503 on API key missing / Mistral unreachable
  - 404 on execution_id not found
  - 500 on unexpected errors
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import ExecutionNotFoundError, MistralAPIError, MistralRateLimitError
from app.services.telemetry.workflow_service import get_execution, get_metrics, get_workflows_list

router = APIRouter()


@router.get("/workflows", tags=["Workflows"])
def list_workflows(
    workflow_name: str | None = Query(None, description="Filter executions by workflow name"),
    status: str | None = Query(None, description="Filter executions by status (RUNNING, COMPLETED, FAILED, ...)"),
    page_size: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    """
    Returns all workflow definitions and their execution runs.

    Response:
    {
      "status": "ok",
      "total_workflows": N,
      "total_executions": N,
      "workflows": [ { id, name, display_name, description, archived, tags } ],
      "executions": [ { execution_id, workflow_name, status, duration_ms, nb_activities, nb_errors, started_at } ]
    }
    """
    try:
        return get_workflows_list(workflow_name=workflow_name, status=status, page_size=page_size)

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing workflows: {exc}") from exc


@router.get("/workflows/metrics/{workflow_name}", tags=["Workflows"])
def workflow_metrics(workflow_name: str) -> dict[str, Any]:
    """
    Returns execution metrics for a specific workflow name.

    Response:
    { "status": "ok" | "unavailable", "workflow_name": "...", "metrics": { ... } | null }
    """
    try:
        return get_metrics(workflow_name)

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching metrics for {workflow_name!r}: {exc}") from exc


@router.get("/workflows/{execution_id}", tags=["Workflows"])
def get_workflow_execution(execution_id: str) -> dict[str, Any]:
    """
    Returns full detail for a single workflow execution — span tree, agent graph, events.
    """
    try:
        return get_execution(execution_id)

    except ExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching execution {execution_id!r}: {exc}") from exc


@router.post("/workflows/{execution_id}/eval", tags=["Workflows"])
def evaluate_workflow(
    execution_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """
    Evaluates a single workflow execution using a specified judge_id.
    """
    from app.services.telemetry.workflow_service import evaluate_workflow_execution

    judge_id = payload.get("judge_id")
    if not judge_id:
        raise HTTPException(status_code=400, detail="Missing required 'judge_id' parameter in request body.")

    try:
        return evaluate_workflow_execution(execution_id=execution_id, judge_id=judge_id)

    except ExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error evaluating execution {execution_id!r}: {exc}") from exc

