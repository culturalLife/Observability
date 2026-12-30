"""
app/auth/login_limiter.py
-------------------------
Limits failed sign-ins, to stop password guessing. Counts are kept in memory, so they belong to
one server process and start again after a restart.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict

from app.auth.errors import TooManyAttempts


class AttemptLimiter:
    """At most `limit` attempts for a key in a moving window of `window_s` seconds."""

    def __init__(self, limit: int, window_s: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._attempts: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> None:
        """Counts one attempt. Raises TooManyAttempts when the key has none left."""
        now = self._clock()
        with self._lock:
            for old in [k for k, times in self._attempts.items() if now - times[-1] >= self.window_s]:
                del self._attempts[old]
            times = self._attempts.setdefault(key, deque())
            while times and now - times[0] >= self.window_s:
                times.popleft()
            if len(times) >= self.limit:
                raise TooManyAttempts(max(1, math.ceil(self.window_s - (now - times[0]))))
            times.append(now)

    def give_back(self, key: str) -> None:
        """Removes the newest attempt: a correct sign-in is not a failure."""
        with self._lock:
            times = self._attempts.get(key)
            if times:
                times.pop()
                if not times:
                    del self._attempts[key]

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)

    def clear_all(self) -> None:
        with self._lock:
            self._attempts.clear()


_WINDOW_S = 300
# Counted before the password is checked, so parallel guesses count too.
per_account = AttemptLimiter(limit=5, window_s=_WINDOW_S)
per_address = AttemptLimiter(limit=30, window_s=_WINDOW_S)
