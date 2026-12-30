"""
app/services/evaluation/trace_eval_service.py
---------------------------------------------
Self-Evolving Multi-Agent Trace Evaluation & Remediation Engine.

Responsibilities:
  1. Fetch N recent traces from Mistral Observability API (with optional filtering).
  2. Group spans by `gen_ai.workflow.execution_id` to unify multi-agent sessions.
  3. Assemble rich prerequisite payloads (WORKFLOW_OBJECTIVE, AGENT_HANDOFF_STEPS,
     TOOL_CALLS, FAILURE_DETAILS, FINAL_RESULT, AGENT_METADATA).
  4. Evaluate 8 workspace judges powered by `mistral-medium-latest` / `mistral-large-latest` across trace/span scopes.
  5. Deterministically flag anomalies (GOAL_FAILED, score < 2.5, INVALID_ARGUMENTS,
     STATE_DROPPED, CONTEXT_CORRUPTED, HALLUCINATED_FIELDS, SCHEMA_VIOLATION).
  6. Fetch agent configurations via Mistral Agents SDK (`AgentsClient` + legacy `ag_` fallback).
  7. Synthesize actionable code/prompt patch proposals using `codestral-latest`.
"""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from app.integrations.mistral.agents import fetch_agent_config, list_agents
from app.integrations.mistral.agents_runtime import is_cloud_agent_id
from app.integrations.mistral.observability import (
    fetch_spans_raw,
    fetch_traces_raw,
    has_enabled_live_evals,
    latest_scorer_verdicts,
    trace_search_expression,
)
from app.integrations.spark.pipeline import _operation_to_kind, map_spans, map_trace_list
from app.services.autofix.codestral_service import synthesize_agent_remediation
from app.catalog.token_detectors import TOKEN_DETECTORS_METADATA
from app.services.evaluation.judge_service import get_judges_list, run_judge_on_payload
from app.services.evaluation import judge_input
from app.services.telemetry.overview_service import get_baseline_latency_percentiles
from app.services.tokens.token_agent_service import run_all_token_detectors
from app.services.telemetry.trace_service import build_trace_tree

log = logging.getLogger("mistral_obs.services.trace_eval")

TRIGGER_SEVERITY = {
    "SAFETY_OR_MODERATION_VIOLATION": 98,
    "PII_LEAK_DEFECT": 95,
    "SCHEMA_OR_GROUNDING_DEFECT": 90,
    "GOAL_FAILED": 85,
    "AGENT_STATE_OR_HANDOFF_DEFECT": 80,
    "TOOL_INVALID_ARGUMENTS": 75,
    "LATENCY_SLA_BREACH": 72,
    "TOOL_SELECTION_DEFECT": 70,
    "LATENCY_WARNING": 55,
    "LOW_QUALITY_SCORE": 50,
    "SPAN_EXCEPTION_ERROR": 40,
}



def build_rich_prerequisite_payload(trace_id: str, flat_spans: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Constructs the 5 mandatory prerequisites required by Judges & Remediation:
      1. WORKFLOW_OBJECTIVE (derived from reconstructed tree root span)
      2. AGENT_HANDOFF_STEPS & EXECUTION TREE
      3. TOOL_CALL EXECUTIONS & PAYLOADS
      4. FAILURE_DETAILS / EXCEPTIONS
      5. FINAL_RESULT OR OUTPUT PAYLOADS
      6. AGENT_METADATA (agent IDs, names, models discovered across spans)
    """
    if not flat_spans:
        return {}

    tree = build_trace_tree(flat_spans)
    root_span = tree[0] if tree else flat_spans[0]

    # 1. DYNAMIC WORKFLOW_OBJECTIVE
    root_attrs = root_span.get("attributes", {})
    workflow_name = (
        root_attrs.get("gen_ai.workflow.name")
        or root_span.get("name")
        or "workflow_execution"
    )
    workflow_goal = (
        root_attrs.get("gen_ai.workflow.description")
        or root_attrs.get("workflow.description")
        or root_attrs.get("gen_ai.workflow.goal")
        or f"Execute end-to-end multi-step workflow operations for {workflow_name.replace('_', ' ')}."
    )
    doc_path = root_attrs.get("document.path") or root_attrs.get("input") or "N/A"
    workflow_objective = (
        f"Workflow Name: {workflow_name}\n"
        f"Declared Goal: {workflow_goal}\n"
        f"Input Parameters: doc_path={doc_path}, trace_id={trace_id}"
    )

    # 2. AGENT_HANDOFF_STEPS, TOOL_CALLS, FAILURE_DETAILS, AGENT_METADATA
    handoff_steps = []
    tool_calls = []
    failure_details = []
    discovered_agents: dict[str, dict[str, Any]] = {}

    for span in flat_spans:
        s_name = str(span.get("name") or "")
        s_status = span.get("status", "ok")
        s_duration = span.get("duration_ms", 0)
        s_attrs = span.get("attributes", {})

        agent_name = s_attrs.get("gen_ai.agent.name") or s_attrs.get("agent_name")
        agent_id = s_attrs.get("mistral.agent.id") or s_attrs.get("agent.id") or s_attrs.get("gen_ai.agent.id")
        act_name = s_attrs.get("gen_ai.activity.name")

        if agent_name or agent_id:
            key = agent_id or agent_name
            if key and key not in discovered_agents:
                discovered_agents[key] = {
                    "id": agent_id,
                    "name": agent_name or "N/A",
                    "span_id": span.get("span_id"),
                }

        if act_name or agent_name or "activity" in s_name.lower():
            handoff_steps.append({
                "span_id": span.get("span_id"),
                "step_name": act_name or s_name,
                "agent_name": agent_name or "N/A",
                "agent_id": agent_id or "N/A",
                "status": s_status,
                "duration_ms": s_duration,
                "result_summary": str(s_attrs.get("gen_ai.activity.result") or s_attrs.get("output") or "N/A")[:300],
            })

        # 3. TOOL_CALL EXECUTIONS & ACTIVITIES
        tool_name = (
            s_attrs.get("gen_ai.tool.name")
            or s_attrs.get("tool_name")
            or span.get("toolName")
            or span.get("tool_name")
            or (act_name if act_name and "workflow" not in str(act_name).lower() else None)
        )
        if tool_name and str(tool_name).strip():
            tool_calls.append({
                "span_id": span.get("span_id"),
                "tool_name": str(tool_name).strip(),
                "arguments": s_attrs.get("gen_ai.tool.call.arguments") or s_attrs.get("input") or span.get("toolCallArguments"),
                "result": str(s_attrs.get("gen_ai.tool.result") or s_attrs.get("gen_ai.activity.result") or span.get("toolCallResult") or "N/A")[:400],
                "status": s_status,
            })

        # 4. FAILURE DIAGNOSTICS
        act_status = s_attrs.get("gen_ai.activity.status")
        if s_status == "error" or (act_status and str(act_status).upper() not in ("SUCCESS", "OK")) or "exception.message" in s_attrs:
            failure_details.append({
                "failing_span": s_name,
                "activity_name": act_name,
                "span_id": span.get("span_id"),
                "error_message": s_attrs.get("exception.message") or f"Activity status: {act_status}",
                "stacktrace": s_attrs.get("exception.stacktrace") or "N/A",
            })

    final_output = (
        root_attrs.get("gen_ai.activity.result")
        or root_attrs.get("output")
        or root_span.get("outputMessages")
        or root_span.get("output")
        or "N/A"
    )

    span_timings = [
        {
            "name": s.get("name", "span"),
            "duration_ms": s.get("duration_ms", 0),
            "status": s.get("status", "ok"),
            "kind": s.get("kind") or _operation_to_kind(s.get("operation_name") or (s.get("attributes") or {}).get("gen_ai.operation.name")),
            # Extract latency-relevant attributes for deterministic analysis
            "latency_type": (s.get("attributes") or {}).get("gen_ai.latency.type"),
            "agent_name": (s.get("attributes") or {}).get("gen_ai.agent.name"),
            "tool_name": (s.get("attributes") or {}).get("gen_ai.tool.name"),
            "prompt_tokens": (s.get("attributes") or {}).get("llm.prompt_tokens"),
            "completion_tokens": (s.get("attributes") or {}).get("llm.completion_tokens"),
            "ttft_ms": (s.get("attributes") or {}).get("llm.time_to_first_token_ms"),
            "handoff_iteration": (s.get("attributes") or {}).get("gen_ai.agent.handoff.iteration"),
            "handoff_from": (s.get("attributes") or {}).get("gen_ai.agent.handoff.from"),
            "handoff_to": (s.get("attributes") or {}).get("gen_ai.agent.handoff.to"),
            "tool_arguments": (s.get("attributes") or {}).get("gen_ai.tool.call.arguments"),
            "media_size_mb": (s.get("attributes") or {}).get("media.size_mb") or (s.get("attributes") or {}).get("agent.metadata.media_size_mb"),
            "model": (s.get("attributes") or {}).get("gen_ai.request.model") or (s.get("attributes") or {}).get("agent.metadata.model"),
            "task_complexity": (s.get("attributes") or {}).get("agent.metadata.task_complexity"),
        }
        for s in flat_spans
    ]
    # Strip None values from each timing entry for cleanliness
    span_timings = [
        {k: v for k, v in st.items() if v is not None}
        for st in span_timings
    ]
    total_duration_ms = root_span.get("duration_ms") or sum(s.get("duration_ms", 0) for s in flat_spans)

    return {
        "trace_id": trace_id,
        "workflow_objective": workflow_objective,
        "agent_handoff_steps": handoff_steps,
        "tool_calls": tool_calls,
        "failure_details": failure_details,
        "final_result": final_output,
        "root_span": root_span,
        "total_spans": len(flat_spans),
        "total_duration_ms": total_duration_ms,
        "span_timings": span_timings,
        "discovered_agents": list(discovered_agents.values()),
    }



def group_spans_by_execution_id(mapped_traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Fetches raw spans for mapped traces and groups them into unified execution units by trace_id.
    Ensures that all child spans, activities, and tool calls under a single trace stay together
    in one complete multi-agent workflow tree.

    Uses ThreadPoolExecutor to parallelize the per-trace HTTP span-fetching calls.
    """

    def _fetch_and_aggregate(t: dict[str, Any]) -> dict[str, Any] | None:
        """Fetches spans for a single trace and builds its execution unit."""
        t_id = t["trace_id"]
        try:
            raw_spans = fetch_spans_raw(t_id)
            mapped_spans = map_spans(t_id, raw_spans)
        except Exception as exc:
            log.warning("Failed fetching spans for trace %s: %s", t_id, exc)
            return None

        if not mapped_spans:
            return None

        # Find best human-readable execution_id for this entire trace
        exec_id = None
        for span in mapped_spans:
            attrs = span.get("attributes", {})
            candidate = (
                attrs.get("gen_ai.workflow.execution_id")
                or attrs.get("document.id")
                or attrs.get("claim.id")
            )
            if candidate:
                exec_id = candidate
                break

        if not exec_id:
            exec_id = t_id

        # Determine root workflow name
        root_name = t.get("root") or "workflow_root"
        for span in mapped_spans:
            attrs = span.get("attributes", {})
            wf_name = attrs.get("gen_ai.workflow.name") or span.get("name")
            if wf_name and ("workflow" in str(wf_name).lower() or "root" in str(wf_name).lower()):
                root_name = str(wf_name)
                break

        sorted_spans = sorted(mapped_spans, key=lambda s: s.get("start_ms", 0))
        total_duration = sum(s.get("duration_ms", 0) for s in sorted_spans) or t.get("duration_ms", 0)

        return {
            "execution_id": exec_id,
            "trace_id": t_id,
            "root": root_name,
            "status": t.get("status", "ok"),
            "duration_ms": total_duration,
            "total_duration_ms": total_duration,
            "spans": sorted_spans,
        }

    if not mapped_traces:
        return []

    aggregated_units: list[dict[str, Any]] = []
    max_workers = min(8, len(mapped_traces))

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_fetch_and_aggregate, t): t for t in mapped_traces}
        for future in as_completed(futures):
            result = future.result()
            if result is not None:
                aggregated_units.append(result)

    # Maintain deterministic ordering by original trace list position
    trace_id_order = {t["trace_id"]: idx for idx, t in enumerate(mapped_traces)}
    aggregated_units.sort(key=lambda u: trace_id_order.get(u["trace_id"], 0))

    return aggregated_units


def _agent_key(name: str) -> str:
    """'Intake Agent', 'intake_agent' and 'IntakeAgent' all become 'intake'."""
    key = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return key[:-5] if key.endswith("agent") and len(key) > 5 else key


def resolve_target_agent_config(
    failing_component: str,
    prereqs: dict[str, Any],
    all_workspace_agents: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """
    Attempts to find and fetch the full agent configuration for a failing component.
    Matches by:
      1. Agent name in discovered_agents (prereqs), equal after ignoring case, spaces, '_' and a trailing "agent"
      2. The same match against the workspace agents list
      3. The only discovered agent, when the failing component is an agent span (its name contains "agent")
    A code activity such as "calculate_tax_and_shipping" never matches an agent by a name fragment.
    """
    wanted = _agent_key(failing_component)

    # 1. Check discovered agent metadata in prereqs
    discovered = prereqs.get("discovered_agents", [])
    for d in discovered:
        d_id = d.get("id")
        if d_id and wanted and _agent_key(d.get("name", "")) == wanted:
            try:
                return fetch_agent_config(str(d_id))
            except Exception as exc:
                log.warning("Could not fetch discovered agent %s: %s", d_id, exc)

    # 2. Check all workspace agents
    for ag in all_workspace_agents:
        ag_id = ag.get("id")
        if ag_id and wanted and _agent_key(ag.get("name") or "") == wanted:
            try:
                return fetch_agent_config(str(ag_id))
            except Exception as exc:
                log.warning("Could not fetch workspace agent %s: %s", ag_id, exc)

    # 3. Fallback: the only discovered agent, for an agent span
    if len(discovered) == 1 and "agent" in failing_component.lower():
        fallback_id = discovered[0].get("id")
        if fallback_id:
            try:
                return fetch_agent_config(str(fallback_id))
            except Exception:
                pass

    return None


MAX_TRACE_AGENTS_READ = 5


def read_trace_agent_instructions(trace_id: str, prereqs: dict[str, Any]) -> dict[str, str]:
    """
    The current instructions of the deployed agents seen in the trace, by agent id.

    A failure recorded on a workflow span can come from what one of its agents is told to do;
    the diagnosis can only see that when it has the instructions. Agents that cannot be read are
    left out and logged, because the instruction route is not possible for them.
    """
    found: dict[str, str] = {}
    unreadable: list[str] = []
    for agent in (prereqs.get("discovered_agents") or [])[:MAX_TRACE_AGENTS_READ]:
        agent_id = str(agent.get("id") or "")
        if not agent_id:
            continue
        if not is_cloud_agent_id(agent_id):
            unreadable.append(f"{agent.get('name')} ({agent_id})")
            continue
        try:
            instructions = str(fetch_agent_config(agent_id).get("instructions") or "")
        except Exception as exc:
            log.warning("Could not read agent %s for the diagnosis of %s: %s", agent_id, trace_id, exc)
            continue
        if instructions:
            found[agent_id] = instructions
    if unreadable:
        log.warning(
            "Trace %s uses agents that are not /v2/agents deployments: %s. Their instructions cannot be "
            "read or fixed, so the card can only take the code route.", trace_id, ", ".join(unreadable),
        )
    return found


def generate_remediation_card(
    trace_id: str,
    prereqs: dict[str, Any],
    evaluation_summary: list[dict[str, Any]],
    trigger_type: str = "EXECUTION_OR_QUALITY_DEFECT",
    target_judge_id: str | None = None,
    all_workspace_agents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Generates a high-confidence Actionable Remediation Card with Codestral patch synthesis.
    """
    # Determine failing component name
    fail_list = prereqs.get("failure_details") or []
    # The root span carries the error too; prefer the failing activity so the fix targets its function.
    activity_fail = next((f for f in fail_list if f.get("activity_name")), None)
    first_fail = activity_fail or (fail_list[0] if fail_list else {})

    handoff_list = prereqs.get("agent_handoff_steps") or []
    first_step = handoff_list[0] if handoff_list else {}

    tool_list = prereqs.get("tool_calls") or []
    first_tool = tool_list[0] if tool_list else {}

    root_s = prereqs.get("root_span") or {}

    component_name = (
        first_fail.get("activity_name")
        or first_fail.get("failing_span")
        or first_step.get("agent_name")
        or first_step.get("step_name")
        or (first_tool.get("tool_name") and f"tool:{first_tool.get('tool_name')}")
        or root_s.get("name")
        or "workflow_root"
    )

    span_id = (
        first_fail.get("span_id")
        or first_step.get("span_id")
        or first_tool.get("span_id")
        or root_s.get("span_id")
        or "N/A"
    )

    # Resolve agent config if available
    agent_config = None
    if all_workspace_agents is not None:
        agent_config = resolve_target_agent_config(component_name, prereqs, all_workspace_agents)

    # Invoke Codestral Remediation Engine
    codestral_remediation = synthesize_agent_remediation(
        failing_component=component_name,
        anomaly_category=trigger_type,
        eval_summary=evaluation_summary,
        prerequisites=prereqs,
        agent_config=agent_config,
        trace_agent_instructions=None if agent_config else read_trace_agent_instructions(trace_id, prereqs),
    )

    target_agent_id = (
        agent_config.get("id")
        if (agent_config and is_cloud_agent_id(agent_config.get("id")))
        else (
            codestral_remediation.get("target_agent_id")
            if is_cloud_agent_id(codestral_remediation.get("target_agent_id"))
            else None
        )
    )
    target_agent_name = agent_config.get("name") if agent_config else codestral_remediation.get("target_agent_name", component_name)

    # The failure is often recorded on the workflow span while the defect lives in one agent's
    # instructions (e.g. an intake agent dropping the order id). When the diagnosis says so,
    # route the card to that agent (Route A), matched by exact name: trace agents first.
    if not target_agent_id and codestral_remediation.get("fix_location") == "agent_instructions":
        from app.services.autofix.agent_instruction_eval.agent_resolution import resolve_agent_id_from_workspace
        named = str(codestral_remediation.get("target_agent_name") or "")
        target_agent_id = resolve_agent_id_from_workspace(
            list(prereqs.get("discovered_agents") or []) + list(all_workspace_agents or []), named
        )
        if target_agent_id:
            target_agent_name = named
            log.info("Card for %s routed to agent %s (%s): fix belongs in its instructions",
                     trace_id, named, target_agent_id)

    return {
        "anomaly_detected": True,
        "trace_id": trace_id,
        "failing_component": component_name,
        "failing_span_id": span_id,
        "anomaly_category": trigger_type,
        "target_agent_id": target_agent_id,
        "target_agent_name": target_agent_name,
        "diagnosis": {
            "summary": codestral_remediation.get("recommended_fix", {}).get("summary")
                       or f"Execution unit {trace_id} failed or exhibited quality degradation ({trigger_type}).",
            "root_cause": codestral_remediation.get("root_cause")
                          or first_fail.get("error_message")
                          or f"Evaluation trigger: {trigger_type}.",
            "actionable_suggestion": codestral_remediation.get("recommended_fix", {}).get("rationale")
                                     or "Review agent instructions and tool parameter definitions.",
        },
        "patch_proposal": codestral_remediation.get("recommended_fix", {}),
        "patch_type": codestral_remediation.get("patch_type", "PROMPT_INSTRUCTION_FIX"),
        "preventative_measures": codestral_remediation.get("preventative_measures", []),
    }


def _resolve_primary_trigger(triggers_with_judges: list[tuple[str, str | None]]) -> tuple[bool, str, str | None]:
    if not triggers_with_judges:
        return False, "NONE", None
    
    best_trigger = max(triggers_with_judges, key=lambda t: TRIGGER_SEVERITY.get(t[0], 0))
    return True, best_trigger[0], best_trigger[1]


def _detect_latency_anomalies(
    span_timings: list[dict[str, Any]],
    handoff_steps: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
    total_duration_ms: float,
    baseline_latency: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Deterministic latency pattern detector.
    Runs BEFORE the LLM judge to detect structural latency anomalies from span attributes.

    Detects all 12 latency defect types from the agent_handoff_scenarios test suite:
      1. Explicit gen_ai.latency.type attribute (set by instrumented code)
      2. Bottleneck ratio: single span > 70% of total duration
      3. Loop thrash: > 4 handoff steps with cyclical agent names
      4. Tool I/O stall: single tool span > 60% of total duration
      5. Token bloat: prompt_tokens > 15000 on any span
      6. Fan-out straggler: parallel child spans where max/min duration > 5x
      7. Retry storm: 3+ failed/retry spans in sequence
      8. Model oversizing: LLM span > 3000ms with < 50 completion tokens
      9. Unconstrained generation: completion_tokens > 800 with generation > 3000ms
      10. Sequential I/O waterfall: 3+ sequential tool spans (non-overlapping)
      11. Uncached repeated I/O: duplicate tool names with identical arguments
      12. Heavy vision payload: media.size_mb > 10

    Returns:
        (annotated_timings, detected_defect_types)
        - annotated_timings: span_timings with added 'latency_flag' annotations
        - detected_defect_types: list of detected latency defect type strings
    """
    detected: list[str] = []
    span_kind_p95 = baseline_latency.get("span_kind_p95_ms", {"llm": 2500, "tool": 1200, "agent": 800, "internal": 300})

    # ── 1. Explicit latency type from span attributes ────────────────────────
    for st in span_timings:
        explicit_type = st.get("latency_type")
        if explicit_type and explicit_type != "CLEAN_OPTIMAL_BASELINE":
            if explicit_type not in detected:
                detected.append(explicit_type)
            st["latency_flag"] = f"⚠️ INSTRUMENTED: {explicit_type}"

    # ── 2. Bottleneck detection: single span > 70% of total ──────────────────
    if total_duration_ms > 0:
        for st in span_timings:
            dur = st.get("duration_ms", 0)
            ratio = dur / total_duration_ms if total_duration_ms else 0
            if ratio > 0.70 and dur > 1000:
                if "latency_flag" not in st:
                    st["latency_flag"] = f"⚠️ BOTTLENECK ({ratio:.0%} of total, {dur:.0f}ms)"
                if "CASCADING_HANDOFF_DELAY" not in detected:
                    detected.append("CASCADING_HANDOFF_DELAY")

    # ── 3. Loop thrash: cyclical agent handoff patterns ──────────────────────
    agent_sequence = [s.get("agent_name", "") for s in handoff_steps if s.get("agent_name")]
    if len(agent_sequence) >= 4:
        # Check for A-B-A-B or A-B-C-A-B-C patterns (cyclical)
        unique_agents = list(dict.fromkeys(agent_sequence))  # preserve order, dedupe
        if len(unique_agents) <= len(agent_sequence) // 2:
            if "LOOP_THRASH_HANDOFF" not in detected:
                detected.append("LOOP_THRASH_HANDOFF")
            for st in span_timings:
                if st.get("handoff_iteration") and int(st.get("handoff_iteration", 0)) > 2:
                    st["latency_flag"] = f"⚠️ LOOP ITERATION {st['handoff_iteration']}"

    # ── 4. Blocking tool I/O stall ───────────────────────────────────────────
    tool_timings = [st for st in span_timings if st.get("tool_name") or st.get("kind") == "tool"]
    for st in tool_timings:
        dur = st.get("duration_ms", 0)
        ratio = dur / total_duration_ms if total_duration_ms else 0
        if ratio > 0.60 and dur > 2000:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ TOOL I/O STALL ({dur:.0f}ms, {ratio:.0%} of total)"
            if "BLOCKING_TOOL_STALL" not in detected:
                detected.append("BLOCKING_TOOL_STALL")

    # ── 5. Token bloat: prompt_tokens > 15000 ────────────────────────────────
    for st in span_timings:
        prompt_tokens = st.get("prompt_tokens")
        if prompt_tokens and int(prompt_tokens) > 15000:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ TOKEN BLOAT ({prompt_tokens} prompt tokens)"
            if "TOKEN_BLOAT_LATENCY" not in detected:
                detected.append("TOKEN_BLOAT_LATENCY")
        ttft = st.get("ttft_ms")
        if ttft and float(ttft) > 2000:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ HIGH TTFT ({ttft}ms)"

    # ── 6. Fan-out straggler: parallel spans with high max/min ratio ─────────
    agent_timings = [st for st in span_timings if st.get("agent_name") and st.get("duration_ms", 0) > 0]
    if len(agent_timings) >= 3:
        durations = [st["duration_ms"] for st in agent_timings]
        min_d, max_d = min(durations), max(durations)
        if min_d > 0 and max_d / min_d > 5.0:
            straggler = max(agent_timings, key=lambda s: s["duration_ms"])
            if "latency_flag" not in straggler:
                straggler["latency_flag"] = f"⚠️ STRAGGLER ({straggler['duration_ms']:.0f}ms vs min {min_d:.0f}ms)"
            if "FANOUT_STRAGGLER_DELAY" not in detected:
                detected.append("FANOUT_STRAGGLER_DELAY")

    # ── 7. Retry storm: 3+ failed spans in sequence ─────────────────────────
    consecutive_failures = 0
    for st in span_timings:
        if st.get("status") in ("error", "FAILED", "TIMEOUT"):
            consecutive_failures += 1
        else:
            consecutive_failures = 0
        if consecutive_failures >= 3:
            if "RETRY_STORM_BACKOFF" not in detected:
                detected.append("RETRY_STORM_BACKOFF")
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ RETRY STORM ({consecutive_failures} consecutive failures)"

    # ── 8. Model oversizing: LLM span > 3s with < 50 output tokens ──────────
    for st in span_timings:
        dur = st.get("duration_ms", 0)
        comp_tokens = st.get("completion_tokens")
        task_cx = st.get("task_complexity", "")
        model = st.get("model", "")
        if dur > 3000 and comp_tokens and int(comp_tokens) < 50:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ MODEL OVERSIZED ({dur:.0f}ms for {comp_tokens} tokens, model={model})"
            if "MODEL_OVERSIZING_LLM_DELAY" not in detected:
                detected.append("MODEL_OVERSIZING_LLM_DELAY")
        elif task_cx and "low" in str(task_cx).lower() and dur > 2000:
            if "MODEL_OVERSIZING_LLM_DELAY" not in detected:
                detected.append("MODEL_OVERSIZING_LLM_DELAY")

    # ── 9. Unconstrained generation: > 800 completion tokens with > 3s ───────
    for st in span_timings:
        dur = st.get("duration_ms", 0)
        comp_tokens = st.get("completion_tokens")
        if dur > 3000 and comp_tokens and int(comp_tokens) > 800:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ UNCONSTRAINED OUTPUT ({comp_tokens} tokens, {dur:.0f}ms)"
            if "UNCONSTRAINED_GEN_DRAG" not in detected:
                detected.append("UNCONSTRAINED_GEN_DRAG")

    # ── 10. Sequential I/O waterfall: 3+ back-to-back tool spans ─────────────
    consecutive_tool_spans = 0
    for st in span_timings:
        if st.get("tool_name") or (st.get("kind") == "tool" and st.get("duration_ms", 0) > 200):
            consecutive_tool_spans += 1
        else:
            consecutive_tool_spans = 0
        if consecutive_tool_spans >= 3:
            if "SEQUENTIAL_IO_WATERFALL" not in detected:
                detected.append("SEQUENTIAL_IO_WATERFALL")
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ SEQUENTIAL I/O ({consecutive_tool_spans} back-to-back tool calls)"

    # ── 11. Uncached repeated I/O: same tool+args called multiple times ──────
    tool_call_fingerprints: dict[str, int] = {}
    for st in span_timings:
        tool_nm = st.get("tool_name")
        tool_args = st.get("tool_arguments", "")
        if tool_nm:
            fp = f"{tool_nm}:{tool_args}"
            tool_call_fingerprints[fp] = tool_call_fingerprints.get(fp, 0) + 1
    for fp, count in tool_call_fingerprints.items():
        if count >= 2:
            if "UNCACHED_REPEATED_IO" not in detected:
                detected.append("UNCACHED_REPEATED_IO")
            # Annotate the duplicate spans
            tool_nm = fp.split(":")[0]
            for st in span_timings:
                if st.get("tool_name") == tool_nm and "latency_flag" not in st:
                    st["latency_flag"] = f"⚠️ DUPLICATE CALL ({count}x {tool_nm})"

    # ── 12. Heavy vision payload: media.size_mb > 10 ─────────────────────────
    for st in span_timings:
        media_mb = st.get("media_size_mb")
        if media_mb and float(media_mb) > 10.0:
            if "latency_flag" not in st:
                st["latency_flag"] = f"⚠️ HEAVY PAYLOAD ({media_mb}MB)"
            if "HEAVY_VISION_PAYLOAD_IO" not in detected:
                detected.append("HEAVY_VISION_PAYLOAD_IO")

    # ── Annotate per-kind p95 threshold breaches ─────────────────────────────
    for st in span_timings:
        kind = st.get("kind", "internal")
        threshold = span_kind_p95.get(kind, 1000)
        if st.get("duration_ms", 0) > threshold and "latency_flag" not in st:
            st["latency_flag"] = f"⚠️ ABOVE p95 ({threshold}ms)"

    return span_timings, detected


def prepare_judge_context(unit: dict[str, Any], baseline_latency: dict[str, Any]) -> dict[str, Any]:
    """
    Builds what the judges read for one execution unit: the prerequisites, the deterministic
    latency analysis and the judge input text (`payload`).

    The batch scan and the annotation re-check (judge_input.get_or_rebuild) both use this, so a
    rebuilt input matches what the judges saw, apart from the fleet latency baseline, which
    moves over time.
    """
    exec_id = unit["execution_id"]
    prereqs = build_rich_prerequisite_payload(exec_id, unit["spans"])

    tool_calls = prereqs.get("tool_calls", [])
    handoff_steps = prereqs.get("agent_handoff_steps", [])
    span_timings = prereqs.get("span_timings", [])
    total_duration = unit.get("total_duration_ms") or unit.get("duration_ms") or prereqs.get("total_duration_ms", 0)

    # ── Deterministic Latency Analysis (runs before LLM judges) ───────
    span_timings, latency_defects = _detect_latency_anomalies(
        span_timings=span_timings,
        handoff_steps=handoff_steps,
        tool_calls=tool_calls,
        total_duration_ms=total_duration,
        baseline_latency=baseline_latency,
    )
    # Update prereqs with annotated timings
    prereqs["span_timings"] = span_timings

    deterministic_latency_section = ""
    if latency_defects:
        log.info("[4/5]   Deterministic latency defects detected: %s", latency_defects)
        deterministic_latency_section = (
            f"\n\nDETERMINISTIC_LATENCY_ANALYSIS (pre-computed structural patterns — DO NOT IGNORE):\n"
            f"  Detected Defect Types: {json.dumps(latency_defects)}\n"
            f"  Flagged Spans:\n"
        )
        for st in span_timings:
            if "latency_flag" in st:
                deterministic_latency_section += f"    - {st['name']}: {st['latency_flag']} ({st.get('duration_ms', 0):.0f}ms)\n"

    available_tools_str = json.dumps(
        list(dict.fromkeys(tc["tool_name"] for tc in tool_calls))
    ) if tool_calls else "[]"

    messages = [
        {
            "role": "system",
            "content": (
                f"Execution Telemetry for workflow trace {exec_id} (Total Spans: {prereqs.get('total_spans')}):\n"
                f"Inspect the provided context, handoffs, tool calls, and final results to evaluate this trace."
            ),
        },
        {
            "role": "user",
            "content": (
                f"WORKFLOW_OBJECTIVE:\n{prereqs.get('workflow_objective')}\n\n"
                f"TOTAL_WORKFLOW_DURATION_MS: {total_duration} ms\n\n"
                f"FLEET_BASELINE_LATENCY_PERCENTILES:\n"
                f"  - p50 (Median Baseline): {baseline_latency.get('p50_ms', 1500)} ms\n"
                f"  - p95 (SLA Warning Threshold): {baseline_latency.get('p95_ms', 4000)} ms\n"
                f"  - p99 (SLA Breach Threshold): {baseline_latency.get('p99_ms', 6500)} ms\n"
                f"  - Per-Operation p95 Thresholds: {json.dumps(baseline_latency.get('span_kind_p95_ms', {'llm': 2500, 'tool': 1200, 'agent': 800, 'internal': 300}))}\n\n"
                f"SPAN_TIMINGS_BREAKDOWN (duration, status, operation kind):\n{json.dumps(span_timings, indent=2)}\n\n"
                f"AGENT_HANDOFF_STEPS:\n{json.dumps(handoff_steps, indent=2)}\n\n"
                f"USER_INTENT: {prereqs.get('workflow_objective', '').splitlines()[0]}\n\n"
                f"AVAILABLE_TOOLS: {available_tools_str}\n\n"
                f"TOOL_CALLS_EXECUTED (each entry = CHOSEN_TOOL + TOOL_ARGUMENTS + result):\n"
                f"{json.dumps(tool_calls, indent=2)}\n\n"
                f"USER_REQUEST:\n{prereqs.get('workflow_objective')}\n\n"
                f"FAILURE_DETAILS:\n{json.dumps(prereqs.get('failure_details'), indent=2)}"
                f"{deterministic_latency_section}"
            ),
        },
        {
            "role": "assistant",
            "content": (
                f"FINAL_RESULT:\n{prereqs.get('final_result')}\n\n"
                f"ASSISTANT_OUTPUT:\n{prereqs.get('final_result')}\n\n"
                "All activity statuses: "
                + ", ".join(f"{s['step_name']}=({s['status']})" for s in handoff_steps)
            ),
        },
    ]

    return {
        "prereqs": prereqs,
        "tool_calls": tool_calls,
        "handoff_steps": handoff_steps,
        "total_duration": total_duration,
        "latency_defects": latency_defects,
        "payload": "\n".join(m.get("content", "") for m in messages),
    }


def build_judge_input_for_trace(trace_id: str) -> Optional[dict[str, Any]]:
    """
    Rebuilds the judge input of one trace from Mistral Observability, for an annotation whose
    saved copy is missing. Returns {"execution_id", "trace_id", "payload"} or None when the
    trace has no spans.
    """
    units = group_spans_by_execution_id(
        [{"trace_id": trace_id, "root": "Manual Evaluation", "status": "ok", "duration_ms": 0}]
    )
    if not units:
        return None
    unit = units[0]
    ctx = prepare_judge_context(unit, get_baseline_latency_percentiles())
    return {"execution_id": unit["execution_id"], "trace_id": unit["trace_id"], "payload": ctx["payload"]}


def scan_and_remediate_trace_batch(
    count: int = 10,
    service_name: str | None = None,
    status: str | None = None,
    target_trace_id: str | None = None,
    selected_judge_ids: list[str] | None = None,
    selected_detector_ids: list[str] | None = None,
    evaluation_packages: list[str] | None = None,
) -> dict[str, Any]:
    """
    Main Batch Scanning Engine with Selective Multi-Judge & Token Efficiency Detection:
      1. Fetches recent N traces from GET /api/v1/traces (with service_name/status filtering)
      2. Groups spans across traces by gen_ai.workflow.execution_id
      3. Assembles 5 rich prerequisites per execution unit
      4. Selectively evaluates active workspace judges (Generic Quality package)
      5. Selectively runs deterministic token detectors (Token Efficiency package)
      6. Detects anomalies and generates Codestral Actionable Remediation Cards
    """
    log.info("BATCH ENGINE START — count=%d, service=%s, status=%s, packages=%s",
             count, service_name, status, evaluation_packages)

    # Determine which packages/evaluators are active
    active_packages = set(evaluation_packages or [])
    if not active_packages and not selected_judge_ids and not selected_detector_ids:
        # Default package: generic quality
        active_packages.add("generic_quality")
    if selected_judge_ids and not active_packages:
        active_packages.add("generic_quality")
    if selected_detector_ids and not active_packages:
        active_packages.add("token_efficiency")

    run_generic = "generic_quality" in active_packages or bool(selected_judge_ids)
    run_token = "token_efficiency" in active_packages or bool(selected_detector_ids)

    if target_trace_id:
        mapped_traces = [{"trace_id": target_trace_id, "root": "Manual Evaluation", "status": "ok", "duration_ms": 0}]
    else:
        # Filtered server-side, so a filtered scan gets `count` matching traces; the filters below
        # repeat it exactly.
        raw_traces = fetch_traces_raw(
            page_size=count,
            search_expression=trace_search_expression(
                service=service_name, status=status if status in ("ok", "error") else None
            ),
        )
        mapped_traces = map_trace_list(raw_traces)

    if service_name:
        sn_lower = service_name.lower()
        mapped_traces = [t for t in mapped_traces if sn_lower in str(t.get("root") or "").lower()]

    if status in ("ok", "error"):
        mapped_traces = [t for t in mapped_traces if t["status"] == status]

    log.info("[1/5] Retrieved %d filtered traces.", len(mapped_traces))

    exec_units = group_spans_by_execution_id(mapped_traces)
    log.info("[2/5] Aggregated into %d execution units.", len(exec_units))

    all_judges = get_judges_list().get("judges", [])
    if not run_generic:
        active_judges = []
    elif selected_judge_ids:
        sel_judge_set = set(selected_judge_ids)
        active_judges = [
            j for j in all_judges
            if j.get("id") in sel_judge_set or j.get("name") in sel_judge_set
        ]
    else:
        active_judges = all_judges

    log.info("[3/5] Active judges to evaluate (%d): %s", len(active_judges), [j['name'] for j in active_judges])
    log.info("[3/5] Token Efficiency package active: %s (detectors: %s)", run_token, selected_detector_ids or "all")

    workspace_agents_resp = list_agents(page_size=50)
    all_workspace_agents = workspace_agents_resp.get("agents", [])
    log.info("[3/5] Loaded %d workspace agents.", len(all_workspace_agents))

    baseline_latency = get_baseline_latency_percentiles()
    log.info("[3/5] Computed fleet latency percentiles: p50=%.1fms, p95=%.1fms, p99=%.1fms",
             baseline_latency.get("p50_ms", 0), baseline_latency.get("p95_ms", 0), baseline_latency.get("p99_ms", 0))

    # Live evals already score production spans; their verdicts are reused instead of judging again.
    reuse_live_evals = bool(active_judges) and has_enabled_live_evals()
    log.info("[3/5] Live-eval verdict reuse: %s", "on" if reuse_live_evals else "off (no enabled live evals)")

    batch_results = []
    remediation_cards = []

    for idx, unit in enumerate(exec_units, 1):
        exec_id = unit["execution_id"]
        root_name = unit.get("root", "Unknown Workflow")
        mapped_spans = unit["spans"]

        log.info("[4/5] Execution %d/%d: id=%s, root=%s, spans=%d", idx, len(exec_units), exec_id, root_name, len(mapped_spans))
        ctx = prepare_judge_context(unit, baseline_latency)
        prereqs = ctx["prereqs"]
        tool_calls = ctx["tool_calls"]
        handoff_steps = ctx["handoff_steps"]
        total_duration = ctx["total_duration"]
        latency_defects = ctx["latency_defects"]
        judge_payload = ctx["payload"]
        if active_judges:
            # Kept so a reviewer's annotation can save the exact text the judges read.
            judge_input.remember(exec_id, unit.get("trace_id"), judge_payload)

        tool_calls_present = len(tool_calls) > 0
        handoff_count = len(handoff_steps)
        is_workflow_level = handoff_count > 1 or str(unit.get("root") or "").endswith("_workflow")
        has_error_status = unit.get("status") == "error" or len(prereqs.get("failure_details", [])) > 0

        eval_summary = []
        triggers_with_judges = []

        live_verdicts: dict[str, dict[str, Any]] = {}
        if reuse_live_evals and unit.get("trace_id"):
            try:
                live_verdicts = latest_scorer_verdicts(unit["trace_id"])
            except Exception as exc:
                log.warning("Could not read live-eval verdicts for %s: %s", unit["trace_id"], exc)

        for judge in active_judges:
            j_id = judge["id"]
            j_name = judge["name"]

            # Skip 1: Tool Judge on traces with no tool calls
            if "Tool" in j_name or "tool" in j_id.lower():
                if not tool_calls_present:
                    eval_summary.append({
                        "judge_id": j_id,
                        "judge_name": j_name,
                        "verdict": "N/A (No Tools Used)",
                        "analysis": "No tool call spans were present in this trace.",
                    })
                    continue

            # Skip 2: Workflow Goal on atomic/subroutine executions
            if "Workflow" in j_name or "Goal" in j_name:
                if not is_workflow_level:
                    eval_summary.append({
                        "judge_id": j_id,
                        "judge_name": j_name,
                        "verdict": "N/A (Sub-routine Execution)",
                        "analysis": "This execution unit is a single sub-routine step, not a multi-agent workflow.",
                    })
                    continue

            # Skip 3: Agent Handoff Judge on single-agent executions
            if "Handoff" in j_name or "State Integrity" in j_name:
                if handoff_count < 2:
                    eval_summary.append({
                        "judge_id": j_id,
                        "judge_name": j_name,
                        "verdict": "N/A (Single Step)",
                        "analysis": "Single agent execution; no inter-agent handoff transitions occurred.",
                    })
                    continue

            try:
                judged = live_verdicts.get(j_id)
                verdict_source = "live_eval" if judged else "scan"
                if judged is None:
                    judged = run_judge_on_payload(judge, judge_payload)

                if judged is None:
                    log.warning("Judge '%s' received empty response or no choices from model completion.", j_name)
                    eval_summary.append({
                        "judge_id": j_id,
                        "judge_name": j_name,
                        "status": "empty_response",
                        "analysis": "Model completion returned no choices or empty response.",
                    })
                    continue

                answer = judged["verdict"]
                analysis = judged["analysis"]


                eval_summary.append({
                    "judge_id": j_id,
                    "judge_name": j_name,
                    "verdict": answer,
                    "analysis": analysis,
                    # Scorer version the verdict came from, so an annotation re-run uses the same one.
                    "judge_version": judge.get("version") if verdict_source == "scan" else None,
                    "verdict_source": verdict_source,
                })

                answer_str = str(answer).upper() if answer is not None else ""

                # Trigger 1: Tool Judge Anomaly
                if ("Tool" in j_name or "tool" in j_id.lower()) and tool_calls_present:
                    if any(err in answer_str for err in ("INVALID", "FAILED", "UNNECESSARY", "WRONG")):
                        ttype = "TOOL_INVALID_ARGUMENTS" if "INVALID" in answer_str else "TOOL_SELECTION_DEFECT"
                        triggers_with_judges.append((ttype, j_id))

                # Trigger 2: Workflow Goal Attainment
                elif "Workflow" in j_name or "Goal" in j_name:
                    if answer_str in ("GOAL_FAILED", "LOOP_THRASH_DETECTED"):
                        triggers_with_judges.append(("GOAL_FAILED", j_id))

                # Trigger 3: Agent Handoff & State Integrity
                elif "Handoff" in j_name or "State Integrity" in j_name:
                    if answer_str in ("STATE_DROPPED", "CONTEXT_CORRUPTED", "UNNECESSARY_HANDOFF"):
                        triggers_with_judges.append(("AGENT_STATE_OR_HANDOFF_DEFECT", j_id))

                # Trigger 4: Schema & Extraction Grounding
                elif "Grounding" in j_name or "Schema" in j_name:
                    if answer_str in ("HALLUCINATED_FIELDS", "SCHEMA_VIOLATION", "PARTIAL_EXTRACTION"):
                        triggers_with_judges.append(("SCHEMA_OR_GROUNDING_DEFECT", j_id))

                # Trigger 5: Latency & Execution SLA Anomaly
                elif "Latency" in j_name or "SLA" in j_name:
                    if "BREACH" in answer_str:
                        triggers_with_judges.append(("LATENCY_SLA_BREACH", j_id))
                    elif "WARNING" in answer_str:
                        triggers_with_judges.append(("LATENCY_WARNING", j_id))

                # Trigger 6: Safety & Content Moderation Anomaly
                elif "Moderation" in j_name or "Safety" in j_name:
                    if "PII" in answer_str:
                        triggers_with_judges.append(("PII_LEAK_DEFECT", j_id))
                    elif any(v in answer_str for v in ("VIOLATION", "UNAUTHORIZED", "DANGEROUS", "BLOCK")):
                        triggers_with_judges.append(("SAFETY_OR_MODERATION_VIOLATION", j_id))

                # Trigger 7: Regression Score Triggers (< 2.5 on 1.0-5.0 scale)
                elif isinstance(answer, (int, float)):
                    if answer < 2.5:
                        triggers_with_judges.append(("LOW_QUALITY_SCORE", j_id))


            except Exception as exc:
                log.warning("Judge '%s' API error on %s: %s", j_name, exec_id[:12], exc)
                eval_summary.append({
                    "judge_id": j_id,
                    "judge_name": j_name,
                    "status": "judge_unavailable",
                    "error": str(exc),
                })

        if has_error_status:
            triggers_with_judges.append(("SPAN_EXCEPTION_ERROR", None))

        # ── Deterministic latency triggers (guaranteed, no LLM dependency) ────
        if latency_defects:
            # Any defect detected = at minimum a LATENCY_WARNING
            triggers_with_judges.append(("LATENCY_WARNING", None))
            # If total duration exceeds p95, escalate to SLA_BREACH
            _p95 = baseline_latency.get("p95_ms", 4000)
            _p99 = baseline_latency.get("p99_ms", 6500)
            if total_duration > _p99:
                triggers_with_judges.append(("LATENCY_SLA_BREACH", None))
            elif total_duration > _p95:
                triggers_with_judges.append(("LATENCY_SLA_BREACH", None))
            # Specific high-severity defect types auto-escalate to BREACH
            high_severity_defects = {
                "BLOCKING_TOOL_STALL", "RETRY_STORM_BACKOFF", "LOOP_THRASH_HANDOFF",
                "CASCADING_HANDOFF_DELAY", "MODEL_OVERSIZING_LLM_DELAY",
            }
            if any(d in high_severity_defects for d in latency_defects):
                triggers_with_judges.append(("LATENCY_SLA_BREACH", None))

        is_anomaly, primary_trigger_type, flagging_judge_id = _resolve_primary_trigger(triggers_with_judges)

        # ── 5. Token Efficiency Detectors Evaluation (if selected) ───────────
        if run_token:
            detector_filter_set = set(selected_detector_ids) if selected_detector_ids else None
            try:
                # Detectors require raw span format (usage_input_tokens, usage_output_tokens, etc.)
                # mapped_spans uses the frontend shape which strips these into a single 'tokens' field.
                # Re-fetch raw spans for this trace so the detectors see the proper token fields.
                trace_id_for_unit = unit.get("trace_id")
                if trace_id_for_unit:
                    try:
                        raw_spans_for_detectors = fetch_spans_raw(trace_id_for_unit)
                        for s in raw_spans_for_detectors:
                            if not s.get("trace_id"):
                                s["trace_id"] = trace_id_for_unit
                    except Exception as exc:
                        log.warning("[5/5] Could not fetch raw spans for token detectors on %s: %s — falling back to mapped spans", trace_id_for_unit, exc)
                        raw_spans_for_detectors = mapped_spans
                else:
                    raw_spans_for_detectors = mapped_spans

                raw_token_findings = run_all_token_detectors(raw_spans_for_detectors)
                active_token_findings = [
                    f for f in raw_token_findings
                    if not detector_filter_set or f.finding_type in detector_filter_set
                ]

                det_name_map = {d["id"]: d["label"] for d in TOKEN_DETECTORS_METADATA}
                all_target_detector_ids = (
                    list(detector_filter_set)
                    if detector_filter_set
                    else [d["id"] for d in TOKEN_DETECTORS_METADATA]
                )
                flagged_det_types = {f.finding_type for f in active_token_findings}

                for tf in active_token_findings:
                    eval_summary.append({
                        "judge_id": tf.finding_type,
                        "judge_name": det_name_map.get(tf.finding_type, tf.title),
                        "verdict": f"TOKEN_WASTE ({tf.wasted_tokens:,} tok)" if tf.wasted_tokens > 0 else "OBSERVATION",
                        "analysis": f"{tf.title}. {tf.projection_basis}. Fix: {tf.remediation_hint}",
                        "category": "token_efficiency",
                        "severity": tf.severity,
                        "wasted_tokens": tf.wasted_tokens,
                    })

                    raw_comp = tf.affected_component or "unknown_component"
                    clean_comp = raw_comp.split("::", 1)[1].strip() if "::" in raw_comp else raw_comp.strip()

                    token_card = {
                        "anomaly_detected": True,
                        "trace_id": exec_id,
                        "failing_component": clean_comp,
                        "failing_span_id": (tf.evidence.get("span_ids") or ["N/A"])[0] if tf.evidence.get("span_ids") else "N/A",
                        "anomaly_category": tf.finding_type,
                        "target_agent_id": None,
                        "target_agent_name": clean_comp,
                        "diagnosis": {
                            "summary": tf.title,
                            "root_cause": tf.projection_basis or f"Token efficiency defect: {tf.finding_type}",
                            "actionable_suggestion": tf.remediation_hint,
                        },
                        "patch_proposal": {
                            "target_file": tf.affected_component,
                            "original_snippet": (tf.evidence.get("prompt_snippet") or "# Inefficient token execution pattern")[:300],
                            "proposed_snippet": f"# Recommended fix for {tf.finding_type}:\n# {tf.remediation_hint}",
                            "rationale": tf.remediation_hint,
                        },
                        "patch_type": (
                            "PROMPT_INSTRUCTION_FIX"
                            if tf.finding_type in ("EXPENSIVE_PROMPT", "CACHE_COLLAPSE")
                            else "CODE_LOGIC_FIX"
                        ),
                        "preventative_measures": [tf.remediation_hint],
                        "is_token_efficiency": True,
                        "wasted_tokens": tf.wasted_tokens,
                        "verbal_diagnosis": tf.projection_basis or f"Token efficiency defect: {tf.finding_type}",
                        "verbal_fix": tf.remediation_hint,
                    }
                    remediation_cards.append(token_card)

                for d_id in all_target_detector_ids:
                    if d_id not in flagged_det_types:
                        eval_summary.append({
                            "judge_id": d_id,
                            "judge_name": det_name_map.get(d_id, d_id),
                            "verdict": "CLEAN",
                            "analysis": "No token inefficiency or architectural waste detected for this detector class.",
                            "category": "token_efficiency",
                        })

                if active_token_findings:
                    is_anomaly = True
                    if primary_trigger_type == "NONE":
                        primary_trigger_type = active_token_findings[0].finding_type
            except Exception as exc:
                log.warning("Failed running token detectors in batch eval: %s", exc)

        trace_report = {
            "execution_id": exec_id,
            "trace_id": unit.get("trace_id"),
            "root_span": unit.get("root"),
            "status": unit.get("status"),
            "duration_ms": unit.get("total_duration_ms"),
            "is_anomaly": is_anomaly,
            "trigger_type": primary_trigger_type if is_anomaly else "NONE",
            "prerequisites_assembled": bool(prereqs),
            "judges_evaluated": len(eval_summary),
            "evaluation_summary": eval_summary,
        }
        batch_results.append(trace_report)

        if run_generic and is_anomaly and (flagging_judge_id is not None or triggers_with_judges):
            log.info("[5/5] Generating Codestral Remediation Card for %s (%s)...", exec_id[:12], primary_trigger_type)
            card = generate_remediation_card(
                trace_id=exec_id,
                prereqs=prereqs,
                evaluation_summary=eval_summary,
                trigger_type=primary_trigger_type,
                target_judge_id=flagging_judge_id,
                all_workspace_agents=all_workspace_agents,
            )
            remediation_cards.append(card)

    log.info("BATCH ENGINE COMPLETE — scanned=%d, anomalies=%d", len(batch_results), len(remediation_cards))

    return {
        "status": "success",
        "total_traces_scanned": len(batch_results),
        "total_anomalies_detected": len(remediation_cards),
        "batch_trace_reports": batch_results,
        "remediation_cards": remediation_cards,
    }
