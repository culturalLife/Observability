"""
app/api/v1/router.py
----------------------
Aggregates all v1 route modules into a single APIRouter.

To add a new feature area:
  1. Create app/api/v1/routes/my_feature.py
  2. Import its router here and call protected.include_router(...)
  3. Add its routes that are not GET to app/auth/policy.py

Routes on `protected` need a signed-in user with the permission from app/auth/policy.py.
Only health and sign-in are open; the admin router checks for the administrator itself.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.v1.routes import (
    admin,
    agent_fix,
    agents,
    annotations,
    auth,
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
from app.auth.dependencies import authorize

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)

protected = APIRouter(dependencies=[Depends(authorize)])
protected.include_router(filters.router)
protected.include_router(judges.router)
protected.include_router(logs.router)
protected.include_router(overview.router)
protected.include_router(traces.router)
protected.include_router(workflows.router)
protected.include_router(projects.router)
protected.include_router(datasets.router)
protected.include_router(events.router)
protected.include_router(evaluations.router)
protected.include_router(agents.router)
protected.include_router(agent_fix.router)
protected.include_router(gitops.router)
protected.include_router(tokens.router)
protected.include_router(autofix_history.router)
protected.include_router(annotations.router)
protected.include_router(clusters.router)

api_router.include_router(protected)
