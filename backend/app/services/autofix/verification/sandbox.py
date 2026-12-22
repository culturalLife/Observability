"""
app/services/autofix/verification/sandbox.py
--------------------------------------------
Ephemeral fail-closed sandbox manager for deterministic test verification.
Isolates the target codebase, enforces PYTHONPATH priority, and scrubs secrets.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional, Tuple

log = logging.getLogger("mistral_obs.verification.sandbox")

SENSITIVE_ENV_KEYS = {
    "MISTRAL_API_KEY",
    "GITHUB_PAT",
    "GITHUB_TOKEN",
    "DATABASE_URL",
    "POSTGRES_PASSWORD",
    "SECRET_KEY",
    "OPENAI_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
}


_COPY_EXCLUDED = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv",
    ".idea", ".vscode", "node_modules", "scratch", "_autofix_support", ".autofix",
}


def _link_directory(source: Path, link: Path) -> None:
    """
    Links `link` to `source`. On Windows a directory junction is used: it needs no admin
    rights or Developer Mode, unlike os.symlink, which fails there by default.
    """
    try:
        if sys.platform.startswith("win"):
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(source)],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, check=False,
            )
            if res.returncode != 0:
                raise OSError(res.stderr.strip() or f"mklink exited {res.returncode}")
        else:
            os.symlink(str(source), str(link), target_is_directory=True)
    except Exception as exc:
        log.warning("[sandbox] Could not link %s into the sandbox (%s); the backend interpreter "
                    "will run the target's code.", source, exc)


def _unlink_venv(sandbox_dir: Path) -> None:
    """Removes the .venv link without following it (rmtree on a junction deletes the target)."""
    link = sandbox_dir / ".venv"
    try:
        is_junction = bool(getattr(os.path, "isjunction", lambda _p: False)(link))
        if is_junction:
            os.rmdir(link)  # removes the junction itself, not the target
        elif link.is_symlink():
            link.unlink()
    except OSError as exc:
        log.warning("[sandbox] Could not remove the .venv link in %s: %s", sandbox_dir, exc)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _remove_readonly(func, path, exc_info):
    """Windows onerror callback to remove read-only file lock before deletion."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def scrub_env_file(source_env_file: Path, target_env_file: Path) -> None:
    """Copies an .env file while redacting sensitive keys."""
    if not source_env_file.exists():
        return
    try:
        lines = source_env_file.read_text(encoding="utf-8", errors="replace").splitlines()
        scrubbed = []
        for line in lines:
            line_str = line.strip()
            if not line_str or line_str.startswith("#") or "=" not in line_str:
                scrubbed.append(line)
                continue
            key, _, val = line.partition("=")
            clean_key = key.strip()
            if clean_key.upper() in SENSITIVE_ENV_KEYS:
                scrubbed.append(f"{clean_key}=mock_redacted_for_test_sandbox")
            else:
                scrubbed.append(line)
        target_env_file.write_text("\n".join(scrubbed) + "\n", encoding="utf-8")
    except Exception as exc:
        log.warning("[sandbox] Could not scrub .env file: %s", exc)


def create_verification_sandbox(
    repo_path: Path,
    run_id: str,
) -> Tuple[Path, Dict[str, str]]:
    """
    Creates an isolated ephemeral sandbox directory.
    Copies repository files, establishes clean environment variables,
    and guarantees fail-closed semantics.

    Returns:
        (sandbox_dir, env_dict)
    """
    repo_path = repo_path.resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"Target repository path does not exist: {repo_path}")

    prefix = f"autofix_sandbox_{run_id}_"
    sandbox_dir = Path(tempfile.mkdtemp(prefix=prefix)).resolve()

    try:
        # 1. Copy source files, excluding caches and version control
        def _ignore_patterns(path, names):
            ignored = set()
            for name in names:
                if name in _COPY_EXCLUDED:
                    ignored.add(name)
                elif name.endswith(".pyc") or name.endswith(".pyo"):
                    ignored.add(name)
            return ignored

        shutil.copytree(str(repo_path), str(sandbox_dir), ignore=_ignore_patterns, dirs_exist_ok=True)

        # 2. Link the virtual environment (read through, never installed into)
        host_venv = repo_path / ".venv"
        sandbox_venv = sandbox_dir / ".venv"
        if host_venv.exists() and not sandbox_venv.exists():
            _link_directory(host_venv, sandbox_venv)

        # 3. Scrub secrets in sandbox .env
        source_env = repo_path / ".env"
        target_env = sandbox_dir / ".env"
        scrub_env_file(source_env, target_env)

        # 4. Prepare sanitized environment dict
        env = os.environ.copy()
        for k in SENSITIVE_ENV_KEYS:
            env.pop(k, None)

        # Force PYTHONPATH so sandbox files take absolute precedence over installed packages
        sandbox_src = sandbox_dir / "src"
        python_paths = [str(sandbox_dir)]
        if sandbox_src.exists():
            python_paths.insert(0, str(sandbox_src))
        existing_pp = env.get("PYTHONPATH", "")
        if existing_pp:
            python_paths.append(existing_pp)
        env["PYTHONPATH"] = os.pathsep.join(python_paths)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        log.info("[sandbox] Initialized ephemeral fail-closed sandbox at %s", sandbox_dir)
        return sandbox_dir, env

    except Exception as exc:
        # Fail closed: Clean up and re-raise
        log.error("[sandbox] Sandbox creation failed: %s. Cleaning up...", exc)
        cleanup_verification_sandbox(sandbox_dir)
        raise RuntimeError(f"Failed to create secure verification sandbox: {exc}") from exc


def cleanup_verification_sandbox(sandbox_dir: Optional[Path]) -> None:
    """Safely removes the ephemeral sandbox directory."""
    if not sandbox_dir or not sandbox_dir.exists():
        return
    _unlink_venv(sandbox_dir)
    if _is_link(sandbox_dir / ".venv"):
        # Never let rmtree walk into a linked virtualenv we failed to unlink.
        log.error("[sandbox] Leaving %s in place: its .venv link could not be removed safely.", sandbox_dir)
        return
    try:
        shutil.rmtree(str(sandbox_dir), onerror=_remove_readonly)
        log.info("[sandbox] Cleaned up sandbox: %s", sandbox_dir)
    except Exception as exc:
        log.warning("[sandbox] Could not completely remove sandbox %s: %s", sandbox_dir, exc)
