"""
app/services/autofix/verification/shared_code.py
------------------------------------------------
Warns when a patch changes how the target calls a repository function that other code also
calls. The tests pass, but if the defect is inside that function the other callers still have
it: the fix treats the symptom in one place.
"""

from __future__ import annotations

import ast
import difflib
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .signature_guard import _find_function_node

_SKIP_DIRS = {"__pycache__", "node_modules", "venv", "tests", "test"}


def _changed_lines(before: str, after: str) -> Set[int]:
    """1-based line numbers of `after` that were added or replaced."""
    changed: Set[int] = set()
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines())
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            changed.update(range(j1 + 1, j2 + 1))
    return changed


def _callee(call: ast.Call) -> Optional[str]:
    """`helper(...)` or `self.helper(...)`; method calls on other objects are mostly library calls."""
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in ("self", "cls"):
        return func.attr
    return None


def _production_files(repo: Path) -> List[Path]:
    files = []
    for p in repo.rglob("*.py"):
        parts = p.relative_to(repo).parts
        name = p.name
        if any(part.startswith(".") or part in _SKIP_DIRS for part in parts[:-1]):
            continue
        if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
            continue
        files.append(p)
    return files


def shared_code_warnings(before: str, after: str, qualname: str, repo: Path, target_file: str) -> List[str]:
    """
    Warnings for repository functions that the patched lines call and that other code calls too.
    `before` and `after` are the source of `target_file` (relative to `repo`), which is searched.
    """
    try:
        tree_before, tree_after = ast.parse(before), ast.parse(after)
    except SyntaxError:
        return []
    fn_after = _find_function_node(tree_after, qualname)
    fn_before = _find_function_node(tree_before, qualname)
    if fn_after is None or fn_before is None:
        return []

    changed = _changed_lines(before, after)
    own_name = qualname.rsplit(".", 1)[-1]
    callees = {
        name for node in ast.walk(fn_after) if isinstance(node, ast.Call)
        for name in [_callee(node)]
        if name and name != own_name and changed & set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    }
    if not callees:
        return []

    target = target_file.replace("\\", "/")
    own_range = range(fn_before.lineno, (fn_before.end_lineno or fn_before.lineno) + 1)
    defined: Set[str] = set()
    other_calls: Dict[str, List[Tuple[str, int]]] = {name: [] for name in callees}
    for path in _production_files(repo):
        rel = path.relative_to(repo).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in callees:
                defined.add(node.name)
            elif isinstance(node, ast.Call):
                name = _callee(node)
                if name in other_calls and not (rel == target and node.lineno in own_range):
                    other_calls[name].append((rel, node.lineno))

    warnings = []
    for name in sorted(callees & defined):
        sites = other_calls[name]
        if sites:
            first_file, first_line = sites[0]
            warnings.append(
                f"The patch changes how `{qualname}` calls `{name}`, which {len(sites)} other place(s) also call "
                f"(for example {first_file}:{first_line}). If the defect is inside `{name}`, those places still have it."
            )
    return warnings[:3]
