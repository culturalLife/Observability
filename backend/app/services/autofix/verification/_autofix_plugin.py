"""
Auto-Fix pytest plugin (copied into the verification sandbox and loaded with
`-p autofix_pytest_plugin`). Standard library + pytest only: it runs inside the target
repo's interpreter, not the backend's.

It provides:
  1. Outbound network block (loopback allowed) so tests can't call live LLMs or APIs.
  2. A call counter on the target function, per test, so calibration can reject tests
     that never exercise the code being fixed.
  3. A structured results file (AUTOFIX_RESULTS_FILE): each test's markers, outcome,
     phase, exception type/message and traceback frames. Calibration compares these
     with the exception recorded in the production trace.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import socket
from pathlib import Path
from typing import Any, Dict, List

import pytest
from autofix_import import import_target  # _autofix_import.py, copied next to this file

_ORIGINAL_CONNECT = socket.socket.connect
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}

_STATE: Dict[str, Any] = {
    "target_module": os.getenv("AUTOFIX_TARGET_MODULE", ""),
    "target_function": os.getenv("AUTOFIX_TARGET_FUNCTION", ""),
    "spy_installed": False,
    "spy_error": None,
    "current": None,
    "tests": {},
}


class AutofixNetworkBlocked(RuntimeError):
    """Its own type, so a blocked call can never pass for a production RuntimeError."""


def _guarded_connect(self, address):
    host = address[0] if isinstance(address, tuple) and address else address
    host_str = str(host).lower()
    if host_str not in _ALLOWED_HOSTS and not host_str.startswith("127."):
        raise AutofixNetworkBlocked(
            f"[autofix] Outbound network blocked during verification: {address!r}. "
            "Mock the client (see the recorded_llm fixture)."
        )
    return _ORIGINAL_CONNECT(self, address)


def _record(nodeid: str) -> Dict[str, Any]:
    return _STATE["tests"].setdefault(nodeid, {
        "nodeid": nodeid,
        "markers": [],
        "outcome": None,
        "when": None,
        "exc_type": None,
        "exc_qualname": None,
        "exc_message": None,
        "frames": [],
        "longrepr": None,
        "target_calls": 0,
        "duration_s": 0.0,
    })


def _install_spy() -> None:
    mod_name, fn_path = _STATE["target_module"], _STATE["target_function"]
    if not mod_name or not fn_path:
        return
    try:
        owner: Any = import_target(mod_name)
        parts = fn_path.split(".")
        for part in parts[:-1]:
            owner = getattr(owner, part)
        name = parts[-1]
        original = inspect.getattr_static(owner, name) if inspect.isclass(owner) else getattr(owner, name)
    except Exception as exc:  # the test will report the import problem itself
        _STATE["spy_error"] = f"{type(exc).__name__}: {exc}"
        return

    is_static = isinstance(original, staticmethod)
    is_class = isinstance(original, classmethod)
    func = original.__func__ if (is_static or is_class) else original

    def _count():
        current = _STATE.get("current")
        if current:
            _record(current)["target_calls"] += 1

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def spy(*args, **kwargs):
            _count()
            return await func(*args, **kwargs)
    else:
        @functools.wraps(func)
        def spy(*args, **kwargs):
            _count()
            return func(*args, **kwargs)

    wrapped: Any = staticmethod(spy) if is_static else classmethod(spy) if is_class else spy
    setattr(owner, name, wrapped)
    _STATE["spy_installed"] = True


def pytest_configure(config):
    if os.getenv("AUTOFIX_BLOCK_NETWORK", "1") == "1":
        socket.socket.connect = _guarded_connect
    for line in (
        "autofix_repro: reproduces a production failure; must fail before the fix and pass after",
        "autofix_context: guards existing behaviour; must pass before and after the fix",
    ):
        config.addinivalue_line("markers", line)
    _install_spy()


def pytest_unconfigure(config):
    socket.socket.connect = _ORIGINAL_CONNECT


def pytest_collection_modifyitems(session, config, items):
    for item in items:
        _record(item.nodeid)["markers"] = sorted({m.name for m in item.iter_markers()})


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    _STATE["current"] = item.nodeid
    try:
        yield
    finally:
        _STATE["current"] = None


def _frames(excinfo) -> List[Dict[str, Any]]:
    frames = []
    try:
        for entry in excinfo.traceback:
            frames.append({"file": str(entry.path).replace("\\", "/"), "line": entry.lineno + 1, "function": entry.name})
    except Exception:
        pass
    return frames[-30:]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    rec = _record(item.nodeid)
    rec["duration_s"] = round(rec["duration_s"] + float(getattr(report, "duration", 0.0) or 0.0), 4)
    if report.when == "call" or report.failed or report.skipped:
        if report.passed and report.when == "call" and rec["outcome"] is None:
            rec["outcome"], rec["when"] = "passed", "call"
        elif report.skipped and rec["outcome"] is None:
            rec["outcome"], rec["when"] = "skipped", report.when
        elif report.failed and rec["outcome"] in (None, "passed"):
            rec["outcome"] = "failed" if report.when == "call" else "error"
            rec["when"] = report.when
            excinfo = call.excinfo
            if excinfo is not None:
                etype = excinfo.type
                rec["exc_type"] = getattr(etype, "__name__", str(etype))
                rec["exc_qualname"] = f"{getattr(etype, '__module__', '')}.{getattr(etype, '__qualname__', rec['exc_type'])}"
                try:
                    rec["exc_message"] = str(excinfo.value)[:2000]
                except Exception:
                    rec["exc_message"] = None
                rec["frames"] = _frames(excinfo)
            try:
                rec["longrepr"] = str(report.longrepr)[-4000:]
            except Exception:
                rec["longrepr"] = None


def pytest_sessionfinish(session, exitstatus):
    path = os.getenv("AUTOFIX_RESULTS_FILE") or str(Path.cwd() / "_autofix_results.json")
    data = {
        "exitstatus": int(exitstatus),
        "spy_installed": _STATE["spy_installed"],
        "spy_error": _STATE["spy_error"],
        "tests": list(_STATE["tests"].values()),
    }
    try:
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass
