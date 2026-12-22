"""
app/api/v1/router.py
----------------------
Aggregates all v1 route modules into a single APIRouter.

To add a new feature area:
  1. Create app/api/v1/routes/my_feature.py
  2. Import its router here and call api_router.include_router(...)
  3. No changes needed anywhere else.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import (
    agent_fix,
    agents,
    annotations,
    autofix_history,
    clusters,
    datasets,
    evaluations,
    events,
    filters,
    gitops,
    health,
    judges,
    logs,
    overview,
    projects,
    tokens,
    traces,
    workflows,
)

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(filters.router)
api_router.include_router(judges.router)
api_router.include_router(logs.router)
api_router.include_router(overview.router)
api_router.include_router(traces.router)
api_router.include_router(workflows.router)
api_router.include_router(projects.router)
api_router.include_router(datasets.router)
api_router.include_router(events.router)
api_router.include_router(evaluations.router)
api_router.include_router(agents.router)
api_router.include_router(agent_fix.router)
api_router.include_router(gitops.router)
api_router.include_router(tokens.router)
api_router.include_router(autofix_history.router)
api_router.include_router(annotations.router)
api_router.include_router(clusters.router)



