"""
app/services/autofix/local_code_reader.py
-----------------------------------------
Lightweight utility for reading source files from the local target repository
(`LOCAL_REPO_PATH`). Replaces the slow GitHub MCP Connector round-trip for
Phase 1 fix proposals.

Responsibilities:
  1. read_file()  — reads a file relative to the repo root.
  2. find_file()  — resolves a span/step name to an actual Python file path +
                     callable metadata (function name, module path, is_async).
  3. list_python_files() — lists .py files in a subtree for discovery.
"""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import LOCAL_REPO_PATH

log = logging.getLogger("mistral_obs.services.local_code_reader")


class TargetNotFound(ValueError):
    """No file or function in the repository matches the failing component."""


# ── File Reading ──────────────────────────────────────────────────────────────

def read_file(file_path: str, repo_path: Optional[str] = None) -> str:
    """
    Reads a file from LOCAL_REPO_PATH (or repo_path override).
    `file_path` is relative to the repo root.

    Raises PermissionError if path attempts to escape the repo root.
    Raises FileNotFoundError if file does not exist.
    """
    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    full_path = (root / file_path).resolve()

    if not full_path.is_relative_to(root):
        raise PermissionError(f"Access denied: path escapes repository root ({file_path})")
    if not full_path.exists():
        raise FileNotFoundError(f"File not found: {full_path}")
    if not full_path.is_file():
        raise ValueError(f"Path is not a file: {full_path}")

    content = full_path.read_text(encoding="utf-8")
    log.info("[local_code_reader] Read %d bytes from %s", len(content), file_path)
    return content


# ── File Discovery ────────────────────────────────────────────────────────────

def list_python_files(directory: str = "src/", repo_path: Optional[str] = None) -> List[str]:
    """Lists .py files under `directory` (relative to repo root), returned as relative paths."""
    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    search_dir = root / directory

    if not search_dir.exists():
        return []

    results = []
    for py_file in search_dir.rglob("*.py"):
        # Skip __pycache__, .venv, etc.
        parts = py_file.relative_to(root).parts
        if any(p.startswith(".") or p == "__pycache__" for p in parts):
            continue
        results.append(str(py_file.relative_to(root)).replace("\\", "/"))

    return sorted(results)


def find_file(
    span_name: str,
    step_name: Optional[str] = None,
    repo_path: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Resolves the actual source file from a span/activity name.

    Returns:
        (relative_file_path, callable_metadata)

    Resolution order:
      1. step_name grep — search for 'def {step_name}' or 'async def {step_name}' in .py files
      2. span_name grep — search for '{span_name}' as a string or function name in .py files
    Raises TargetNotFound when neither matches (there is no default file).

    callable_metadata dict:
      { function_name, module_path, is_async, target_type, file_path }
    """
    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    # Search src/ first, then expand to entire repository (including tools/latency_tests/, test/, and root scripts)
    py_files = list_python_files("src/", repo_path)
    all_repo_files = list_python_files("", repo_path)
    for extra in all_repo_files:
        if extra not in py_files:
            py_files.append(extra)

    # ── Strategy 1: Search by step_name (the actual Python function name) ─────
    if step_name and step_name.strip():
        clean_name = step_name.strip()
        result = _search_for_function(clean_name, py_files, root)
        if result:
            log.info("[local_code_reader] Resolved file via step_name '%s' → %s", clean_name, result[0])
            return result

    # ── Strategy 2: Search by span_name (may match function or string literal) ─
    if span_name and span_name.strip():
        clean_span = span_name.strip()

        # Try treating span_name directly as a function name
        result = _search_for_function(clean_span, py_files, root)
        if result:
            log.info("[local_code_reader] Resolved file via span_name-as-function '%s' → %s", clean_span, result[0])
            return result

        # Try grep for span_name as a string reference (e.g. span label, decorator arg)
        result = _search_for_string_reference(clean_span, py_files, root)
        if result:
            log.info("[local_code_reader] Resolved file via span_name string grep '%s' → %s", clean_span, result[0])
            return result

    raise TargetNotFound(
        f"Could not find the code for '{span_name}' in the repository. "
        "Choose the file and function to fix."
    )


def _match_frame_to_repo_file(frame_file: str, repo_files: List[str]) -> Optional[str]:
    """Matches a production stack frame path to a unique repo-relative file path."""
    path = str(frame_file or "").replace("\\", "/")
    if not path or path.startswith("<") or "site-packages" in path or "/lib/python" in path:
        return None
    parts = path.strip("/").split("/")
    for i in range(len(parts)):  # longest trailing path first
        tail = "/".join(parts[i:])
        hits = [f for f in repo_files if f == tail or f.endswith("/" + tail)]
        if hits:
            return hits[0] if len(hits) == 1 else None
    return None


def targets_from_frames(
    frames: List[Dict[str, Any]],
    repo_path: Optional[str] = None,
    max_targets: int = 4,
) -> List[Dict[str, str]]:
    """
    Unique repo-relative {"file", "function"} pairs resolved from stack frames, innermost first.
    Frames that match zero or multiple repository files are skipped.
    """
    from app.services.autofix.verification.signature_guard import resolve_qualname

    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    repo_files = list_python_files("", repo_path)
    out: List[Dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    source_cache: Dict[str, str] = {}
    for frame in reversed(frames or []):
        if len(out) >= max(1, max_targets):
            break
        rel = _match_frame_to_repo_file(str(frame.get("file") or ""), repo_files)
        if not rel:
            continue
        if rel not in source_cache:
            source_cache[rel] = (root / rel).read_text(encoding="utf-8", errors="replace")
        qualname = resolve_qualname(source_cache[rel], str(frame.get("function") or ""))
        if not qualname or (rel, qualname) in seen:
            continue
        seen.add((rel, qualname))
        out.append({"file": rel, "function": qualname})
    return out


def target_from_frames(frames: List[Dict[str, Any]], repo_path: Optional[str] = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    (file, callable_metadata) for the innermost stack frame that points into this repository,
    or None. Frames come from the production stack trace, so their paths are matched to repo
    files by their trailing path; a path that matches several files is skipped.
    """
    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    matches = targets_from_frames(frames, repo_path=repo_path, max_targets=1)
    if not matches:
        return None
    rel, qualname = matches[0]["file"], matches[0]["function"]
    source = (root / rel).read_text(encoding="utf-8", errors="replace")
    return rel, {
        "function_name": qualname,
        "module_path": _file_path_to_module(rel),
        "is_async": bool(re.search(rf"async\s+def\s+{re.escape(qualname.rsplit('.', 1)[-1])}\b", source)),
        "target_type": "workflow_activity",
        "file_path": rel,
    }


# ── Internal Search Helpers ───────────────────────────────────────────────────

def _search_for_function(
    function_name: str,
    py_files: List[str],
    root: Path,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Scans Python files for a function definition matching the given name.
    Returns (file_path, callable_metadata) or None.
    """
    # Pattern: 'def function_name(' or 'async def function_name('
    pattern = re.compile(rf"^\s*(async\s+)?def\s+{re.escape(function_name)}\s*\(", re.MULTILINE)

    for py_file in py_files:
        full_path = root / py_file
        try:
            content = full_path.read_text(encoding="utf-8")
            match = pattern.search(content)
            if match:
                is_async = bool(match.group(1))
                module_path = _file_path_to_module(py_file)
                return py_file, {
                    "function_name": function_name,
                    "module_path": module_path,
                    "is_async": is_async,
                    "target_type": "workflow_activity",
                    "file_path": py_file,
                }
        except Exception:
            continue

    return None


def _search_for_string_reference(
    span_name: str,
    py_files: List[str],
    root: Path,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Scans Python files for a string reference to the span name (e.g. in decorators,
    span labels, or variable assignments). Then tries to extract the enclosing function.
    """
    # Search for the span name as a quoted string or identifier
    patterns = [
        re.compile(rf'["\']({re.escape(span_name)})["\']'),   # "span_name" or 'span_name'
        re.compile(rf'\b{re.escape(span_name)}\b'),            # bare identifier
    ]

    for py_file in py_files:
        full_path = root / py_file
        try:
            content = full_path.read_text(encoding="utf-8")
            for pat in patterns:
                if pat.search(content):
                    # Found the span name reference — try to extract the nearest function
                    meta = _extract_nearest_function(content, span_name, py_file)
                    return py_file, meta
        except Exception:
            continue

    return None


def _extract_nearest_function(
    content: str,
    span_name: str,
    file_path: str,
) -> Dict[str, Any]:
    """
    Given file content containing a span_name reference, tries to find the
    function that contains or follows it. Falls back to first public function.
    """
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return {
            "function_name": span_name,
            "module_path": _file_path_to_module(file_path),
            "is_async": False,
            "target_type": "workflow_activity",
            "file_path": file_path,
        }

    # Find the line number where span_name appears
    span_line = None
    for i, line in enumerate(content.splitlines(), 1):
        if span_name in line:
            span_line = i
            break

    functions = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node)

    # Find the function that contains the span_name line
    best_fn = None
    if span_line:
        for fn in functions:
            fn_end = getattr(fn, "end_lineno", fn.lineno + 50)
            if fn.lineno <= span_line <= fn_end:
                best_fn = fn
                break

    # Fallback: first non-private function
    if not best_fn:
        for fn in functions:
            if not fn.name.startswith("_"):
                best_fn = fn
                break

    if not best_fn and functions:
        best_fn = functions[0]

    if best_fn:
        return {
            "function_name": best_fn.name,
            "module_path": _file_path_to_module(file_path),
            "is_async": isinstance(best_fn, ast.AsyncFunctionDef),
            "target_type": "workflow_activity",
            "file_path": file_path,
        }

    return {
        "function_name": span_name,
        "module_path": _file_path_to_module(file_path),
        "is_async": False,
        "target_type": "workflow_activity",
        "file_path": file_path,
    }


def _build_fallback_metadata(file_path: str, root: Path) -> Dict[str, Any]:
    """Builds callable_metadata for the fallback file by AST-parsing its first public function."""
    full_path = root / file_path
    meta: Dict[str, Any] = {
        "function_name": "main",
        "module_path": _file_path_to_module(file_path),
        "is_async": False,
        "target_type": "workflow_activity",
        "file_path": file_path,
    }

    if not full_path.exists():
        return meta

    try:
        content = full_path.read_text(encoding="utf-8")
        tree = ast.parse(content)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    meta["function_name"] = node.name
                    meta["is_async"] = isinstance(node, ast.AsyncFunctionDef)
                    break
    except Exception:
        pass

    return meta


def _file_path_to_module(file_path: str) -> str:
    """
    Converts a relative file path to a Python module path.
    e.g. 'src/examples/ecommerce_claims/activities.py' → 'examples.ecommerce_claims.activities'
    """
    # Remove src/ prefix if present and .py extension
    clean = file_path.replace("\\", "/")
    if clean.startswith("src/"):
        clean = clean[4:]
    if clean.endswith(".py"):
        clean = clean[:-3]
    return clean.replace("/", ".")


def extract_callable_metadata(
    target_file: str,
    repo_path: Optional[str] = None,
    span_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Extracts callable metadata (function_name, module_path, is_async) from a target file.
    Used by Vibe Verification Engine to build deterministic test harness scripts.
    """
    root = Path(repo_path or LOCAL_REPO_PATH).resolve()
    full_path = root / target_file

    if not full_path.exists():
        return _build_fallback_metadata(target_file, root)

    try:
        content = full_path.read_text(encoding="utf-8")
        if span_name:
            return _extract_nearest_function(content, span_name, target_file)
        return _build_fallback_metadata(target_file, root)
    except Exception as exc:
        log.warning("[local_code_reader] Could not extract metadata for %s: %s", target_file, exc)
        return _build_fallback_metadata(target_file, root)
