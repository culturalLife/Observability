"""
app/api/v1/routes/auth.py
-------------------------
Sign-in and the user's own account.

POST /api/auth/login        — email + password; sets the session cookie
POST /api/auth/logout       — ends the session
GET  /api/auth/me           — the signed-in user with role and permissions (401 when signed out)
POST /api/auth/me/password  — change the own password
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.auth import accounts, sessions
from app.auth.dependencies import SESSION_COOKIE, authenticate, check_origin, session_token
from app.auth.errors import AuthError, Conflict, InvalidCredentials, InvalidInput, NotFound, NotSetUp, TooManyAttempts
from app.auth.sessions import CurrentUser
from app.core.config import AUTH_COOKIE_SECURE
from app.schemas.auth import ChangePasswordRequest, SignInRequest

router = APIRouter(prefix="/auth", tags=["Sign-in"])

_STATUS = {InvalidCredentials: 401, TooManyAttempts: 429, NotSetUp: 503, InvalidInput: 400, NotFound: 404, Conflict: 409}


def http_error(exc: AuthError) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after_s)} if isinstance(exc, TooManyAttempts) else None
    return HTTPException(status_code=_STATUS.get(type(exc), 400), detail=str(exc), headers=headers)


@router.post("/login", dependencies=[Depends(check_origin)])
def login(body: SignInRequest, request: Request, response: Response) -> Dict[str, Any]:
    address = request.client.host if request.client else "unknown"
    try:
        token, user = sessions.sign_in(body.email, body.password, address=address)
    except AuthError as exc:
        raise http_error(exc) from exc
    response.set_cookie(
        SESSION_COOKIE, token, max_age=sessions.max_age_s(), httponly=True, samesite="lax", path="/api",
        secure=AUTH_COOKIE_SECURE or request.url.scheme == "https",
    )
    return user


@router.post("/logout", dependencies=[Depends(check_origin)])
def logout(request: Request, response: Response) -> Dict[str, bool]:
    sessions.sign_out(session_token(request))
    response.delete_cookie(SESSION_COOKIE, path="/api")
    return {"signed_out": True}


@router.get("/me")
def me(user: CurrentUser = Depends(authenticate)) -> Dict[str, Any]:
    return sessions.profile(user.id)


@router.post("/me/password")
def change_password(body: ChangePasswordRequest, user: CurrentUser = Depends(authenticate)) -> Dict[str, bool]:
    try:
        accounts.change_own_password(
            user.id, current=body.current_password, new=body.new_password, keep_session=user.session_hash,
        )
    except AuthError as exc:
        raise http_error(exc) from exc
    return {"changed": True}
