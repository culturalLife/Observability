"""
app/api/v1/routes/admin.py
--------------------------
Users and roles. Every route needs the administrator role (set on the router).

GET    /api/admin/users                 — all users
POST   /api/admin/users                 — create a user
PATCH  /api/admin/users/{id}            — change name or role, deactivate or activate
POST   /api/admin/users/{id}/password   — set a new password for a user
GET    /api/admin/permissions           — the permissions a role can have
GET    /api/admin/roles                 — all roles
POST   /api/admin/roles                 — create a role
PATCH  /api/admin/roles/{id}            — change description or permissions
DELETE /api/admin/roles/{id}            — delete a role that no user has
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, TypeVar

from fastapi import APIRouter, Depends

from app.api.v1.routes.auth import http_error
from app.auth import accounts, permissions
from app.auth.dependencies import require_admin
from app.auth.errors import AuthError
from app.auth.sessions import CurrentUser
from app.schemas.auth import (
    CreateRoleRequest,
    CreateUserRequest,
    SetPasswordRequest,
    UpdateRoleRequest,
    UpdateUserRequest,
)

log = logging.getLogger("mistral_obs.auth")
router = APIRouter(prefix="/admin", tags=["Users & roles"], dependencies=[Depends(require_admin)])

T = TypeVar("T")


def _run(action: str, admin: CurrentUser, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Runs a change, logs who made it, and translates errors."""
    try:
        result = fn(*args, **kwargs)
    except AuthError as exc:
        raise http_error(exc) from exc
    log.info("%s: %s", admin.email, action)
    return result


@router.get("/users")
def list_users() -> List[Dict[str, Any]]:
    return accounts.list_users()


@router.post("/users", status_code=201)
def create_user(body: CreateUserRequest, admin: CurrentUser = Depends(require_admin)) -> Dict[str, Any]:
    return _run("created a user", admin, accounts.create_user,
                email=body.email, password=body.password, name=body.name, role_id=body.role_id)


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UpdateUserRequest, admin: CurrentUser = Depends(require_admin)) -> Dict[str, Any]:
    return _run(f"changed user {user_id}", admin, accounts.update_user, user_id,
                changed_by=admin.id, name=body.name, role_id=body.role_id, is_active=body.is_active)


@router.post("/users/{user_id}/password")
def set_password(user_id: str, body: SetPasswordRequest, admin: CurrentUser = Depends(require_admin)) -> Dict[str, bool]:
    _run(f"set a new password for user {user_id}", admin, accounts.set_password,
         user_id, body.new_password, changed_by=admin.id)
    return {"changed": True}


@router.get("/permissions")
def list_permissions() -> List[Dict[str, str]]:
    return permissions.catalog()


@router.get("/roles")
def list_roles() -> List[Dict[str, Any]]:
    return accounts.list_roles()


@router.post("/roles", status_code=201)
def create_role(body: CreateRoleRequest, admin: CurrentUser = Depends(require_admin)) -> Dict[str, Any]:
    return _run("created a role", admin, accounts.create_role,
                name=body.name, description=body.description, permission_names=body.permissions)


@router.patch("/roles/{role_id}")
def update_role(role_id: str, body: UpdateRoleRequest, admin: CurrentUser = Depends(require_admin)) -> Dict[str, Any]:
    return _run(f"changed role {role_id}", admin, accounts.update_role, role_id,
                description=body.description, permission_names=body.permissions)


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, admin: CurrentUser = Depends(require_admin)) -> Dict[str, str]:
    _run(f"deleted role {role_id}", admin, accounts.delete_role, role_id)
    return {"deleted": role_id}
