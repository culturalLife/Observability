"""
app/api/v1/routes/agents.py
---------------------------
FastAPI route module for Mistral Platform Agents (read-only: deployed agents are changed
by redeploying their code, not over this API).

GET    /api/agents                   — List workspace agents
GET    /api/agents/{agent_id}        — Fetch agent configuration
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import AgentNotFoundError, MistralAPIError, MistralRateLimitError
from app.integrations.mistral.agents import fetch_agent_config, list_agents

log = logging.getLogger("mistral_obs.routes.agents")
router = APIRouter()


@router.get("/agents", tags=["Agents"])
def get_agents_list(
    page_size: int = Query(default=50, ge=1, le=100),
    page_token: Optional[str] = Query(default=None),
) -> dict[str, Any]:
    """
    Lists all Mistral Platform agents in the current workspace.
    """
    try:
        return list_agents(page_size=page_size, page_token=page_token)
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list agents: {exc}") from exc


@router.get("/agents/{agent_id}", tags=["Agents"])
def get_agent(agent_id: str) -> dict[str, Any]:
    """
    Fetches full agent configuration (instructions, tools, model) by ID or name.
    """
    try:
        return fetch_agent_config(agent_id)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fetch agent {agent_id}: {exc}") from exc
