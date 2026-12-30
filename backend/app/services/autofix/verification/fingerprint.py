"""
app/services/autofix/verification/fingerprint.py
------------------------------------------------
Decides whether a reproduction test fails *for the same reason* as the production trace.

A test that fails on an ImportError, a typo or a fixture problem is red but proves
nothing. Calibration only accepts a reproduction test whose failure matches the
expected fingerprint:

  crash    the trace recorded an exception: the test must raise the same exception type
           (by class name) out of the target function. If a fake in the test raises it, its
           message must match the trace's too.
  logic    no exception was recorded (wrong output, wrong state): the test must fail on an
           assertion written in the test body, after calling the target function.
  latency  a latency defect: same rule as logic (performance-contract assertions).
"""

from __future__ import annotations

import difflib
import re
from typing import Any, Dict, Optional, Tuple

_ASSERTION_TYPES = {"AssertionError", "Failed"}  # pytest.fail raises _pytest.outcomes.Failed
_SETUP_TYPES = {
    "ImportError", "ModuleNotFoundError", "SyntaxError", "IndentationError", "NameError",
    "FixtureLookupError", "AttributeError",
}
_LATENCY_HINTS = ("LATENCY", "SLOW", "STALL", "TIMEOUT", "WATERFALL", "STRAGGLER", "RETRY_STORM",
                  "THRASH", "BLOAT", "TTFT", "DRAG", "UNCACHED", "FANOUT", "OVERSIZING", "PAYLOAD")


def _short_type(name: str) -> str:
    return (name or "").rsplit(".", 1)[-1].strip()


def _normalise(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"\d+", "#", text)
    text = re.sub(r"['\"`]", "", text)
    return " ".join(text.split())


def defect_kind(bundle: Dict[str, Any], anomaly_category: str = "") -> str:
    """'crash' when the trace recorded an exception, 'latency' for latency defects, else 'logic'."""
    exc = (bundle or {}).get("exception") or {}
    if exc.get("type") or exc.get("stacktrace"):
        return "crash"
    latency_type = ((bundle or {}).get("timing") or {}).get("latency_type") or ""
    category = f"{anomaly_category or ''} {latency_type}".upper()
    if latency_type or any(h in category for h in _LATENCY_HINTS):
        return "latency"
    return "logic"


def expected_fingerprint(
    bundle: Dict[str, Any],
    anomaly_category: str,
    target_file: str,
    function_name: str,
) -> Dict[str, Any]:
    """What a valid reproduction failure must look like for this defect."""
    exc = (bundle or {}).get("exception") or {}
    kind = defect_kind(bundle, anomaly_category)
    return {
        "kind": kind,
        "exc_type": _short_type(exc.get("type", "")) if kind == "crash" else None,
        "exc_message": exc.get("message") if kind == "crash" else None,
        "function": (function_name or "").rsplit(".", 1)[-1],
        "file": (target_file or "").replace("\\", "/"),
        "latency_type": ((bundle or {}).get("timing") or {}).get("latency_type"),
    }


def _frame_in_target(frames: list, expected: Dict[str, Any]) -> bool:
    fn = expected.get("function") or ""
    target = expected.get("file") or ""
    tail = target.rsplit("/", 1)[-1]
    for fr in frames or []:
        file = str(fr.get("file") or "").replace("\\", "/")
        if fn and fr.get("function") == fn and (not tail or file.endswith(tail)):
            return True
    return False


def _messages_match(actual: str, expected: str) -> bool:
    a, e = _normalise(actual), _normalise(expected)
    if not a or not e:
        return False
    short, long_ = sorted((a, e), key=len)
    return a == e or (len(short) >= 20 and long_.startswith(short)) or difflib.SequenceMatcher(None, a, e).ratio() >= 0.8


def _path(frame: Dict[str, Any]) -> str:
    return str(frame.get("file") or "").replace("\\", "/")


def _is_test_body(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py")


def _is_test_side(path: str) -> bool:
    """A test, a conftest fake or the Auto-Fix harness: code the fixer is not asked to change."""
    return _is_test_body(path) or path.endswith("/conftest.py") or "/_autofix_support/" in path


def _raise_site(frames: list) -> Optional[Dict[str, Any]]:
    """The innermost frame of the exception, ignoring pytest's own frames."""
    for fr in reversed(frames or []):
        if "/_pytest/" not in _path(fr) and "/pluggy/" not in _path(fr):
            return fr
    return None


def match_failure(test: Dict[str, Any], expected: Dict[str, Any]) -> Tuple[bool, str]:
    """
    (matches, reason) for one failing test record from the Auto-Fix pytest plugin.
    A test that passed, errored during setup or never called the target never matches.
    """
    outcome, when = test.get("outcome"), test.get("when")
    if outcome == "passed":
        return False, "The test passed on the unpatched code, so it does not reproduce the defect."
    if outcome == "skipped":
        return False, "The test was skipped."
    if when != "call":
        return False, f"The test errored during {when or 'collection'} ({test.get('exc_type')}: {test.get('exc_message')}), not while calling the code."
    frames = test.get("frames") or []
    # A traceback through the target proves the call even when the call counter missed it.
    if not test.get("target_calls") and not _frame_in_target(frames, expected):
        return False, ("The test never called the target function "
                       f"`{expected.get('function')}`; call it through its module so the fix is exercised.")

    exc_type = _short_type(test.get("exc_type") or "")
    kind = expected.get("kind")
    if kind == "crash":
        want = expected.get("exc_type") or ""
        if exc_type in _ASSERTION_TYPES and want not in _ASSERTION_TYPES:
            return False, (f"The test failed on an assertion, but the trace crashed with {want}. "
                           "Let the original exception propagate (or use pytest.raises only in context tests).")
        if want and exc_type != want:
            return False, f"Expected the trace's {want}, but the test failed with {exc_type}: {test.get('exc_message')}"
        if not _frame_in_target(frames, expected):
            return False, (f"{exc_type} was raised, but not out of `{expected.get('function')}`; "
                           "call the target so the exception comes from it.")
        site = _raise_site(frames)
        if site and _is_test_side(_path(site)) and not _messages_match(
                test.get("exc_message") or "", expected.get("exc_message") or ""):
            return False, (f"{exc_type} was raised by a fake in the test with a different message than the trace "
                           f"({expected.get('exc_message')!r}). Let the target raise it, or make the fake raise the trace's message.")
        return True, f"Reproduced: {exc_type} raised inside the target function."

    # logic / latency: an assertion written in the test body, not one raised by a fake or production code.
    if exc_type in _ASSERTION_TYPES:
        site = _raise_site(frames)
        if site and not _is_test_body(_path(site)):
            return False, (f"The assertion was raised in {_path(site).rsplit('/', 1)[-1]}, not by the test itself. "
                           f"Call `{expected.get('function')}` and assert on its wrong result or behaviour in the test body.")
        return True, f"Reproduced: assertion failed ({kind})."
    if exc_type in _SETUP_TYPES:
        return False, f"The test failed with {exc_type}: {test.get('exc_message')}; fix the test, not the code."
    return False, (f"The test crashed with {exc_type} instead of failing an assertion; for a {kind} defect "
                   "assert on the wrong result or behaviour.")


def failure_line(test: Optional[Dict[str, Any]]) -> str:
    """One-line description of a test result, for feedback and UI."""
    if not test:
        return "not run"
    if test.get("outcome") == "passed":
        return "passed"
    return f"{test.get('outcome')} ({test.get('exc_type')}: {(test.get('exc_message') or '')[:200]})"
