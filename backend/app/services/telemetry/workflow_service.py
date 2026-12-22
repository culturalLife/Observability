"""
app/services/telemetry/workflow_service.py
------------------------------------------
Business logic for the /workflows endpoints.

Responsibilities:
  - Retrieve workflow definitions and execution runs from the Mistral integration
  - Combine definitions + runs into grouped response shapes for the frontend
  - Delegate execution detail fetching (span tree, events) to the integration layer
  - Re-raise typed exceptions for the route layer to translate into HTTP responses
"""

from __future__ import annotations

import logging
from typing import Any

from app.integrations.mistral.workflows import (
    get_execution_detail,
    get_workflow_metrics,
    list_executions,
    list_workflows,
)

log = logging.getLogger("mistral_obs.services.workflow")


def get_workflows_list(
    workflow_name: str | None = None,
    status: str | None = None,
    page_size: int = 50,
) -> dict[str, Any]:
    """
    Returns the combined list of workflow definitions and their executions.

    The frontend list page needs:
      - Workflow definitions (name, display_name, description, tags)
      - Execution runs grouped by workflow_name (status, duration, errors, activities)

    Response shape:
    {
      "status": "ok",
      "total_workflows": N,
      "total_executions": N,
      "workflows": [ { id, name, display_name, ... } ],
      "executions": [ { execution_id, workflow_name, status, duration_ms, ... } ]
    }
    """
    _origin = "app.services.telemetry.workflow_service.get_workflows_list"

    workflows = list_workflows()
    executions = list_executions(workflow_name=workflow_name, status=status, page_size=page_size)

    log.debug(
        "[%s] Fetched %d workflows and %d executions.",
        _origin, len(workflows), len(executions),
    )

    return {
        "status": "ok",
        "total_workflows": len(workflows),
        "total_executions": len(executions),
        "workflows": workflows,
        "executions": executions,
    }


def get_execution(execution_id: str) -> dict[str, Any]:
    """
    Returns full execution detail for the workflow detail page.

    Raises:
        ExecutionNotFoundError  – execution_id not found
        MistralAPIError         – SDK call failed

    Response shape:
    {
      "status": "ok",
      "execution_id": ...,
      "workflow_name": ...,
      "status": ...,
      "duration_ms": ...,
      "nb_activities": ...,
      "agent_nodes": [...],
      "agent_edges": [...],
      "spans": [...],
      "events": [...],
      "result": { ... }
    }
    """
    _origin = "app.services.telemetry.workflow_service.get_execution"
    log.debug("[%s] Fetching detail for execution %r.", _origin, execution_id)

    detail = get_execution_detail(execution_id)
    return {"status": "ok", **detail}


def get_metrics(workflow_name: str) -> dict[str, Any]:
    """
    Returns execution metrics for a specific workflow.

    Response shape:
    { "status": "ok", "workflow_name": ..., "metrics": { ... } }
    OR
    { "status": "unavailable", "workflow_name": ..., "metrics": null }
    """
    _origin = "app.services.telemetry.workflow_service.get_metrics"
    log.debug("[%s] Fetching metrics for workflow %r.", _origin, workflow_name)

    metrics = get_workflow_metrics(workflow_name)
    return {
        "status": "ok" if metrics else "unavailable",
        "workflow_name": workflow_name,
        "metrics": metrics,
    }


def evaluate_workflow_execution(execution_id: str, judge_id: str) -> dict[str, Any]:
    """
    Evaluates a single workflow execution run using a specific judge_id.
    Formats execution tree & activities into a standard 3-role conversation payload.
    """
    from app.services.evaluation.judge_service import evaluate_conversation

    _origin = "app.services.telemetry.workflow_service.evaluate_workflow_execution"
    log.info("[%s] Evaluating workflow execution %r with judge %r.", _origin, execution_id, judge_id)

    detail = get_execution_detail(execution_id)

    # Build 3-role conversation payload for Mistral Judge API
    nodes = detail.get("agent_nodes") or []
    node_summary = ", ".join([f"{n.get('label', n.get('id'))} ({n.get('status', 'done')})" for n in nodes]) or "No activities recorded"

    messages = [
        {
            "role": "system",
            "content": (
                f"Workflow Objective & Context:\n"
                f"Workflow Name: {detail.get('workflow_name')}\n"
                f"Execution ID: {detail.get('execution_id')}\n"
                f"Total Duration: {detail.get('duration_ms')} ms\n"
                f"Total Activities: {detail.get('nb_activities')}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Executed Activity Sequence:\n{node_summary}\n\n"
                f"Detailed Activity Events:\n"
                + "\n".join([f"- [{e.get('ts_ms')}ms] {e.get('type')}: {e.get('message')}" for e in (detail.get("events") or [])[:15]])
            ),
        },
        {
            "role": "assistant",
            "content": (
                f"Execution Terminal State:\n"
                f"Status: {detail.get('status')}\n"
                f"Failure Details: {detail.get('failure') if detail.get('failure') else 'None'}\n"
                f"Output / Result: {detail.get('result') if detail.get('result') else 'None'}"
            ),
        },
    ]

    eval_resp = evaluate_conversation(judge_id=judge_id, messages=messages)
    return {
        "status": "ok",
        "execution_id": execution_id,
        "judge_id": judge_id,
        "evaluation": eval_resp.get("evaluation"),
    }

