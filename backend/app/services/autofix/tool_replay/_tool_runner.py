"""
Runs an agent's real tools inside the sandbox copy of the target repo. Standard library only:
this file is copied into the sandbox and runs in the target repo's interpreter, not the backend's.

One process serves one agent run, so a tool can keep state between calls and nothing passes on
to the next run. The backend (session.py) talks to it with one JSON object per line:

  in   {"bindings": [{"tool", "target", "style"}], "clock": "<ISO time>" | null}
  out  {"tools": {"<tool>": null | "<why it could not be loaded>"}}
  in   {"tool": "<name>", "arguments": {...}}                       (repeated, until stdin closes)
  out  {"ok", "value", "error_type", "error", "blocked": [...]}

Blocked here: network connections, new processes, and changes to files outside the sandbox.
These are Python-level guards for code the customer already trusts in production. They are not a
container: native code can get past them.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as _datetime
import importlib
import inspect
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from autofix_import import import_target  # verification/_autofix_import.py, copied next to this file

_ROOT = os.path.normcase(os.path.realpath(os.getcwd()))
_blocked: List[str] = []
_allow = threading.local()


class ToolBlocked(PermissionError):
    """An OSError, so libraries that can work without the blocked step still do."""


# ── Guards ────────────────────────────────────────────────────────────────────

_NETWORK_EVENTS = {
    "socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
}
_PROCESS_EVENTS = {
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile",
    "os.startfile/2", "_winapi.CreateProcess", "os.fork", "os.forkpty", "pty.spawn",
}
# Event -> how many of its first arguments are paths that the call changes
_CHANGE_EVENTS = {
    "os.remove": 1, "os.rmdir": 1, "os.mkdir": 1, "os.truncate": 1, "os.chmod": 1, "os.utime": 1,
    "os.rename": 2, "os.link": 2, "os.symlink": 2, "shutil.rmtree": 1,
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_DEVICES = {"nul", "/dev/null"}


def _deny(what: str) -> None:
    _blocked.append(what)
    raise ToolBlocked(f"[autofix] Blocked in the tool runner: {what}")


def _check_path(path: Any) -> None:
    if path is None or isinstance(path, int):  # an open file descriptor was checked when it was opened
        return
    text = os.fsdecode(path)
    if text.lower() in _DEVICES:
        return
    real = os.path.normcase(os.path.realpath(text))
    if real != _ROOT and not real.startswith(_ROOT + os.sep):
        _deny(f"change a file outside the repository copy ({text})")


def _guard(event: str, args: tuple) -> None:
    if event in _NETWORK_EVENTS:
        if not getattr(_allow, "socketpair", False):
            _deny(f"network access ({event}: {args[-1] if event == 'socket.connect' else args[0]!r})")
    elif event in _PROCESS_EVENTS:
        _deny(f"start a process ({event})")
    elif event == "open":
        path, mode, flags = args
        writes = isinstance(mode, str) and any(c in mode for c in "wax+")
        if writes or (isinstance(flags, int) and flags & _WRITE_FLAGS):
            _check_path(path)
    elif event in _CHANGE_EVENTS:
        for path in args[:_CHANGE_EVENTS[event]]:
            _check_path(path)
    elif event == "sqlite3.connect":
        database = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes, os.PathLike)) else ""
        if database in ("", ":memory:") or "mode=memory" in database or database.startswith("file::memory:"):
            return
        if database.startswith("file:"):
            _deny(f"open a database by URI ({database})")
        _check_path(database)


def _install_guards() -> None:
    # An event loop on Windows connects two local sockets to itself when it starts.
    real_socketpair = socket.socketpair

    def socketpair(*args: Any, **kwargs: Any) -> Any:
        _allow.socketpair = True
        try:
            return real_socketpair(*args, **kwargs)
        finally:
            _allow.socketpair = False

    socket.socketpair = socketpair

    # Two Windows C APIs raise no audit event: the one asyncio connects with, and the one
    # shutil.copy2 copies with (without it, copy2 opens the files, which is checked).
    if sys.platform == "win32":
        import _winapi
        from asyncio import windows_events

        if hasattr(_winapi, "CopyFile2"):
            del _winapi.CopyFile2

        def connect(self: Any, conn: Any, address: Any) -> Any:
            _deny(f"network access (asyncio: {address!r})")

        def sendto(self: Any, conn: Any, buf: Any, flags: int = 0, addr: Any = None) -> Any:
            _deny(f"network access (asyncio: {addr!r})")

        windows_events.IocpProactor.connect = connect
        windows_events.IocpProactor.sendto = sendto

    sys.addaudithook(_guard)  # cannot be removed again by the code that runs after it


# ── Clock ─────────────────────────────────────────────────────────────────────

def _set_clock(iso_time: str) -> None:
    """
    Moves the clock to `iso_time`; it keeps running from there. Tools compare dates with today
    ("the pickup date must be in the future"), so an old trace only replays at its own time.
    """
    start = _datetime.datetime.fromisoformat(iso_time)
    if start.tzinfo is None:
        start = start.replace(tzinfo=_datetime.timezone.utc)
    real_time, real_localtime, real_gmtime, real_strftime = time.time, time.localtime, time.gmtime, time.strftime
    offset = start.timestamp() - real_time()

    def now() -> float:
        return real_time() + offset

    time.time = now
    time.time_ns = lambda: int(now() * 1e9)
    time.localtime = lambda secs=None: real_localtime(now() if secs is None else secs)
    time.gmtime = lambda secs=None: real_gmtime(now() if secs is None else secs)
    time.strftime = lambda fmt, t=None: real_strftime(fmt, time.localtime() if t is None else t)

    real_date, real_datetime = _datetime.date, _datetime.datetime

    class _Meta(type):
        """Real dates count as instances of the replacement classes."""

        def __instancecheck__(cls, obj: Any) -> bool:
            real = {"date": real_date, "datetime": real_datetime}.get(cls.__name__) if cls in replaced else None
            return isinstance(obj, real) if real else type.__instancecheck__(cls, obj)

        def __subclasscheck__(cls, sub: type) -> bool:
            real = {"date": real_date, "datetime": real_datetime}.get(cls.__name__) if cls in replaced else None
            return issubclass(sub, real) if real else type.__subclasscheck__(cls, sub)

    replaced: List[type] = []

    class date(real_date, metaclass=_Meta):
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            return real_date.__new__(real_date if cls is date else cls, *args, **kwargs)

        @classmethod
        def today(cls) -> Any:
            return cls.fromtimestamp(now())

    class datetime(real_datetime, metaclass=_Meta):
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            return real_datetime.__new__(real_datetime if cls is datetime else cls, *args, **kwargs)

        @classmethod
        def now(cls, tz: Any = None) -> Any:
            return cls.fromtimestamp(now(), tz)

        @classmethod
        def today(cls) -> Any:
            return cls.fromtimestamp(now())

        @classmethod
        def utcnow(cls) -> Any:
            return cls.fromtimestamp(now(), _datetime.timezone.utc).replace(tzinfo=None)

    replaced += [date, datetime]
    _datetime.date, _datetime.datetime = date, datetime  # type: ignore[misc]


# ── Tools ─────────────────────────────────────────────────────────────────────

def _load(target: str, instances: Dict[type, Any]) -> Callable[..., Any]:
    """
    The callable for 'package.module:function' or 'package.module:Class.method'. A class is
    created once per process, without arguments, and shared by all its tools.
    """
    module_name, _, path = target.partition(":")
    importlib.invalidate_caches()
    owner: Any = import_target(module_name)
    *parents, name = path.split(".")
    for parent in parents:
        owner = getattr(owner, parent)
        if inspect.isclass(owner) and not isinstance(
            inspect.getattr_static(owner, name, None), (staticmethod, classmethod)
        ):
            if owner not in instances:
                instances[owner] = owner()
            owner = instances[owner]
    fn = getattr(owner, name)
    if not callable(fn):  # a framework object around the function, e.g. from a @tool decorator
        fn = next((f for f in (getattr(fn, a, None) for a in ("func", "fn", "__wrapped__")) if callable(f)), fn)
    if not callable(fn):
        raise TypeError(f"{target} is not callable")
    return fn


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return str(value)


def _call(fn: Callable[..., Any], style: str, tool: str, arguments: Dict[str, Any],
          loop: asyncio.AbstractEventLoop) -> Dict[str, Any]:
    del _blocked[:]
    reply: Dict[str, Any] = {"ok": True, "value": None, "error_type": None, "error": None}
    try:
        value = fn(tool, arguments) if style == "name_and_args" else fn(**arguments)
        if inspect.isawaitable(value):
            async def _wait() -> Any:
                return await value
            value = loop.run_until_complete(_wait())
        reply["value"] = json.loads(json.dumps(value, default=_plain))
    except (Exception, SystemExit) as exc:
        reply.update(ok=False, error_type=type(exc).__name__, error=str(exc))
    # Listed even when the tool caught the error, because its answer is then not the real one.
    reply["blocked"] = list(dict.fromkeys(_blocked))
    return reply


def main() -> None:
    # The tools may print or read input; keep the protocol on private copies of both streams.
    requests = os.fdopen(os.dup(0), "r", encoding="utf-8")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    sys.path[0] = str(Path.cwd())  # the repo root, not this file's own folder

    def reply(data: Dict[str, Any]) -> None:
        replies.write(json.dumps(data) + "\n")
        replies.flush()

    config = json.loads(requests.readline())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _install_guards()
    if config.get("clock"):
        _set_clock(config["clock"])

    tools: Dict[str, tuple] = {}
    problems: Dict[str, Optional[str]] = {}
    instances: Dict[type, Any] = {}
    for binding in config["bindings"]:
        name = binding["tool"]
        try:
            tools[name] = (_load(binding["target"], instances), binding["style"])
            problems[name] = None
        except (Exception, SystemExit) as exc:
            problems[name] = f"{type(exc).__name__}: {exc}"
    reply({"tools": problems})

    for line in requests:
        request = json.loads(line)
        fn, style = tools[request["tool"]]
        reply(_call(fn, style, request["tool"], request["arguments"], loop))


if __name__ == "__main__":
    main()
