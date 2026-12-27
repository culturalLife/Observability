"""
app/services/autofix/verification/signature_guard.py
---------------------------------------------------
AST guards on the patched file: the target keeps its signature, and nothing outside the
target's body changes. The target is named by its qualified name ("Class.method" for a method).
A target that is not defined in the original file fails both guards.
"""

from __future__ import annotations

import ast
import copy
import logging
from typing import Iterator, List, Optional, Tuple

log = logging.getLogger("mistral_obs.verification.signature_guard")

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _walk_defs(body: List[ast.stmt], prefix: str = "") -> Iterator[Tuple[str, ast.AST]]:
    """(qualified name, node) for every function in module, class and function bodies."""
    for node in body:
        if isinstance(node, _DEFS):
            yield prefix + node.name, node
            yield from _walk_defs(node.body, prefix + node.name + ".")
        elif isinstance(node, ast.ClassDef):
            yield from _walk_defs(node.body, prefix + node.name + ".")


def resolve_qualname(source: str, name: str) -> Optional[str]:
    """
    The qualified name of function `name` in `source`: exact qualified name, else the module-level
    function, else the one method or nested function with that bare name. None when it is missing
    or ambiguous.
    """
    try:
        names = [q for q, _ in _walk_defs(ast.parse(source).body)]
    except SyntaxError:
        return None
    if name in names:
        return name
    matches = [q for q in names if q.rsplit(".", 1)[-1] == name]
    return matches[0] if len(matches) == 1 else None


def _find_function_node(tree: ast.Module, qualname: str) -> Optional[ast.FunctionDef | ast.AsyncFunctionDef]:
    return next((node for q, node in _walk_defs(tree.body) if q == qualname), None)  # type: ignore[return-value]


def _extract_param_names(args: ast.arguments) -> List[str]:
    """Extracts all positional and keyword argument names in order."""
    params = []
    # Positional only + standard positional/keyword
    for a in getattr(args, "posonlyargs", []):
        params.append(a.arg)
    for a in args.args:
        params.append(a.arg)
    for a in getattr(args, "kwonlyargs", []):
        params.append(a.arg)
    return params


def verify_signature_invariance(
    before_source: str,
    after_source: str,
    function_name: str,
) -> Tuple[bool, Optional[str]]:
    """
    Enforces strict signature invariance for `function_name` between before and after source.

    Rules:
      1. The function must exist in the original source.
      2. Must retain identical async/sync status.
      3. No parameters may be added (even if provided with default values).
      4. No parameters may be removed.
      5. Parameter order must be preserved.

    Returns:
        (passed, error_detail)
    """
    try:
        tree_before = ast.parse(before_source)
    except SyntaxError as exc:
        return False, f"Original source has syntax error: {exc}"

    try:
        tree_after = ast.parse(after_source)
    except SyntaxError as exc:
        return False, f"Patched source has syntax error: {exc}"

    fn_before = _find_function_node(tree_before, function_name)
    fn_after = _find_function_node(tree_after, function_name)

    if not fn_before:
        return False, f"Function '{function_name}' is not defined in the original file."

    if not fn_after:
        return False, f"Function '{function_name}' was removed or renamed in the patched source."

    # 1. Check async/sync parity
    is_async_before = isinstance(fn_before, ast.AsyncFunctionDef)
    is_async_after = isinstance(fn_after, ast.AsyncFunctionDef)
    if is_async_before != is_async_after:
        return False, (
            f"Signature invariance violation: '{function_name}' changed from "
            f"{'async' if is_async_before else 'sync'} to {'async' if is_async_after else 'sync'}."
        )

    # 2. Check parameter invariance
    params_before = _extract_param_names(fn_before.args)
    params_after = _extract_param_names(fn_after.args)

    if params_before != params_after:
        added = [p for p in params_after if p not in params_before]
        removed = [p for p in params_before if p not in params_after]
        details = []
        if added:
            details.append(f"added parameter(s) {added} (fixes must target the default path without adding parameters)")
        if removed:
            details.append(f"removed parameter(s) {removed}")
        return False, f"Signature invariance violation in '{function_name}': {'; '.join(details)}."

    log.info("[signature_guard] Signature invariance verified for '%s': parameters match %s", function_name, params_before)
    return True, None


def _node_label(node: ast.stmt) -> str:
    name = getattr(node, "name", None)
    if name:
        return f"{type(node).__name__} '{name}'"
    return f"line {getattr(node, 'lineno', '?')}: {ast.unparse(node)[:80]}"


def _bound_names(node: ast.stmt) -> set:
    """Names a top-level definition or assignment binds."""
    if isinstance(node, (*_DEFS, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    return set()


def _skeleton(tree: ast.Module, qualname: str) -> Tuple[List[ast.stmt], Optional[ast.AST]]:
    """The module body without imports and without the target's body and decorators."""
    tree = copy.deepcopy(tree)
    node = _find_function_node(tree, qualname)
    decorators = None
    if node is not None:
        decorators = [ast.dump(d) for d in node.decorator_list]
        placeholder: List[ast.stmt] = [ast.Pass()]
        node.body, node.decorator_list = placeholder, []
    return [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))], decorators  # type: ignore[return-value]


def verify_rest_of_file_untouched(
    before_source: str,
    after_source: str,
    function_name: str,
) -> Tuple[bool, Optional[str]]:
    """
    Enforces that the patch only changes the body of `function_name`.

    Everything else in the original file (classes, other functions, constants, the target's
    signature and decorators, and sibling methods) must be unchanged. A patch may add or change
    imports, and may add new top-level functions, classes or constants whose names are not
    already used. The scope check only knows which *file* changed; without this, an agent that
    rewrites the file down to the one function under test still passes.
    """
    try:
        tree_before = ast.parse(before_source)
        tree_after = ast.parse(after_source)
    except SyntaxError as exc:
        return False, f"Source has syntax error: {exc}"

    if _find_function_node(tree_before, function_name) is None:
        return False, f"Function '{function_name}' is not defined in the original file."

    before, decorators_before = _skeleton(tree_before, function_name)
    after, decorators_after = _skeleton(tree_after, function_name)
    used = set().union(*(_bound_names(n) for n in before)) if before else set()
    # A new definition or constant is fine when it does not reuse a name the file already binds.
    kept = [n for n in after if not (_bound_names(n) and not _bound_names(n) & used)]

    dumps_before = [ast.dump(n) for n in before]
    dumps_kept = [ast.dump(n) for n in kept]
    problems = [f"{_node_label(n)} was removed or modified" for n in before if ast.dump(n) not in dumps_kept]
    problems += [f"{_node_label(n)} was added or replaces an existing name" for n in kept if ast.dump(n) not in dumps_before]
    if not problems and dumps_before != dumps_kept:
        problems.append("top-level statements were reordered")
    if decorators_after is not None and decorators_before != decorators_after:
        problems.append(f"decorators of '{function_name}' changed")

    if problems:
        shown = "; ".join(problems[:8]) + (f"; and {len(problems) - 8} more" if len(problems) > 8 else "")
        return False, (
            f"Only the body of '{function_name}' may change, but: {shown}. "
            f"Restore them exactly and edit only the body of '{function_name}'."
        )

    log.info("[signature_guard] Rest of file untouched outside '%s'.", function_name)
    return True, None


def verify_signatures_for_functions(
    before_source: str,
    after_source: str,
    function_names: List[str],
) -> Tuple[bool, Optional[str]]:
    """Runs verify_signature_invariance for every allowlisted function in one file."""
    for fn in function_names:
        ok, err = verify_signature_invariance(before_source, after_source, fn)
        if not ok:
            return False, err
    return True, None


def _skeleton_multi(tree: ast.Module, qualnames: List[str]) -> Tuple[List[ast.stmt], dict[str, list]]:
    """Module body without imports and without bodies/decorators of every allowlisted function."""
    tree = copy.deepcopy(tree)
    decorators: dict[str, list] = {}
    for qualname in qualnames:
        node = _find_function_node(tree, qualname)
        if node is not None:
            decorators[qualname] = [ast.dump(d) for d in node.decorator_list]
            placeholder: List[ast.stmt] = [ast.Pass()]
            node.body, node.decorator_list = placeholder, []
    return [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))], decorators  # type: ignore[return-value]


def verify_rest_of_file_untouched_multi(
    before_source: str,
    after_source: str,
    function_names: List[str],
) -> Tuple[bool, Optional[str]]:
    """
    Enforces that the patch changes only the bodies of the allowlisted `function_names`.
    Single-function lists delegate directly to `verify_rest_of_file_untouched`.
    """
    if len(function_names) == 1:
        return verify_rest_of_file_untouched(before_source, after_source, function_names[0])
    try:
        tree_before = ast.parse(before_source)
        tree_after = ast.parse(after_source)
    except SyntaxError as exc:
        return False, f"Source has syntax error: {exc}"

    missing = [fn for fn in function_names if _find_function_node(tree_before, fn) is None]
    if missing:
        return False, f"Allowlisted function(s) not defined in the original file: {missing}."

    before, dec_before = _skeleton_multi(tree_before, function_names)
    after, dec_after = _skeleton_multi(tree_after, function_names)
    used = set().union(*(_bound_names(n) for n in before)) if before else set()
    kept = [n for n in after if not (_bound_names(n) and not _bound_names(n) & used)]

    dumps_before = [ast.dump(n) for n in before]
    dumps_kept = [ast.dump(n) for n in kept]
    problems = [f"{_node_label(n)} was removed or modified" for n in before if ast.dump(n) not in dumps_kept]
    problems += [f"{_node_label(n)} was added or replaces an existing name" for n in kept if ast.dump(n) not in dumps_before]
    if not problems and dumps_before != dumps_kept:
        problems.append("top-level statements were reordered")
    for fn in function_names:
        if fn in dec_after and dec_before.get(fn) != dec_after.get(fn):
            problems.append(f"decorators of '{fn}' changed")

    if problems:
        shown = "; ".join(problems[:8]) + (f"; and {len(problems) - 8} more" if len(problems) > 8 else "")
        allowed_txt = ", ".join(f"'{fn}'" for fn in function_names)
        return False, (
            f"Only the bodies of {allowed_txt} may change, but: {shown}. "
            "Restore them exactly and edit only the allowlisted function bodies."
        )

    log.info("[signature_guard] Rest of file untouched outside %s.", function_names)
    return True, None
