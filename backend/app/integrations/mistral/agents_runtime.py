"""
app/integrations/mistral/agents_runtime.py
------------------------------------------
Shared runtime adapter for the `mistralai-agents` SDK (`from mistralai import agents`)
and the `/v2/agents` control-plane client (`AgentsClient`).

Provides:
  - `run_sync(coro)`: safe async-to-sync bridge for FastAPI sync routes and thread pools
  - `build_completion_config(...)`: wires `MISTRAL_API_KEY` and `MISTRAL_BASE_URL`
  - `UsageRecorderHook`: captures `PostLlmCall.usage` (`TokenUsage`) per run
  - `json_schema_tools_to_client_tools(...)`: converts JSON-schema tool dicts to `ClientTool`s
  - `run_agent_turn(...)`: executes one local `agents.Agent` turn with clean cancellation on `Blocked`
  - `get_agents_client()`: constructs `AgentsClient` for `/v2/agents` control-plane queries
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import keyword
import logging
import os
import re
import warnings
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, Dict, List, Optional, Sequence, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, create_model

os.environ.setdefault("AGENTS_SDK_TELEMETRY_ENABLED", "false")

from mistralai import agents
# An explicit MistralCompletionConfig is required: without one the Agents SDK builds its own with
# base_url=None and calls the public API, ignoring a custom MISTRAL_BASE_URL.
from mistralai.vibe.harness.runtime.completion.providers.mistral import MistralCompletionConfig
from mistralai.vibe_agents.agents_client import AgentsClient
from app.core.exceptions import APIKeyMissingError

log = logging.getLogger("mistral_obs.mistral.agents_runtime")

T = TypeVar("T")

_UUID_HYPHENATED_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def is_v2_agent_id(agent_id: Any) -> bool:
    """Returns True for canonical hyphenated UUID `/v2/agents` deployment IDs."""
    return isinstance(agent_id, str) and bool(_UUID_HYPHENATED_RE.match(agent_id.strip()))


def is_cloud_agent_id(agent_id: Any) -> bool:
    """True when the id names a deployed Mistral agent (a `/v2/agents` UUID), as opposed to
    a code component or an OTel trace id."""
    return is_v2_agent_id(agent_id)

_JSON_TYPE_MAP: Dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list[Any],
    "object": dict[str, Any],
}


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """Runs an async coroutine synchronously, safe both inside and outside an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def clean_mistral_server_url(raw_url: Optional[str] = None) -> str:
    """Normalizes the Mistral API root URL without a trailing `/v1`."""
    from app.core import config

    url = (raw_url if raw_url is not None else config.MISTRAL_BASE_URL or "").split("#")[0].strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]
    return url or "https://api.mistral.ai"


def ensure_mistral_env() -> str:
    """
    Ensures `MISTRAL_API_KEY` (and `MISTRAL_API_URL` if configured) are available in `os.environ`
    for `mistralai-agents`, returning the cleaned API key.
    """
    from app.core import config

    clean_key = (config.MISTRAL_API_KEY or "").split("#")[0].strip()
    if not clean_key:
        raise APIKeyMissingError(origin="app.integrations.mistral.agents_runtime.ensure_mistral_env")
    if not os.environ.get("MISTRAL_API_KEY"):
        os.environ["MISTRAL_API_KEY"] = clean_key
    server_url = clean_mistral_server_url()
    if server_url and not os.environ.get("MISTRAL_API_URL"):
        os.environ["MISTRAL_API_URL"] = server_url
    os.environ.setdefault("AGENTS_SDK_TELEMETRY_ENABLED", "false")
    return clean_key


def build_completion_config(
    model: str,
    *,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    top_p: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
) -> MistralCompletionConfig:
    """Builds a `MistralCompletionConfig` aligned with `app.core.config`."""
    base_url = clean_mistral_server_url()
    kwargs: Dict[str, Any] = {
        "model": model,
        "base_url": base_url,
        "api_key_env_var": "MISTRAL_API_KEY",
    }
    if temperature is not None:
        kwargs["temperature"] = float(temperature)
    if max_tokens is not None and int(max_tokens) > 0:
        kwargs["max_tokens"] = int(max_tokens)
    if top_p is not None:
        kwargs["top_p"] = float(top_p)
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    return MistralCompletionConfig(**kwargs)


def get_agents_client() -> AgentsClient:
    """Returns an async `AgentsClient` targeting the `/v2/agents` control plane."""
    api_key = ensure_mistral_env()
    server_url = clean_mistral_server_url()
    agents_url = f"{server_url}/v2/agents"
    return AgentsClient(base_url=agents_url, api_key=api_key)


class UsageRecorderHook(agents.Hook):
    """Captures `PostLlmCall.usage` (`TokenUsage`) across all model calls in a turn."""

    _totals: Dict[str, int] = PrivateAttr(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})

    def __init__(self, totals: Optional[Dict[str, int]] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._totals = totals if totals is not None else {"input_tokens": 0, "output_tokens": 0}

    async def post_llm_call(self, ctx: agents.HookCallbackContext, invocation: agents.hook.PostLlmCall) -> None:
        del ctx
        usage = getattr(invocation, "usage", None)
        if usage is None:
            return
        inp = getattr(usage, "input_tokens", None)
        if inp is None:
            inp = getattr(usage, "prompt_tokens", 0)
        out = getattr(usage, "output_tokens", None)
        if out is None:
            out = getattr(usage, "completion_tokens", 0)
        self._totals["input_tokens"] += int(inp or 0)
        self._totals["output_tokens"] += int(out or 0)


def _schema_prop_type(spec: Any) -> Any:
    if not isinstance(spec, dict):
        return Any
    raw_type = spec.get("type")
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if t != "null"]
        raw_type = non_null[0] if len(non_null) == 1 else None
    if raw_type in _JSON_TYPE_MAP:
        return _JSON_TYPE_MAP[raw_type]
    return Any


def _safe_field_name(raw_name: str, index: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw_name)
    if not cleaned or cleaned[0].isdigit() or keyword.iskeyword(cleaned) or cleaned.startswith("_"):
        return f"arg_{index}_{cleaned}"
    return cleaned


def schema_to_pydantic_model(model_name: str, parameters: Optional[Dict[str, Any]]) -> type[BaseModel]:
    """Creates a Pydantic model matching a JSON Schema `parameters` object."""
    params = parameters if isinstance(parameters, dict) else {}
    props = params.get("properties") if isinstance(params.get("properties"), dict) else {}
    required = set(params.get("required") or [])
    fields: Dict[str, Any] = {}
    for idx, (prop_name, prop_spec) in enumerate(props.items()):
        py_type = _schema_prop_type(prop_spec)
        desc = prop_spec.get("description") if isinstance(prop_spec, dict) else None
        safe_name = _safe_field_name(str(prop_name), idx)
        field_kwargs: Dict[str, Any] = {}
        if desc:
            field_kwargs["description"] = str(desc)
        if safe_name != prop_name:
            field_kwargs["alias"] = str(prop_name)
        if prop_name in required:
            fields[safe_name] = (py_type, Field(..., **field_kwargs))
        else:
            fields[safe_name] = (Optional[py_type], Field(default=None, **field_kwargs))

    safe_model_name = re.sub(r"[^A-Za-z0-9_]", "_", model_name) or "ToolInput"
    if safe_model_name[0].isdigit():
        safe_model_name = f"T_{safe_model_name}"
    cfg = ConfigDict(populate_by_name=True, extra="allow")
    return create_model(safe_model_name, __config__=cfg, **fields)


def json_schema_tools_to_client_tools(tools: Optional[Sequence[Any]]) -> List[agents.ClientTool[Any, Any]]:
    """
    Converts OpenAI/Mistral JSON-schema tool dicts into `agents.ClientTool` stubs
    so `agents.Agent` exposes the same tool signatures without executing real backends.
    """
    out: List[agents.ClientTool[Any, Any]] = []
    seen: set[str] = set()
    for tool_def in tools or ():
        if not isinstance(tool_def, dict):
            continue
        fn = tool_def.get("function") if isinstance(tool_def.get("function"), dict) else None
        raw_name = (fn.get("name") if fn else None) or tool_def.get("name")
        if not raw_name:
            builtin_type = tool_def.get("type")
            if builtin_type and builtin_type != "function":
                raw_name = str(builtin_type)
            else:
                continue
        name = str(raw_name).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        description = str((fn.get("description") if fn else None) or tool_def.get("description") or f"Tool {name}")
        parameters = (fn.get("parameters") if fn else None) or tool_def.get("parameters") or {}
        input_model = schema_to_pydantic_model(f"{name}_Input", parameters)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            stub = agents.client_tool(
                name=name,
                description=description,
                input_schema=input_model,
                model_access="direct",
            )
        out.append(stub)
    return out


@dataclass
class AgentTurnResult:
    status: str  # completed | blocked | failed | interrupted | running | unknown
    text: str = ""
    output: Any = None
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    error: Optional[str] = None
    # Stable Agents SDK failure code on a failed turn, e.g. "completion_rate_limited",
    # "completion_context_too_large", "completion_timed_out", "completion_unavailable".
    error_code: Optional[str] = None


def strip_tool_namespace(name: str) -> str:
    """Normalizes `client.<tool>` (default ClientTool namespace) back to `<tool>`."""
    return name.removeprefix("client.")


def build_plain_agent(
    *,
    model: str,
    instructions: str,
    name: str = "observability_agent",
    description: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    top_p: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
    output_type: Optional[type[BaseModel]] = None,
    tools: Optional[Sequence[Any]] = None,
    subagents: Optional[Sequence[agents.Subagent]] = None,
    hooks: Optional[Sequence[agents.Hook]] = None,
    model_override: Optional[Any] = None,
) -> agents.Agent:
    """
    Constructs an in-process `agents.Agent` with sandbox/skills/shell/scripting disabled
    (unless `subagents` are declared, which requires `subagents=True` and `programmatic_tool_calling=True`).
    """
    has_subagents = bool(subagents)
    completion = (
        None
        if model_override is not None
        else build_completion_config(
            model,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            reasoning_effort=reasoning_effort,
        )
    )
    agent = agents.Agent(
        model=model,
        name=name,
        description=description,
        instructions=instructions,
        completion=completion,
        output_type=output_type,
        environment=agents.NoSandbox(),
        builtins=agents.Builtins(
            skills=False,
            subagents=has_subagents,
            programmatic_tool_calling=has_subagents,
            background_processes=False,
        ),
        tools=list(tools) if tools else None,
        subagents=tuple(subagents) if subagents else (),
        hooks=list(hooks) if hooks else None,
    )
    if model_override is not None:
        return agent.override(model=model_override)
    return agent


async def run_agent_turn_async(
    *,
    model: str,
    instructions: str,
    prompt: str,
    name: str = "observability_agent",
    description: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    top_p: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
    output_type: Optional[type[BaseModel]] = None,
    tools: Optional[Sequence[Any]] = None,
    subagents: Optional[Sequence[agents.Subagent]] = None,
    on_client_tool: Optional[Callable[[agents.ClientToolCall], Any] | agents.ClientToolAnswers] = None,
    timeout: Optional[float] = None,
    model_override: Optional[Any] = None,
) -> AgentTurnResult:
    """Runs one `agents.Agent` turn and normalizes the `TurnState` into `AgentTurnResult`."""
    if model_override is None:
        ensure_mistral_env()

    from app.integrations.mistral.rate_limiter import get_mistral_limiter

    usage_totals = {"input_tokens": 0, "output_tokens": 0}
    usage_hook = UsageRecorderHook(usage_totals)
    agent = build_plain_agent(
        model=model,
        instructions=instructions,
        name=name,
        description=description,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        reasoning_effort=reasoning_effort,
        output_type=output_type,
        tools=tools,
        subagents=subagents,
        hooks=[usage_hook],
        model_override=model_override,
    )

    async def _run_once() -> AgentTurnResult:
        state = await agent.run(
            prompt,
            output_type=output_type,
            on_client_tool=on_client_tool,
            timeout=timeout,
        )
        try:
            return _normalize_turn_state(state, usage_totals)
        finally:
            if isinstance(state, (agents.Blocked, agents.Running)):
                try:
                    await agent.session(state.session_id).cancel()
                except Exception as cancel_exc:
                    log.debug("[agents_runtime] Failed cancelling paused session %s: %s", state.session_id, cancel_exc)

    def _is_rate_limited(result: AgentTurnResult) -> bool:
        return result.status == "failed" and result.error_code == "completion_rate_limited"

    return await get_mistral_limiter().call_async(
        _run_once,
        origin=f"agents_runtime:{name}",
        is_rate_limited_result=_is_rate_limited,
    )


def run_agent_turn(**kwargs: Any) -> AgentTurnResult:
    """Synchronous wrapper around `run_agent_turn_async`."""
    return run_sync(run_agent_turn_async(**kwargs))


def _normalize_turn_state(state: Any, usage_totals: Dict[str, int]) -> AgentTurnResult:
    in_tok = usage_totals.get("input_tokens", 0)
    out_tok = usage_totals.get("output_tokens", 0)

    if isinstance(state, agents.Completed):
        calls = [
            {"name": strip_tool_namespace(tc.name), "arguments": tc.arguments, "tool_call_id": ""}
            for tc in (state.tool_calls or ())
        ]
        output = state.output
        err: Optional[str] = None
        if isinstance(output, agents.InvalidOutput):
            err = f"Invalid structured output: {output.error}"
        elif state.stop_reason in ("rejected", "iteration_limit", "output_limit", "repeated_tool_failure"):
            err = f"Turn stopped early: {state.stop_reason}"
        return AgentTurnResult(
            status="completed",
            text=state.text or "",
            output=output,
            tool_calls=calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            error=err,
        )

    if isinstance(state, agents.Blocked):
        calls = []
        for cb in state.callbacks or ():
            if isinstance(cb, agents.OpenClientToolCall):
                calls.append({
                    "name": strip_tool_namespace(cb.call.name),
                    "arguments": cb.call.arguments,
                    "tool_call_id": cb.id,
                })
        return AgentTurnResult(
            status="blocked",
            text=state.text or "",
            tool_calls=calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
        )

    if isinstance(state, agents.Failed):
        code = getattr(state.error, "code", None)
        msg = getattr(state.error, "message", None) or str(state.error)
        if code and code not in msg:
            msg = f"{code}: {msg}"
        return AgentTurnResult(
            status="failed",
            text=state.text or "",
            input_tokens=in_tok,
            output_tokens=out_tok,
            error_code=code,
            error=msg,
        )

    if isinstance(state, agents.Interrupted):
        return AgentTurnResult(
            status="interrupted",
            text=state.text or "",
            input_tokens=in_tok,
            output_tokens=out_tok,
            error=f"Turn interrupted: {state.cause}",
        )

    if isinstance(state, agents.Running):
        return AgentTurnResult(
            status="running",
            text=state.text or "",
            input_tokens=in_tok,
            output_tokens=out_tok,
            error="Turn still running after timeout",
        )

    return AgentTurnResult(
        status="unknown",
        text=getattr(state, "text", None) or "",
        input_tokens=in_tok,
        output_tokens=out_tok,
        error=f"Unexpected turn state: {type(state).__name__}",
    )
