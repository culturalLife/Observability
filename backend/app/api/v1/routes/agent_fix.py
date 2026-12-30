"""
app/api/v1/routes/agent_fix.py
------------------------------
Route A of Auto-Fix (recommendation-only): evaluate candidate instructions for a
Mistral cloud agent and recommend the winning instruction set.

GET  /api/agent-fix/catalog          — metric groups, metrics and gates (for the UI)
GET  /api/agent-fix                  — recent fixes (optionally for one agent and/or trace)
POST /api/agent-fix/propose          — diagnose and generate candidate instruction sets
GET  /api/agent-fix/{id}             — one fix, with its evaluation and recommendation if run
POST /api/agent-fix/{id}/evaluate    — run the metric matrix (or DSPy + matrix), streamed as NDJSON
GET  /api/agent-fix/{id}/tools       — where the code of the agent's tools is, and the last check
POST /api/agent-fix/{id}/tools/draft — find that code and propose the list (runs nothing)
PUT  /api/agent-fix/{id}/tools       — approve the list, with corrections
POST /api/agent-fix/{id}/tools/check — replay the trace's tool calls on the approved tools
POST /api/agent-fix/{id}/apply       — deprecated (410): Route A is recommendation-only
POST /api/agent-fix/{id}/rollback    — deprecated (410): Route A is recommendation-only
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.core.exceptions import AgentNotFoundError, MistralAPIError, MistralRateLimitError
from app.core.identity import keep_actor
from app.repositories import agent_fix_repository as store
from app.schemas.agent_fix import (
    ApplyAgentFixRequest,
    ApproveToolListRequest,
    EvaluateAgentFixRequest,
    ProposeAgentFixRequest,
)
from app.services.autofix.agent_instruction_eval import orchestrator
from app.services.autofix.agent_instruction_eval.metrics import normalize_groups
from app.services.autofix.tool_replay import service as tool_replay
from app.services.evaluation import annotation_service

log = logging.getLogger("mistral_obs.routes.agent_fix")
router = APIRouter(prefix="/agent-fix", tags=["Agent Instruction Fix"])


def _http_error(exc: Exception, action: str) -> HTTPException:
    if isinstance(exc, orchestrator.AgentFixNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AgentNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if type(exc) is LookupError:  # not its subclasses: a KeyError is a bug, not a missing record
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (orchestrator.VersionConflictError, tool_replay.ToolListNotApprovedError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, orchestrator.RecommendationOnlyError):
        return HTTPException(status_code=410, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, MistralRateLimitError):
        headers = {"Retry-After": str(exc.retry_after_s)} if exc.retry_after_s is not None else None
        return HTTPException(status_code=429, detail=exc.message, headers=headers)
    if isinstance(exc, MistralAPIError):
        return HTTPException(status_code=502, detail=str(exc))
    log.error("[agent_fix] %s failed: %s", action, exc, exc_info=True)
    return HTTPException(status_code=500, detail=f"{action} failed: {exc}")


@router.get("/catalog")
def get_catalog() -> Dict[str, Any]:
    return orchestrator.metric_catalog()


@router.get("")
def list_agent_fixes(
    limit: int = Query(default=20, ge=1, le=100),
    agent_id: Optional[str] = Query(default=None),
    trace_id: Optional[str] = Query(default=None),
) -> List[Dict[str, Any]]:
    return store.list_records(limit=limit, agent_id=agent_id, trace_id=trace_id)


@router.post("/propose")
def propose_agent_fix(payload: ProposeAgentFixRequest) -> Dict[str, Any]:
    try:
        # Reviewer annotations of this trace's verdicts and of this fix go to the candidate writers.
        eval_summary, _ = annotation_service.with_human_review(
            payload.eval_summary, payload.trace_id, payload.failing_component, payload.anomaly_category,
        )
        return orchestrator.propose(
            trace_id=payload.trace_id,
            agent_id=payload.agent_id,
            failing_component=payload.failing_component,
            anomaly_category=payload.anomaly_category,
            eval_summary=eval_summary,
            prerequisites=payload.prerequisites,
        )
    except Exception as exc:
        raise _http_error(exc, "Propose") from exc


@router.get("/{fix_id}")
def get_agent_fix(fix_id: str) -> Dict[str, Any]:
    record = store.get_record(fix_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Agent fix '{fix_id}' not found")
    return record


@router.post("/{fix_id}/evaluate")
def evaluate_agent_fix(fix_id: str, payload: EvaluateAgentFixRequest) -> StreamingResponse:
    """Streams progress events (one JSON object per line) and ends with a 'done' or 'error' event."""
    if not store.get_record(fix_id):
        raise HTTPException(status_code=404, detail=f"Agent fix '{fix_id}' not found")
    try:
        groups = normalize_groups(payload.metric_groups)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

    def worker() -> None:
        try:
            orchestrator.evaluate(
                fix_id,
                mode=payload.mode,
                metric_groups=groups,
                variant_overrides=payload.variant_overrides,
                event_callback=events.put,
            )
        except Exception as exc:
            log.error("[agent_fix] Evaluation of %s failed: %s", fix_id, exc, exc_info=True)
            events.put({"type": "error", "error": str(exc)})
        finally:
            events.put(None)

    threading.Thread(target=keep_actor(worker), daemon=True).start()

    def stream():
        while True:
            item = events.get()
            if item is None:
                break
            yield json.dumps(item, default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@router.get("/{fix_id}/tools")
def get_tool_list(fix_id: str) -> Dict[str, Any]:
    try:
        return tool_replay.get(fix_id)
    except Exception as exc:
        raise _http_error(exc, "Read tool list") from exc


@router.post("/{fix_id}/tools/draft")
def draft_tool_list(fix_id: str) -> Dict[str, Any]:
    try:
        return tool_replay.draft(fix_id)
    except Exception as exc:
        raise _http_error(exc, "Draft tool list") from exc


@router.put("/{fix_id}/tools")
def approve_tool_list(fix_id: str, payload: ApproveToolListRequest) -> Dict[str, Any]:
    try:
        return tool_replay.approve(fix_id, [t.model_dump() for t in payload.tools])
    except Exception as exc:
        raise _http_error(exc, "Approve tool list") from exc


@router.post("/{fix_id}/tools/check")
def check_tool_list(fix_id: str) -> Dict[str, Any]:
    try:
        return tool_replay.check(fix_id)
    except Exception as exc:
        raise _http_error(exc, "Check tools") from exc


@router.post("/{fix_id}/apply")
def apply_agent_fix(fix_id: str, payload: ApplyAgentFixRequest) -> Dict[str, Any]:
    try:
        return orchestrator.apply(fix_id, payload.variant_id)
    except Exception as exc:
        raise _http_error(exc, "Apply") from exc


@router.post("/{fix_id}/rollback")
def rollback_agent_fix(fix_id: str) -> Dict[str, Any]:
    try:
        return orchestrator.rollback(fix_id)
    except Exception as exc:
        raise _http_error(exc, "Rollback") from exc
