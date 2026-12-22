"""
app/services/autofix/verification/proc.py
-----------------------------------------
Subprocess helpers shared by the verification engine.

  run_process()      — runs a command with a hard timeout and kills the whole process tree
                       on timeout (Vibe and pytest spawn children; killing only the parent
                       leaves them running against the sandbox).
  python_command()   — the interpreter to run the target repo's code with.
  pytest_command()   — how to run pytest for the target repo.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

log = logging.getLogger("mistral_obs.verification.proc")

IS_WINDOWS = platform.system() == "Windows"


@dataclass
class ProcResult:
    returncode: int
    output: str
    timed_out: bool
    duration_s: float


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception as exc:  # the process may already be gone
        log.debug("[proc] kill tree for %s: %s", proc.pid, exc)
    try:
        proc.kill()
    except Exception:
        pass


def run_process(
    cmd: Sequence[str],
    cwd: Path | str,
    env: Optional[Dict[str, str]] = None,
    timeout_s: float = 120,
) -> ProcResult:
    """Runs `cmd`, merging stderr into stdout. On timeout the process tree is killed."""
    start = time.time()
    kwargs: Dict[str, object] = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,  # type: ignore[arg-type]
        )
    except (OSError, ValueError) as exc:
        return ProcResult(returncode=-1, output=f"Could not start {cmd[0]!r}: {exc}", timed_out=False,
                          duration_s=round(time.time() - start, 2))
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return ProcResult(proc.returncode, out or "", False, round(time.time() - start, 2))
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, _ = proc.communicate(timeout=10)
        except Exception:
            out = ""
        return ProcResult(-9, (out or "") + f"\n[autofix] Killed after {timeout_s}s timeout.", True,
                          round(time.time() - start, 2))


# ── Interpreter resolution ────────────────────────────────────────────────────

def _venv_python(root: Path) -> Optional[Path]:
    candidate = root / ".venv" / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")
    return candidate if candidate.exists() else None


def _has_module(python: Sequence[str], module: str, cwd: Path, env: Optional[Dict[str, str]]) -> bool:
    res = run_process([*python, "-c", f"import {module}"], cwd=cwd, env=env, timeout_s=60)
    return res.returncode == 0


def python_command(sandbox_dir: Path, env: Optional[Dict[str, str]] = None) -> List[str]:
    """
    Interpreter for the target repo, in order: AUTOFIX_TARGET_PYTHON, the repo's .venv
    (linked into the sandbox), then the backend's own interpreter.
    """
    from app.core.config import AUTOFIX_TARGET_PYTHON

    if AUTOFIX_TARGET_PYTHON:
        return [AUTOFIX_TARGET_PYTHON]
    venv = _venv_python(sandbox_dir)
    if venv:
        return [str(venv)]
    log.info("[proc] %s has no .venv; running its code with the backend interpreter.", sandbox_dir)
    return [sys.executable]


def _interpreter_info(python: Sequence[str], cwd: Path, env: Optional[Dict[str, str]]) -> tuple[str, str]:
    """(sys.executable, 'major.minor') of an interpreter command, or ('', '') when it fails."""
    res = run_process(
        [*python, "-c", "import sys;print(sys.executable);print('%d.%d' % sys.version_info[:2])"],
        cwd=cwd, env=env, timeout_s=60,
    )
    lines = [ln.strip() for ln in res.output.splitlines() if ln.strip()]
    if res.returncode != 0 or len(lines) < 2:
        return "", ""
    return lines[-2], lines[-1]


def _pytest_overlay(executable: str, version: str) -> Optional[Path]:
    """
    A folder holding only pytest (and its pure-Python dependencies) for one Python version.

    Put on PYTHONPATH, it lets the target repo's own interpreter run pytest without
    installing anything into the repo's virtualenv (the sandbox links that virtualenv,
    so installing there would change the real one).
    """
    from app.core.config import AUTOFIX_RUNS_DIR

    overlay = Path(AUTOFIX_RUNS_DIR).parent / "autofix_tools" / f"pytest-py{version}"
    if (overlay / "pytest").exists() and (overlay / "_pytest").exists():
        return overlay
    overlay.mkdir(parents=True, exist_ok=True)
    uv = shutil.which("uv")
    attempts: List[List[str]] = []
    if uv:
        attempts.append([uv, "pip", "install", "--quiet", "--python", executable, "--target", str(overlay), "pytest>=8"])
    attempts.append([executable, "-m", "pip", "install", "--quiet", "--target", str(overlay), "pytest>=8"])
    for cmd in attempts:
        res = run_process(cmd, cwd=overlay, timeout_s=300)
        if res.returncode == 0 and (overlay / "pytest").exists():
            log.info("[proc] Installed pytest overlay for Python %s at %s", version, overlay)
            return overlay
        log.warning("[proc] pytest overlay install failed (%s): %s", cmd[0], res.output[-400:])
    return None


def pytest_invocation(sandbox_dir: Path, env: Dict[str, str]) -> tuple[List[str], Dict[str, str]]:
    """
    (command, env) to run pytest for the target repo.

    Uses the repo's interpreter. When it has no pytest, a pytest overlay folder is put on
    PYTHONPATH (after the sandbox's own paths), so the repo needs no setup before its
    first Auto-Fix. Falls back to the backend's interpreter when nothing else works.
    """
    python = python_command(sandbox_dir, env)
    run_env = dict(env)
    if _has_module(python, "pytest", sandbox_dir, run_env):
        return [*python, "-m", "pytest"], run_env
    executable, version = _interpreter_info(python, sandbox_dir, run_env)
    overlay = _pytest_overlay(executable, version) if executable else None
    if overlay is not None:
        paths = [p for p in run_env.get("PYTHONPATH", "").split(os.pathsep) if p]
        run_env["PYTHONPATH"] = os.pathsep.join([*paths, str(overlay)])
        if _has_module(python, "pytest", sandbox_dir, run_env):
            return [*python, "-m", "pytest"], run_env
    log.warning("[proc] Could not give the target interpreter pytest; using the backend interpreter.")
    return [sys.executable, "-m", "pytest"], dict(env)
