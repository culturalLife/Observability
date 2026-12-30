"""
app/auth/database.py
--------------------
Database engine of the auth module. AUTH_DATABASE_URL selects the database: a SQLite file by
default, or for example postgresql+psycopg://user:password@host/name (install the driver first).
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.auth.models import Base

_lock = threading.Lock()
_engine: Optional[Engine] = None
_factory: Optional[sessionmaker[Session]] = None


def _sqlite_pragmas(connection, _record) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def configure(url: str) -> None:
    """Connects to `url` and creates missing tables. Replaces an earlier connection."""
    global _engine, _factory
    parsed = make_url(url)
    is_sqlite = parsed.get_backend_name() == "sqlite"
    if is_sqlite and parsed.database:
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(parsed, pool_pre_ping=not is_sqlite)
    if is_sqlite:
        event.listen(engine, "connect", _sqlite_pragmas)
    Base.metadata.create_all(engine)
    with _lock:
        previous, _engine = _engine, engine
        _factory = sessionmaker(engine, expire_on_commit=False)
    if previous:
        previous.dispose()


def close() -> None:
    global _engine, _factory
    with _lock:
        engine, _engine, _factory = _engine, None, None
    if engine:
        engine.dispose()


@contextmanager
def session_scope() -> Iterator[Session]:
    """A transaction: commits at the end, rolls back when an error leaves the block."""
    if _factory is None:
        raise RuntimeError("The auth database is not open; bootstrap.start() opens it at startup.")
    with _factory() as db, db.begin():
        yield db
