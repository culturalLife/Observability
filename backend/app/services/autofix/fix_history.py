"""
app/services/autofix/fix_history.py
-----------------------------------
Records each Auto-Fix step in the history store (app/repositories/autofix_history_repository.py).

The GitOps routes and the Route A orchestrator call these functions after a step has run;
the browser never writes history. The `record_*` functions swallow their own errors (logged
as warnings): a history problem must never fail the fix step that triggered it.

A step is credited to the signed-in user (app/core/identity.py) unless `actor` is given.
"""

from __future__ import annotations

import functools
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

from app.core.identity import LOCAL_ACTOR, SYSTEM_ACTOR, current_actor
from app.repositories import autofix_history_repository as repo
from app.repositories.autofix_history_repository import SHIPPED, make_event, make_proposal

log = logging.getLogger("mistral_obs.services.fix_history")

ACTOR_SYSTEM = SYSTEM_ACTOR

# Where a finding came from: the judge scan in Auto-Fix Studio, or a bridge from another page.
SOURCES = ("scan", "token_efficiency", "cluster")

T = TypeVar("T")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe(fn: Callable[..., T]) -> Callable[..., Optional[T]]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Optional[T]:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            log.warning("fix_history.%s failed: %s", fn.__name__, exc)
            return None
    return wrapper


def _source(source: Optional[str]) -> str:
    return source if source in SOURCES else "scan"


def _short(text: Any, limit: int = 1000) -> Optional[str]:
    text = str(text or "").strip()
    return text[:limit] or None


# ── Summaries ─────────────────────────────────────────────────────────────────

def verification_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    """Compact verification block from a pytest-engine result (verification_level, tests, gates)."""
    tests = result.get("tests") or []
    gates = result.get("gates") or []
    failed_gate = next((g for g in gates if not g.get("passed")), None)
    detail = result.get("error") or (failed_gate.get("detail") if failed_gate else None) or result.get("verification_label")
    return {
        "passed": bool(result.get("overall_passed")),
        "level": result.get("verification_level"),
        "run_id": result.get("run_id"),
        "checks_passed": sum(1 for g in gates if g.get("passed")),
        "checks_total": len(gates),
        "scenarios_passed": sum(1 for t in tests if t.get("after") == "passed"),
        "scenarios_total": len(tests),
        "reproduced": (result.get("calibration") or {}).get("status") == "reproduced",
        "test_file": result.get("test_file"),
        "warnings": result.get("warnings") or [],
        "duration_ms": result.get("duration_ms"),
        "routing": result.get("routing"),
        "detail": _short(detail),
        "at": _now(),
    }


def _verification_detail(summary: Dict[str, Any]) -> str:
    parts = [f"{summary['checks_passed']}/{summary['checks_total']} gates passed"]
    if summary.get("scenarios_total"):
        parts.append(f"{summary['scenarios_passed']}/{summary['scenarios_total']} tests pass after the fix")
    if summary.get("level") == "unverified_patch":
        parts.append("defect not reproduced — needs review")
    return ", ".join(parts)


def agent_evaluation_summary(evaluation: Dict[str, Any]) -> Dict[str, Any]:
    """Verification block for Route A: the metric-matrix decision stands in for the test run."""
    decision = evaluation.get("decision") or {}
    return {
        "passed": decision.get("decision") not in (None, "KEEP_ORIGINAL"),
        "decision": decision.get("decision"),
        "winner": decision.get("winner"),
        "detail": _short("; ".join(decision.get("reasons") or [])),
        "duration_ms": evaluation.get("duration_ms"),
        "at": evaluation.get("finished_at") or _now(),
    }


def _proposal_fields(proposal: Dict[str, Any]) -> Dict[str, Any]:
    """Record fields from a propose-fix response (or one item of a batch-propose response)."""
    code_fix = proposal.get("code_fix") or {}
    return {
        "target": proposal.get("target_file"),
        "patch_type": proposal.get("patch_type"),
        "proposal": make_proposal(
            summary=code_fix.get("description") or proposal.get("remediation_recommendation"),
            root_cause=proposal.get("root_cause") or proposal.get("verbal_diagnosis"),
            before=code_fix.get("before"),
            after=code_fix.get("after"),
        ),
    }


# ── Shared step logic ─────────────────────────────────────────────────────────

def _propose(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str],
    route: str,
    source: str,
    actor: str,
    fields: Dict[str, Any],
    detail: Optional[str] = None,
) -> Dict[str, Any]:
    """Adds an attempt to the fix's open record, or creates a record if none is open."""
    latest = repo.find_latest(trace_id, failing_component, anomaly_category)
    if latest and latest["status"] not in SHIPPED:
        attempt = int(latest.get("attempts") or 1) + 1
        return repo.transition(
            latest["id"], "proposed",
            event="re_proposed", actor=actor,
            detail=detail or f"Attempt {attempt}",
            fields={**fields, "verification": None, "dismiss_reason": None},
            new_attempt=True,
        )
    return repo.create_record(
        trace_id=trace_id, failing_component=failing_component, anomaly_category=anomaly_category,
        route=route, source=source, actor=actor, detail=detail, fields=fields,
    )


def _open_record(
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str],
    source: Optional[str],
    proposal: Optional[Dict[str, Any]],
    actor: str,
) -> Dict[str, Any]:
    """
    The record a verify/apply step belongs to. A card can reach verify without a recorded
    proposal (a proposal handed over from the Token Efficiency or Anomalies page), so one
    is created from what the step request carries.
    """
    latest = repo.find_latest(trace_id, failing_component, anomaly_category)
    if latest:
        return latest
    return repo.create_record(
        trace_id=trace_id, failing_component=failing_component,
        anomaly_category=anomaly_category or (proposal or {}).get("anomaly_category"),
        route="code", source=_source(source), actor=actor,
        detail="Recorded at verification: the proposal was made outside Auto-Fix Studio.",
        fields=_proposal_fields(proposal or {}),
    )


def _normalize_repo(repo_name: Optional[str]) -> Optional[str]:
    """'https://github.com/o/r/tree/dev' and 'o/r' both become 'o/r'."""
    if not repo_name:
        return None
    parts = repo_name.strip().replace("https://github.com/", "").strip("/").split("/")
    return f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else repo_name.strip()


# ── Code fixes (Route B) ──────────────────────────────────────────────────────

@_safe
def record_proposal(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str],
    proposal: Dict[str, Any],
    source: Optional[str] = None,
    actor: Optional[str] = None,
    detail: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    return _propose(
        trace_id=trace_id, failing_component=failing_component,
        anomaly_category=anomaly_category or proposal.get("anomaly_category"),
        route="code", source=_source(source), actor=actor or current_actor(),
        fields=_proposal_fields(proposal), detail=detail,
    )


@_safe
def record_verification(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str] = None,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    source: Optional[str] = None,
    code_fix: Optional[Dict[str, Any]] = None,
    target_file: Optional[str] = None,
    actor: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Pass/fail from a finished verification, or `error` when the verification itself crashed."""
    proposal = {"code_fix": code_fix or {}, "target_file": target_file, "anomaly_category": anomaly_category}
    record = _open_record(trace_id, failing_component, anomaly_category, source, proposal, actor or current_actor())
    if error is not None or result is None:
        return repo.transition(
            record["id"], "error", event="verification_error", actor=actor or current_actor(),
            detail=_short(error or "Verification returned no result."),
        )
    summary = verification_summary(result)
    if summary["passed"]:
        status = "verification_passed"
    elif summary.get("level") == "unverified_patch":
        status = "verification_unverified"
    else:
        status = "verification_failed"
    return repo.transition(
        record["id"], status, event=status, actor=actor or current_actor(),
        detail=_verification_detail(summary), fields={"verification": summary},
    )


@_safe
def record_commit(
    *,
    trace_id: str,
    failing_component: str,
    result: Dict[str, Any],
    repo_name: Optional[str],
    anomaly_category: Optional[str] = None,
    source: Optional[str] = None,
    proposal: Optional[Dict[str, Any]] = None,
    actor: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """A commit to the dev branch (the response of apply_service.apply_verified_run)."""
    record = _open_record(trace_id, failing_component, anomaly_category, source, proposal, actor or current_actor())
    sha = result.get("commit_sha") or ""
    branch = result.get("branch") or "dev"
    commit = {
        "repo": _normalize_repo(repo_name),
        "branch": branch,
        "sha": sha or None,
        "target_file": result.get("target_file"),
        "files": result.get("files"),
        "verification_run_id": result.get("verification_run_id"),
        "at": _now(),
    }
    return repo.transition(
        record["id"], "committed", event="committed", actor=actor or current_actor(),
        detail=f"Committed {sha[:7] or '(no sha)'} to {branch}", fields={"commit": commit},
    )


@_safe
def record_pr(*, repo_name: Optional[str], result: Dict[str, Any], actor: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    The dev -> main PR carries every commit on dev, so every committed fix for this repo
    moves to pr_open with the same PR.
    """
    target_repo = _normalize_repo(repo_name)
    pr = {
        "url": result.get("pr_url"),
        "number": result.get("pr_number"),
        "title": result.get("pr_title"),
        "at": _now(),
    }
    label = f"PR #{pr['number']}" if pr["number"] else "PR"
    updated: List[Dict[str, Any]] = []
    for record in repo.list_records(limit=10_000, status="committed"):
        if (record.get("commit") or {}).get("repo") != target_repo:
            continue
        updated.append(repo.transition(
            record["id"], "pr_open", event="pr_opened", actor=actor or current_actor(),
            detail=f"{label} opened (dev → main)", fields={"pr": pr},
        ))
    return updated


@_safe
def record_error(
    *,
    trace_id: str,
    failing_component: str,
    step: str,
    error: str,
    anomaly_category: Optional[str] = None,
    actor: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """A step that crashed. Only marks an existing open record; never creates one."""
    latest = repo.find_latest(trace_id, failing_component, anomaly_category)
    if not latest or latest["status"] in SHIPPED or latest["status"] == "dismissed":
        return None
    return repo.transition(
        latest["id"], "error", event=f"{step}_error", actor=actor or current_actor(), detail=_short(error),
    )


def dismiss(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str] = None,
    reason: Optional[str] = None,
    actor: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Dismisses the fix's latest record. Returns None when there is no record.
    Raises InvalidTransitionError when it already shipped.
    """
    latest = repo.find_latest(trace_id, failing_component, anomaly_category)
    if not latest:
        return None
    return repo.transition(
        latest["id"], "dismissed", event="dismissed", actor=actor or current_actor(),
        detail=_short(reason), fields={"dismiss_reason": _short(reason)},
    )


# ── Agent instruction fixes (Route A) ─────────────────────────────────────────

@_safe
def record_agent_proposal(
    run: Dict[str, Any], actor: Optional[str] = None, source: str = "scan"
) -> Optional[Dict[str, Any]]:
    """A new Route A run (agent_fix_repository record) with its candidate instruction sets."""
    candidates = max(0, len(run.get("variants") or []) - 1)
    fields = {
        "target": f"agent:{run['agent_id']}",
        "target_agent_id": run["agent_id"],
        "patch_type": "PROMPT_INSTRUCTION_FIX",
        "agent_fix_id": run["id"],
        "proposal": make_proposal(
            summary=f"{candidates} candidate instruction set(s) for {run.get('agent_name') or run['agent_id']}",
            root_cause=run.get("root_cause"),
        ),
    }
    return _propose(
        trace_id=run["trace_id"], failing_component=run["failing_component"],
        anomaly_category=run.get("anomaly_category"), route="agent", source=_source(source),
        actor=actor or current_actor(), fields=fields,
    )


def _agent_transition(history_id: Optional[str], to_status: str, **kwargs: Any) -> Optional[Dict[str, Any]]:
    if not history_id:
        return None
    return repo.transition(history_id, to_status, **kwargs)


@_safe
def record_agent_evaluation(history_id: Optional[str], evaluation: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    summary = agent_evaluation_summary(evaluation)
    status = "verification_passed" if summary["passed"] else "verification_failed"
    return _agent_transition(
        history_id, status, event=status, actor=current_actor(),
        detail=f"Metric matrix decision: {summary['decision']}", fields={"verification": summary},
    )


@_safe
def record_agent_error(history_id: Optional[str], error: str) -> Optional[Dict[str, Any]]:
    return _agent_transition(
        history_id, "error", event="evaluation_error", actor=current_actor(), detail=_short(error),
    )


@_safe
def record_agent_applied(history_id: Optional[str], applied: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    version = {"applied_version": applied.get("applied_version"), "previous_version": applied.get("previous_version")}
    return _agent_transition(
        history_id, "applied", event="applied",
        actor=ACTOR_SYSTEM if applied.get("auto") else current_actor(),
        detail=(
            f"Uploaded candidate {applied.get('variant_id')} as agent version {applied.get('applied_version')}"
            + (" automatically" if applied.get("auto") else "")
        ),
        fields={"agent_version": version},
    )


@_safe
def record_agent_rolled_back(history_id: Optional[str], rolled_back: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return _agent_transition(
        history_id, "rolled_back", event="rolled_back", actor=current_actor(),
        detail=f"Restored agent version {rolled_back.get('to_version')}",
    )


# ── Migration from the v1 history file ────────────────────────────────────────

def _record_from_agent_run(entry: Dict[str, Any], run: Dict[str, Any], migrated_at: str) -> Dict[str, Any]:
    """Rebuilds a v1 Route A entry from its run record, which holds the real outcome."""
    candidates = max(0, len(run.get("variants") or []) - 1)
    created = run.get("created_at") or entry.get("timestamp") or migrated_at
    status = "proposed"
    events = [make_event(
        "proposed", "proposed", LOCAL_ACTOR,
        f"{candidates} candidate instruction set(s) for {run.get('agent_name')}", at=created,
    )]
    verification = None
    agent_version = None

    evaluation = run.get("evaluation") or {}
    if (evaluation.get("decision") or {}).get("decision"):
        verification = agent_evaluation_summary(evaluation)
        status = "verification_passed" if verification["passed"] else "verification_failed"
        events.append(make_event(
            status, status, LOCAL_ACTOR, f"Metric matrix decision: {verification['decision']}",
            at=verification["at"],
        ))
    applied = run.get("applied")
    if applied:
        status = "applied"
        agent_version = {"applied_version": applied.get("applied_version"), "previous_version": applied.get("previous_version")}
        events.append(make_event(
            "applied", "applied", ACTOR_SYSTEM if applied.get("auto") else LOCAL_ACTOR,
            f"Uploaded candidate {applied.get('variant_id')} as agent version {applied.get('applied_version')}",
            at=applied.get("applied_at") or created,
        ))
    rolled_back = run.get("rolled_back")
    if rolled_back:
        status = "rolled_back"
        events.append(make_event(
            "rolled_back", "rolled_back", LOCAL_ACTOR,
            f"Restored agent version {rolled_back.get('to_version')}", at=rolled_back.get("at") or created,
        ))
    if run.get("status") == "failed":
        status = "error"
        events.append(make_event("evaluation_error", "error", LOCAL_ACTOR, "The evaluation did not finish.", at=created))
    events.append(make_event(
        "migrated", status, ACTOR_SYSTEM,
        "Rebuilt from the Route A run record when Auto-Fix history moved to one record per fix.",
        at=migrated_at,
    ))
    category = run.get("anomaly_category") or entry.get("anomaly_category") or "OTHER"
    return {
        "id": entry["id"],   # agent_fix_runs.json links to this id (history_entry_id)
        "fix_key": repo.fix_key(run["trace_id"], run["failing_component"], category),
        "trace_id": run["trace_id"],
        "failing_component": run["failing_component"],
        "anomaly_category": category,
        "route": "agent",
        "source": "scan",
        "status": status,
        "attempts": 1,
        "target": f"agent:{run['agent_id']}",
        "target_agent_id": run["agent_id"],
        "patch_type": "PROMPT_INSTRUCTION_FIX",
        "proposal": make_proposal(
            summary=f"{candidates} candidate instruction set(s) for {run.get('agent_name')}",
            root_cause=run.get("root_cause"),
        ),
        "verification": verification,
        "commit": None,
        "pr": None,
        "agent_fix_id": run["id"],
        "agent_version": agent_version,
        "dismiss_reason": None,
        "events": events,
        "created_at": created,
        "updated_at": events[-2]["at"] if len(events) > 1 else created,
    }


def migrate_v1_entries(entries: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Converts v1 history entries. Returns (records to keep, archive document).

    v1 entries were written by the browser and their status and verification fields are not
    reliable, so they are archived. The exception is Route A entries: their outcome is kept in
    agent_fix_runs.json, so they are rebuilt from those run records and carried over. The
    archive holds every v1 entry, each marked "kept" or "archived".
    """
    from app.repositories import agent_fix_repository

    migrated_at = _now()
    runs = {
        r["history_entry_id"]: r
        for r in agent_fix_repository.list_records(limit=100_000)
        if r.get("history_entry_id")
    }
    records: List[Dict[str, Any]] = []
    marked: List[Dict[str, Any]] = []
    for entry in entries:
        run = runs.get(entry.get("id"))
        keep = entry.get("source") == "agent_instruction_eval" and run is not None
        if keep:
            records.append(_record_from_agent_run(entry, run, migrated_at))
        marked.append({**entry, "migration": "kept" if keep else "archived"})
    records.sort(key=lambda r: r["updated_at"], reverse=True)
    archive_doc = {
        "archived_at": migrated_at,
        "schema_version": 1,
        "note": (
            "Auto-Fix history before the one-record-per-fix rework. Entries marked 'kept' were "
            "rebuilt from agent_fix_runs.json; entries marked 'archived' were not carried over "
            "because their status and verification fields were written unreliably by the browser."
        ),
        "entries": marked,
    }
    return records, archive_doc
