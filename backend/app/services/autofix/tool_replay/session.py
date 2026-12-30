"""
app/services/autofix/tool_replay/session.py
-------------------------------------------
Runs an agent's real tools in a sandbox copy of the target repo.

  ToolSandbox   the copy, shared by many runs. It holds no API keys.
  ToolSession   one agent run: its own process, so every run starts with new tool state.

The process gets a short list of environment variables instead of the backend's own, so a key
that the backend knows cannot reach the tools under any name.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.core.config import AUTOFIX_TOOL_TIMEOUT_S
from app.services.autofix.verification.proc import IS_WINDOWS, _kill_tree, python_command
from app.services.autofix.verification.sandbox import cleanup_verification_sandbox, create_verification_sandbox

log = logging.getLogger("mistral_obs.services.tool_replay.session")

_SUPPORT_DIR = "_autofix_tools"
_START_TIMEOUT_S = 90  # the first import of a large package can be slow
_SUPPORT_FILES = {
    "tool_runner.py": Path(__file__).parent / "_tool_runner.py",
    "autofix_import.py": Path(__file__).parents[1] / "verification" / "_autofix_import.py",
}
# Needed to start Python; nothing here is a secret
_ENV_KEPT = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "TZ", "LD_LIBRARY_PATH",
)
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|PWD|CREDENTIAL|DSN|(^|_)PAT($|_)|(^|_)AUTH($|_)", re.IGNORECASE)
_URL_LOGIN = re.compile(r"://[^/\s:@]*:[^/\s@]+@")


@dataclass(frozen=True)
class ToolBinding:
    tool: str
    target: str  # "package.module:function" or "package.module:Class.method"
    style: str = "kwargs"  # "kwargs": fn(**arguments); "name_and_args": fn(tool, arguments)


@dataclass
class ToolResult:
    ok: bool
    value: Any = None
    error_type: Optional[str] = None
    error: Optional[str] = None
    blocked: List[str] = field(default_factory=list)  # what the guards stopped during this call


class ToolRunnerError(RuntimeError):
    """The tool runner did not start, stopped, or did not answer in time. Not a tool's own error."""


def remove_secrets(sandbox_dir: Path) -> None:
    """Empties every secret-looking value in the .env files of the copy, in any folder."""
    for folder, subfolders, files in os.walk(sandbox_dir):
        subfolders[:] = [s for s in subfolders if s != ".venv"]
        for name in files:
            if not (name == ".env" or name.startswith(".env.") or name.endswith(".env")):
                continue
            path = Path(folder) / name
            kept: List[str] = []
            open_quote = ""  # inside a secret that spans several lines, e.g. a private key
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if open_quote:
                    open_quote = "" if open_quote in line else open_quote
                    continue
                key, equals, value = line.partition("=")
                if equals and (_SECRET_NAME.search(key) or _URL_LOGIN.search(value)):
                    value = value.strip()
                    if value[:1] in ("'", '"') and value[0] not in value[1:]:
                        open_quote = value[0]
                    line = f"{key}="
                kept.append(line)
            path.write_text("\n".join(kept) + "\n", encoding="utf-8")


class ToolSandbox:
    """`with ToolSandbox(repo) as box:` copies the repo and removes the copy afterwards."""

    def __init__(self, repo_path: Path | str):
        self._repo = Path(repo_path)
        self.root: Path = Path()
        self._command: List[str] = []
        self._env: Dict[str, str] = {}

    def __enter__(self) -> "ToolSandbox":
        self.root, base_env = create_verification_sandbox(self._repo, f"tools_{uuid.uuid4().hex[:8]}")
        try:
            remove_secrets(self.root)
            support = self.root / _SUPPORT_DIR
            home = support / "home"
            home.mkdir(parents=True)
            for name, source in _SUPPORT_FILES.items():
                (support / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            self._env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEPT}
            self._env.update({
                # Only the sandbox's own folders, not the backend's
                "PYTHONPATH": os.pathsep.join(
                    p for p in base_env["PYTHONPATH"].split(os.pathsep) if p and Path(p).is_relative_to(self.root)
                ),
                "PYTHONDONTWRITEBYTECODE": "1",
                **{k: str(home) for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR")},
            })
            self._command = [*python_command(self.root, self._env), str(support / "tool_runner.py")]
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc: object) -> None:
        cleanup_verification_sandbox(self.root)

    def session(self, bindings: Sequence[ToolBinding], clock: Optional[str] = None) -> "ToolSession":
        """A new run. `clock` (ISO time) is the time the tools see, e.g. when the trace was recorded."""
        return ToolSession(self._command, self.root, self._env, bindings, clock)


class ToolSession:
    """`with box.session(bindings) as tools: tools.call("get_order", {...})`"""

    def __init__(self, command: List[str], root: Path, env: Dict[str, str],
                 bindings: Sequence[ToolBinding], clock: Optional[str]):
        self._command, self._root, self._env = command, root, env
        self._bindings, self._clock = list(bindings), clock
        self._log_path = root / _SUPPORT_DIR / f"run_{uuid.uuid4().hex[:8]}.log"
        self._lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        # Tool name -> why its code could not be loaded
        self.load_errors: Dict[str, str] = {}

    def __enter__(self) -> "ToolSession":
        with open(self._log_path, "wb") as log_file:
            self._proc = subprocess.Popen(
                self._command, cwd=str(self._root), env=self._env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_file,
                text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if IS_WINDOWS else 0,
                start_new_session=not IS_WINDOWS,
            )
        threading.Thread(target=self._read, args=(self._proc,), daemon=True).start()
        try:
            reply = self._ask({
                "bindings": [vars(b) for b in self._bindings],
                "clock": self._clock,
            }, _START_TIMEOUT_S)
        except BaseException:
            self.close()
            raise
        self.load_errors = {tool: why for tool, why in reply["tools"].items() if why}
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout or ():
            self._lines.put(line)
        self._lines.put(None)

    def _ask(self, request: Dict[str, Any], timeout_s: float) -> Dict[str, Any]:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ToolRunnerError("The tool runner is not running.")
        try:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            line = self._lines.get(timeout=timeout_s)
        except queue.Empty:
            self.close()  # a late answer must not be read as the answer to the next call
            raise ToolRunnerError(f"No answer from the tool within {timeout_s:g} s.") from None
        except (OSError, ValueError):
            line = None
        if line is None:
            self.close()
            raise ToolRunnerError(f"The tool runner stopped. {self._log_tail()}".strip())
        return json.loads(line)

    def _log_tail(self) -> str:
        try:
            return self._log_path.read_text(encoding="utf-8", errors="replace").strip()[-600:]
        except OSError:
            return ""

    def call(self, tool: str, arguments: Dict[str, Any]) -> ToolResult:
        """Runs one tool. A tool that raises gives ok=False; ToolRunnerError means the runner failed."""
        if tool in self.load_errors or tool not in {b.tool for b in self._bindings}:
            raise ToolRunnerError(self.load_errors.get(tool) or f"No code is bound to the tool '{tool}'.")
        with self._lock:  # the agent may ask for two tools at the same time
            return ToolResult(**self._ask({"tool": tool, "arguments": arguments}, AUTOFIX_TOOL_TIMEOUT_S))

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()  # the runner stops when its input ends
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            _kill_tree(proc)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                log.warning("[tool_replay] Tool runner %s did not stop.", proc.pid)
