"""
app/services/autofix/agent_instruction_eval/agent_resolution.py
----------------------------------------------------------------
Finds the Mistral agent id (`/v2/agents` UUID) behind a failing component,
for callers that only know the component's name (the token and cluster auto-fix bridges).

Matching is exact (case-insensitive) on names, never substring, so a component is not routed
to the wrong agent:
  1. a span in the trace whose agent name or span name equals the component and that carries
     an agent id attribute
  2. otherwise, a workspace agent whose name equals the component
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set

from app.integrations.mistral.agents_runtime import is_cloud_agent_id

log = logging.getLogger("mistral_obs.services.agent_eval.resolution")

_AGENT_ID_ATTRS = ("gen_ai.agent.id", "mistral.agent.id", "agent.id")
_PREFIXES = ("agent::", "tool::", "agent:", "tool:")


def component_names(component: str) -> Set[str]:
    """Lower-cased names a component may appear under: 'agent::Triage::chat x' → {'agent::triage::chat x', 'triage'}."""
    raw = (component or "").strip()
    names = {raw.lower()} if raw else set()
    stripped = raw
    for prefix in _PREFIXES:
        if stripped.lower().startswith(prefix):
            stripped = stripped[len(prefix):]
            break
    stripped = stripped.strip()
    if stripped:
        names.add(stripped.lower())
        names.add(stripped.split("::", 1)[0].strip().lower())
    return {n for n in names if n}


def _agent_id_from_span(span: Dict[str, Any]) -> Optional[str]:
    attrs = span.get("span_attributes") or span.get("attributes") or {}
    for key in _AGENT_ID_ATTRS:
        value = str(attrs.get(key) or "").strip()
        if is_cloud_agent_id(value):
            return value
    value = str(span.get("agent_id") or "").strip()
    return value if is_cloud_agent_id(value) else None


def resolve_agent_id_from_spans(spans: List[Dict[str, Any]], component: str) -> Optional[str]:
    names = component_names(component)
    if not names:
        return None
    for span in spans:
        attrs = span.get("span_attributes") or span.get("attributes") or {}
        span_names = {
            str(v).strip().lower()
            for v in (
                span.get("agent_name"),
                attrs.get("gen_ai.agent.name"),
                span.get("span_name"),
                span.get("name"),
            )
            if v
        }
        if span_names & names:
            agent_id = _agent_id_from_span(span)
            if agent_id:
                return agent_id
    return None


def resolve_agent_id_from_workspace(agents: List[Dict[str, Any]], component: str) -> Optional[str]:
    names = component_names(component)
    for agent in agents:
        agent_id = str(agent.get("id") or agent.get("agent_id") or "").strip()
        if is_cloud_agent_id(agent_id) and str(agent.get("name") or "").strip().lower() in names:
            return agent_id
    return None


def resolve_agent_id(trace_id: Optional[str], component: Optional[str]) -> Optional[str]:
    """The cloud agent behind `component` in `trace_id`, or None if it is not a cloud agent."""
    if not component:
        return None
    if trace_id:
        try:
            from app.integrations.mistral.observability import fetch_spans_raw
            agent_id = resolve_agent_id_from_spans(fetch_spans_raw(trace_id), component)
            if agent_id:
                return agent_id
        except Exception as exc:
            log.warning("[agent_resolution] Could not read spans for %s: %s", trace_id, exc)
    try:
        from app.integrations.mistral.agents import list_agents
        return resolve_agent_id_from_workspace(list_agents(page_size=100).get("agents", []), component)
    except Exception as exc:
        log.warning("[agent_resolution] Could not list workspace agents: %s", exc)
        return None
