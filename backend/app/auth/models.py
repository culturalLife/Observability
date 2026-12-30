"""
app/auth/models.py
------------------
Tables of the auth module. Only portable column types are used, so the same models work on
SQLite and PostgreSQL. Times are whole seconds since 1970 (UTC).
"""

from __future__ import annotations

import time
import uuid
from typing import List, Optional

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _new_id() -> str:
    return str(uuid.uuid4())


def now_s() -> int:
    return int(time.time())


class Base(DeclarativeBase):
    pass


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    name: Mapped[str] = mapped_column(String(50), unique=True)
    description: Mapped[str] = mapped_column(String(300), default="")
    permissions: Mapped[List[str]] = mapped_column(JSON, default=list)
    # The roles the app starts with cannot be deleted.
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # The one administrator account that nobody can deactivate or move to another role.
    is_protected: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now_s)
    last_login_at: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)

    role: Mapped[Role] = relationship(lazy="joined")


class AuthSession(Base):
    """One signed-in browser. Only a hash of the cookie value is stored."""

    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now_s)
    last_seen_at: Mapped[int] = mapped_column(BigInteger, default=now_s)
    expires_at: Mapped[int] = mapped_column(BigInteger)

    user: Mapped[User] = relationship(lazy="joined")
