"""
app/auth/dependencies.py
------------------------
FastAPI dependencies that protect the routes. app/api/v1/router.py puts them on whole routers.

  check_origin   refuses changes that another website sends from the user's browser
  authenticate   needs a signed-in user, and credits the request's work to that user
  authorize      authenticate + the permission from policy.py
  require_admin  authenticate + the administrator role
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from app.auth import sessions
from app.auth.policy import required_permission
from app.auth.sessions import CurrentUser
from app.core import identity
from app.core.config import CORS_ORIGINS

SESSION_COOKIE = "observability_session"
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def session_token(request: Request) -> Optional[str]:
    return request.cookies.get(SESSION_COOKIE)


async def check_origin(request: Request) -> None:
    """Browsers send Origin with every change. Tools such as curl do not send it and hold no cookie."""
    origin = request.headers.get("origin")
    if request.method in _SAFE_METHODS or not origin or origin in CORS_ORIGINS:
        return
    if urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(status_code=403, detail="This website is not permitted to use the app.")


def _find_user(request: Request) -> CurrentUser:
    # A plain function, so FastAPI runs the database read in a worker thread.
    user = sessions.find_user(session_token(request))
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return user


async def authenticate(
    _origin: None = Depends(check_origin), user: CurrentUser = Depends(_find_user)
) -> CurrentUser:
    # Must be async: only then does the route see the value that is set here.
    identity.set_actor(user.email)
    return user


async def authorize(request: Request, user: CurrentUser = Depends(authenticate)) -> CurrentUser:
    route = request.scope["route"]
    if not user.can(required_permission(request.method, route.path)):
        raise HTTPException(status_code=403, detail="Your role does not permit this action.")
    return user


async def require_admin(user: CurrentUser = Depends(authenticate)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only an administrator can do this.")
    return user
