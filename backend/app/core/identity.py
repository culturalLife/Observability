"""
app/core/identity.py
--------------------
Who is acting. Sign-in (app/auth) sets the actor for each request; the services that record
human actions (Auto-Fix steps, annotations) read it here and do not need to know about sign-in.
"""

from __future__ import annotations

import contextvars
from typing import Callable, TypeVar

# The actor when there is no signed-in user: scripts, tests, and records made before sign-in existed.
LOCAL_ACTOR = "user 1"

# Steps the backend takes on its own, e.g. Route A uploading a winning candidate automatically.
SYSTEM_ACTOR = "system"

_actor: contextvars.ContextVar[str] = contextvars.ContextVar("actor", default=LOCAL_ACTOR)

T = TypeVar("T")


def set_actor(name: str) -> None:
    _actor.set(name)


def current_actor() -> str:
    """The email address of the signed-in user."""
    return _actor.get()


def keep_actor(fn: Callable[..., T]) -> Callable[..., T]:
    """
    Wraps a function for another thread, so that it acts for the same user. A new thread does not
    know the request it was started from.
    """
    context = contextvars.copy_context()

    def run(*args, **kwargs) -> T:
        # copy(): several threads can run the same wrapped function at the same time.
        return context.copy().run(fn, *args, **kwargs)

    return run
