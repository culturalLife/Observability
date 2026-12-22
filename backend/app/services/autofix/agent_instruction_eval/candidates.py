"""
app/services/autofix/agent_instruction_eval/candidates.py
----------------------------------------------------------
Generates the two candidate instruction sets compared against the original.

  A  surgical edit: the smallest change that addresses the diagnosis (prompt_optimizer_service)
  B  structured rewrite: the full instructions reorganised, with the fix and explicit rules

Each candidate gets static checks (no LLM). A candidate that is empty or identical to the
original or to another candidate is dropped.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from app.core.config import AGENT_EVAL_CANDIDATE_MODEL
from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.utils import parsed_reply
from app.services.autofix.prompt_optimizer_service import compute_prompt_diff, synthesize_surgical_prompt_fix

log = logging.getLogger("mistral_obs.services.agent_eval.candidates")


class _Rewrite(BaseModel):
    """The structured rewrite's reply."""

    instructions: str
    rationale: str

_REWRITE_PROMPT = """You rewrite the system instructions of a production AI agent so that it stops making a diagnosed mistake.

RULES:
1. Keep every business rule, constraint, persona detail and output format of the CURRENT instructions,
   unless the diagnosis says that exact rule causes the defect.
2. Fix the defect with explicit, imperative rules (for example "Always call `tool_x` before `tool_y`").
3. Refer only to tools listed in REGISTERED TOOLS, by their exact names.
4. Organise the result with short headed sections (Role, Rules, Tool use, Output format) when that helps.
5. Keep it no more than about 1.5x the length of the current instructions.

Return ONLY JSON: {"instructions": "<full new instructions>", "rationale": "<how this fixes the defect>"}"""

_BACKTICKED = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]*)`")


def tool_names(agent_config: Dict[str, Any]) -> List[str]:
    names = []
    for t in agent_config.get("tools") or []:
        if isinstance(t, dict):
            name = (t.get("function") or {}).get("name") or t.get("name")
            if name:
                names.append(str(name))
    return names


def describe_tools(agent_config: Dict[str, Any]) -> str:
    """The agent's tools as prompt lines: 'name(arg: type, opt?: type) — description'."""
    lines = []
    for t in agent_config.get("tools") or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or {}
        name = fn.get("name") or t.get("name")
        if not name:
            lines.append(f"- {t.get('type') or 'tool'} (built-in)")
            continue
        params = fn.get("parameters") or {}
        required = set(params.get("required") or [])
        args = ", ".join(
            f"{arg}{'' if arg in required else '?'}: {(spec or {}).get('type', 'any')}"
            for arg, spec in (params.get("properties") or {}).items()
        )
        description = str(fn.get("description") or "").strip()
        lines.append(f"- {name}({args})" + (f" — {description[:200]}" if description else ""))
    return "\n".join(lines) or "(this agent has no tools)"


def unknown_tool_references(candidate: str, original: str, known_tools: List[str]) -> List[str]:
    """Backticked snake_case identifiers in `candidate` that are neither tools nor in the original."""
    refs = set(_BACKTICKED.findall(candidate))
    return sorted(r for r in refs if r not in known_tools and r not in original)


def static_checks(original: str, candidate: str, known_tools: List[str]) -> List[Dict[str, str]]:
    checks: List[Dict[str, str]] = []
    growth = len(candidate) / max(1, len(original))
    checks.append({
        "name": "size_delta",
        "status": "warn" if growth > 1.3 else "pass",
        "detail": f"{len(original)} → {len(candidate)} characters ({growth - 1:+.0%}).",
    })
    unknown = unknown_tool_references(candidate, original, known_tools)
    checks.append({
        "name": "tools_referenced_exist",
        "status": "warn" if unknown else "pass",
        "detail": f"Not registered on the agent: {', '.join(unknown)}" if unknown else "All referenced tools exist.",
    })
    return checks


def _structured_rewrite(
    agent_config: Dict[str, Any],
    failing_component: str,
    anomaly_category: str,
    eval_summary: List[Dict[str, Any]],
    root_cause: str,
    failing_message: str,
) -> Optional[Dict[str, str]]:
    user_prompt = (
        f"=== DIAGNOSIS ===\nComponent: {failing_component}\nCategory: {anomaly_category}\nRoot cause: {root_cause}\n\n"
        f"=== JUDGE FINDINGS ===\n{json.dumps(eval_summary, indent=2, default=str)[:3000]}\n\n"
        f"=== FAILING USER INPUT ===\n{failing_message[:1500]}\n\n"
        f"=== REGISTERED TOOLS ===\n{json.dumps(tool_names(agent_config))}\n\n"
        f"=== CURRENT INSTRUCTIONS ===\n{agent_config.get('instructions') or ''}"
    )
    try:
        client = get_mistral_client()
        parsed = parsed_reply(client.chat.parse(
            response_format=_Rewrite,
            model=AGENT_EVAL_CANDIDATE_MODEL,
            messages=[{"role": "system", "content": _REWRITE_PROMPT}, {"role": "user", "content": user_prompt}],
            temperature=0.4,
        ))
        text = parsed.instructions.strip() if parsed is not None else ""
        if not text:
            return None
        return {"instructions": text, "rationale": parsed.rationale}
    except Exception as exc:
        log.warning("[candidates] Structured rewrite failed: %s", exc)
        return None


def make_variant(
    variant_id: str,
    label: str,
    strategy: str,
    instructions: str,
    rationale: str,
    original: str,
    agent_name: str,
    known_tools: List[str],
) -> Dict[str, Any]:
    return {
        "id": variant_id,
        "label": label,
        "strategy": strategy,
        "instructions": instructions,
        "rationale": rationale,
        "diff": compute_prompt_diff(original, instructions, agent_name=agent_name) if variant_id != "original" else "",
        "checks": static_checks(original, instructions, known_tools) if variant_id != "original" else [],
        "edited": False,
    }


def generate_candidates(
    agent_config: Dict[str, Any],
    failing_component: str,
    anomaly_category: str,
    eval_summary: List[Dict[str, Any]],
    root_cause: str,
    real_inputs: List[Dict[str, Any]],
    trace_id: Optional[str] = None,
    prerequisites: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Returns the original plus up to two candidates (A surgical, B rewrite) as variant dicts."""
    original = str(agent_config.get("instructions") or "").strip()
    agent_name = agent_config.get("name") or failing_component
    known = tool_names(agent_config)
    variants = [make_variant("original", "Original", "current live instructions", original, "", original, agent_name, known)]

    try:
        surgical = synthesize_surgical_prompt_fix(
            agent_config=agent_config,
            failing_component=failing_component,
            anomaly_category=anomaly_category,
            eval_summary=eval_summary,
            root_cause=root_cause,
            trace_id=trace_id,
            prerequisites=prerequisites,
            real_inputs=real_inputs,
        )
        text_a = (surgical.get("full_new_instructions") or "").strip()
        if text_a and text_a != original:
            variants.append(make_variant(
                "A", "Candidate A", "surgical edit", text_a,
                str((surgical.get("surgical_patch") or {}).get("rationale") or ""), original, agent_name, known,
            ))
    except Exception as exc:
        log.warning("[candidates] Surgical candidate failed: %s", exc)

    failing_message = ""
    if real_inputs:
        failing_message = str((real_inputs[0].get("inputs") or {}).get("conversation_message") or "")
    rewrite = _structured_rewrite(agent_config, failing_component, anomaly_category, eval_summary, root_cause, failing_message)
    if rewrite:
        text_b = rewrite["instructions"]
        if text_b != original and all(v["instructions"] != text_b for v in variants):
            variants.append(make_variant(
                "B", "Candidate B", "structured rewrite", text_b, rewrite["rationale"], original, agent_name, known,
            ))

    return variants
