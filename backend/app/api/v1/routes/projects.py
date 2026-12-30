"""
app/api/v1/routes/projects.py
--------------------------------
GET /api/projects                 — every project (workflow) with trace stats + workspace totals
GET /api/projects/{project_name}  — one project with its traces (workflow runs)

A project is a workflow; a trace of the project is one run of that workflow.
Trace detail stays on GET /api/workflows/{execution_id}.

Route contract:
  - 503 on API key missing / Mistral unreachable
  - 404 on project not found
  - 500 on unexpected errors
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import MistralAPIError, MistralRateLimitError, ProjectNotFoundError
from app.services.telemetry.project_service import get_project, get_projects

router = APIRouter()


@router.get("/projects", tags=["Projects"])
def list_projects(
    hours: int | None = Query(None, ge=1, le=720, description="Only count traces started in the last N hours"),
    environment: str | None = Query(None, description="Only count traces of one environment (see GET /api/filters)"),
) -> dict[str, Any]:
    """
    Returns all projects and workspace-wide totals for the dashboard.

    Response:
    {
      "status": "ok",
      "summary": { total_projects, active_projects, total_traces, running_traces, failed_traces, error_rate_pct, ... },
      "projects": [ { id, name, display_name, total_traces, failed_traces, avg_duration_ms, last_trace_at, ... } ],
      "truncated": bool
    }
    """
    try:
        return {"status": "ok", **get_projects(hours=hours, environment=environment)}

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing projects: {exc}") from exc


@router.get("/projects/{project_name}", tags=["Projects"])
def project_detail(
    project_name: str,
    hours: int | None = Query(None, ge=1, le=720, description="Only include traces started in the last N hours"),
    status: str | None = Query(None, description="Filter traces by status (RUNNING, COMPLETED, FAILED, ...)"),
    page_size: int = Query(100, ge=1, le=500),
    environment: str | None = Query(None, description="Only include traces of one environment"),
) -> dict[str, Any]:
    """
    Returns one project with its stats and its traces (workflow runs), newest first.

    Response:
    { "status": "ok", "project": { ... }, "total": N, "traces": [ { execution_id, status, duration_ms, started_at, ... } ] }
    """
    try:
        return {"status": "ok", **get_project(project_name, hours=hours, status=status, page_size=page_size, environment=environment)}

    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching project {project_name!r}: {exc}") from exc
