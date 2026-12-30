"""
app/services/autofix/agent_instruction_eval/runner.py
------------------------------------------------------
Runs one instruction variant of an agent on one test input in-process via
`mistralai-agents` (`agents.Agent`) and records text, tool calls, token usage,
and latency without creating temporary cloud agents.

When the agent asks for a tool and the source trace recorded that tool's output,
the output is fed back (up to `MAX_TOOL_REPLAYS` calls) through `on_client_tool`.
Otherwise `KeepCallbackOpen()` pauses the run at the first unrecorded tool call and
that call is scored.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from mistralai import agents

from app.integrations.mistral.agents_runtime import (
    json_schema_tools_to_client_tools,
    run_agent_turn,
    strip_tool_namespace,
)
from app.services.autofix.agent_verification_service import validate_arguments_against_schema

log = logging.getLogger("mistral_obs.services.agent_eval.runner")

MAX_TOOL_REPLAYS = 6
_MAX_TEXT_CHARS = 4000


@dataclass
class RunResult:
    variant_id: str
    case_id: str
    run_index: int
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    tool_replays: int = 0
    stopped_at_tool_call: bool = False
    error: Optional[str] = None

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["text"] = d["text"][:_MAX_TEXT_CHARS]
        d["total_tokens"] = self.total_tokens
        return d


def registered_tool_map(tools: Optional[List[Any]]) -> Dict[str, Dict[str, Any]]:
    """Maps each function tool's name to its JSON-schema parameters. Built-in tools are skipped."""
    tool_map: Dict[str, Dict[str, Any]] = {}
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or {}
        name = fn.get("name") or t.get("name")
        if name:
            # Tool definitions from a trace have no "function" level
            tool_map[name] = fn.get("parameters") or t.get("parameters") or {}
    return tool_map


def validate_tool_call(
    name: str,
    raw_args: Any,
    tool_map: Dict[str, Dict[str, Any]],
    *,
    tool_call_id: str = "",
) -> Dict[str, Any]:
    """Validates one tool call against the agent's registered tool map and JSON schema."""
    call: Dict[str, Any] = {
        "name": name,
        "tool_call_id": tool_call_id,
        "arguments": raw_args,
        "is_hallucinated": name not in tool_map,
        "schema_valid": True,
        "error": None,
    }
    if call["is_hallucinated"]:
        call["error"] = f"Tool '{name}' is not registered on the agent"
        return call

    parsed: Any = raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args) if raw_args.strip() else {}
        except Exception as jerr:
            call["schema_valid"] = False
            call["error"] = f"Arguments for '{name}' are not valid JSON: {jerr}"
    if call["schema_valid"]:
        call["arguments"] = parsed
        valid, schema_err = validate_arguments_against_schema(
            parsed if isinstance(parsed, dict) else {}, tool_map.get(name) or {}
        )
        if not valid:
            call["schema_valid"] = False
            call["error"] = schema_err
    return call


def inline_run_kwargs(agent_config: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts the agent's model, tools, and completion args from its normalized config."""
    kwargs: Dict[str, Any] = {"model": agent_config.get("model") or "mistral-medium-latest"}
    tools = [t for t in (agent_config.get("tools") or []) if isinstance(t, dict)]
    if tools:
        kwargs["tools"] = tools
    completion_args = {k: v for k, v in (agent_config.get("completion_args") or {}).items() if v is not None}
    if completion_args:
        kwargs["completion_args"] = completion_args
    return kwargs


def _build_subagents(agent_config: Dict[str, Any]) -> List[agents.Subagent]:
    """Builds in-process `agents.Subagent` descriptors from handoff/subagent configs."""
    raw_entries = agent_config.get("subagents") or agent_config.get("handoffs") or []
    subagents: List[agents.Subagent] = []
    seen_names: set[str] = set()
    for idx, entry in enumerate(raw_entries):
        if isinstance(entry, agents.Subagent):
            subagents.append(entry)
            continue
        if isinstance(entry, dict):
            raw_name = str(entry.get("name") or entry.get("agent_name") or entry.get("id") or f"subagent_{idx}")
            desc = str(entry.get("description") or f"Delegate target {raw_name}")
            instr = str(entry.get("instructions") or f"Act as delegated subagent {raw_name}.")
            sub_model = entry.get("model")
        else:
            raw_name = str(entry)
            desc = f"Handoff target agent {raw_name}"
            instr = f"Act as delegated subagent {raw_name}."
            sub_model = None

        safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", raw_name).strip("_")[:80] or f"subagent_{idx}"
        if safe_name in seen_names:
            safe_name = f"{safe_name[:72]}_{idx}"
        seen_names.add(safe_name)
        subagents.append(
            agents.Subagent(
                name=safe_name,
                description=desc[:200],
                instructions=instr,
                model=sub_model,
                sandbox_access="none",
            )
        )
    return subagents


def run_variant_once(
    agent_config: Dict[str, Any],
    instructions: str,
    message: str,
    *,
    variant_id: str,
    case_id: str,
    run_index: int,
    recorded_tool_outputs: Optional[Dict[str, str]] = None,
    model_override: Optional[Any] = None,
) -> RunResult:
    """
    Runs `message` through an in-process `agents.Agent` configured with `instructions`,
    tools, completion parameters, and any declared subagents/handoffs.
    """
    result = RunResult(variant_id=variant_id, case_id=case_id, run_index=run_index)
    tool_map = registered_tool_map(agent_config.get("tools"))
    recorded = recorded_tool_outputs or {}
    started = time.time()

    run_cfg = inline_run_kwargs(agent_config)
    completion_args = run_cfg.get("completion_args") or {}
    client_tools = json_schema_tools_to_client_tools(run_cfg.get("tools"))
    subagents = _build_subagents(agent_config)

    observed_calls: List[Dict[str, Any]] = []
    replay_state = {"count": 0}

    def _on_client_tool(call: agents.ClientToolCall) -> Any:
        name = strip_tool_namespace(call.name)
        validated = validate_tool_call(name, call.arguments, tool_map)
        observed_calls.append(validated)

        if name in recorded and replay_state["count"] < MAX_TOOL_REPLAYS:
            replay_state["count"] += 1
            return str(recorded[name])
        return agents.KeepCallbackOpen()

    try:
        turn_res = run_agent_turn(
            model=str(run_cfg.get("model") or "mistral-medium-latest"),
            name=str(agent_config.get("name") or "variant_eval_agent"),
            instructions=instructions,
            prompt=message,
            temperature=completion_args.get("temperature"),
            max_tokens=completion_args.get("max_tokens"),
            top_p=completion_args.get("top_p"),
            reasoning_effort=completion_args.get("reasoning_effort"),
            tools=client_tools or None,
            subagents=subagents or None,
            on_client_tool=_on_client_tool if client_tools else None,
            model_override=model_override,
        )
        result.prompt_tokens = turn_res.input_tokens
        result.completion_tokens = turn_res.output_tokens
        result.tool_replays = replay_state["count"]

        if observed_calls:
            result.tool_calls = observed_calls
        elif turn_res.tool_calls:
            result.tool_calls = [
                validate_tool_call(
                    tc.get("name", ""),
                    tc.get("arguments"),
                    tool_map,
                    tool_call_id=str(tc.get("tool_call_id") or ""),
                )
                for tc in turn_res.tool_calls
            ]

        if turn_res.status == "blocked":
            result.stopped_at_tool_call = True
        else:
            result.stopped_at_tool_call = False

        if turn_res.error:
            result.error = turn_res.error
        result.text = (turn_res.text or "").strip()
    except Exception as exc:
        log.warning("[runner] Run %s/%s/%d failed: %s", variant_id, case_id, run_index, exc)
        result.error = str(exc)

    result.latency_ms = int((time.time() - started) * 1000)
    return result
