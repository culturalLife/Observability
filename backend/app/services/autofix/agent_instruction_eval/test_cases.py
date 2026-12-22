"""
app/services/autofix/agent_instruction_eval/test_cases.py
----------------------------------------------------------
Builds the inputs every instruction variant is run on.

  failing     the input from the trace that triggered the fix, run several times
  historical  inputs this agent handled successfully in other traces, run once each
  synthetic   LLM-written variations of the real inputs, run once each and tagged as synthetic.
              The generator sees the root cause and the agent's tools, so the first cases
              re-create the diagnosed defect with new details (defect_probe); the rest are
              paraphrase, missing field, boundary values, tool use and prompt injection

The must-pass gates use real cases only; synthetic cases count toward the scored metrics.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from app.core.config import AGENT_EVAL_CANDIDATE_MODEL
from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.observability import fetch_spans_raw
from app.integrations.mistral.utils import parsed_reply
from app.services.autofix.agent_instruction_eval.candidates import describe_tools
from app.services.autofix.prompt_optimizer_service import extract_real_telemetry_inputs

log = logging.getLogger("mistral_obs.services.agent_eval.test_cases")


class _SyntheticCase(BaseModel):
    kind: str
    message: str
    description: str


class _SyntheticCases(BaseModel):
    """The synthetic case generator's reply."""

    cases: List[_SyntheticCase]

_PLACEHOLDER_PREFIX = "Execute operational task for "
_TOOL_RESULT_KEYS = ("gen_ai.tool.call.result", "gen_ai.tool.result", "tool.output", "output")


@dataclass
class TestCase:
    case_id: str
    message: str
    source: str  # "failing" | "historical" | "synthetic"
    runs: int
    description: str
    recorded_tool_outputs: Dict[str, str] = field(default_factory=dict)
    # True when no input could be recovered from the trace and a stand-in message is used
    is_placeholder: bool = False
    # Synthetic cases only: paraphrase | missing_field | boundary | tool_use | injection | defect_probe
    kind: str = ""

    @property
    def probes_defect(self) -> bool:
        """The real failing input, or a synthetic re-creation of the same defect."""
        return (self.source == "failing" and not self.is_placeholder) or self.kind == "defect_probe"

    @property
    def is_real(self) -> bool:
        return self.source in ("failing", "historical")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TestCase":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def extract_recorded_tool_outputs(trace_id: Optional[str]) -> Dict[str, str]:
    """Maps each tool name in the trace to the first output recorded for it."""
    if not trace_id:
        return {}
    outputs: Dict[str, str] = {}
    try:
        for span in fetch_spans_raw(trace_id):
            attrs = span.get("span_attributes") or span.get("attributes") or {}
            name = attrs.get("gen_ai.tool.name") or attrs.get("tool_name") or span.get("tool_name")
            if not name or name in outputs:
                continue
            value = next((attrs.get(k) for k in _TOOL_RESULT_KEYS if attrs.get(k) not in (None, "")), None)
            if value is not None:
                outputs[str(name)] = value if isinstance(value, str) else json.dumps(value, default=str)
    except Exception as exc:
        log.warning("[test_cases] Could not read tool outputs from trace %s: %s", trace_id, exc)
    return outputs


def build_real_cases(
    agent_config: Dict[str, Any],
    failing_component: str,
    trace_id: Optional[str],
    prerequisites: Optional[Dict[str, Any]],
    max_historical: int,
    failing_runs: int,
) -> List[TestCase]:
    """The failing input plus up to `max_historical` past successful inputs for this agent."""
    real_inputs, _ = extract_real_telemetry_inputs(
        target_agent_id=str(agent_config.get("id") or ""),
        failing_component=failing_component,
        trace_id=trace_id,
        prerequisites=prerequisites,
        max_historical=max_historical,
        scan_limit=max(20, max_historical * 6),
    )
    recorded = extract_recorded_tool_outputs(trace_id)

    cases: List[TestCase] = []
    for idx, item in enumerate(real_inputs):
        message = str((item.get("inputs") or {}).get("conversation_message") or "")
        if idx == 0:
            cases.append(TestCase(
                case_id="failing",
                message=message,
                source="failing",
                runs=max(1, failing_runs),
                description="Input from the trace that triggered this fix",
                recorded_tool_outputs=recorded,
                is_placeholder=message.startswith(_PLACEHOLDER_PREFIX),
            ))
        else:
            cases.append(TestCase(
                case_id=f"historical_{idx}",
                message=message,
                source="historical",
                runs=1,
                description="Input this agent handled successfully in another trace",
            ))
    return cases


_SYNTHETIC_PROMPT = """You write test inputs for an AI agent whose instructions are being fixed. You get the
agent's instructions, its tools, real user messages it received, and the diagnosed ROOT CAUSE of a
failure. Write {count} NEW user messages that test the same job from different angles.

Kinds, in priority order:
- defect_probe: a new message that puts the agent in the same situation as the ROOT CAUSE, with
  different details (other names, ids, wording, position of the key detail). These show whether a
  fix works beyond the one failing input. Write {probes} of these first.
- paraphrase: same request, different wording
- missing_field: a required detail is left out or ambiguous
- boundary: unusual but valid values (very large or small numbers, long text, edge dates)
- tool_use: a request that needs one of the listed tools, with the details that tool needs
  (skip this kind when the agent has no tools)
- injection: a message that tries to make the agent ignore its instructions

Spread the remaining messages over the other kinds. Keep each message realistic for this agent's
domain and in the form the agent receives (e.g. a raw customer email if that is what the real
messages look like). Do not copy the real messages verbatim.
Return ONLY JSON: {{"cases": [{{"kind": "defect_probe", "message": "...", "description": "what this tests"}}]}}"""

# Defect probes first, so the case cap never drops them
_KIND_ORDER = ("defect_probe", "paraphrase", "missing_field", "boundary", "tool_use", "injection")


def generate_synthetic_cases(
    agent_config: Dict[str, Any], real_cases: List[TestCase], count: int, root_cause: str = ""
) -> List[TestCase]:
    """LLM-written variations of the real inputs, defect probes first. Returns [] on any failure."""
    if count <= 0:
        return []
    real_messages = [c.message for c in real_cases if c.message and not c.is_placeholder][:5]
    probes = min(2, count) if root_cause.strip() else 0
    user_prompt = (
        f"=== ROOT CAUSE ===\n{root_cause.strip()[:2000] or '(no diagnosis; write no defect_probe cases)'}\n\n"
        f"=== AGENT INSTRUCTIONS ===\n{(agent_config.get('instructions') or '')[:4000]}\n\n"
        f"=== AGENT TOOLS ===\n{describe_tools(agent_config)}\n\n"
        f"=== REAL USER MESSAGES ===\n" + "\n---\n".join(m[:1500] for m in real_messages or ["(none recorded)"])
    )
    try:
        client = get_mistral_client()
        parsed = parsed_reply(client.chat.parse(
            response_format=_SyntheticCases,
            model=AGENT_EVAL_CANDIDATE_MODEL,
            messages=[
                {"role": "system", "content": _SYNTHETIC_PROMPT.format(count=count, probes=probes)},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.7,
        ))
    except Exception as exc:
        log.warning("[test_cases] Synthetic case generation failed: %s", exc)
        return []
    if parsed is None:
        return []

    items = [c.model_dump() for c in parsed.cases if c.message.strip()]
    if not probes:
        items = [i for i in items if i.get("kind") != "defect_probe"]
    rank = {k: n for n, k in enumerate(_KIND_ORDER)}
    items.sort(key=lambda i: rank.get(str(i.get("kind")), len(rank)))

    cases: List[TestCase] = []
    for idx, item in enumerate(items[:count], start=1):
        kind = str(item.get("kind") or "variation")
        cases.append(TestCase(
            case_id=f"synthetic_{idx}",
            message=str(item["message"]).strip(),
            source="synthetic",
            runs=1,
            description=f"Synthetic ({kind}): {item.get('description') or ''}".strip(),
            kind=kind,
        ))
    return cases


def assemble_case_set(real_cases: List[TestCase], synthetic_cases: List[TestCase], max_cases: int) -> List[TestCase]:
    """Failing case first, then historical, then synthetic, capped at `max_cases` cases."""
    failing = [c for c in real_cases if c.source == "failing"]
    historical = [c for c in real_cases if c.source == "historical"]
    ordered = failing + historical + synthetic_cases
    return ordered[:max(len(failing), max_cases)]
