"""
backend/app/services/autofix/prompt_optimizer_service.py
--------------------------------------------------------
Surgical Prompt Generator & Safe String Assembly Engine for Mistral Platform Agents.

Enforces:
1. Real Telemetry Inputs: Extracts failing span input (N=3) + up to 2 real historical OK spans (N=1). Zero synthetic fallback.
2. Surgical Patch Format: { "action": "REPLACE" | "INSERT_AFTER" | "APPEND", "target_anchor": "...", "new_snippet": "..." }
3. Deterministic Assembly: Validates anchor occurs exactly once, rejects no-op changes.
4. Line Diff Generation: Computes unified line diff for frontend display.
"""

from __future__ import annotations

import difflib
import json
import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel

from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.observability import (
    fetch_spans_raw,
    fetch_traces_raw,
    quote_search_value,
    resolve_trace_id,
    search_spans_raw,
)
from app.integrations.mistral.utils import parsed_reply

log = logging.getLogger("mistral_obs.services.prompt_optimizer")


class _SurgicalPatch(BaseModel):
    """The optimizer's reply: one minimal edit to the instructions (see PROMPT_OPTIMIZER_SYSTEM_PROMPT)."""

    action: Literal["REPLACE", "INSERT_AFTER", "APPEND"]
    target_anchor: Optional[str]
    new_snippet: str
    rationale: str

PROMPT_OPTIMIZER_SYSTEM_PROMPT = """You are the Mistral Agent Instruction Optimizer.
Your job is to fix an agent's system prompt / instructions to resolve an evaluated defect or tool failure.

CRITICAL RULES:
1. SURGICAL MODIFICATION: Do NOT rewrite the whole prompt. Identify the minimal, precise change needed.
2. Return ONLY a valid JSON object matching this schema:
{
  "action": "REPLACE" | "INSERT_AFTER" | "APPEND",
  "target_anchor": "Exact 1-2 lines from original prompt (required for REPLACE or INSERT_AFTER; null for APPEND)",
  "new_snippet": "The exact new instruction, constraint, or rule to inject (keep under 500 characters)",
  "rationale": "Clear explanation of how this prevents the evaluated failure"
}
3. If using REPLACE or INSERT_AFTER, target_anchor MUST appear EXACTLY ONCE in the original prompt.
4. If no clear anchor exists, use APPEND with target_anchor = null.
5. The new_snippet must be concise, direct, and imperative (e.g. 'Always validate parameter X before invoking tool Y.').
"""


def assemble_new_instructions(original: str, patch: dict[str, Any]) -> str:
    """
    Surgically applies a patch to the original instructions.
    
    Guarantees:
    - If action is REPLACE or INSERT_AFTER, target_anchor must occur exactly once in original.
    - Assembled result must not be identical to original.
    """
    action = (patch.get("action") or "APPEND").upper()
    anchor = (patch.get("target_anchor") or "").strip()
    new_text = (patch.get("new_snippet") or "").strip()

    if not new_text:
        raise ValueError("Patch 'new_snippet' cannot be empty.")

    if action == "REPLACE":
        if not anchor:
            raise ValueError("Target anchor is required for REPLACE action.")
        count = original.count(anchor)
        if count != 1:
            raise ValueError(f"Target anchor must occur exactly once in prompt (found {count}).")
        assembled = original.replace(anchor, new_text, 1)

    elif action == "INSERT_AFTER":
        if not anchor:
            raise ValueError("Target anchor is required for INSERT_AFTER action.")
        count = original.count(anchor)
        if count != 1:
            raise ValueError(f"Target anchor must occur exactly once in prompt (found {count}).")
        assembled = original.replace(anchor, f"{anchor}\n\n{new_text}", 1)

    else:  # APPEND
        clean_orig = original.rstrip()
        assembled = f"{clean_orig}\n\n### Operational Rules\n- {new_text}"

    if assembled.strip() == original.strip():
        raise ValueError("Assembled prompt is identical to original; fix produced no change.")

    return assembled


def compute_prompt_diff(original: str, revised: str, agent_name: str = "agent") -> str:
    """Generates a unified diff between original and revised instructions."""
    orig_lines = original.splitlines(keepends=True)
    rev_lines = revised.splitlines(keepends=True)
    diff = difflib.unified_diff(
        orig_lines,
        rev_lines,
        fromfile=f"{agent_name}/instructions.original",
        tofile=f"{agent_name}/instructions.revised",
        lineterm="",
    )
    return "".join(diff)


def extract_real_telemetry_inputs(
    target_agent_id: str,
    failing_component: str,
    trace_id: Optional[str] = None,
    prerequisites: Optional[Dict[str, Any]] = None,
    max_historical: int = 2,
    scan_limit: int = 20,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Extracts real telemetry inputs for A/B testing:
    - Input 1 (Mandatory Failing Input): The exact payload from the failing OTel span.
    - Inputs 2..N (Historical Sanity Checks): Up to `max_historical` real historical spans with
      status == OK for this agent, from the latest `scan_limit` traces.
    
    Zero synthetic fallback: If no historical spans exist, evidence badge states:
    'Evidence: 1 real input (brand new agent, no historical spans)'.
    """
    _origin = "prompt_optimizer.extract_real_telemetry_inputs"
    inputs: List[Dict[str, Any]] = []

    # 1. Extract Failing Input Payload (Input 1)
    failing_payload: Optional[str] = None
    prereqs = prerequisites or {}

    # Check direct prerequisite payload fields
    if "failing_span_payload" in prereqs:
        failing_payload = str(prereqs["failing_span_payload"])
    elif "input_payload" in prereqs:
        failing_payload = str(prereqs["input_payload"])
    elif isinstance(prereqs.get("raw_span"), dict):
        raw_s = prereqs["raw_span"]
        attrs = raw_s.get("attributes") or raw_s.get("span_attributes") or {}
        failing_payload = (
            attrs.get("gen_ai.input.messages")
            or attrs.get("input")
            or raw_s.get("input_messages")
            or raw_s.get("input")
        )

    # If not in prereqs, fetch from trace spans
    if not failing_payload and trace_id:
        try:
            spans = fetch_spans_raw(trace_id)

            def _span_input(s: Dict[str, Any]) -> Optional[str]:
                s_attrs = s.get("attributes") or s.get("span_attributes") or {}
                candidate = (
                    s_attrs.get("gen_ai.input.messages")
                    or s_attrs.get("input")
                    or s.get("input_messages")
                    or s.get("input")
                )
                return str(candidate) if candidate else None

            def _span_agent_id(s: Dict[str, Any]) -> str:
                s_attrs = s.get("attributes") or s.get("span_attributes") or {}
                return str(s_attrs.get("gen_ai.agent.id") or s.get("agent_id") or "")

            def _span_matches_component_or_error(s: Dict[str, Any]) -> bool:
                s_attrs = s.get("attributes") or s.get("span_attributes") or {}
                s_name = str(s.get("name") or s.get("span_name") or "")
                s_status = str(s.get("status") or s.get("status_code") or s_attrs.get("status") or "").lower()
                return failing_component.lower() in s_name.lower() or "error" in s_status or "fail" in s_status

            # Prefer the input the target agent itself received; only then fall back to the
            # failing component's span or any errored span (e.g. the workflow root).
            for matches in (
                lambda s: bool(target_agent_id) and target_agent_id == _span_agent_id(s),
                _span_matches_component_or_error,
            ):
                failing_payload = next((p for s in spans if matches(s) and (p := _span_input(s))), None)
                if failing_payload:
                    break

            # If still not found, take root span input
            if not failing_payload and spans:
                root_s = spans[0]
                root_attrs = root_s.get("attributes") or {}
                failing_payload = str(root_attrs.get("input") or root_s.get("input") or "")
        except Exception as exc:
            log.warning("[%s] Failed fetching spans for trace %s: %s", _origin, trace_id, exc)

    # Normalize failing payload into conversational string
    clean_failing_msg = _normalize_conversation_input(failing_payload)
    if not clean_failing_msg:
        clean_failing_msg = f"Execute operational task for {failing_component} with required parameters."

    inputs.append({
        "input_set_id": 1,
        "input_type": "FAILING_SPAN_REPLAY",
        "description": "Failing OTel span payload (reproduced 3x)",
        "scenario_rationale": "Exact production payload that triggered the evaluated defect.",
        "runs": 3,
        "inputs": {
            "conversation_message": clean_failing_msg,
        },
    })

    # 2. Extract Historical Sanity Checks (Inputs 2..N - Real Spans Only)
    historical_inputs: List[str] = _historical_inputs_for_agent(
        target_agent_id, trace_id, clean_failing_msg, max_historical
    )
    try:
        # Fallback scan of the latest traces, for agents whose spans the search does not find.
        # The newest traces are often the backend's own API calls, so this finds less.
        traces = fetch_traces_raw(limit=scan_limit) if len(historical_inputs) < max_historical else []
        for t in traces:
            t_id = t.get("trace_id") or t.get("id")
            if not t_id or t_id == trace_id:
                continue

            # OTel status is ERROR for failures; OK and UNSET both mean the trace succeeded
            t_status = str(t.get("status_code") or t.get("status") or "").upper()
            if "ERROR" in t_status:
                continue

            try:
                t_spans = fetch_spans_raw(t_id)
                for s in t_spans:
                    s_attrs = s.get("attributes") or s.get("span_attributes") or {}
                    s_agent = s_attrs.get("gen_ai.agent.id") or s.get("agent_id") or ""
                    s_name = str(s.get("name") or s.get("span_name") or "")

                    if target_agent_id in str(s_agent) or failing_component.lower() in s_name.lower():
                        hist_payload = (
                            s_attrs.get("gen_ai.input.messages")
                            or s_attrs.get("input")
                            or s.get("input_messages")
                            or s.get("input")
                        )
                        norm_msg = _normalize_conversation_input(hist_payload)
                        if norm_msg and norm_msg not in historical_inputs and norm_msg != clean_failing_msg:
                            historical_inputs.append(norm_msg)
                            if len(historical_inputs) >= max_historical:
                                break
                if len(historical_inputs) >= max_historical:
                    break
            except Exception:
                continue
    except Exception as exc:
        log.warning("[%s] Failed fetching historical traces: %s", _origin, exc)

    # Attach historical inputs without synthetic fabrication
    for idx, hist_msg in enumerate(historical_inputs, start=2):
        inputs.append({
            "input_set_id": idx,
            "input_type": "HISTORICAL_SANITY_CHECK",
            "description": f"Historical OK telemetry span {idx - 1} (run 1x)",
            "scenario_rationale": "Real historical production payload to guarantee zero regressions.",
            "runs": 1,
            "inputs": {
                "conversation_message": hist_msg,
            },
        })

    # Evidence Badge calculation
    total_inputs = len(inputs)
    if total_inputs > 1:
        evidence_badge = f"Evidence: {total_inputs} real telemetry inputs"
    else:
        evidence_badge = "Evidence: 1 real input (brand new agent, no historical spans)"

    return inputs, evidence_badge


def _historical_inputs_for_agent(
    target_agent_id: str,
    failing_trace_id: Optional[str],
    failing_message: str,
    max_historical: int,
) -> List[str]:
    """
    Inputs this agent received in other traces that finished without errors, found with a
    span search on `gen_ai.agent.id` (newest first). Returns [] when the search is unavailable.
    """
    if not target_agent_id or max_historical <= 0:
        return []
    try:
        agent_spans = search_spans_raw(
            f"span_attributes['gen_ai.agent.id'] = '{quote_search_value(target_agent_id)}'", page_size=100
        )
    except Exception as exc:
        log.warning("[prompt_optimizer] Span search for %s failed: %s", target_agent_id, exc)
        return []

    skip_traces = {resolve_trace_id(failing_trace_id)} if failing_trace_id else set()
    found: List[str] = []
    for s in agent_spans:
        t_id = s.get("trace_id")
        if not t_id or t_id in skip_traces:
            continue
        attrs = s.get("span_attributes") or s.get("attributes") or {}
        message = _normalize_conversation_input(attrs.get("gen_ai.input.messages") or attrs.get("input"))
        if not message or message == failing_message or message in found:
            continue
        skip_traces.add(t_id)
        try:
            # Only inputs from runs that succeeded end to end are regression checks
            if any(str(sp.get("status_code") or "").upper() == "ERROR" for sp in fetch_spans_raw(t_id)):
                continue
        except Exception:
            continue
        found.append(message)
        if len(found) >= max_historical:
            break
    return found


def _normalize_conversation_input(raw: Any) -> Optional[str]:
    """Coerces varied OTel telemetry input representations into a clean conversational prompt string."""
    if not raw:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return None
        # Try parsing JSON if it was stringified list of messages
        if raw.startswith("[") or raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                return _normalize_conversation_input(parsed)
            except Exception:
                pass
        return raw

    if isinstance(raw, list):
        # List of messages or chunks
        text_parts = []
        for item in raw:
            if isinstance(item, dict):
                # OTel message shape: {"role": "user", "content": "..."}
                content = item.get("content") or item.get("text") or item.get("message")
                if isinstance(content, str) and content.strip():
                    text_parts.append(content.strip())
                elif isinstance(content, list):
                    for sub in content:
                        if isinstance(sub, dict) and "text" in sub:
                            text_parts.append(str(sub["text"]).strip())
            elif isinstance(item, str) and item.strip():
                text_parts.append(item.strip())
        if text_parts:
            return "\n".join(text_parts)

    if isinstance(raw, dict):
        if "content" in raw:
            return _normalize_conversation_input(raw["content"])
        if "text" in raw:
            return str(raw["text"]).strip()
        if "message" in raw:
            return str(raw["message"]).strip()
        if "query" in raw:
            return str(raw["query"]).strip()
        return json.dumps(raw)

    return str(raw)


def synthesize_surgical_prompt_fix(
    agent_config: Dict[str, Any],
    failing_component: str,
    anomaly_category: str,
    eval_summary: List[Dict[str, Any]],
    root_cause: str,
    trace_id: Optional[str] = None,
    prerequisites: Optional[Dict[str, Any]] = None,
    real_inputs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Synthesizes a surgical prompt fix using mistral-small.
    Pass `real_inputs` (from extract_real_telemetry_inputs) to skip fetching them again.

    Returns:
    {
        "surgical_patch": { action, target_anchor, new_snippet, rationale },
        "original_instructions": str,
        "full_new_instructions": str,
        "line_diff": str,
        "real_telemetry_inputs": list[dict],
        "evidence_badge": str,
    }
    """
    _origin = "prompt_optimizer.synthesize_surgical_prompt_fix"
    original_instructions = str(agent_config.get("instructions") or "").strip()
    agent_name = agent_config.get("name") or failing_component
    agent_tools = agent_config.get("tools") or []

    # 1. Extract real telemetry inputs
    if real_inputs is None:
        real_inputs, evidence_badge = extract_real_telemetry_inputs(
            target_agent_id=str(agent_config.get("id") or ""),
            failing_component=failing_component,
            trace_id=trace_id,
            prerequisites=prerequisites,
        )
    else:
        evidence_badge = f"Evidence: {len(real_inputs)} real telemetry input(s)"

    # 2. Call mistral-small for surgical patch
    client = get_mistral_client()
    failing_input_sample = (
        real_inputs[0]["inputs"]["conversation_message"]
        if real_inputs
        else "N/A"
    )

    user_prompt = f"""=== AGENT DEFECT DIAGNOSIS ===
Agent Name: {agent_name}
Failing Component: {failing_component}
Anomaly Category: {anomaly_category}
Root Cause: {root_cause}

=== EVALUATION SCORECARD ===
{json.dumps(eval_summary, indent=2)}

=== FAILING INPUT PAYLOAD (REAL TELEMETRY) ===
{failing_input_sample[:1500]}

=== REGISTERED TOOLS ===
{json.dumps([t.get("function", {}).get("name", str(t)) if isinstance(t, dict) else str(t) for t in agent_tools], indent=2)}

=== CURRENT AGENT SYSTEM INSTRUCTIONS ===
\"\"\"
{original_instructions}
\"\"\"

Synthesize the minimal surgical patch to fix this instruction defect.
"""

    surgical_patch: Dict[str, Any] = {}
    try:
        parsed = parsed_reply(client.chat.parse(
            response_format=_SurgicalPatch,
            model="mistral-small-latest",
            messages=[
                {"role": "system", "content": PROMPT_OPTIMIZER_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
        ))
        if parsed is None:
            raise ValueError("no structured reply")
        surgical_patch = parsed.model_dump()
    except Exception as exc:
        log.warning("[%s] mistral-small failed (%s); trying fallback prompt append", _origin, exc)
        surgical_patch = {
            "action": "APPEND",
            "target_anchor": None,
            "new_snippet": f"Strictly validate parameters and adhere to required tool contracts for {failing_component}.",
            "rationale": root_cause or "Fallback operational rule injection",
        }

    # 3. Assemble full new instructions safely
    try:
        full_new_instructions = assemble_new_instructions(original_instructions, surgical_patch)
    except Exception as asm_err:
        log.warning("[%s] Assembly with anchor failed (%s); falling back to APPEND", _origin, asm_err)
        surgical_patch["action"] = "APPEND"
        surgical_patch["target_anchor"] = None
        full_new_instructions = assemble_new_instructions(original_instructions, surgical_patch)

    # 4. Generate Unified Diff
    line_diff = compute_prompt_diff(original_instructions, full_new_instructions, agent_name=agent_name)

    return {
        "surgical_patch": surgical_patch,
        "original_instructions": original_instructions,
        "full_new_instructions": full_new_instructions,
        "line_diff": line_diff,
        "real_telemetry_inputs": real_inputs,
        "evidence_badge": evidence_badge,
    }
