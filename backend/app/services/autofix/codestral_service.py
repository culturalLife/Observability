"""
app/services/autofix/codestral_service.py
-----------------------------------------
In-process diagnostic agents powered by `mistralai-agents` (`agents.Agent`) that
diagnose failures without cloud agent registration or Beta Conversations:

  MistralRemediationAgent   one failure: root cause, recommended fix, patch type, preventative
                            measures, and — when the failing component is not an agent —
                            whether the defect lives in code or in an agent's instructions
                            (fix_location), which routes the card to Route A or Route B.
  BatchRemediationAgent     the same for several errors in one turn.
  diagnose_code_fix         code-fix diagnosis helper for Auto-Fix Route B (`fix_agent_service`).
  run_remediation_prompt    lightweight text helper for `token_agent_service`.

Code fixes are tested by the pytest engine (services/autofix/verification), whose test
author writes reproduction tests against the real code; no tests are generated here.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.integrations.mistral.agents_runtime import (
    AgentTurnResult,
    is_cloud_agent_id,
    run_agent_turn,
)
from app.integrations.mistral.utils import parse_llm_json

log = logging.getLogger("mistral_obs.services.codestral")

DEFAULT_CODESTRAL_MODEL = os.getenv("CODESTRAL_MODEL", "mistral-medium-latest")


# ===========================================================================
# STRUCTURED OUTPUT SCHEMAS
# ===========================================================================

class RecommendedFixModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    summary: str = ""
    field_to_modify: Optional[str] = "code"
    original_snippet: Optional[str] = None
    proposed_snippet: str = ""
    rationale: str = ""


class RemediationDiagnosisModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    root_cause: str
    patch_type: str = "CODE_LOGIC_FIX"
    target_agent_id: Optional[str] = None
    target_agent_name: Optional[str] = None
    recommended_fix: RecommendedFixModel
    preventative_measures: List[str] = Field(default_factory=list)
    fix_location: Optional[str] = None


class BatchFixDetailModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    summary: str = ""
    rationale: str = ""


class BatchDiagnosisItemModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    error_index: int
    root_cause: str
    recommended_fix: BatchFixDetailModel
    patch_type: str = "CODE_LOGIC_FIX"
    preventative_measures: List[str] = Field(default_factory=list)


class BatchRemediationOutputModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    batch_diagnoses: List[BatchDiagnosisItemModel] = Field(default_factory=list)


def _extract_structured_dict(result: AgentTurnResult) -> Dict[str, Any]:
    """Converts a `run_agent_turn` outcome into a JSON dict, falling back to text JSON parsing."""
    if isinstance(result.output, BaseModel):
        return result.output.model_dump()
    if result.text and result.text.strip():
        return parse_llm_json(result.text, require=True)
    if result.status == "failed":
        if result.error_code == "completion_rate_limited":
            raise MistralRateLimitError(origin="codestral_service")
        raise MistralAPIError(
            result.error or "Mistral agent call failed without output.",
            origin="codestral_service",
        )
    raise RuntimeError(result.error or f"Agent run ended without output (status={result.status})")


# ===========================================================================
# REMEDIATION AGENT (single failure)
# ===========================================================================

MISTRAL_REMEDIATION_AGENT_SYSTEM_PROMPT = """You are the Mistral Observability Remediation Agent - an elite diagnostic AI specializing in multi-agent workflows, OpenTelemetry trace analysis, and autonomous remediation.

Your mission:
Analyze telemetry traces, judge evaluation scorecards, tool call histories, and agent execution paths to pinpoint the exact failure mechanism and formulate an authoritative, high-confidence remediation strategy.

Return ONLY a valid JSON object matching this schema:
{
  "root_cause": "Detailed, highly specific explanation of why the failure occurred, citing exact parameter or line.",
  "patch_type": "CODE_LOGIC_FIX" | "PROMPT_INSTRUCTION_FIX" | "TOOL_SCHEMA_OR_PARAMETER_FIX" | "HANDOFF_STATE_FIX" | "SCHEMA_VALIDATION_FIX",
  "target_agent_id": "string or null",
  "target_agent_name": "string",
  "recommended_fix": {
    "summary": "Brief 1-sentence action summary",
    "field_to_modify": "code" | "instructions" | "tools" | "model" | "temperature" | "handoff_logic",
    "original_snippet": "Exact problematic snippet (or null if adding new)",
    "proposed_snippet": "Exact corrected code, prompt text, or schema rule",
    "rationale": "Why this change directly resolves the failure without causing regressions"
  },
  "preventative_measures": [
    "List of 2-3 architectural best practices to prevent similar anomalies"
  ]
}
"""


def prerequisites_json(prerequisites: Optional[Dict[str, Any]], limit: int) -> str:
    """The trace prerequisites as JSON cut to `limit` characters, with the failure details kept first."""
    data = prerequisites or {}
    ordered = {k: data[k] for k in ("failure_details",) if k in data}
    ordered.update({k: v for k, v in data.items() if k not in ordered})
    return json.dumps(ordered, indent=2, default=str)[:limit]


# Characters of each agent's instructions shown to the diagnosis model
MAX_TRACE_AGENT_INSTRUCTIONS = 3000


def _fix_location_section(
    prerequisites: Dict[str, Any],
    agent_config: Optional[Dict[str, Any]],
    agent_instructions: Optional[Dict[str, str]] = None,
) -> str:
    """
    Asks where the fix belongs when the failing component is not itself a known agent:
    in one cloud agent's instructions (Route A) or in the workflow code (Route B).
    The agents listed are the ones seen in the trace's spans. `agent_instructions` maps their
    ids to their current instructions, so the model can compare them with what the tools accept.
    """
    if agent_config:
        return ""
    known = agent_instructions or {}
    agents = [
        {
            "name": a.get("name"),
            "id": a.get("id"),
            **({"instructions": known[a["id"]][:MAX_TRACE_AGENT_INSTRUCTIONS]} if known.get(a["id"]) else {}),
        }
        for a in (prerequisites or {}).get("discovered_agents") or []
        if is_cloud_agent_id(a.get("id"))
    ]
    if not agents:
        return ""
    return (
        "\n=== MISTRAL AGENTS IN THIS TRACE ===\n"
        f"{json.dumps(agents, indent=2)}\n\n"
        "Compare each agent's instructions (when given) with the tool errors in the trace: an agent told "
        "to use a format or value that its tool rejects is a defect in the instructions, not in the code.\n"
        "Also decide WHERE the fix belongs and add two keys to your JSON:\n"
        '- "fix_location": "agent_instructions" if the defect is caused by what one of the agents above '
        'is told to do (its system instructions), otherwise "code".\n'
        '- "target_agent_name": the exact name of that agent from the list above when fix_location is '
        '"agent_instructions", otherwise null.\n'
    )


class MistralRemediationAgent:
    """In-process diagnostic agent for Auto-Fix Route A and trace triage."""

    def __init__(self, model_name: str = DEFAULT_CODESTRAL_MODEL):
        self.model_name = model_name

    def diagnose_and_recommend(
        self,
        failing_component: str,
        anomaly_category: str,
        eval_summary: List[Dict[str, Any]],
        prerequisites: Dict[str, Any],
        agent_config: Optional[Dict[str, Any]] = None,
        trace_agent_instructions: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        try:
            agent_id = agent_config.get("id") if agent_config else None
            agent_name = (agent_config.get("name") if agent_config else None) or failing_component
            agent_model = agent_config.get("model") if agent_config else "unknown"
            agent_instructions = agent_config.get("instructions") if agent_config else "N/A"
            agent_tools = agent_config.get("tools") if agent_config else []

            user_content = f"""=== ANOMALY DIAGNOSTIC CONTEXT ===
Failing Component: {failing_component}
Anomaly Category: {anomaly_category}

=== JUDGE EVALUATION SCORECARD ===
{json.dumps(eval_summary, indent=2)}

=== TARGET AGENT CONFIGURATION ===
Agent ID: {agent_id or 'N/A'}
Agent Name: {agent_name}
Model: {agent_model}
Tools Configured: {json.dumps(agent_tools, indent=2)}

Current System Instructions:
\"\"\"
{agent_instructions}
\"\"\"

=== TELEMETRY PREREQUISITES ===
{prerequisites_json(prerequisites, 4000)}
{_fix_location_section(prerequisites, agent_config, trace_agent_instructions)}"""

            result = run_agent_turn(
                model=self.model_name,
                name="MistralRemediationAgent",
                instructions=MISTRAL_REMEDIATION_AGENT_SYSTEM_PROMPT,
                prompt=user_content,
                output_type=RemediationDiagnosisModel,
            )
            parsed = _extract_structured_dict(result)

            parsed["target_agent_id"] = agent_id if is_cloud_agent_id(agent_id) else None
            if "target_agent_name" not in parsed or not parsed["target_agent_name"]:
                parsed["target_agent_name"] = agent_name
            return parsed
        except MistralAPIError:
            raise
        except Exception as exc:
            return {
                "root_cause": f"Remediation Agent error: {exc}",
                "patch_type": "CODE_LOGIC_FIX",
                "target_agent_id": None,
                "target_agent_name": failing_component,
                "recommended_fix": {
                    "summary": "Manual inspection required.",
                    "field_to_modify": "code",
                    "original_snippet": None,
                    "proposed_snippet": "",
                    "rationale": str(exc),
                },
            }


def synthesize_agent_remediation(
    failing_component: str,
    anomaly_category: str,
    eval_summary: List[Dict[str, Any]],
    prerequisites: Dict[str, Any],
    agent_config: Optional[Dict[str, Any]] = None,
    trace_agent_instructions: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Compatibility wrapper delegating to MistralRemediationAgent."""
    agent = MistralRemediationAgent()
    return agent.diagnose_and_recommend(
        failing_component=failing_component,
        anomaly_category=anomaly_category,
        eval_summary=eval_summary,
        prerequisites=prerequisites,
        agent_config=agent_config,
        trace_agent_instructions=trace_agent_instructions,
    )


def diagnose_code_fix(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: str,
    file_path: str,
    eval_summary: List[Dict[str, Any]],
    prerequisites: Dict[str, Any],
    model_name: str = DEFAULT_CODESTRAL_MODEL,
) -> Dict[str, Any]:
    """Runs an in-process `MistralRemediationAgent` turn for Route B code-fix diagnosis."""
    prompt = (
        f"=== INCIDENT TELEMETRY & INVESTIGATION TASK ===\n"
        f"Trace ID: {trace_id}\n"
        f"Failing Component: {failing_component}\n"
        f"Anomaly Category: {anomaly_category}\n"
        f"Target File: {file_path}\n\n"
        f"=== JUDGE EVALUATION SCORECARD / DETECTOR FINDINGS ===\n"
        f"{json.dumps(eval_summary, indent=2)}\n\n"
        f"=== TELEMETRY PREREQUISITES & TRACE CONTEXT ===\n"
        f"{prerequisites_json(prerequisites, 3000)}\n\n"
        f"Return a valid JSON object with:\n"
        f"- 'root_cause': Detailed diagnosis of what failed and why\n"
        f"- 'recommended_fix': Object with 'summary' and 'rationale'\n"
        f"- 'patch_type': One of CODE_LOGIC_FIX | PROMPT_INSTRUCTION_FIX | TOOL_SCHEMA_OR_PARAMETER_FIX | HANDOFF_STATE_FIX | SCHEMA_VALIDATION_FIX\n"
        f"- 'preventative_measures': List of 3 preventative guardrails\n"
    )
    result = run_agent_turn(
        model=model_name,
        name="MistralRemediationAgent",
        instructions=MISTRAL_REMEDIATION_AGENT_SYSTEM_PROMPT,
        prompt=prompt,
        output_type=RemediationDiagnosisModel,
    )
    return _extract_structured_dict(result)


def run_remediation_prompt(
    prompt: str,
    *,
    instructions: str = "You are a concise technical observability analyst.",
    model_name: str = DEFAULT_CODESTRAL_MODEL,
    temperature: Optional[float] = 0.2,
    max_tokens: Optional[int] = 400,
) -> Optional[str]:
    """Runs a plain-text `agents.Agent` turn and returns stripped text, or None if empty."""
    result = run_agent_turn(
        model=model_name,
        name="ObservabilityAnalystAgent",
        instructions=instructions,
        prompt=prompt,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if result.status != "completed" and result.error and not result.text.strip():
        raise RuntimeError(result.error)
    text = (result.text or "").strip()
    return text or None


# ===========================================================================
# BATCH AUTO-FIX AGENT
# ===========================================================================

BATCH_REMEDIATION_AGENT_SYSTEM_PROMPT = """You are the Mistral Batch Remediation Agent — an elite multi-error diagnostic AI.
You receive a JSON array of N independent errors from a single workflow run. Each error has:
- error_index: integer (1-based, used to key your output)
- trace_id, failing_component, anomaly_category, eval_summary, prerequisites

YOUR TASK: Diagnose EACH error independently. For each error, produce one diagnosis object.

RULES:
1. Diagnose each error INDEPENDENTLY — the root cause of error 2 must not be influenced by error 1.
2. Maintain the same error_index in your output as the input.
3. Each diagnosis must cite the specific failing span/function/parameter that caused the failure.
4. patch_type must be one of: CODE_LOGIC_FIX | PROMPT_INSTRUCTION_FIX | TOOL_SCHEMA_OR_PARAMETER_FIX | HANDOFF_STATE_FIX | SCHEMA_VALIDATION_FIX

Return ONLY a valid JSON object:
{
  "batch_diagnoses": [
    {
      "error_index": 1,
      "root_cause": "...",
      "recommended_fix": {
        "summary": "...",
        "rationale": "..."
      },
      "patch_type": "CODE_LOGIC_FIX",
      "preventative_measures": ["...", "...", "..."]
    }
  ]
}
"""


class BatchRemediationAgent:
    """In-process multi-error diagnostic agent powered by `mistralai-agents`."""

    def __init__(self, model_name: str = DEFAULT_CODESTRAL_MODEL):
        self.model_name = model_name

    def diagnose_batch(
        self,
        errors: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Diagnoses a batch of N independent errors in a single agent turn."""
        _origin = "app.services.autofix.codestral_service.BatchRemediationAgent.diagnose_batch"
        try:
            prompt_input = {
                "errors": [
                    {
                        "error_index": err.get("error_index", idx + 1),
                        "trace_id": err.get("trace_id", ""),
                        "failing_component": err.get("failing_component", ""),
                        "anomaly_category": err.get("anomaly_category", "OTHER"),
                        "eval_summary": err.get("eval_summary", []),
                        "prerequisites": err.get("prerequisites", {}),
                    }
                    for idx, err in enumerate(errors)
                ]
            }

            user_content = f"""=== BATCH ANOMALY DIAGNOSTIC CONTEXT ===
Diagnose the following {len(errors)} independent errors:
{json.dumps(prompt_input, indent=2, default=str)}

Return ONLY a valid JSON object containing "batch_diagnoses".
"""
            log.info("[%s] Running batch diagnosis agent for %d errors", _origin, len(errors))
            result = run_agent_turn(
                model=self.model_name,
                name="BatchRemediationAgent",
                instructions=BATCH_REMEDIATION_AGENT_SYSTEM_PROMPT,
                prompt=user_content,
                output_type=BatchRemediationOutputModel,
            )
            parsed = _extract_structured_dict(result)

            if "batch_diagnoses" not in parsed:
                log.warning("[%s] Missing 'batch_diagnoses' in agent output, wrapping raw", _origin)
                parsed = {"batch_diagnoses": parsed if isinstance(parsed, list) else [parsed]}

            return parsed
        except MistralAPIError:
            raise
        except Exception as exc:
            log.error("[%s] Batch remediation failed: %s", _origin, exc)
            fallback_diagnoses = []
            for idx, err in enumerate(errors):
                fallback_diagnoses.append({
                    "error_index": err.get("error_index", idx + 1),
                    "root_cause": f"Batch Remediation Agent error: {exc}",
                    "patch_type": "CODE_LOGIC_FIX",
                    "recommended_fix": {
                        "summary": "Manual inspection required due to diagnosis error.",
                        "rationale": str(exc),
                    },
                    "preventative_measures": ["Add comprehensive unit tests."],
                })
            return {"batch_diagnoses": fallback_diagnoses}
