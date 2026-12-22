"""
app/services/autofix/verification/vibe_runner.py
------------------------------------------------
The one place the Mistral Vibe CLI is launched from.

Both agent roles go through run_vibe(): the test author (writes the reproduction test) and
the fixer (patches the target function). Each run:
  * holds a global lock (concurrent Vibe sessions fight over the session lease on Windows),
  * gets the Mistral key, endpoint and model through the environment,
  * streams the session's reasoning and tool calls to the caller,
  * is killed with its whole process tree when it exceeds the timeout.
"""

from __future__ import annotations

import logging
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .proc import IS_WINDOWS, ProcResult, run_process

log = logging.getLogger("mistral_obs.verification.vibe_runner")

_VIBE_SESSION_LOCK = threading.Lock()

EventCallback = Optional[Callable[[Dict[str, Any]], None]]


@dataclass
class VibeRun:
    returncode: int
    output: str
    timed_out: bool
    duration_s: float
    hit_turn_limit: bool

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def find_vibe_command() -> Optional[List[str]]:
    """The command prefix that starts Vibe, or None when it is not installed."""
    from app.core.config import AUTOFIX_VIBE_BIN

    if AUTOFIX_VIBE_BIN:
        if AUTOFIX_VIBE_BIN.endswith(".py"):
            return [sys.executable, AUTOFIX_VIBE_BIN]
        return [AUTOFIX_VIBE_BIN]
    found = shutil.which("vibe")
    if not found and IS_WINDOWS:
        found = shutil.which("vibe.cmd") or shutil.which("vibe.exe")
    return [found] if found else None


def build_vibe_env(base_env: Dict[str, str]) -> Dict[str, str]:
    """
    Copy of base_env with the Mistral key, endpoint and model Vibe needs.

    The verification sandbox strips MISTRAL_API_KEY from its env; without it Vibe falls back
    to whatever key is in ~/.vibe or the OS keyring, which may be stale.
    """
    from app.core.config import (
        MISTRAL_API_KEY,
        MISTRAL_BASE_URL,
        MISTRAL_SERVERLESS_API_KEY,
        VIBE_API_BASE,
        VIBE_MODEL,
    )

    env = dict(base_env)
    clean_key = (MISTRAL_SERVERLESS_API_KEY or MISTRAL_API_KEY or "").split("#")[0].strip()
    for name in ("MISTRAL_API_KEY", "MISTRAL_SERVERLESS_API_KEY", "VIBE_MISTRAL_API_KEY", "VIBE_API_KEY"):
        env[name] = clean_key

    if MISTRAL_SERVERLESS_API_KEY:
        vibe_api_base = (VIBE_API_BASE or "https://api.mistral.ai/v1").strip().rstrip("/")
        sdk_base_url = vibe_api_base[:-3] if vibe_api_base.endswith("/v1") else vibe_api_base
    else:
        sdk_base_url = (MISTRAL_BASE_URL or "https://api.mistral.ai").strip().rstrip("/")
        if sdk_base_url.endswith("/v1"):
            sdk_base_url = sdk_base_url[:-3]
        vibe_api_base = f"{sdk_base_url}/v1"

    env["MISTRAL_BASE_URL"] = sdk_base_url
    env["SERVER_URL"] = sdk_base_url
    env["VIBE_API_BASE"] = vibe_api_base
    env["VIBE_BASE_URL"] = vibe_api_base
    model = VIBE_MODEL or "mistral-large-latest"
    env["VIBE_MODEL"] = model
    env["VIBE_ACTIVE_MODEL"] = model
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _emit(callback: EventCallback, event: Dict[str, Any]) -> None:
    if callback:
        try:
            callback(event)
        except Exception:
            pass


def run_vibe(
    prompt: str,
    workdir: Path,
    env: Dict[str, str],
    *,
    label: str,
    event_callback: EventCallback = None,
    timeout_s: Optional[int] = None,
    max_turns: Optional[int] = None,
) -> VibeRun:
    """
    Runs one non-interactive Vibe session in `workdir` and returns its transcript.

    `label` names the role in logs and streamed events ("test author", "fixer").
    """
    from app.core.config import AUTOFIX_VIBE_MAX_TURNS, AUTOFIX_VIBE_TIMEOUT_S
    from app.services.autofix.vibe_session_tailer import _tail_vibe_session_events

    vibe = find_vibe_command()
    if not vibe:
        return VibeRun(-1, "Mistral Vibe CLI (`vibe`) was not found on PATH.", False, 0.0, False)

    cmd = [
        *vibe,
        "-p", prompt,
        "--workdir", str(workdir),
        "--trust",
        "--auto-approve",
        "--max-turns", str(max_turns or AUTOFIX_VIBE_MAX_TURNS),
        "--output", "text",
    ]
    timeout = timeout_s or AUTOFIX_VIBE_TIMEOUT_S
    _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] waiting for the Vibe session slot…"})
    with _VIBE_SESSION_LOCK:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe started in {workdir.name}"})
        started = time.time()
        stop = threading.Event()
        tailer = threading.Thread(
            target=_tail_vibe_session_events, args=(started, stop, event_callback), daemon=True,
        )
        tailer.start()
        try:
            res: ProcResult = run_process(cmd, cwd=workdir, env=build_vibe_env(env), timeout_s=timeout)
        finally:
            time.sleep(0.3)
            stop.set()

    lowered = res.output.lower()
    hit_limit = "<vibe_stop_event>" in lowered or "turn limit" in lowered
    if res.timed_out:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe timed out after {timeout}s and was stopped."})
    elif res.returncode != 0:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe exited with code {res.returncode}."})
    log.info("[vibe_runner] %s finished in %.1fs (rc=%s, timeout=%s, turn_limit=%s)",
             label, res.duration_s, res.returncode, res.timed_out, hit_limit)
    return VibeRun(res.returncode, res.output, res.timed_out, res.duration_s, hit_limit)
