"""
app/auth/sessions.py
--------------------
Sign in, find the user of a request, sign out.

The browser holds a random number in a cookie; the server holds its hash and the user. Nothing
in the cookie can be changed to get another user's access, and there is no signing key to protect.
A role change or a deactivated account takes effect on the next request.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional, Tuple

from sqlalchemy import delete, select

from app.auth import accounts, login_limiter, permissions, security
from app.auth.database import session_scope
from app.auth.errors import InvalidCredentials, NotSetUp
from app.auth.models import AuthSession, User, now_s

log = logging.getLogger("mistral_obs.auth")

# last_seen_at is written at most this often, not on every request.
_TOUCH_EVERY_S = 60


@dataclass(frozen=True)
class CurrentUser:
    id: str
    email: str
    name: str
    role: str
    permissions: FrozenSet[str]
    session_hash: str = ""

    @property
    def is_admin(self) -> bool:
        return self.role == permissions.ADMIN_ROLE

    def can(self, permission: Optional[str]) -> bool:
        """None means: only the administrator."""
        return self.is_admin or (permission is not None and permission in self.permissions)


def _idle_limit_s() -> int:
    from app.core.config import AUTH_SESSION_IDLE_HOURS

    return AUTH_SESSION_IDLE_HOURS * 3600


def max_age_s() -> int:
    from app.core.config import AUTH_SESSION_MAX_DAYS

    return AUTH_SESSION_MAX_DAYS * 86400


def _expired(session: AuthSession, now: int) -> bool:
    return now >= session.expires_at or now - session.last_seen_at >= _idle_limit_s()


def sign_in(email: str, password: str, *, address: str) -> Tuple[str, Dict[str, Any]]:
    """Returns (cookie value, user). `address` is the network address of the browser."""
    clean = security.clean_email(email)
    account_key = f"{address}|{clean}"
    login_limiter.per_address.take(address)
    login_limiter.per_account.take(account_key)

    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == clean))
        if user is None and db.scalar(select(User.id).where(User.is_protected)) is None:
            raise NotSetUp()
        password_hash = user.password_hash if user else security.unknown_user_hash()

    # Outside the transaction: a password check takes a noticeable part of a second.
    password_ok = security.verify_password(password, password_hash)
    if user is None or not password_ok or not user.is_active:
        # One message for all three cases, so it does not show which accounts exist.
        log.warning("Sign-in refused for %s from %s", clean, address)
        raise InvalidCredentials()

    login_limiter.per_address.give_back(address)
    login_limiter.per_account.clear(account_key)

    token = security.new_session_token()
    now = now_s()
    with session_scope() as db:
        db.execute(delete(AuthSession).where(
            (AuthSession.expires_at <= now) | (AuthSession.last_seen_at <= now - _idle_limit_s())
        ))
        account = db.get_one(User, user.id)
        account.last_login_at = now
        db.add(AuthSession(
            token_hash=security.hash_token(token), user_id=account.id,
            created_at=now, last_seen_at=now, expires_at=now + max_age_s(),
        ))
        view = accounts.user_view(account)
    log.info("%s signed in from %s", clean, address)
    return token, view


def find_user(token: Optional[str]) -> Optional[CurrentUser]:
    """The active user of a cookie value, or None when the session is missing or has ended."""
    if not token:
        return None
    token_hash = security.hash_token(token)
    now = now_s()
    with session_scope() as db:
        session = db.get(AuthSession, token_hash)
        if session is None or _expired(session, now) or not session.user.is_active:
            return None
        if now - session.last_seen_at >= _TOUCH_EVERY_S:
            session.last_seen_at = now
        user = session.user
        return CurrentUser(
            id=user.id,
            email=user.email,
            name=user.name,
            role=user.role.name,
            permissions=frozenset(permissions.effective(user.role.name, user.role.permissions or [])),
            session_hash=token_hash,
        )


def profile(user_id: str) -> Dict[str, Any]:
    with session_scope() as db:
        return accounts.user_view(db.get_one(User, user_id))


def sign_out(token: Optional[str]) -> None:
    if token:
        with session_scope() as db:
            db.execute(delete(AuthSession).where(AuthSession.token_hash == security.hash_token(token)))
