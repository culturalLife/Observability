"""
app/services/autofix/verification/vibe_runner.py
------------------------------------------------
The one place the Mistral Vibe CLI is launched from.

Both agent roles go through run_vibe(): the test author (writes the reproduction test) and
the fixer (patches the target function). Each run:
  * holds a global lock (concurrent Vibe sessions fight over the session lease on Windows),
  * uses an isolated VIBE_HOME config.toml when provided (never reads personal ~/.vibe),
  * passes --model and --thinking when supplied by model routing,
  * streams the session's reasoning and tool calls to the caller,
  * reads final token usage from the session's meta.json,
  * is killed with its whole process tree when it exceeds the timeout.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.exceptions import MISTRAL_BUSY_MESSAGE
from .proc import IS_WINDOWS, ProcResult, run_process

log = logging.getLogger("mistral_obs.verification.vibe_runner")

_VIBE_SESSION_LOCK = threading.Lock()
_RATE_LIMIT_MARKERS = (
    "status 429",
    "status_code=429",
    "status=429",
    "http 429",
    "429 too many",
    "too many requests",
    "rate limit",
    "rate_limit",
    "ratelimit",
)

# Waits before starting Vibe again when it could not open its session (see _failed_to_start)
_STARTUP_RETRY_DELAYS_S = (1.0, 3.0)

EventCallback = Optional[Callable[[Dict[str, Any]], None]]


@dataclass
class VibeRun:
    returncode: int
    output: str
    timed_out: bool
    duration_s: float
    hit_turn_limit: bool
    rate_limited: bool = False
    model: Optional[str] = None
    thinking: Optional[str] = None
    vibe_home: Optional[str] = None
    tokens: Optional[Dict[str, Any]] = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.rate_limited


def detect_rate_limit_in_text(text: str) -> bool:
    """True when Vibe output or vibe.log text reports HTTP 429 or a rate limit."""
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


def _failed_to_start(res: ProcResult, log_text: str) -> bool:
    """
    True when Vibe exited because Windows refused it a file while it opened its session. This is
    usually a short lock (for example an antivirus scan) and happens before any model call, so
    starting again is safe and costs no tokens.
    """
    if res.returncode == 0 or res.timed_out:
        return False
    return "session open failed" in log_text.lower() and (
        "PermissionError" in log_text or "denies this account access" in res.output
    )


def resolve_vibe_log_path(env: Dict[str, str]) -> Path:
    """Path to Vibe's vibe.log for the given environment (VIBE_HOME or ~/.vibe)."""
    vibe_home = (env.get("VIBE_HOME") or os.environ.get("VIBE_HOME") or "").strip()
    base = Path(vibe_home) if vibe_home else Path(os.path.expanduser("~/.vibe"))
    return base / "logs" / "vibe.log"


def _read_log_since(log_path: Path, offset: int) -> str:
    try:
        if not log_path.exists():
            return ""
        size = log_path.stat().st_size
        start = offset if size >= offset else 0
        with log_path.open("rb") as fh:
            fh.seek(start)
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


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


def _resolve_mistral_endpoint() -> Tuple[str, str, str, str]:
    """Returns `(api_key, api_key_env_var, sdk_base_url, vibe_api_base)`."""
    from app.core.config import (
        MISTRAL_API_KEY,
        MISTRAL_BASE_URL,
        MISTRAL_SANDBOX_API_KEY,
        MISTRAL_SANDBOX_BASE_URL,
        MISTRAL_SERVERLESS_API_KEY,
        VIBE_API_BASE,
    )

    if MISTRAL_SANDBOX_API_KEY:
        clean_key = MISTRAL_SANDBOX_API_KEY.split("#")[0].strip()
        vibe_api_base = (MISTRAL_SANDBOX_BASE_URL or "https://api.mistral.ai/v1").strip().rstrip("/")
        sdk_base_url = vibe_api_base[:-3] if vibe_api_base.endswith("/v1") else vibe_api_base
        return clean_key, "MISTRAL_SANDBOX_API_KEY", sdk_base_url, vibe_api_base

    if MISTRAL_SERVERLESS_API_KEY:
        clean_key = MISTRAL_SERVERLESS_API_KEY.split("#")[0].strip()
        vibe_api_base = (VIBE_API_BASE or "https://api.mistral.ai/v1").strip().rstrip("/")
        sdk_base_url = vibe_api_base[:-3] if vibe_api_base.endswith("/v1") else vibe_api_base
        return clean_key, "MISTRAL_SERVERLESS_API_KEY", sdk_base_url, vibe_api_base

    clean_key = (MISTRAL_API_KEY or "").split("#")[0].strip()
    sdk_base_url = (MISTRAL_BASE_URL or "https://api.mistral.ai").strip().rstrip("/")
    if sdk_base_url.endswith("/v1"):
        sdk_base_url = sdk_base_url[:-3]
    vibe_api_base = f"{sdk_base_url}/v1"
    return clean_key, "MISTRAL_API_KEY", sdk_base_url, vibe_api_base


def _default_model_entries(active_model: str, model_id: Optional[str]) -> List[Dict[str, Any]]:
    """Minimal [[models]] entries written into an isolated VIBE_HOME/config.toml."""
    from app.services.autofix.model_routing.ladder import DEFAULT_ALIASES

    entries: List[Dict[str, Any]] = []
    seen_aliases: set[str] = set()

    def _add(alias: str, name: str, *, auto_compact: int = 400000) -> None:
        if not alias or alias in seen_aliases:
            return
        seen_aliases.add(alias)
        entries.append({
            "name": name,
            "alias": alias,
            "temperature": 1.0 if "mistral-5-" in name else 0.2,
            "auto_compact_threshold": auto_compact,
        })

    if active_model:
        _add(active_model, model_id or active_model)
    for mid, alias in DEFAULT_ALIASES.items():
        _add(alias, mid)
        _add(mid, mid)
    return entries


def write_vibe_config(
    vibe_home: Path,
    *,
    active_model: str,
    model_id: Optional[str],
    api_base: str,
    api_key_env_var: str,
) -> Path:
    """
    Writes an isolated `<vibe_home>/config.toml` so Vibe does not read personal ~/.vibe settings.
    """
    vibe_home.mkdir(parents=True, exist_ok=True)
    lines: List[str] = [
        f'active_model = "{active_model}"',
        "enable_update_checks = false",
        "enable_auto_update = false",
        "enable_telemetry = false",
        "disable_welcome_banner_animation = true",
        "",
        "[[providers]]",
        'name = "mistral"',
        f'api_base = "{api_base}"',
        f'api_key_env_var = "{api_key_env_var}"',
        'api_style = "mistral"',
        'backend = "mistral"',
        'reasoning_field_name = "reasoning_content"',
        'project_id = ""',
        'region = ""',
        "",
    ]
    for entry in _default_model_entries(active_model, model_id):
        lines.extend([
            "[[models]]",
            f'name = "{entry["name"]}"',
            'provider = "mistral"',
            f'alias = "{entry["alias"]}"',
            f'temperature = {entry["temperature"]}',
            "input_price = 0.0",
            "output_price = 0.0",
            'thinking = "off"',
            "supports_images = true",
            f'auto_compact_threshold = {entry["auto_compact_threshold"]}',
            "",
        ])
    cfg_path = vibe_home / "config.toml"
    cfg_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return cfg_path


def build_vibe_env(
    base_env: Dict[str, str],
    *,
    model: Optional[str] = None,
    vibe_home: Optional[Path] = None,
) -> Dict[str, str]:
    """
    Copy of base_env with the Mistral key, endpoint, model, and optional VIBE_HOME Vibe needs.

    The verification sandbox strips MISTRAL_API_KEY from its env; without it Vibe falls back
    to whatever key is in ~/.vibe or the OS keyring, which may be stale.
    """
    from app.core.config import VIBE_MODEL

    env = dict(base_env)
    clean_key, _key_env, sdk_base_url, vibe_api_base = _resolve_mistral_endpoint()
    for name in (
        "MISTRAL_API_KEY",
        "MISTRAL_SANDBOX_API_KEY",
        "MISTRAL_SERVERLESS_API_KEY",
        "VIBE_MISTRAL_API_KEY",
        "VIBE_API_KEY",
    ):
        env[name] = clean_key

    env["MISTRAL_BASE_URL"] = sdk_base_url
    env["SERVER_URL"] = sdk_base_url
    env["VIBE_API_BASE"] = vibe_api_base
    env["VIBE_BASE_URL"] = vibe_api_base
    selected_model = model or VIBE_MODEL or "mistral-large-latest"
    env["VIBE_MODEL"] = selected_model
    env["VIBE_ACTIVE_MODEL"] = selected_model
    if vibe_home is not None:
        env["VIBE_HOME"] = str(vibe_home)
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
    model: Optional[str] = None,
    model_id: Optional[str] = None,
    thinking: Optional[str] = None,
    vibe_home: Optional[Path] = None,
) -> VibeRun:
    """
    Runs one non-interactive Vibe session in `workdir` and returns its transcript and usage.

    `label` names the role in logs and streamed events ("test author", "fixer").
    """
    from app.core.config import AUTOFIX_VIBE_MAX_TURNS, AUTOFIX_VIBE_TIMEOUT_S, VIBE_MODEL
    from app.services.autofix.vibe_session_tailer import _tail_vibe_session_events, read_session_usage

    vibe = find_vibe_command()
    if not vibe:
        return VibeRun(-1, "Mistral Vibe CLI (`vibe`) was not found on PATH.", False, 0.0, False)

    selected_model = model or VIBE_MODEL or "mistral-large-latest"
    cmd = [
        *vibe,
        "-p", prompt,
        "--workdir", str(workdir),
        "--trust",
        "--auto-approve",
        "--max-turns", str(max_turns or AUTOFIX_VIBE_MAX_TURNS),
        "--output", "text",
    ]
    if model:
        cmd.extend(["--model", model])
    if thinking:
        cmd.extend(["--thinking", thinking])

    timeout = timeout_s or AUTOFIX_VIBE_TIMEOUT_S
    _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] waiting for the Vibe session slot…"})
    with _VIBE_SESSION_LOCK:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe started in {workdir.name}"})
        vibe_env = build_vibe_env(env, model=selected_model, vibe_home=vibe_home)
        if vibe_home is not None:
            _clean_key, key_env, _sdk_base, vibe_api_base = _resolve_mistral_endpoint()
            write_vibe_config(
                vibe_home,
                active_model=selected_model,
                model_id=model_id,
                api_base=vibe_api_base,
                api_key_env_var=key_env,
            )
        log_path = resolve_vibe_log_path(vibe_env)
        try:
            log_offset = log_path.stat().st_size if log_path.exists() else 0
        except OSError:
            log_offset = 0
        resolved_home = Path(vibe_env["VIBE_HOME"]) if vibe_env.get("VIBE_HOME") else None
        started = time.time()
        stop = threading.Event()
        tailer = threading.Thread(
            target=_tail_vibe_session_events,
            args=(started, stop, event_callback, resolved_home),
            daemon=True,
        )
        tailer.start()
        try:
            for delay_s in (*_STARTUP_RETRY_DELAYS_S, None):
                res: ProcResult = run_process(cmd, cwd=workdir, env=vibe_env, timeout_s=timeout)
                if delay_s is None or not _failed_to_start(res, _read_log_since(log_path, log_offset)):
                    break
                log.warning("[vibe_runner] %s: Vibe could not open its session; retrying in %ss", label, delay_s)
                _emit(event_callback, {"type": "log", "kind": "agent",
                                       "message": f"[{label}] Vibe could not open its session; starting it again."})
                time.sleep(delay_s)
                try:
                    log_offset = log_path.stat().st_size
                except OSError:
                    log_offset = 0
        finally:
            time.sleep(0.3)
            stop.set()

    lowered = res.output.lower()
    hit_limit = "<vibe_stop_event>" in lowered or "turn limit" in lowered
    log_tail = _read_log_since(log_path, log_offset) if (res.timed_out or res.returncode != 0) else ""
    rate_limited = bool(
        (res.timed_out or res.returncode != 0)
        and (detect_rate_limit_in_text(log_tail) or detect_rate_limit_in_text(res.output))
    )
    usage = read_session_usage(resolved_home, started)
    tokens: Optional[Dict[str, Any]] = None
    if any(k in usage for k in ("input_tokens", "output_tokens", "total_tokens")):
        tokens = {
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "cached_input_tokens": int(usage.get("cached_input_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }

    if rate_limited:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] {MISTRAL_BUSY_MESSAGE}"})
    elif res.timed_out:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe timed out after {timeout}s and was stopped."})
    elif res.returncode != 0:
        _emit(event_callback, {"type": "log", "kind": "agent", "message": f"[{label}] Vibe exited with code {res.returncode}."})
    log.info(
        "[vibe_runner] %s finished in %.1fs (model=%s, thinking=%s, rc=%s, timeout=%s, turn_limit=%s, rate_limited=%s)",
        label, res.duration_s, selected_model, thinking, res.returncode, res.timed_out, hit_limit, rate_limited,
    )
    return VibeRun(
        res.returncode,
        res.output,
        res.timed_out,
        res.duration_s,
        hit_limit,
        rate_limited=rate_limited,
        model=selected_model,
        thinking=thinking,
        vibe_home=str(resolved_home) if resolved_home is not None else None,
        tokens=tokens,
    )
