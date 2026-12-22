"""
app/services/telemetry/project_service.py
-----------------------------------------
Business logic for the /projects endpoints.

A project is a workflow, and every run of that workflow is one trace of the project.

Projects are discovered from two places and merged by workflow name:
  - Observability traces: each trace carries the `workflow_name` it was emitted
    under, so every distinct name is a project and the trace is one of its runs.
    This is where traces from SDK-instrumented code land.
  - The Workflows API: workflow definitions registered on the platform, plus
    their platform executions. A definition with no traces is still a project.

Responsibilities:
  - Normalise observability traces and platform executions into one trace shape
  - Group them under their workflow and aggregate per-project stats
  - Roll the per-project stats up into workspace totals for the dashboard
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import MAX_TRACES
from app.core.exceptions import ProjectNotFoundError
from app.integrations.mistral.workflows import list_executions, list_workflows
from app.services.telemetry.filters import UNSET_ENVIRONMENT, filter_by_environment
from app.services.telemetry.trace_service import get_raw_traces

log = logging.getLogger("mistral_obs.services.project")

_RUNNING_STATUSES = {"RUNNING", "RETRYING_AFTER_ERROR", "CONTINUED_AS_NEW"}
_FAILED_STATUSES = {"FAILED", "TERMINATED", "TIMED_OUT"}

# Traces emitted without a workflow name are kept together under this project.
UNASSIGNED = "unassigned"

# How many recent traces the per-workflow trend strip covers.
_TREND_LENGTH = 12


def _outcome(status: str) -> str:
    """Trace status → "success" | "failed" | "running" | "other"."""
    if status in _FAILED_STATUSES:
        return "failed"
    if status in _RUNNING_STATUSES:
        return "running"
    return "success" if status == "COMPLETED" else "other"


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _pct(part: int, total: int) -> float:
    return round(100 * part / total, 2) if total else 0.0


# ── Trace normalisation ───────────────────────────────────────────────────────

def _telemetry_trace(t: dict[str, Any]) -> dict[str, Any]:
    """Observability trace → project trace."""
    started = _parse_dt(t.get("start_time"))
    input_tokens = int(t.get("input_tokens") or 0)
    output_tokens = int(t.get("output_tokens") or 0)
    return {
        "trace_id": t.get("trace_id") or "",
        "source": "telemetry",
        "execution_id": None,
        "workflow_name": t.get("workflow_name") or "",
        "name": str(t.get("root_span_name") or t.get("service_name") or "unknown"),
        "status": "FAILED" if str(t.get("status_code") or "").lower() == "error" else "COMPLETED",
        "started_at": started.isoformat() if started else None,
        "duration_ms": int((t.get("duration_ns") or 0) / 1_000_000),
        "nb_spans": int(t.get("span_count") or 0),
        "error_count": int(t.get("error_count") or 0),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "models_used": t.get("models_used") or [],
    }


def _platform_trace(run: dict[str, Any]) -> dict[str, Any]:
    """Workflows API execution → project trace."""
    started = _parse_dt(run.get("started_at"))
    return {
        "trace_id": run["execution_id"],
        "source": "platform",
        "execution_id": run["execution_id"],
        "workflow_name": run["workflow_name"],
        "name": run["execution_id"],
        "status": run["status"],
        "started_at": started.isoformat() if started else None,
        "duration_ms": run["duration_ms"],
        "nb_spans": None,
        "error_count": run.get("nb_errors", 0),
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "models_used": [],
    }


# ── Aggregation ───────────────────────────────────────────────────────────────

def _stats(traces: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate a list of traces into project stats."""
    total = len(traces)
    running = sum(1 for t in traces if t["status"] in _RUNNING_STATUSES)
    failed = sum(1 for t in traces if t["status"] in _FAILED_STATUSES)
    completed = sum(1 for t in traces if t["status"] == "COMPLETED")

    # Latency only over traces that have finished; a running one has no duration yet.
    durations = sorted(t["duration_ms"] for t in traces if t["duration_ms"] > 0 and t["status"] not in _RUNNING_STATUSES)
    avg_ms = round(sum(durations) / len(durations)) if durations else 0
    p95_ms = durations[max(0, math.ceil(0.95 * len(durations)) - 1)] if durations else 0

    latest = max(traces, key=lambda t: t["started_at"] or "", default=None)
    # Outcome of the most recent traces, oldest first, for the per-workflow trend strip.
    recent = sorted(traces, key=lambda t: t["started_at"] or "")[-_TREND_LENGTH:]
    return {
        "total_traces": total,
        "completed_traces": completed,
        "failed_traces": failed,
        "running_traces": running,
        "error_rate_pct": _pct(failed, total),
        "success_rate_pct": _pct(completed, total),
        "avg_duration_ms": avg_ms,
        "p95_duration_ms": p95_ms,
        "total_tokens": sum(t["total_tokens"] for t in traces),
        "last_trace_at": latest["started_at"] if latest else None,
        "last_trace_id": latest["trace_id"] if latest else None,
        "last_status": latest["status"] if latest else None,
        "recent_outcomes": [_outcome(t["status"]) for t in recent],
    }


def _project(definition: dict[str, Any] | None, name: str, traces: list[dict[str, Any]]) -> dict[str, Any]:
    d = definition or {}
    return {
        "id": d.get("id") or name,
        "name": name,
        "display_name": d.get("display_name") or ("Unassigned" if name == UNASSIGNED else name),
        "description": d.get("description"),
        "type": d.get("type"),
        "archived": bool(d.get("archived", False)),
        "tags": d.get("tags") or [],
        "has_definition": definition is not None,
        **_stats(traces),
    }


def _collect(hours: int | None, environment: str | None = None) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], bool]:
    """
    Returns (definitions by name, traces grouped by project name, truncated).

    Every definition and every workflow name seen on any fetched trace gets a
    group, so a project stays listed (with no traces) when `hours` excludes all
    of its traces. Traces in each group are newest first.

    `environment` keeps only that environment's traces. Platform workflow runs
    carry no environment, so they count as UNSET_ENVIRONMENT.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours) if hours else None

    definitions = list_workflows()
    runs = list_executions(page_size=100, max_runs=MAX_TRACES, started_after=cutoff)
    raw = filter_by_environment(get_raw_traces(), environment)
    if environment and environment.strip().lower() != UNSET_ENVIRONMENT:
        runs = []

    traces = [_telemetry_trace(t) for t in raw] + [_platform_trace(r) for r in runs]
    traces.sort(key=lambda t: t["started_at"] or "", reverse=True)

    # A trace names its workflow by `name`; some carry the display name instead.
    by_name = {d["name"]: d for d in definitions}
    alias = {d["display_name"]: d["name"] for d in definitions if d.get("display_name")}

    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in by_name}
    for trace in traces:
        wf = trace["workflow_name"]
        key = wf if wf in by_name else alias.get(wf, wf or UNASSIGNED)
        group = grouped.setdefault(key, [])
        if cutoff is None or (dt := _parse_dt(trace["started_at"])) is None or dt >= cutoff:
            group.append(trace)

    truncated = len(raw) >= MAX_TRACES or len(runs) >= MAX_TRACES
    return by_name, grouped, truncated


# ── Public API ────────────────────────────────────────────────────────────────

def get_projects(hours: int | None = None, environment: str | None = None) -> dict[str, Any]:
    """
    Returns every project (workflow) with its aggregated trace stats, plus
    workspace-wide totals.

    `hours` limits the traces that are counted to those started in that window;
    projects with no traces in the window are still listed, with zero traces.

    Response shape:
    {
      "summary": { total_projects, active_projects, total_traces, ... },
      "projects": [ { id, name, display_name, total_traces, error_rate_pct, ... } ],
      "truncated": bool   # True when a trace scan hit MAX_TRACES
    }
    """
    _origin = "app.services.telemetry.project_service.get_projects"

    by_name, grouped, truncated = _collect(hours, environment)

    projects = [_project(by_name.get(name), name, group) for name, group in grouped.items()]
    projects.sort(key=lambda p: (p["last_trace_at"] or "", p["display_name"]), reverse=True)

    totals = _stats([t for group in grouped.values() for t in group])
    summary = {
        "total_projects": len(projects),
        "active_projects": sum(1 for p in projects if p["total_traces"] > 0),
        "archived_projects": sum(1 for p in projects if p["archived"]),
        **{k: totals[k] for k in (
            "total_traces", "completed_traces", "failed_traces", "running_traces", "error_rate_pct",
            "success_rate_pct", "avg_duration_ms", "p95_duration_ms", "total_tokens", "last_trace_at",
        )},
    }

    log.debug("[%s] %d projects, %d traces (hours=%r).", _origin, len(projects), totals["total_traces"], hours)
    return {"summary": summary, "projects": projects, "truncated": truncated}


def get_project(
    project_name: str,
    hours: int | None = None,
    status: str | None = None,
    page_size: int = 100,
    environment: str | None = None,
) -> dict[str, Any]:
    """
    Returns one project (workflow) with its stats and its traces, newest first.

    `status` filters the returned traces only; the stats always cover every trace
    in the window.

    Raises:
        ProjectNotFoundError  – no workflow definition and no trace with that name
        MistralAPIError       – SDK call failed

    Response shape:
    { "project": { ...definition, ...stats }, "total": N, "traces": [ { trace_id, source, status, ... } ] }
    """
    _origin = "app.services.telemetry.project_service.get_project"

    by_name, grouped, _ = _collect(hours, environment)
    definition = next(
        (d for d in by_name.values() if project_name in (d["name"], d["id"], d.get("display_name"))),
        None,
    )
    name = definition["name"] if definition else project_name

    if name not in grouped:
        raise ProjectNotFoundError(project_name, origin=_origin)

    project_traces = grouped[name]
    traces = [t for t in project_traces if t["status"] == status] if status else project_traces

    log.debug("[%s] Project %r: %d traces, %d returned.", _origin, name, len(project_traces), min(len(traces), page_size))
    return {
        "project": _project(definition, name, project_traces),
        "total": len(traces),
        "traces": traces[:page_size],
    }
