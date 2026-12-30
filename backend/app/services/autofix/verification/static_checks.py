"""
app/services/autofix/verification/static_checks.py
--------------------------------------------------
Cheap checks that catch broken patches before (and besides) the tests:

  compile_check   the patched file compiles under the target repo's own Python version
  import_check    the target module still imports (catches module-level NameErrors,
                  circular or missing imports the tests might not hit)
  lint_findings   ruff's pyflakes (F) rules; compared with the original file so only
                  problems the patch introduced count (undefined names fail the gate)
  diff_size       number of changed lines, against AUTOFIX_MAX_DIFF_LINES
"""

from __future__ import annotations

import json
import logging
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from .proc import python_command, run_process

log = logging.getLogger("mistral_obs.verification.static_checks")

_IMPORT_SCRIPT = Path(__file__).parent / "_autofix_import.py"

# New findings with these codes fail the gate: the code would crash at runtime.
BLOCKING_LINT_CODES = {"F821", "F822", "F823", "F811", "F632", "F701", "F702", "F704", "F706", "F707"}


def compile_check(sandbox_dir: Path, target_file: str, env: Dict[str, str]) -> Dict[str, Any]:
    python = python_command(sandbox_dir, env)
    res = run_process([*python, "-m", "py_compile", target_file], cwd=sandbox_dir, env=env, timeout_s=60)
    return {"passed": res.returncode == 0, "output": res.output.strip()[-2000:]}


def import_check(sandbox_dir: Path, module_path: str, env: Dict[str, str]) -> Dict[str, Any]:
    if not module_path:
        return {"passed": True, "skipped": True, "output": "No module path known."}
    python = python_command(sandbox_dir, env)
    res = run_process([*python, str(_IMPORT_SCRIPT), module_path], cwd=sandbox_dir, env=env, timeout_s=90)
    return {"passed": res.returncode == 0, "output": res.output.strip()[-2000:]}


def _ruff_command() -> Optional[List[str]]:
    ruff = shutil.which("ruff")
    if ruff:
        return [ruff]
    uv = shutil.which("uv")
    if uv:
        return [uv, "tool", "run", "ruff"]
    return None


def lint_findings(sandbox_dir: Path, target_file: str) -> Optional[List[Dict[str, Any]]]:
    """pyflakes findings for one file, or None when ruff is unavailable."""
    cmd = _ruff_command()
    if not cmd:
        return None
    res = run_process(
        [*cmd, "check", "--select", "F", "--output-format", "json", "--no-cache", "--exit-zero",
         "--isolated", target_file],
        cwd=sandbox_dir, timeout_s=120,
    )
    text = res.output.strip()
    start = text.find("[")
    if res.returncode != 0 or start < 0:
        log.info("[static_checks] ruff unavailable or failed: %s", text[-300:])
        return None
    try:
        items = json.loads(text[start:])
    except ValueError:
        return None
    return [{"code": i.get("code"), "message": i.get("message"), "line": (i.get("location") or {}).get("row")}
            for i in items if isinstance(i, dict)]


def lint_regressions(before: Optional[List[Dict[str, Any]]], after: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Findings the patch added (compared by code + message, ignoring line moves)."""
    if before is None or after is None:
        return {"passed": True, "skipped": True, "new": [], "blocking": []}
    key = lambda f: (f.get("code"), f.get("message"))  # noqa: E731
    remaining = Counter(key(f) for f in before)
    new: List[Dict[str, Any]] = []
    for f in after:
        k = key(f)
        if remaining[k] > 0:
            remaining[k] -= 1
        else:
            new.append(f)
    blocking = [f for f in new if f.get("code") in BLOCKING_LINT_CODES]
    return {"passed": not blocking, "skipped": False, "new": new, "blocking": blocking}


def diff_size(unified_diff: str) -> int:
    """Changed lines (added + removed) in a unified diff."""
    return sum(
        1 for line in unified_diff.splitlines()
        if (line.startswith("+") and not line.startswith("+++")) or (line.startswith("-") and not line.startswith("---"))
    )


def _type_checker_command() -> Optional[tuple[str, List[str]]]:
    """Returns ('mypy', cmd) or ('pyright', cmd), or None if neither is installed."""
    mypy = shutil.which("mypy")
    if mypy:
        return ("mypy", [mypy])
    pyright = shutil.which("pyright")
    if pyright:
        return ("pyright", [pyright])
    return None


def _parse_mypy_output(text: str) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if ": error:" not in line:
            continue
        parts = line.split(":", 3)
        line_no = int(parts[1]) if len(parts) > 1 and parts[1].strip().isdigit() else None
        msg = parts[3].strip() if len(parts) > 3 else line.strip()
        code = "mypy"
        if msg.endswith("]") and "[" in msg:
            bracket = msg.rfind("[")
            code = msg[bracket + 1:-1].strip() or "mypy"
            msg = msg[:bracket].strip()
        findings.append({"tool": "mypy", "code": code, "message": msg, "line": line_no})
    return findings


def _parse_pyright_output(text: str) -> Optional[List[Dict[str, Any]]]:
    start = text.find("{")
    if start < 0:
        return None
    try:
        payload = json.loads(text[start:])
    except ValueError:
        return None
    diags = payload.get("generalDiagnostics") or []
    return [
        {
            "tool": "pyright",
            "code": str(d.get("rule") or d.get("severity") or "pyright"),
            "message": str(d.get("message") or "").splitlines()[0].strip(),
            "line": ((d.get("range") or {}).get("start") or {}).get("line"),
        }
        for d in diags
        if isinstance(d, dict) and str(d.get("severity") or "").lower() == "error"
    ]


def type_findings(sandbox_dir: Path, target_file: str, env: Optional[Dict[str, str]] = None) -> Optional[List[Dict[str, Any]]]:
    """Type-checker errors for one file (mypy preferred, else pyright), or None if unavailable."""
    found = _type_checker_command()
    if not found:
        return None
    tool, cmd = found
    if tool == "mypy":
        res = run_process(
            [*cmd, "--no-color-output", "--no-error-summary", "--ignore-missing-imports", target_file],
            cwd=sandbox_dir, env=env, timeout_s=120,
        )
        return _parse_mypy_output(res.output)
    res = run_process(
        [*cmd, "--outputjson", target_file],
        cwd=sandbox_dir, env=env, timeout_s=120,
    )
    parsed = _parse_pyright_output(res.output)
    if parsed is None:
        log.info("[static_checks] pyright output could not be parsed: %s", res.output[-300:])
    return parsed


def type_regressions(
    before: Optional[List[Dict[str, Any]]],
    after: Optional[List[Dict[str, Any]]],
    *,
    blocking: bool = True,
) -> Dict[str, Any]:
    """Type errors introduced by the patch (compared by code + message, ignoring line moves)."""
    if before is None or after is None:
        return {"passed": True, "skipped": True, "new": [], "blocking": []}
    key = lambda f: (f.get("code"), f.get("message"))  # noqa: E731
    remaining = Counter(key(f) for f in before)
    new: List[Dict[str, Any]] = []
    for f in after:
        k = key(f)
        if remaining[k] > 0:
            remaining[k] -= 1
        else:
            new.append(f)
    return {"passed": (not new) if blocking else True, "skipped": False, "new": new, "blocking": new if blocking else []}
