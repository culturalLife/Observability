"""
app/services/autofix/verification/engine.py
-------------------------------------------
Pytest verification engine for code fixes (Auto-Fix Route B).

  1. Prepare   sandbox copy of the target repo; replay bundle from the trace (inputs, LLM and
               tool calls, exception, timings); Auto-Fix conftest + fixture written.
  2. Reproduce Vibe (test author) writes tests/autofix/test_<slug>.py; calibration runs it on
               the unpatched code: @autofix_repro must fail the way production failed,
               @autofix_context must pass, twice. Up to AUTOFIX_MAX_TEST_ROUNDS rounds.
  3. Freeze    tests made read-only and hashed; baselines recorded (repo + saved Auto-Fix
               tests, import, lint).
  4. Fix       Vibe (fixer) edits only the target function; each attempt starts from the
               original file. Up to AUTOFIX_MAX_FIX_ATTEMPTS attempts.
  5. Gates     changed · scope · compile · signature · rest-of-file · diff size · import ·
               lint · tests · regression · stability — all deterministic, no LLM.
  6. Result    stored as a run (runs.py) with the patch, the test and the fixture.
               Verification never commits; apply does, after a person approves.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from app.core.exceptions import MISTRAL_BUSY_MESSAGE
from app.services.autofix.model_routing import (
    classify_defect,
    extract_function_source,
    get_routing_targets,
    normalize_mode,
    select_model,
)
from . import runs
from .calibration import calibrate_test_file, calibration_feedback
from .fingerprint import expected_fingerprint, failure_line
from .frozen_tree import restore_tree, set_path_readonly, set_path_writable, snapshot_directory, verify_tree_integrity
from .prompts import author_prompt, build_brief, fixer_prompt
from .pytest_runner import forget_sandbox, install_plugin, pytest_command_text, run_pytest
from .regression import run_regression_gate
from .replay import build_replay_bundle, replay_summary
from .sandbox import cleanup_verification_sandbox, create_verification_sandbox
from .shared_code import shared_code_warnings
from .signature_guard import (
    resolve_qualname,
    verify_rest_of_file_untouched_multi,
    verify_signatures_for_functions,
)
from .static_checks import (
    compile_check,
    diff_size,
    import_check,
    lint_findings,
    lint_regressions,
    type_findings,
    type_regressions,
)
from .verdict import LEVEL_FAILED, LEVEL_REPRODUCED, build_verification_verdict, determine_verification_level
from .vibe_runner import find_vibe_command, run_vibe

log = logging.getLogger("mistral_obs.verification.engine")

EventCallback = Optional[Callable[[Dict[str, Any]], None]]

AUTOFIX_DIR = "tests/autofix"
CONFTEST_PATH = f"{AUTOFIX_DIR}/conftest.py"
CONFTEST_MARKER = "autofix-conftest-version:"
_CONFTEST_TEMPLATE = Path(__file__).parent / "templates" / "conftest_autofix.py"
# The template is copied verbatim into client repos. Bump "autofix-conftest-version" when changing it:
# _bootstrap_conftest rewrites any managed conftest whose text differs from the template, so keep
# internal notes out of the template itself.

STEP_TITLES = {
    1: "Preparing sandbox and trace replay",
    2: "Writing a reproduction test",
    3: "Freezing tests and recording the baseline",
    4: "Patching the code",
    5: "Checking the patch",
    6: "Result",
}


@dataclass
class VerifyRequest:
    target_file: str
    failing_component: str
    trace_id: str = ""
    root_cause: str = ""
    actionable_fix: str = ""
    anomaly_category: str = ""
    patch_type: str = "CODE_LOGIC_FIX"
    callable_metadata: Optional[Dict[str, Any]] = None
    custom_repo_path: Optional[str] = None
    target_repo: Optional[str] = None
    check_remote_base: Optional[bool] = None
    allow_multi_target: bool = False
    allowed_targets: List[Dict[str, str]] = field(default_factory=list)
    replay_bundle: Optional[Dict[str, Any]] = None
    # Verify on top of an earlier, not yet applied run (two fixes in the same file):
    # its files are laid over the sandbox first, and it must be applied before this one.
    stack_on_run_id: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)


# ── Helpers ───────────────────────────────────────────────────────────────────

class _Events:
    def __init__(self, callback: EventCallback):
        self.callback = callback

    def emit(self, event: Dict[str, Any]) -> None:
        if self.callback:
            try:
                self.callback(event)
            except Exception:
                pass

    def step(self, step: int, detail: str, status: str = "running", title: Optional[str] = None) -> None:
        self.emit({"type": "step", "step": step, "title": title or STEP_TITLES[step], "detail": detail, "status": status})

    def log(self, message: str, kind: str = "engine") -> None:
        self.emit({"type": "log", "kind": kind, "message": message})


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _slug(function_name: str, trace_id: str, run_id: str) -> str:
    base = re.sub(r"[^a-z0-9_]+", "_", (function_name or "target").rsplit(".", 1)[-1].lower()).strip("_") or "target"
    tag = re.sub(r"[^a-z0-9]+", "", (trace_id or "").lower())[:8] or run_id[-8:]
    return f"{base}_{tag}"


def _unified_diff(before: str, after: str, path: str) -> str:
    return "\n".join(difflib.unified_diff(
        before.splitlines(), after.splitlines(), fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="",
    ))


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def _test_function_names(nodeids: List[str]) -> Set[str]:
    return {nid.split("::")[-1].split("[", 1)[0] for nid in nodeids}


def prune_test_functions(source: str, remove: Set[str]) -> str:
    """Removes top-level test functions named in `remove` (with their decorators)."""
    if not remove:
        return source
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    lines = source.splitlines(keepends=True)
    drop: List[tuple] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in remove:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            drop.append((start, node.end_lineno or node.lineno))
    for start, end in sorted(drop, reverse=True):
        del lines[start:end]
    return "".join(lines)


def _bootstrap_conftest(sandbox_dir: Path) -> Optional[str]:
    """
    Writes tests/autofix/conftest.py when missing or an older managed version.
    Returns its content when Auto-Fix wrote it (so apply commits it), else None.
    """
    template = _CONFTEST_TEMPLATE.read_text(encoding="utf-8")
    path = sandbox_dir / CONFTEST_PATH
    current = _read(path)
    if current and CONFTEST_MARKER not in current:
        return None  # the repo's own conftest: leave it alone
    if current == template:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template, encoding="utf-8", newline="\n")
    return template


def _test_rows(cal: Dict[str, Any], after: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for d in cal.get("details", []):
        if not d.get("valid"):
            continue
        t_after = after.get(d["nodeid"])
        rows.append({
            "nodeid": d["nodeid"],
            "role": d["role"],
            "before": d.get("before"),
            "after": failure_line(t_after) if t_after else ("not run" if after else None),
        })
    return rows


def _gate(name: str, label: str, passed: bool, detail: str, skipped: bool = False) -> Dict[str, Any]:
    return {"gate": name, "name": label, "passed": passed, "skipped": skipped, "detail": detail}


def _error_result(req: VerifyRequest, message: str, check: str, start: float, run_id: Optional[str] = None,
                  function_name: str = "", module_path: str = "", attempts: int = 0,
                  routing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return build_verification_verdict(
        run_id=run_id, target_file=req.target_file, failing_component=req.failing_component,
        function_name=function_name, module_path=module_path, verification_level=LEVEL_FAILED,
        duration_ms=runs.elapsed_ms(start),
        checks=[{"check": check, "name": check.replace("_", " ").capitalize(), "passed": False, "detail": message}],
        gates=[], tests=[], calibration={}, unified_diff="", patched_code="", summary_text=message,
        root_cause=req.root_cause, error=message, attempts=attempts, routing=routing,
    )


# ── Engine ────────────────────────────────────────────────────────────────────

def _resolve_allowed_targets(
    *,
    req: VerifyRequest,
    primary_file: str,
    primary_function: str,
    bundle: Dict[str, Any],
    repo_path: Path,
    max_targets: int,
) -> tuple[List[Dict[str, str]], Optional[str]]:
    """
    Returns (allowlisted targets, error message or None).
    Single-target mode always returns only the primary (file, function).
    """
    from app.services.autofix.local_code_reader import targets_from_frames

    primary = {"file": primary_file, "function": primary_function}
    if not req.allow_multi_target:
        return [primary], None

    candidates = list(req.allowed_targets or [])
    if not candidates:
        candidates = targets_from_frames(
            (bundle.get("exception") or {}).get("frames") or [],
            repo_path=str(repo_path),
            max_targets=max_targets,
        )

    out: List[Dict[str, str]] = [primary]
    seen: Set[tuple[str, str]] = {(primary_file, primary_function)}
    repo_root = repo_path.resolve()
    for item in candidates:
        if not isinstance(item, dict):
            return [], f"Invalid allowed_targets entry: {item!r}"
        rel = str(item.get("file") or "").replace("\\", "/").lstrip("/")
        fn = str(item.get("function") or "").strip()
        if not rel or not fn:
            return [], f"Each allowed target needs 'file' and 'function': {item!r}"
        full = (repo_root / rel).resolve()
        if not full.is_relative_to(repo_root):
            return [], f"Allowed target escapes repository root: {rel}"
        if not full.is_file():
            return [], f"Allowed target file not found: {rel}"
        src = full.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        qual = resolve_qualname(src, fn)
        if qual is None:
            return [], f"Allowlisted function `{fn}` is not defined (or is ambiguous) in {rel}."
        if (rel, qual) in seen:
            continue
        seen.add((rel, qual))
        out.append({"file": rel, "function": qual})
    if len(out) > max(1, max_targets):
        return [], (
            f"Too many allowed targets ({len(out)}); maximum is {max_targets} "
            "(AUTOFIX_MAX_ALLOWED_TARGETS)."
        )
    return out, None


def _group_targets_by_file(targets: List[Dict[str, str]]) -> Dict[str, List[str]]:
    grouped: Dict[str, List[str]] = {}
    for t in targets:
        grouped.setdefault(t["file"], [])
        if t["function"] not in grouped[t["file"]]:
            grouped[t["file"]].append(t["function"])
    return grouped


def run_verification(req: VerifyRequest, event_callback: EventCallback = None) -> Dict[str, Any]:
    """Runs the full pytest verification for one proposed fix. Never commits anything."""
    from app.core.config import (
        AUTOFIX_CHECK_REMOTE_BASE,
        AUTOFIX_LLM_SUMMARY,
        AUTOFIX_MAX_ALLOWED_TARGETS,
        AUTOFIX_MAX_DIFF_LINES,
        AUTOFIX_MAX_FIX_ATTEMPTS,
        AUTOFIX_MAX_TEST_ROUNDS,
        AUTOFIX_PYTEST_TIMEOUT_S,
        AUTOFIX_ROUTING,
        AUTOFIX_TYPE_CHECK_BLOCKING,
        LOCAL_REPO_PATH,
        VIBE_MODEL,
    )
    from app.services.autofix.apply_service import check_remote_base_match
    from app.services.autofix.local_code_reader import _file_path_to_module, extract_callable_metadata

    events = _Events(event_callback)
    start = time.time()
    run_id = runs.new_run_id()
    repo_path = Path(req.custom_repo_path or LOCAL_REPO_PATH).resolve()
    target_file = (req.target_file or "").replace("\\", "/").lstrip("/")

    if not repo_path.exists():
        return _error_result(req, f"Local repository path does not exist: {repo_path}", "repo_access", start)
    if not target_file or not (repo_path / target_file).is_file():
        return _error_result(req, f"Target file not found in the repository: {target_file or '(none)'}", "target_file", start)
    if not find_vibe_command():
        return _error_result(req, "Mistral Vibe CLI (`vibe`) was not found on PATH.", "vibe_binary_check", start)

    # Pre-flight remote base check runs before creating sandboxes or spending Vibe turns.
    do_remote_check = AUTOFIX_CHECK_REMOTE_BASE if req.check_remote_base is None else bool(req.check_remote_base)
    remote_base_checks: List[Dict[str, Any]] = []
    if do_remote_check:
        raw_local_primary = (repo_path / target_file).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
        base_status = check_remote_base_match(req.target_repo, target_file, raw_local_primary)
        if base_status["status"] in ("mismatch", "missing_remote"):
            return _error_result(req, base_status["detail"], "remote_base", start, run_id=run_id)
        remote_base_checks.append({
            "check": "remote_base",
            "name": "Remote base hash",
            "passed": True,
            "skipped": base_status["status"] == "skipped",
            "detail": base_status["detail"],
        })

    events.step(1, f"Copying {repo_path.name} into a sandbox")
    try:
        sandbox, env = create_verification_sandbox(repo_path, run_id[-8:])
    except Exception as exc:
        return _error_result(req, f"Could not create the verification sandbox: {exc}", "sandbox_isolation", start)

    checks: List[Dict[str, Any]] = [
        {"check": "sandbox_isolation", "name": "Sandbox", "passed": True,
         "detail": "Repository copied; secrets removed from the environment."},
        *remote_base_checks,
    ]
    try:
        if req.stack_on_run_id:
            parent = runs.load_run(req.stack_on_run_id)
            if parent.get("verification_level") == LEVEL_FAILED:
                raise ValueError(f"Run {req.stack_on_run_id} has no patch to build on.")
            if not parent.get("applied"):
                for rel in parent.get("files", []):
                    if rel == "pyproject.toml":
                        continue
                    dest = sandbox / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(runs.read_repo_file(req.stack_on_run_id, rel), encoding="utf-8", newline="")
                checks.append({"check": "stacked", "name": "Built on an earlier fix", "passed": True,
                               "detail": f"Verified on top of run {req.stack_on_run_id}; apply that run first."})
        install_plugin(sandbox)
        meta = dict(req.callable_metadata or {})
        if not meta.get("function_name"):
            meta = extract_callable_metadata(target_file=target_file, repo_path=str(sandbox),
                                             span_name=req.failing_component)
        function_name = str(meta.get("function_name") or req.failing_component)
        module_path = str(meta.get("module_path") or _file_path_to_module(target_file))

        target_fp = sandbox / target_file
        raw_original = target_fp.read_bytes()
        crlf = b"\r\n" in raw_original
        original_code = raw_original.decode("utf-8", errors="replace").replace("\r\n", "\n")
        target_fp.write_text(original_code, encoding="utf-8", newline="\n")  # Vibe's edits fail on CRLF

        # A method is "Class.method" from here on, so the spy and the guards find the right function.
        qualname = resolve_qualname(original_code, function_name)
        if qualname is None:
            return _error_result(
                req, f"Function `{function_name}` is not defined (or is ambiguous) in {target_file}; "
                     "pick the file and function to fix.",
                "target_function", start, run_id=run_id, function_name=function_name, module_path=module_path)
        function_name = qualname
        simple_name = function_name.rsplit(".", 1)[-1]

        bundle = req.replay_bundle
        if bundle is None:
            events.log(f"Fetching trace {req.trace_id or '(none)'} for the replay data…")
            bundle = (build_replay_bundle(req.trace_id, req.failing_component, target_file, function_name)
                      if req.trace_id else {"schema": "autofix-replay/1", "notes": ["No trace id was given."]})

        allowed_targets, target_err = _resolve_allowed_targets(
            req=req,
            primary_file=target_file,
            primary_function=function_name,
            bundle=bundle,
            repo_path=sandbox,
            max_targets=AUTOFIX_MAX_ALLOWED_TARGETS,
        )
        if target_err:
            return _error_result(req, target_err, "allowed_targets", start, run_id=run_id,
                                 function_name=function_name, module_path=module_path)
        targets_by_file = _group_targets_by_file(allowed_targets)
        allowed_files = sorted(targets_by_file)
        original_codes: Dict[str, str] = {target_file: original_code}
        crlf_by_file: Dict[str, bool] = {target_file: crlf}
        module_by_file: Dict[str, str] = {target_file: module_path}
        for rel in allowed_files:
            if rel == target_file:
                continue
            if do_remote_check:
                raw_extra_local = (repo_path / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
                extra_base = check_remote_base_match(req.target_repo, rel, raw_extra_local)
                if extra_base["status"] in ("mismatch", "missing_remote"):
                    return _error_result(req, extra_base["detail"], "remote_base", start, run_id=run_id,
                                         function_name=function_name, module_path=module_path)
            fp = sandbox / rel
            raw_bytes = fp.read_bytes()
            crlf_by_file[rel] = b"\r\n" in raw_bytes
            norm = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
            fp.write_text(norm, encoding="utf-8", newline="\n")
            original_codes[rel] = norm
            module_by_file[rel] = _file_path_to_module(rel)
        base_sha256s: Dict[str, str] = {rel: _sha256(code) for rel, code in original_codes.items()}

        summary = replay_summary(bundle)
        events.emit({"type": "replay", "summary": summary})
        expected = expected_fingerprint(bundle, req.anomaly_category, target_file, function_name)
        kind = expected["kind"]

        # ── Model selection (Switchyard) ─────────────────────────────────────
        routing_mode = normalize_mode(AUTOFIX_ROUTING)
        routing_targets = get_routing_targets() if routing_mode == "on" else {}
        if routing_mode == "off":
            defect_class = "complex"
            routing: Dict[str, Any] = {
                "mode": "off",
                "defect_class": None,
                "reason": "Model routing disabled (AUTOFIX_ROUTING=off).",
                "used_judge": False,
                "used_fallback": False,
                "judge_model": None,
                "latency_ms": 0.0,
                "error": None,
                "attempts": [],
            }
        else:
            fn_code_parts = [
                extract_function_source(original_codes[t["file"]], t["function"])
                for t in allowed_targets
                if t["file"] in original_codes
            ]
            exc_info = bundle.get("exception") if isinstance(bundle.get("exception"), dict) else {}
            exc_text = str(
                summary.get("exception")
                or " ".join(str(exc_info.get(k) or "") for k in ("type", "message")).strip()
                or "none"
            )
            cls_result = classify_defect(
                defect_type=kind,
                exception_text=exc_text,
                root_cause=req.root_cause,
                proposed_fix=req.actionable_fix,
                function_count=len(allowed_targets),
                function_code="\n\n".join(p for p in fn_code_parts if p),
            )
            defect_class = cls_result.defect_class
            routing = {
                "mode": routing_mode,
                **cls_result.to_dict(),
                "attempts": [],
            }
            runs.save_log(run_id, "routing_decision.json", json.dumps(routing, indent=2, default=str))
            events.emit({"type": "routing", **routing})
            events.log(
                f"[routing] mode={routing_mode} class={defect_class} "
                f"reason={cls_result.reason} ({cls_result.latency_ms:.0f}ms)"
            )

        slug = _slug(function_name, req.trace_id, run_id)
        test_file = f"{AUTOFIX_DIR}/test_{slug}.py"
        fixture_rel = f"{AUTOFIX_DIR}/fixtures/{slug}.json"
        conftest_written = _bootstrap_conftest(sandbox)
        fixture_text = json.dumps(bundle, indent=2, ensure_ascii=False, default=str) + "\n"
        (sandbox / fixture_rel).parent.mkdir(parents=True, exist_ok=True)
        (sandbox / fixture_rel).write_text(fixture_text, encoding="utf-8", newline="\n")
        if (sandbox / test_file).exists():
            (sandbox / test_file).unlink()  # a re-run for the same trace starts from scratch

        pytest_cmd = pytest_command_text(sandbox, env)
        brief = build_brief(
            kind=kind, failing_component=req.failing_component, target_file=target_file,
            function_name=function_name, module_path=module_path, root_cause=req.root_cause,
            actionable_fix=req.actionable_fix, fixture_name=slug, replay_summary=summary,
            expected=expected, pytest_cmd=pytest_cmd, allowed_targets=allowed_targets,
        )
        (sandbox / ".autofix").mkdir(exist_ok=True)
        (sandbox / ".autofix" / "brief.md").write_text(brief, encoding="utf-8")
        runs.save_log(run_id, "brief.md", brief)
        managed: Dict[str, str] = dict(original_codes)
        managed[fixture_rel] = fixture_text
        if conftest_written:
            managed[CONFTEST_PATH] = conftest_written
        checks.append({"check": "trace_replay", "name": "Trace replay data", "passed": bool(bundle.get("failing_span")),
                       "detail": (f"{summary.get('llm_call_count', 0)} LLM call(s), {summary.get('tool_call_count', 0)} "
                                  f"tool call(s); exception: {summary.get('exception') or 'none'}; kind: {kind}")})
        events.step(1, f"Replay ready ({kind}); target {module_path}.{function_name}", status="completed")

        # ── 2. Reproduce ──────────────────────────────────────────────────────
        snap_author = snapshot_directory(sandbox)
        feedback = ""
        cal: Dict[str, Any] = {"status": "invalid", "calibrated": False, "repro_ids": [], "context_ids": [],
                               "details": [], "discarded": [], "reason": "No test was written."}
        for rnd in range(1, AUTOFIX_MAX_TEST_ROUNDS + 1):
            events.step(2, f"Round {rnd}/{AUTOFIX_MAX_TEST_ROUNDS}: the test author is writing {test_file}")
            prompt = author_prompt(test_file=test_file, target_file=target_file, function_name=function_name,
                                   module_path=module_path, fixture_name=slug, kind=kind, expected=expected,
                                   round_number=rnd, feedback=feedback)
            runs.save_log(run_id, f"author_round{rnd}_prompt.txt", prompt)
            model_step = select_model(
                routing_mode, defect_class, rnd,
                targets=routing_targets, fallback_model=VIBE_MODEL,
            )
            vibe_home = runs.run_dir(run_id) / "vibe_home" / f"author_{rnd}"
            vibe = run_vibe(
                prompt, sandbox, env, label="test author", event_callback=event_callback,
                model=model_step.alias if model_step.routed else None,
                model_id=model_step.model_id if model_step.routed else None,
                thinking=model_step.thinking,
                vibe_home=vibe_home,
            )
            routing["attempts"].append({
                "role": "test_author",
                "attempt": rnd,
                "model": vibe.model or model_step.alias,
                "model_id": model_step.model_id,
                "thinking": model_step.thinking,
                "duration_s": round(vibe.duration_s, 2),
                "tokens": vibe.tokens,
                "rate_limited": vibe.rate_limited,
            })
            runs.save_log(run_id, f"author_round{rnd}_transcript.txt", vibe.output)
            if vibe.rate_limited:
                events.step(2, MISTRAL_BUSY_MESSAGE, status="error")
                return _error_result(
                    req, MISTRAL_BUSY_MESSAGE, "rate_limit", start,
                    run_id=run_id, function_name=function_name, module_path=module_path,
                    attempts=0, routing=routing,
                )

            ok_scope, violations = verify_tree_integrity(sandbox, snap_author, test_file)
            scope_note = ""
            if not ok_scope:
                restore_tree(sandbox, snap_author, repo_path, keep={test_file}, managed=managed)
                scope_note = ("You changed files other than the test file; those changes were undone: "
                              + "; ".join(violations[:5]))
                events.log(f"[test author] {scope_note}")
            if not (sandbox / test_file).exists():
                feedback = "\n".join(filter(None, [scope_note, f"The file {test_file} was not created."]))
                cal = {**cal, "status": "invalid", "reason": feedback}
                continue

            cal = calibrate_test_file(sandbox, test_file, env, expected, target_module=module_path,
                                      target_function=function_name, timeout_s=AUTOFIX_PYTEST_TIMEOUT_S)
            runs.save_log(run_id, f"author_round{rnd}_calibration.json", json.dumps(cal, indent=2, default=str))
            for d in cal.get("details", []):
                events.emit({"type": "test_result", "phase": "before", "nodeid": d["nodeid"], "role": d["role"],
                             "passed": d["before"] == "passed", "valid": d["valid"], "detail": d["reason"]})
            if cal.get("calibrated"):
                break
            if cal.get("harness_blocked"):
                events.log(f"[test author] stopped: Auto-Fix could not import {module_path} to count calls "
                           f"({cal.get('spy_error')}); another test cannot fix that.")
                break
            feedback = "\n".join(filter(None, [scope_note, calibration_feedback(cal)]))

        calibrated = bool(cal.get("calibrated"))
        accepted_ids = list(cal.get("repro_ids", [])) + list(cal.get("context_ids", []))
        test_code: Optional[str] = None
        if accepted_ids and (sandbox / test_file).exists():
            discarded_names = _test_function_names([d["nodeid"] for d in cal.get("discarded", [])])
            discarded_names -= _test_function_names(accepted_ids)
            test_code = prune_test_functions(_read(sandbox / test_file), discarded_names)
            (sandbox / test_file).write_text(test_code, encoding="utf-8", newline="\n")
        elif (sandbox / test_file).exists():
            (sandbox / test_file).unlink()  # nothing usable: do not keep or commit it
        checks.append({
            "check": "test_calibration",
            "name": "Reproduction test (unpatched code)",
            "passed": calibrated,
            "detail": (f"{len(cal.get('repro_ids', []))} reproducing test(s), {len(cal.get('context_ids', []))} "
                       f"context test(s), {len(cal.get('discarded', []))} discarded"
                       + ("" if calibrated else " — the defect was not reproduced; the patch will need review")),
            "details": cal.get("details", []),
        })
        events.step(2, "Defect reproduced" if calibrated else "Defect not reproduced — continuing without a repro test",
                    status="completed")

        # ── 3. Freeze and baseline ────────────────────────────────────────────
        events.step(3, "Locking tests and running the existing suite on the unpatched code")
        for rel in (test_file, fixture_rel, CONFTEST_PATH):
            set_path_readonly(sandbox / rel)
        if test_code is not None:
            managed[test_file] = test_code
        snap_frozen = snapshot_directory(sandbox)
        exclude = [test_file] if test_code is not None else []
        baseline = run_regression_gate(sandbox, env, exclude=exclude, timeout_s=AUTOFIX_PYTEST_TIMEOUT_S * 3)
        if baseline.get("timed_out"):
            return _error_result(
                req, f"The repository's own test suite did not finish within {AUTOFIX_PYTEST_TIMEOUT_S * 3}s, so a patch "
                     "cannot be checked against it. Raise AUTOFIX_PYTEST_TIMEOUT_S or speed up the suite.",
                "baseline_suite", start, run_id=run_id, function_name=function_name, module_path=module_path)
        import_before_map: Dict[str, Dict[str, Any]] = {
            rel: import_check(sandbox, module_by_file[rel], env) for rel in allowed_files
        }
        lint_before_map: Dict[str, Optional[List[Dict[str, Any]]]] = {
            rel: lint_findings(sandbox, rel) for rel in allowed_files
        }
        type_before_map: Dict[str, Optional[List[Dict[str, Any]]]] = {
            rel: type_findings(sandbox, rel, env) for rel in allowed_files
        }
        # Files the repo's own tests write (reports, coverage) are test output, not a scope violation.
        generated = {rel for rel, digest in snapshot_directory(sandbox).items() if snap_frozen.get(rel) != digest}
        events.step(3, baseline.get("summary", ""), status="completed")

        # ── 4/5. Fix attempts with gates ──────────────────────────────────────
        patched_code = original_code
        patched_codes: Dict[str, str] = dict(original_codes)
        changed_files: List[str] = []
        unified_diff = ""
        gates: List[Dict[str, Any]] = []
        gates_passed = False
        after_results: Dict[str, Dict[str, Any]] = {}
        feedback = ""
        attempt = 0
        for attempt in range(1, AUTOFIX_MAX_FIX_ATTEMPTS + 1):
            if attempt > 1:
                for rel in allowed_files:
                    set_path_writable(sandbox / rel)
                restore_tree(sandbox, snap_frozen, repo_path, keep=generated, managed=managed)
                for rel, code in original_codes.items():
                    (sandbox / rel).write_text(code, encoding="utf-8", newline="\n")
            events.step(4, f"Attempt {attempt}/{AUTOFIX_MAX_FIX_ATTEMPTS}: the fixer is editing {simple_name}")
            prompt = fixer_prompt(target_file=target_file, function_name=function_name, module_path=module_path,
                                  test_ids=accepted_ids, pytest_cmd=pytest_cmd, attempt=attempt,
                                  reproduced=calibrated, feedback=feedback, allowed_targets=allowed_targets)
            runs.save_log(run_id, f"fixer_attempt{attempt}_prompt.txt", prompt)
            model_step = select_model(
                routing_mode, defect_class, attempt,
                targets=routing_targets, fallback_model=VIBE_MODEL,
            )
            vibe_home = runs.run_dir(run_id) / "vibe_home" / f"fixer_{attempt}"
            vibe = run_vibe(
                prompt, sandbox, env, label="fixer", event_callback=event_callback,
                model=model_step.alias if model_step.routed else None,
                model_id=model_step.model_id if model_step.routed else None,
                thinking=model_step.thinking,
                vibe_home=vibe_home,
            )
            routing["attempts"].append({
                "role": "fixer",
                "attempt": attempt,
                "model": vibe.model or model_step.alias,
                "model_id": model_step.model_id,
                "thinking": model_step.thinking,
                "duration_s": round(vibe.duration_s, 2),
                "tokens": vibe.tokens,
                "rate_limited": vibe.rate_limited,
            })
            runs.save_log(run_id, f"fixer_attempt{attempt}_transcript.txt", vibe.output)
            if vibe.rate_limited:
                events.step(4, MISTRAL_BUSY_MESSAGE, status="error")
                return _error_result(
                    req, MISTRAL_BUSY_MESSAGE, "rate_limit", start,
                    run_id=run_id, function_name=function_name, module_path=module_path,
                    attempts=attempt - 1, routing=routing,
                )

            patched_codes = {rel: _read(sandbox / rel).replace("\r\n", "\n") for rel in allowed_files}
            changed_files = [rel for rel in allowed_files if patched_codes[rel].strip() != original_codes[rel].strip()]
            patched_code = patched_codes[target_file]
            unified_diff = "\n".join(
                d for d in (_unified_diff(original_codes[rel], patched_codes[rel], rel) for rel in changed_files) if d
            )
            events.emit({"type": "code_patch", "target_file": target_file, "unified_diff": unified_diff,
                         "patched_code": patched_code, "attempt": attempt,
                         "patch_explanation": f"Attempt {attempt} by the fixer agent."})
            events.step(5, f"Checking attempt {attempt}")

            gates, failure, after_results = _run_gates(
                sandbox=sandbox, env=env, target_file=target_file, module_path=module_path,
                function_name=function_name, simple_name=simple_name, original_codes=original_codes,
                patched_codes=patched_codes, changed_files=changed_files, targets_by_file=targets_by_file,
                module_by_file=module_by_file, unified_diff=unified_diff, snap_frozen=snap_frozen,
                accepted_ids=accepted_ids, exclude=exclude, baseline=baseline, ignore=generated,
                import_before_map=import_before_map, lint_before_map=lint_before_map,
                type_before_map=type_before_map, type_check_blocking=AUTOFIX_TYPE_CHECK_BLOCKING,
                vibe_timed_out=vibe.timed_out, max_diff_lines=AUTOFIX_MAX_DIFF_LINES,
                timeout_s=AUTOFIX_PYTEST_TIMEOUT_S, events=events,
            )
            runs.save_log(run_id, f"fixer_attempt{attempt}_gates.json", json.dumps(gates, indent=2, default=str))
            if failure is None:
                gates_passed = True
                break
            feedback = failure
            events.log(f"[gates] attempt {attempt} rejected: {failure.splitlines()[0][:200]}")

        level = determine_verification_level(calibrated, gates_passed)
        tests = _test_rows(cal, after_results)
        for row in tests:
            events.emit({"type": "test_result", "phase": "after", "nodeid": row["nodeid"], "role": row["role"],
                         "passed": row["after"] == "passed", "valid": True, "detail": row["after"]})

        # ── 6. Result ─────────────────────────────────────────────────────────
        events.step(6, "Writing the summary")
        summary_text = _summary(level, req, target_file, tests, gates, unified_diff, calibrated, AUTOFIX_LLM_SUMMARY)
        patch_ready = level != LEVEL_FAILED
        warnings: List[str] = []
        if patch_ready:
            try:
                warnings = shared_code_warnings(original_code, patched_code, function_name, repo_path, target_file)
            except Exception as exc:  # a heuristic: never fail a verification over it
                log.warning("[engine] shared-code check failed: %s", exc)
        files: Dict[str, str] = {}
        saved_base_hashes: Dict[str, str] = {}
        if patch_ready:
            to_save = changed_files or [target_file]
            for rel in to_save:
                code = patched_codes[rel]
                files[rel] = code.replace("\n", "\r\n") if crlf_by_file.get(rel) else code
                saved_base_hashes[rel] = base_sha256s[rel]
            if test_code is not None:
                files[test_file] = test_code
                files[fixture_rel] = fixture_text
                if conftest_written:
                    files[CONFTEST_PATH] = conftest_written
            for rel, text in files.items():
                runs.save_repo_file(run_id, rel, text)

        result = build_verification_verdict(
            run_id=run_id, target_file=target_file, failing_component=req.failing_component,
            function_name=function_name, module_path=module_path, verification_level=level,
            duration_ms=runs.elapsed_ms(start), checks=checks, gates=gates, tests=tests, calibration={
                "status": cal.get("status"), "kind": kind, "expected": expected,
                "repro_ids": cal.get("repro_ids", []), "context_ids": cal.get("context_ids", []),
                "discarded": cal.get("discarded", []),
            },
            unified_diff=unified_diff, patched_code=patched_code, summary_text=summary_text,
            root_cause=req.root_cause, replay_summary=summary, test_file=test_file if test_code else None,
            test_code=test_code, attempts=attempt, warnings=warnings, routing=routing,
        )
        runs.write_run(run_id, {
            "run_id": run_id,
            "created_at": runs.now_iso(),
            "request": {k: v for k, v in req.__dict__.items() if k not in ("replay_bundle",)},
            "repo_path": str(repo_path),
            "target_file": target_file,
            "function_name": function_name,
            "module_path": module_path,
            "allowed_targets": allowed_targets,
            "base_sha256": base_sha256s[target_file],
            "base_sha256s": saved_base_hashes or {target_file: base_sha256s[target_file]},
            "verification_level": level,
            "files": sorted(files),
            "test_file": test_file if test_code else None,
            "conftest_bootstrapped": bool(conftest_written and test_code is not None),
            "stacked_on": req.stack_on_run_id,
            "routing": routing,
            "applied": None,
            "result": {k: v for k, v in result.items() if k not in ("patched_code", "test_code")},
        })
        runs.prune()
        events.step(6, result["verification_label"], status="completed" if patch_ready else "failed")
        return result
    except Exception as exc:
        log.exception("[engine] Verification run %s failed", run_id)
        runs.save_log(run_id, "error.txt", repr(exc))
        return _error_result(req, f"Verification crashed: {exc}", "engine_error", start, run_id=run_id)
    finally:
        forget_sandbox(sandbox)
        cleanup_verification_sandbox(sandbox)


def _run_gates(
    *,
    sandbox: Path,
    env: Dict[str, str],
    target_file: str,
    module_path: str,
    function_name: str,
    simple_name: str,
    original_codes: Dict[str, str],
    patched_codes: Dict[str, str],
    changed_files: List[str],
    targets_by_file: Dict[str, List[str]],
    module_by_file: Dict[str, str],
    unified_diff: str,
    snap_frozen: Dict[str, str],
    accepted_ids: List[str],
    exclude: List[str],
    baseline: Dict[str, Any],
    ignore: Set[str],
    import_before_map: Dict[str, Dict[str, Any]],
    lint_before_map: Dict[str, Optional[List[Dict[str, Any]]]],
    type_before_map: Dict[str, Optional[List[Dict[str, Any]]]],
    type_check_blocking: bool,
    vibe_timed_out: bool,
    max_diff_lines: int,
    timeout_s: int,
    events: _Events,
) -> tuple[List[Dict[str, Any]], Optional[str], Dict[str, Dict[str, Any]]]:
    """
    Runs the gates in order and stops at the first failure.
    Returns (gates, failure feedback or None, per-test results after the patch).
    """
    gates: List[Dict[str, Any]] = []
    after: Dict[str, Dict[str, Any]] = {}
    allowed_files = set(targets_by_file)

    def record(g: Dict[str, Any]) -> bool:
        gates.append(g)
        events.emit({"type": "gate", **g})
        return g["passed"]

    if not changed_files:
        detail = "The fixer made no change" + (" (it timed out)." if vibe_timed_out else ".")
        record(_gate("changed", "Code changed", False, detail))
        return gates, f"{detail} Edit {target_file} to apply the fix described in the brief.", after
    record(_gate("changed", "Code changed", True, f"{diff_size(unified_diff)} line(s) changed across {len(changed_files)} file(s)."))

    scope_arg: str | Set[str] = target_file if len(allowed_files) == 1 else allowed_files
    ok, violations = verify_tree_integrity(sandbox, snap_frozen, scope_arg, ignore=ignore)
    scope_label = "Only the target file changed" if len(allowed_files) == 1 else "Only allowlisted files changed"
    if not record(_gate("scope", scope_label, ok,
                        f"Only {', '.join(sorted(changed_files))} changed." if ok else "; ".join(violations[:6]))):
        return gates, "Files outside the allowlist were changed (tests are read-only): " + "; ".join(violations[:6]), after

    for rel in changed_files:
        comp = compile_check(sandbox, rel, env)
        if not comp["passed"]:
            record(_gate("compile", "Compiles", False, f"{rel}: {comp['output']}"))
            return gates, f"The patched file {rel} does not compile:\n{comp['output']}", after
    record(_gate("compile", "Compiles", True, "py_compile passed."))

    for rel in changed_files:
        ok, err = verify_signatures_for_functions(original_codes[rel], patched_codes[rel], targets_by_file[rel])
        if not ok:
            record(_gate("signature", "Signature unchanged", False, f"{rel}: {err}"))
            return gates, f"Signature changed in {rel}: {err}", after
    record(_gate("signature", "Signature unchanged", True, "Same parameters, same async/sync."))

    for rel in changed_files:
        ok, err = verify_rest_of_file_untouched_multi(original_codes[rel], patched_codes[rel], targets_by_file[rel])
        if not ok:
            record(_gate("rest_of_file", "Only allowlisted functions changed", False, f"{rel}: {err}"))
            return gates, f"Code outside allowlisted functions in {rel} changed: {err}", after
    rest_label = "Only the target function changed" if len(allowed_files) == 1 and len(targets_by_file[target_file]) == 1 else "Only allowlisted functions changed"
    record(_gate("rest_of_file", rest_label, True, "Everything outside the allowlisted functions is unchanged."))

    size = diff_size(unified_diff)
    ok = size <= max_diff_lines
    if not record(_gate("diff_size", "Patch size", ok, f"{size} changed line(s) (limit {max_diff_lines}).")):
        return gates, f"The patch changes {size} lines; keep it under {max_diff_lines} and focused on the defect.", after

    import_checked = 0
    for rel in changed_files:
        imp_before = import_before_map.get(rel) or {}
        if imp_before.get("passed") and not imp_before.get("skipped"):
            import_checked += 1
            imp = import_check(sandbox, module_by_file[rel], env)
            if not imp["passed"]:
                record(_gate("import", "Module imports", False, f"{rel}: {imp['output']}"))
                return gates, f"`import {module_by_file[rel]}` fails after the patch:\n{imp['output']}", after
    if import_checked:
        record(_gate("import", "Module imports", True, f"All {import_checked} changed module(s) import."))
    else:
        record(_gate("import", "Module imports", True, "Skipped: module(s) did not import before the patch either.",
                     skipped=True))

    lint_ran = False
    new_lint: List[Dict[str, Any]] = []
    for rel in changed_files:
        before_l = lint_before_map.get(rel)
        if before_l is None:
            continue
        lint_ran = True
        res_l = lint_regressions(before_l, lint_findings(sandbox, rel))
        if not res_l["passed"]:
            detail = "; ".join(f"{rel}:{f['line']} {f['code']} {f['message']}" for f in res_l["blocking"][:5])
            record(_gate("lint", "No new undefined names", False, detail))
            return gates, f"The patch introduces errors: {detail}", after
        new_lint.extend(res_l["new"])
    if not lint_ran:
        record(_gate("lint", "No new undefined names", True, "Skipped: ruff unavailable.", skipped=True))
    else:
        detail = "; ".join(f"{f['code']} {f['message']} (line {f['line']})" for f in new_lint[:5]) or "No new pyflakes findings."
        record(_gate("lint", "No new undefined names", True, detail))

    type_ran = False
    new_type_all: List[Dict[str, Any]] = []
    for rel in changed_files:
        before_t = type_before_map.get(rel)
        if before_t is None:
            continue
        type_ran = True
        res_t = type_regressions(before_t, type_findings(sandbox, rel, env), blocking=type_check_blocking)
        if not res_t["skipped"]:
            new_type_all.extend([{**f, "file": rel} for f in res_t["new"]])
            if not res_t["passed"]:
                detail = "; ".join(f"{rel}:{f.get('line') or '?'} {f['code']} {f['message']}" for f in res_t["blocking"][:5])
                record(_gate("type_check", "No new type errors", False, detail))
                return gates, f"The patch introduces type errors: {detail}", after
    if not type_ran:
        record(_gate("type_check", "No new type errors", True, "Skipped: mypy/pyright unavailable.", skipped=True))
    elif new_type_all:
        detail = "; ".join(f"{f['file']}:{f.get('line') or '?'} {f['code']} {f['message']}" for f in new_type_all[:5])
        record(_gate("type_check", "No new type errors", True, f"Warnings (non-blocking): {detail}"))
    else:
        record(_gate("type_check", "No new type errors", True, "No new type errors."))

    if accepted_ids:
        res = run_pytest(sandbox, accepted_ids, env, timeout_s=timeout_s,
                         target_module=module_path, target_function=function_name)
        after = res["tests"]
        failing = [nid for nid in accepted_ids if (after.get(nid) or {}).get("outcome") != "passed"]
        detail = (f"All {len(accepted_ids)} test(s) pass." if not failing else
                  "; ".join(f"{nid}: {failure_line(after.get(nid))}" for nid in failing[:4]))
        if not record(_gate("tests", "Reproduction and context tests pass", not failing, detail)):
            longreprs = "\n\n".join(str((after.get(nid) or {}).get("longrepr") or "")[-1500:] for nid in failing[:3])
            return gates, f"Tests still fail after the patch:\n{detail}\n\n{longreprs}", after
    else:
        record(_gate("tests", "Reproduction and context tests pass", True,
                     "No accepted test for this defect (not reproduced).", skipped=True))

    reg = run_regression_gate(sandbox, env, exclude=exclude, baseline=baseline, timeout_s=timeout_s * 3)
    if not record(_gate("regression", "Existing and saved tests still pass", reg["passed"], reg["summary"],
                        skipped=not reg["ran"])):
        details = "\n\n".join(f"{nid}:\n{str(text)[-1200:]}" for nid, text in list((reg.get("failures") or {}).items())[:3])
        return gates, f"{reg['summary']}\n{details}", after

    if accepted_ids:
        rerun = run_pytest(sandbox, accepted_ids, env, timeout_s=timeout_s,
                           target_module=module_path, target_function=function_name)
        flaky = [nid for nid in accepted_ids if (rerun["tests"].get(nid) or {}).get("outcome") != "passed"]
        if not record(_gate("stability", "Same result on a second run", not flaky,
                            "Stable." if not flaky else f"Changed on re-run: {', '.join(flaky[:4])}")):
            return gates, "The tests pass only some of the time after the patch (flaky): " + ", ".join(flaky[:4]), after
    return gates, None, after


def _summary(level: str, req: VerifyRequest, target_file: str, tests: List[Dict[str, Any]],
             gates: List[Dict[str, Any]], unified_diff: str, calibrated: bool, use_llm: bool) -> str:
    from .pytest_runner import summarize_test_results_with_mistral

    junit = {
        "tests": [{"name": t["nodeid"], "status": "passed" if t.get("after") == "passed" else "failed",
                   "message": None if t.get("after") == "passed" else t.get("after")} for t in tests],
        "total": len(tests),
        "passed_count": sum(1 for t in tests if t.get("after") == "passed"),
        "failed_count": sum(1 for t in tests if t.get("after") != "passed"),
    }
    failed_gate = next((g for g in gates if not g["passed"]), None)
    fallback = (
        f"{'Reproduced the production failure with a test, then fixed it' if calibrated else 'Could not reproduce the failure with a test; patched from the diagnosis'} "
        f"in `{target_file}`. {junit['passed_count']}/{junit['total']} defect test(s) pass; "
        + (f"stopped at gate '{failed_gate['name']}': {failed_gate['detail']}" if failed_gate else
           "all gates passed (scope, compile, signature, import, lint, existing and saved tests).")
    )
    if not use_llm or level == LEVEL_FAILED:
        return fallback
    try:
        regression = next((g for g in gates if g["gate"] == "regression"), None)
        return summarize_test_results_with_mistral(
            test_file_path="tests/autofix", junit_results=junit, failure_traceback=None,
            component_name=req.failing_component, target_file=target_file,
            verification_level=level if level != LEVEL_REPRODUCED else "reproduced_and_fixed",
            unified_diff=unified_diff,
            regression_results={"passed": bool(regression and regression["passed"]),
                                "baseline_passed": 0, "newly_failed_tests": []} if regression else None,
            root_cause=req.root_cause,
        ) or fallback
    except Exception as exc:
        log.warning("[engine] summary failed: %s", exc)
        return fallback
