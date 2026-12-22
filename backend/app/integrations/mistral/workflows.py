"""
app/integrations/mistral/workflows.py
---------------------------------------
Wraps the Mistral SDK workflow methods into plain-dict responses.

No PySpark — workflow data is low-volume and already structured.
All SDK calls are wrapped with typed exceptions so the service layer
always receives either clean data or a WorkflowError subclass.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.exceptions import (
    APIKeyMissingError,
    ExecutionNotFoundError,
    MistralAPIError,
)
from app.integrations.mistral.client import get_mistral_client

log = logging.getLogger("mistral_obs.mistral.workflows")

_COLORS = ["cyan", "violet", "lime", "amber", "pink", "primary"]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt.tzinfo is None else dt.isoformat()


def _duration_ms(ex: Any) -> int:
    ms = getattr(ex, "total_duration_ms", None) or 0
    if ms == 0:
        start = getattr(ex, "start_time", None)
        end = getattr(ex, "end_time", None)
        if start and end:
            try:
                ms = int((end - start).total_seconds() * 1000)
            except Exception:
                ms = 0
    return int(ms)


def _flatten_span_tree(span_tree: Any, root_start_ns: int = 0) -> list[dict[str, Any]]:
    """Recursively flatten the span tree into a list of span dicts."""
    if span_tree is None:
        return []

    start_ns = getattr(span_tree, "start_time_unix_nano", 0) or 0
    if root_start_ns == 0:
        root_start_ns = start_ns

    end_ns = getattr(span_tree, "end_time_unix_nano", None) or start_ns
    start_ms = round(max(0.0, (start_ns - root_start_ns) / 1_000_000), 1)
    dur_ms = round(max(0.0, (end_ns - start_ns) / 1_000_000), 1)

    span_id = getattr(span_tree, "span_id", "span_unk")
    span_name = getattr(span_tree, "name", "unnamed_span")

    raw_attrs = getattr(span_tree, "attributes", None) or {}
    attrs: dict[str, str] = {}
    if isinstance(raw_attrs, dict):
        for k, v in raw_attrs.items():
            if v is not None:
                try:
                    attrs[k] = str(v)
                except Exception:
                    attrs[k] = repr(v)

    events_list = getattr(span_tree, "events", None) or []

    span_dict: dict[str, Any] = {
        "span_id": span_id,
        "name": span_name,
        "start_ms": start_ms,
        "duration_ms": dur_ms,
        "status": "ok",
        "attributes": attrs,
        "events": [
            {
                "event_id": f"{span_id}_{i}",
                "ts_ms": round(start_ms + i * 100, 1),
                "type": "activity_completed",
                "message": str(getattr(e, "name", "event")),
            }
            for i, e in enumerate(events_list)
        ],
    }

    result = [span_dict]
    for child in (getattr(span_tree, "children", None) or []):
        result.extend(_flatten_span_tree(child, root_start_ns))
    return result


def _build_agent_graph(flat_spans: list[dict]) -> dict:
    """Build node/edge graph from flat span list for the AgentFlowGraph component."""
    nodes: list[dict] = []
    edges: list[dict] = []
    seen: set[str] = set()

    for i, sp in enumerate(flat_spans):
        name = sp["name"]
        if name not in seen:
            seen.add(name)
            nodes.append({
                "id": name,
                "label": name,
                "x": 10 + (i % 6) * 16,
                "y": 10 + (i // 6) * 22,
                "color": _COLORS[len(nodes) % len(_COLORS)],
                "elapsed_ms": sp["duration_ms"],
                "status": "done" if sp["status"] == "ok" else "error",
                "span_id": sp["span_id"],
            })

    for i in range(1, len(flat_spans)):
        edges.append({
            "from": flat_spans[i - 1]["name"],
            "to": flat_spans[i]["name"],
            "at_ms": flat_spans[i]["start_ms"],
            "kind": "handoff",
        })

    return {"nodes": nodes, "edges": edges}


def _synth_graph_from_result(result_payload: Any, duration_ms: int) -> dict[str, Any]:
    """
    Fallback: synthesise agent nodes/spans from execution output keys
    when no span_tree telemetry is available.
    """
    raw = result_payload
    step_dict = raw.get("result") if (isinstance(raw, dict) and "result" in raw) else raw

    if not isinstance(step_dict, dict) or not step_dict:
        return {"spans": [], "agent_nodes": [], "agent_edges": [], "nb_activities": 1 if duration_ms > 0 else 0}

    steps = list(step_dict.keys())
    step_dur = max(1200, duration_ms // max(1, len(steps)))
    nodes, edges, spans = [], [], []

    for idx, step_name in enumerate(steps):
        start_m = idx * step_dur
        label = step_name.replace("_", " ").title() + " Agent"
        nodes.append({
            "id": step_name, "label": label,
            "x": 15 + (idx % 5) * 18, "y": 15 + (idx // 5) * 20,
            "color": _COLORS[idx % len(_COLORS)],
            "elapsed_ms": step_dur, "status": "done", "span_id": f"span_{idx}",
        })
        spans.append({
            "span_id": f"span_{idx}", "name": label,
            "start_ms": start_m, "duration_ms": step_dur, "status": "ok",
            "attributes": {"output_preview": str(step_dict[step_name])[:120]},
            "events": [
                {"event_id": f"evt_{idx}_s", "ts_ms": start_m, "type": "agent_started", "message": f"{label} started"},
                {"event_id": f"evt_{idx}_d", "ts_ms": start_m + step_dur, "type": "activity_completed", "message": f"{label} completed '{step_name}'"},
            ],
        })
        if idx > 0:
            edges.append({"from": steps[idx - 1], "to": step_name, "at_ms": start_m, "kind": "handoff"})

    return {"spans": spans, "agent_nodes": nodes, "agent_edges": edges, "nb_activities": len(steps)}


# ── Public API ────────────────────────────────────────────────────────────────

def list_workflows() -> list[dict[str, Any]]:
    """
    List all workflow definitions in the workspace.
    Returns [] on any API failure (logged as warning).
    """
    _origin = "app.integrations.mistral.workflows.list_workflows"
    try:
        client = get_mistral_client()
        res = client.workflows.get_workflows()
        payload = getattr(res, "result", res)
        raw = getattr(payload, "workflows", []) or []
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        log.warning("[%s] Failed to list workflows: %s", _origin, exc)
        return []

    return [
        {
            "id": getattr(w, "id", ""),
            "name": getattr(w, "name", ""),
            "display_name": getattr(w, "display_name", ""),
            "type": str(getattr(w, "type", "unknown")),
            "description": getattr(w, "description", None),
            "archived": getattr(w, "archived", False),
            "tags": getattr(w, "tags", None) or [],
        }
        for w in raw
    ]


def list_executions(
    workflow_name: str | None = None,
    status: str | None = None,
    page_size: int = 50,
    max_runs: int | None = None,
    started_after: datetime | None = None,
) -> list[dict[str, Any]]:
    """
    List workflow execution runs, optionally filtered.

    By default a single page of `page_size` runs is returned. When `max_runs` is
    set, further pages are followed until that many runs have been collected.
    Returns [] on any API failure (a failure on a later page keeps the earlier pages).
    """
    _origin = "app.integrations.mistral.workflows.list_executions"
    client = get_mistral_client()
    kwargs: dict[str, Any] = {"page_size": page_size}
    if workflow_name:
        kwargs["workflow_identifier"] = workflow_name
    if status:
        kwargs["status"] = status
    if started_after:
        kwargs["start_time_after"] = started_after

    limit = max_runs or page_size
    raw: list[Any] = []
    try:
        while True:
            res = client.workflows.runs.list_runs(**kwargs)
            payload = getattr(res, "result", res)
            page = getattr(payload, "executions", getattr(payload, "data", [])) or []
            raw.extend(page)
            token = getattr(payload, "next_page_token", None)
            if not page or not isinstance(token, str) or not token or len(raw) >= limit:
                break
            kwargs["next_page_token"] = token
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        log.warning("[%s] Failed to list executions (kept %d): %s", _origin, len(raw), exc)

    raw = raw[:limit]

    executions: list[dict[str, Any]] = []
    for ex in raw:
        dur_ms = _duration_ms(ex)
        ex_status = str(getattr(ex, "status", "UNKNOWN"))
        nb_acts = max(1, round(dur_ms / 2500)) if dur_ms > 0 else 1
        nb_errs = 1 if ex_status in ("FAILED", "TERMINATED", "TIMED_OUT", "RETRYING_AFTER_ERROR") else 0

        executions.append({
            "execution_id": getattr(ex, "execution_id", ""),
            "workflow_name": getattr(ex, "workflow_name", ""),
            "status": ex_status,
            "started_at": _iso(getattr(ex, "start_time", None)),
            "duration_ms": dur_ms,
            "nb_activities": nb_acts,
            "nb_errors": nb_errs,
            "run_id": getattr(ex, "run_id", None),
            "deployment_name": getattr(ex, "deployment_name", None),
            "trace_id": getattr(ex, "execution_id", ""),
        })

    return executions


def _parse_history_to_activities(events: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Parse Temporal history events from client.workflows.executions.get_workflow_execution_history
    into structured activities, graph nodes/edges, timeline events, and failure diagnostics.
    """
    activities: dict[str, dict[str, Any]] = {}
    all_spans: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    ui_events: list[dict[str, Any]] = []
    failure_info: dict[str, Any] | None = None

    wf_start_dt: datetime | None = None
    for ev in events:
        ev_time_str = ev.get("eventTime")
        if ev_time_str:
            try:
                dt = datetime.fromisoformat(ev_time_str.replace("Z", "+00:00"))
                if wf_start_dt is None or dt < wf_start_dt:
                    wf_start_dt = dt
            except Exception:
                pass

    if wf_start_dt is None:
        wf_start_dt = datetime.now(timezone.utc)

    def rel_ms(time_str: str | None) -> float:
        if not time_str:
            return 0.0
        try:
            dt = datetime.fromisoformat(time_str.replace("Z", "+00:00"))
            return round(max(0.0, (dt - wf_start_dt).total_seconds() * 1000), 1)
        except Exception:
            return 0.0

    for ev in events:
        ev_type = str(ev.get("eventType", ""))
        ev_time = str(ev.get("eventTime", ""))
        t_ms = rel_ms(ev_time)

        if ev_type == "EVENT_TYPE_WORKFLOW_EXECUTION_STARTED":
            attrs = ev.get("workflowExecutionStartedEventAttributes", {}) or {}
            wf_type = attrs.get("workflowType", {}).get("name", "workflow")
            ui_events.append({
                "event_id": str(ev.get("eventId", "1")),
                "ts_ms": t_ms,
                "type": "workflow_started",
                "message": f"Workflow execution started ({wf_type})",
                "details": attrs.get("input", {}),
            })

        elif ev_type == "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED":
            attrs = ev.get("activityTaskScheduledEventAttributes", {}) or {}
            sched_id = str(ev.get("eventId"))
            act_name = attrs.get("activityType", {}).get("name", "unknown_activity")
            act_id = str(attrs.get("activityId", sched_id))
            inputs = attrs.get("input", {})

            activities[sched_id] = {
                "sched_id": sched_id,
                "act_id": act_id,
                "name": act_name,
                "start_ms": t_ms,
                "end_ms": t_ms,
                "duration_ms": 0.0,
                "status": "running",
                "input": inputs,
                "output": None,
                "error": None,
            }
            ui_events.append({
                "event_id": sched_id,
                "ts_ms": t_ms,
                "type": "activity_scheduled",
                "message": f"Activity '{act_name}' scheduled",
            })

        elif ev_type == "EVENT_TYPE_ACTIVITY_TASK_STARTED":
            attrs = ev.get("activityTaskStartedEventAttributes", {}) or {}
            sched_id = str(attrs.get("scheduledEventId", ""))
            if sched_id in activities:
                activities[sched_id]["start_ms"] = t_ms

        elif ev_type == "EVENT_TYPE_ACTIVITY_TASK_COMPLETED":
            attrs = ev.get("activityTaskCompletedEventAttributes", {}) or {}
            sched_id = str(attrs.get("scheduledEventId", ""))
            if sched_id in activities:
                act = activities[sched_id]
                act["end_ms"] = t_ms
                act["duration_ms"] = round(max(0.0, t_ms - act["start_ms"]), 1)
                act["status"] = "ok"
                act["output"] = attrs.get("result", {})
                ui_events.append({
                    "event_id": str(ev.get("eventId")),
                    "ts_ms": t_ms,
                    "type": "activity_completed",
                    "message": f"Activity '{act['name']}' completed ({act['duration_ms']} ms)",
                })

        elif ev_type == "EVENT_TYPE_ACTIVITY_TASK_FAILED":
            attrs = ev.get("activityTaskFailedEventAttributes", {}) or {}
            sched_id = str(attrs.get("scheduledEventId", ""))
            if sched_id in activities:
                act = activities[sched_id]
                act["end_ms"] = t_ms
                act["duration_ms"] = round(max(0.0, t_ms - act["start_ms"]), 1)
                act["status"] = "error"
                act["error"] = attrs.get("failure", {})
                fail_msg = attrs.get("failure", {}).get("message", "Activity execution failed")
                ui_events.append({
                    "event_id": str(ev.get("eventId")),
                    "ts_ms": t_ms,
                    "type": "error",
                    "message": f"Activity '{act['name']}' failed: {fail_msg}",
                })

        elif ev_type == "EVENT_TYPE_WORKFLOW_EXECUTION_FAILED":
            attrs = ev.get("workflowExecutionFailedEventAttributes", {}) or {}
            raw_fail = attrs.get("failure", {}) or {}
            cause = raw_fail.get("cause", {}) or {}
            act_info = raw_fail.get("activityFailureInfo", {}) or {}
            failing_act_name = act_info.get("activityType", {}).get("name")

            failure_info = {
                "message": raw_fail.get("message", "Workflow Execution Failed"),
                "failing_activity": failing_act_name,
                "cause_message": cause.get("message"),
                "stack_trace": cause.get("stackTrace"),
                "application_failure_type": cause.get("applicationFailureInfo", {}).get("type"),
            }
            ui_events.append({
                "event_id": str(ev.get("eventId")),
                "ts_ms": t_ms,
                "type": "error",
                "message": f"Workflow failed: {failure_info['cause_message'] or failure_info['message']}",
                "failure": failure_info,
            })

    sorted_acts = sorted(activities.values(), key=lambda x: x["start_ms"])
    for idx, act in enumerate(sorted_acts):
        span_id = f"act_{act['sched_id']}"
        attrs_map: dict[str, str] = {}
        if act["input"]:
            attrs_map["input"] = str(act["input"])
        if act["output"]:
            attrs_map["output"] = str(act["output"])
        if act["error"]:
            attrs_map["error"] = str(act["error"])
            if isinstance(act["error"], dict) and "cause" in act["error"]:
                attrs_map["error_message"] = str(act["error"]["cause"].get("message", ""))
                attrs_map["stack_trace"] = str(act["error"]["cause"].get("stackTrace", ""))

        all_spans.append({
            "span_id": span_id,
            "name": act["name"],
            "start_ms": act["start_ms"],
            "duration_ms": act["duration_ms"],
            "status": act["status"],
            "attributes": attrs_map,
            "events": [
                {
                    "event_id": f"{span_id}_s",
                    "ts_ms": act["start_ms"],
                    "type": "activity_scheduled",
                    "message": f"{act['name']} scheduled",
                },
                {
                    "event_id": f"{span_id}_e",
                    "ts_ms": act["end_ms"],
                    "type": "activity_completed" if act["status"] == "ok" else "activity_failed",
                    "message": f"{act['name']} {'completed' if act['status'] == 'ok' else 'failed'}",
                },
            ],
        })

        nodes.append({
            "id": act["name"],
            "label": act["name"].replace("_", " ").title(),
            "x": 15 + (idx % 5) * 18,
            "y": 15 + (idx // 5) * 20,
            "color": _COLORS[idx % len(_COLORS)],
            "elapsed_ms": act["duration_ms"],
            "status": "done" if act["status"] == "ok" else "error",
            "span_id": span_id,
            "error_detail": act["error"],
        })

        if idx > 0:
            edges.append({
                "from": sorted_acts[idx - 1]["name"],
                "to": act["name"],
                "at_ms": act["start_ms"],
                "kind": "handoff",
            })

    return {
        "spans": all_spans,
        "agent_nodes": nodes,
        "agent_edges": edges,
        "events": ui_events,
        "failure_info": failure_info,
        "nb_activities": len(sorted_acts),
    }


def get_execution_detail(execution_id: str) -> dict[str, Any]:
    """
    Get full execution detail — metadata, span tree (or parsed Temporal history), and events.

    Raises:
        ExecutionNotFoundError  – execution_id does not exist
        MistralAPIError         – SDK call failed
    """
    _origin = "app.integrations.mistral.workflows.get_execution_detail"

    # 1. Execution metadata
    try:
        client = get_mistral_client()
        ex = client.workflows.executions.get_workflow_execution(execution_id=execution_id)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(
            f"get_workflow_execution(execution_id={execution_id!r}) failed: {exc}",
            origin=_origin,
        ) from exc

    if not ex:
        raise ExecutionNotFoundError(execution_id, origin=_origin)

    dur_ms = _duration_ms(ex)
    result: dict[str, Any] = {
        "execution_id": getattr(ex, "execution_id", execution_id),
        "workflow_name": getattr(ex, "workflow_name", ""),
        "status": str(getattr(ex, "status", "UNKNOWN")),
        "started_at": _iso(getattr(ex, "start_time", None)),
        "duration_ms": dur_ms,
        "result": getattr(ex, "result", None),
        "failure": None,
    }

    # 2. Span tree / history processing
    has_spans = False
    try:
        trace = client.workflows.executions.get_workflow_execution_trace_summary(execution_id=execution_id)
        span_tree = getattr(trace, "span_tree", None) if trace else None
        if span_tree:
            flat = _flatten_span_tree(span_tree)
            graph = _build_agent_graph(flat)
            result.update(spans=flat, agent_nodes=graph["nodes"], agent_edges=graph["edges"], nb_activities=len(flat))
            has_spans = True
    except Exception as exc:
        log.debug("[%s] Trace summary failed for %s: %s", _origin, execution_id, exc)

    # 3. Fallback to Temporal history events if no span_tree telemetry is available
    if not has_spans:
        try:
            hist_resp = client.workflows.executions.get_workflow_execution_history(execution_id=execution_id)
            raw_hist_events = hist_resp.get("events", []) if isinstance(hist_resp, dict) else []
            if raw_hist_events:
                parsed_hist = _parse_history_to_activities(raw_hist_events)
                result.update({
                    "spans": parsed_hist["spans"],
                    "agent_nodes": parsed_hist["agent_nodes"],
                    "agent_edges": parsed_hist["agent_edges"],
                    "nb_activities": parsed_hist["nb_activities"] or 1,
                    "failure": parsed_hist["failure_info"],
                })
                if parsed_hist["events"]:
                    result["events"] = parsed_hist["events"]
                has_spans = True
        except Exception as exc:
            log.warning("[%s] History fetch failed for %s: %s", _origin, execution_id, exc)

    # 4. Final synthesis fallback if neither span_tree nor history returned nodes
    if not has_spans or not result.get("agent_nodes"):
        synth = _synth_graph_from_result(result.get("result"), dur_ms)
        result.update(synth)

    # 5. Fetch trace events if events array is still empty
    if "events" not in result or not result["events"]:
        try:
            events_resp = client.workflows.executions.get_workflow_execution_trace_events(execution_id=execution_id)
            raw_events = getattr(events_resp, "events", None) or []
            result["events"] = [
                {
                    "event_id": f"evt_{i}",
                    "ts_ms": 0,
                    "type": getattr(e, "event_type", "internal"),
                    "message": str(getattr(e, "name", "")) or str(getattr(e, "message", "")),
                }
                for i, e in enumerate(raw_events)
            ]
        except Exception as exc:
            log.warning("[%s] Trace events failed for %s: %s", _origin, execution_id, exc)
            result["events"] = []

    return result


def get_workflow_metrics(workflow_name: str) -> dict[str, Any] | None:
    """
    Get execution metrics for a specific workflow.
    Returns None if metrics are unavailable.
    """
    _origin = "app.integrations.mistral.workflows.get_workflow_metrics"
    try:
        client = get_mistral_client()
        m = client.workflows.metrics.get_workflow_metrics(workflow_name=workflow_name)
        if not m:
            return None
        return {
            "execution_count": getattr(getattr(m, "execution_count", None), "value", 0) or 0,
            "success_count": getattr(getattr(m, "success_count", None), "value", 0) or 0,
            "error_count": getattr(getattr(m, "error_count", None), "value", 0) or 0,
            "average_latency_ms": getattr(getattr(m, "average_latency_ms", None), "value", 0) or 0,
            "retry_rate": getattr(getattr(m, "retry_rate", None), "value", 0) or 0,
        }
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        log.warning("[%s] Failed to get metrics for %r: %s", _origin, workflow_name, exc)
        return None
