"""
app/auth/accounts.py
--------------------
Users and roles. Only administrators call the functions that change them (the admin routes check
this); each function protects the administrator account itself.

Users are deactivated, not deleted, because the history refers to them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import permissions, security
from app.auth.database import session_scope
from app.auth.errors import Conflict, InvalidInput, NotFound
from app.auth.models import AuthSession, Role, User


# ── What the API returns ──────────────────────────────────────────────────────

def _iso(seconds: Optional[int]) -> Optional[str]:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat() if seconds else None


def role_view(role: Role) -> Dict[str, Any]:
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description,
        "permissions": permissions.effective(role.name, role.permissions or []),
        "is_system": role.is_system,
        "is_admin": role.name == permissions.ADMIN_ROLE,
    }


def user_view(user: User) -> Dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": role_view(user.role),
        "is_active": user.is_active,
        "is_protected": user.is_protected,
        "created_at": _iso(user.created_at),
        "last_login_at": _iso(user.last_login_at),
    }


# ── Lookups ───────────────────────────────────────────────────────────────────

def _user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if not user:
        raise NotFound("This user does not exist.")
    return user


def _role(db: Session, role_id: str) -> Role:
    role = db.get(Role, role_id)
    if not role:
        raise NotFound("This role does not exist.")
    return role


def end_sessions(db: Session, user_id: str, *, keep: Optional[str] = None) -> None:
    """Signs a user out everywhere, except the session with token hash `keep`."""
    query = delete(AuthSession).where(AuthSession.user_id == user_id)
    if keep:
        query = query.where(AuthSession.token_hash != keep)
    db.execute(query)


# ── Users ─────────────────────────────────────────────────────────────────────

def list_users() -> List[Dict[str, Any]]:
    with session_scope() as db:
        return [user_view(u) for u in db.scalars(select(User).order_by(User.email))]


def create_user(*, email: str, password: str, role_id: str, name: str = "") -> Dict[str, Any]:
    address = security.validate_email(email)
    password_hash = security.hash_password(password)
    try:
        with session_scope() as db:
            user = User(email=address, name=name.strip(), password_hash=password_hash, role=_role(db, role_id))
            db.add(user)
            db.flush()
            return user_view(user)
    except IntegrityError as exc:
        raise Conflict("A user with this email address exists already.") from exc


def update_user(
    user_id: str,
    *,
    changed_by: str,
    name: Optional[str] = None,
    role_id: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> Dict[str, Any]:
    """`changed_by` is the id of the administrator who makes the change."""
    with session_scope() as db:
        user = _user(db, user_id)
        new_role = _role(db, role_id) if role_id is not None else user.role
        loses_access = new_role.id != user.role_id or is_active is False
        if loses_access and user.is_protected:
            raise Conflict("This is the main administrator account. It always keeps its access.")
        if loses_access and user.id == changed_by:
            raise Conflict("You cannot remove your own access.")
        if name is not None:
            user.name = name.strip()
        user.role = new_role
        if is_active is not None:
            user.is_active = is_active
        if not user.is_active:
            end_sessions(db, user.id)
        db.flush()
        return user_view(user)


def set_password(user_id: str, new_password: str, *, changed_by: str) -> None:
    """An administrator sets a new password for another user, who is then signed out."""
    if user_id == changed_by:
        raise Conflict("Use 'Change password' for your own account.")
    password_hash = security.hash_password(new_password)
    with session_scope() as db:
        user = _user(db, user_id)
        if user.is_protected:
            raise Conflict("Only the main administrator can change this password.")
        user.password_hash = password_hash
        end_sessions(db, user.id)


def change_own_password(user_id: str, *, current: str, new: str, keep_session: str) -> None:
    """Needs the current password. Other browsers of the user are signed out."""
    new_hash = security.hash_password(new)
    with session_scope() as db:
        user = _user(db, user_id)
        if not security.verify_password(current, user.password_hash):
            raise InvalidInput("The current password is not correct.")
        user.password_hash = new_hash
        end_sessions(db, user.id, keep=keep_session)


# ── Roles ─────────────────────────────────────────────────────────────────────

def list_roles() -> List[Dict[str, Any]]:
    with session_scope() as db:
        counts = {role_id: n for role_id, n in db.execute(select(User.role_id, func.count()).group_by(User.role_id))}
        roles = db.scalars(select(Role).order_by(Role.is_system.desc(), Role.name))
        return [{**role_view(r), "user_count": counts.get(r.id, 0)} for r in roles]


def create_role(*, name: str, description: str = "", permission_names: Iterable[str] = ()) -> Dict[str, Any]:
    clean = name.strip().lower()
    if not clean:
        raise InvalidInput("Enter a name for the role.")
    granted = permissions.validate(permission_names)
    try:
        with session_scope() as db:
            role = Role(name=clean, description=description.strip(), permissions=granted, is_system=False)
            db.add(role)
            db.flush()
            return role_view(role)
    except IntegrityError as exc:
        raise Conflict(f"A role with the name '{clean}' exists already.") from exc


def update_role(
    role_id: str, *, description: Optional[str] = None, permission_names: Optional[Iterable[str]] = None
) -> Dict[str, Any]:
    """A change applies to signed-in users on their next request."""
    with session_scope() as db:
        role = _role(db, role_id)
        if role.name == permissions.ADMIN_ROLE:
            raise Conflict("The admin role always has all permissions.")
        if description is not None:
            role.description = description.strip()
        if permission_names is not None:
            role.permissions = permissions.validate(permission_names)
        db.flush()
        return role_view(role)


def delete_role(role_id: str) -> None:
    with session_scope() as db:
        role = _role(db, role_id)
        if role.is_system:
            raise Conflict("The first roles of the app cannot be deleted.")
        if db.scalar(select(func.count()).select_from(User).where(User.role_id == role.id)):
            raise Conflict("Users have this role. Give them a different role first.")
        db.delete(role)
