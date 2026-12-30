"""
app/auth/bootstrap.py
---------------------
Prepares the auth database at startup: tables, the first roles and the administrator.
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.auth import accounts, database, permissions, security
from app.auth.database import session_scope
from app.auth.errors import InvalidInput
from app.auth.models import Role, User

log = logging.getLogger("mistral_obs.auth")


def _seed_roles() -> None:
    """Adds missing first roles. Existing roles keep the permissions an administrator gave them."""
    with session_scope() as db:
        existing = set(db.scalars(select(Role.name)))
        for role in permissions.DEFAULT_ROLES:
            if role["name"] not in existing:
                db.add(Role(
                    name=role["name"], description=role["description"],
                    permissions=[str(p) for p in role["permissions"]], is_system=True,
                ))


def prepare(url: str) -> None:
    """Opens the database with its tables and first roles."""
    database.configure(url)
    _seed_roles()


def has_administrator() -> bool:
    with session_scope() as db:
        return db.scalar(select(User.id).where(User.is_protected)) is not None


def set_administrator(email: str, password: str) -> bool:
    """
    Creates the main administrator, or gives the existing one this email address and password.
    Returns True when the account was created.
    """
    address = security.validate_email(email)
    password_hash = security.hash_password(password)
    with session_scope() as db:
        admin_role = db.scalars(select(Role).where(Role.name == permissions.ADMIN_ROLE)).one()
        admin = db.scalar(select(User).where(User.is_protected))
        same_address = db.scalar(select(User).where(User.email == address))
        if same_address and same_address is not admin:
            if admin:
                raise InvalidInput("A different user has this email address.")
            admin = same_address
        created = admin is None
        if admin is None:
            admin = User(name="Administrator")
            db.add(admin)
        admin.email = address
        admin.password_hash = password_hash
        admin.role = admin_role
        admin.is_active = True
        admin.is_protected = True
        db.flush()
        accounts.end_sessions(db, admin.id)
        return created


def start() -> None:
    """
    Opens the database and creates the administrator from ADMIN_EMAIL and ADMIN_PASSWORD when
    there is none. The settings are not used again after that, so a changed password stays.
    """
    from app.core.config import ADMIN_EMAIL, ADMIN_PASSWORD, AUTH_DATABASE_URL

    prepare(AUTH_DATABASE_URL)
    if has_administrator():
        return
    if not (ADMIN_EMAIL and ADMIN_PASSWORD):
        log.error("There is no administrator account, so nobody can sign in. Set ADMIN_EMAIL and "
                  "ADMIN_PASSWORD in backend/.env, or run: uv run python -m app.auth.cli")
        return
    try:
        set_administrator(ADMIN_EMAIL, ADMIN_PASSWORD)
    except InvalidInput as exc:
        log.error("The administrator account was not created: %s Correct ADMIN_EMAIL or ADMIN_PASSWORD.", exc)
        return
    log.info("Administrator account created. You can now remove ADMIN_PASSWORD from backend/.env.")
