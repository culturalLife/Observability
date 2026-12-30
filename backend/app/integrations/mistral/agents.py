"""
app/integrations/mistral/agents.py
----------------------------------
Read-only Mistral Agents control-plane integration: deployed agents on `/v2/agents`
through `AgentsClient` (hyphenated UUID ids).

Deployed agents are changed by redeploying their code (`mistral agents deploy`), never over
REST, so this module only reads. Auto-Fix proposes instruction changes (Route A) or code PRs
(Route B) instead.

Public functions:
  list_agents(page_size, page_token) -> dict with normalized agents & count
  get_agent_by_name(name)            -> normalized agent dict or None
  fetch_agent_config(agent_id)       -> normalized agent dict (by UUID, or by name)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

from mistralai.vibe_agents.agents_client.api_models import (
    AgentDetailResponse,
    AgentResponse,
)

from app.core.exceptions import (
    APIKeyMissingError,
    AgentNotFoundError,
    MistralAPIError,
)
from app.integrations.mistral.agents_runtime import (
    ensure_mistral_env,
    get_agents_client,
    is_v2_agent_id,
    run_sync,
)
from app.integrations.mistral.utils import is_not_found_error, maybe_json

log = logging.getLogger("mistral_obs.mistral.agents")

DEFAULT_V2_FALLBACK_MODEL = "mistral-medium-latest"


def _normalize_v2_summary(item: AgentResponse) -> Dict[str, Any]:
    return {
        "id": str(item.agent_id),
        "agent_id": str(item.agent_id),
        "name": item.agent_name,
        "workflow_name": item.workflow_name,
        "deployment_name": item.deployment_name,
        "source": item.source,
        "is_active": item.is_active,
        "managed": item.managed,
        "chat_url": item.chat_url,
        "console_url": item.console_url,
        "model": None,
        "instructions": None,
        "tools": [],
        "version": None,
    }


def _extract_v2_span_metadata(agent_id: str) -> Dict[str, Any]:
    """Best-effort enrichment of model/instructions/tools from recent telemetry spans."""
    meta: Dict[str, Any] = {}
    try:
        from app.integrations.mistral.observability import search_spans_raw

        spans = search_spans_raw(f"span_attributes['gen_ai.agent.id'] = '{agent_id}'", page_size=5) or []
        for sp in spans:
            attrs = sp.get("span_attributes") or sp.get("attributes") or {}
            if not isinstance(attrs, dict):
                continue
            if not meta.get("model"):
                model = attrs.get("gen_ai.request.model") or sp.get("request_model")
                if model:
                    meta["model"] = str(model)
            if not meta.get("instructions"):
                instr = attrs.get("gen_ai.system_instructions") or attrs.get("gen_ai.system.prompt")
                if instr:
                    meta["instructions"] = str(instr)
            if not meta.get("tools"):
                # A span attribute cannot hold a list of objects, so this is usually JSON text
                tools = maybe_json(attrs.get("gen_ai.tool.definitions"))
                if isinstance(tools, list) and tools:
                    meta["tools"] = tools
            if meta.get("model") and meta.get("instructions"):
                break
    except Exception as exc:
        log.debug("[agents] Telemetry enrichment skipped for v2 agent %s: %s", agent_id, exc)
    return meta


def _normalize_v2_detail(detail: AgentDetailResponse) -> Dict[str, Any]:
    patch = detail.settings_patch if isinstance(detail.settings_patch, dict) else {}
    model = patch.get("model")
    instructions = patch.get("instructions")
    tools = patch.get("tools") if isinstance(patch.get("tools"), list) else []

    if not model or not instructions:
        span_meta = _extract_v2_span_metadata(str(detail.agent_id))
        model = model or span_meta.get("model") or DEFAULT_V2_FALLBACK_MODEL
        instructions = instructions or span_meta.get("instructions") or ""
        if not tools and isinstance(span_meta.get("tools"), list):
            tools = span_meta["tools"]

    completion_args: Dict[str, Any] = {}
    if patch.get("temperature") is not None:
        completion_args["temperature"] = patch["temperature"]

    return {
        "id": str(detail.agent_id),
        "agent_id": str(detail.agent_id),
        "name": detail.agent_name,
        "deployment_name": detail.deployment_name,
        "source": detail.source,
        "is_active": detail.is_active,
        "managed": detail.managed,
        "shared_worker": detail.shared_worker,
        "model": str(model),
        "instructions": str(instructions or ""),
        "tools": tools,
        "completion_args": completion_args,
        "version": None,
        "settings_patch": detail.settings_patch,
        "base_agent_id": str(detail.base_agent_id) if detail.base_agent_id else None,
        "chat_url": detail.chat_url,
        "console_url": detail.console_url,
    }


async def _v2_list_agents(page_size: int, page_token: Optional[str]) -> tuple[List[Dict[str, Any]], Optional[str]]:
    from app.integrations.mistral.rate_limiter import get_mistral_limiter

    async def _call():
        async with get_agents_client() as client:
            return await client.list_agents(limit=page_size, cursor=page_token)

    res = await get_mistral_limiter().call_async(_call, origin="agents.list_agents")
    items = [_normalize_v2_summary(item) for item in (res.items or [])]
    return items, res.next_cursor


async def _v2_get_agent(agent_id: str) -> AgentDetailResponse:
    from app.integrations.mistral.rate_limiter import get_mistral_limiter

    parsed = UUID(agent_id.strip())

    async def _call():
        async with get_agents_client() as client:
            return await client.get_agent(parsed)

    return await get_mistral_limiter().call_async(_call, origin="agents.get_agent")


async def _v2_get_agent_by_name(agent_name: str) -> AgentDetailResponse:
    from app.integrations.mistral.rate_limiter import get_mistral_limiter

    async def _call():
        async with get_agents_client() as client:
            return await client.get_agent_by_name(agent_name)

    return await get_mistral_limiter().call_async(_call, origin="agents.get_agent_by_name")


def list_agents(page_size: int = 50, page_token: Optional[str] = None) -> dict[str, Any]:
    """Lists the workspace's deployed agents (`/v2/agents`)."""
    _origin = "app.integrations.mistral.agents.list_agents"
    ensure_mistral_env()
    try:
        agents, next_token = run_sync(_v2_list_agents(page_size, page_token))
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral /v2/agents list failed: {exc}", origin=_origin) from exc
    return {"count": len(agents), "next_page_token": next_token, "agents": agents}


def get_agent_by_name(name: str) -> Optional[dict[str, Any]]:
    """Fetches a deployed agent by its exact name, or None when there is none."""
    _origin = "app.integrations.mistral.agents.get_agent_by_name"
    try:
        ensure_mistral_env()
        return _normalize_v2_detail(run_sync(_v2_get_agent_by_name(name)))
    except MistralAPIError:
        raise
    except Exception as exc:
        log.warning("[%s] Failed to fetch agent by name %r: %s", _origin, name, exc)
    return None


def _listed_name(agent_id: str) -> Optional[str]:
    """The name /v2/agents lists for an id, or None."""
    try:
        agents, _ = run_sync(_v2_list_agents(200, None))
    except Exception:
        return None
    return next((a["name"] for a in agents if a["id"] == agent_id.strip()), None)


def fetch_agent_config(agent_id: str) -> dict[str, Any]:
    """
    Fetches the normalized configuration of a deployed agent: by `/v2/agents` UUID, or
    by agent name for any other value.
    """
    _origin = "app.integrations.mistral.agents.fetch_agent_config"
    ensure_mistral_env()
    by_id = is_v2_agent_id(agent_id)
    try:
        detail = run_sync(_v2_get_agent(agent_id) if by_id else _v2_get_agent_by_name(agent_id))
        return _normalize_v2_detail(detail)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            # Built-in agents (source "builtin") are listed but answer 404 by id; they resolve by name.
            name = _listed_name(agent_id) if by_id else None
            if name:
                try:
                    return _normalize_v2_detail(run_sync(_v2_get_agent_by_name(name)))
                except Exception as by_name_exc:
                    log.debug("[%s] by-name lookup of %r failed: %s", _origin, name, by_name_exc)
            raise AgentNotFoundError(agent_id, origin=_origin) from exc
        call = "get_agent" if by_id else "get_agent_by_name"
        raise MistralAPIError(f"Mistral AgentsClient.{call}({agent_id!r}) failed: {exc}", origin=_origin) from exc
