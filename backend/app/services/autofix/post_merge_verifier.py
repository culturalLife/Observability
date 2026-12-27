"""
app/services/autofix/post_merge_verifier.py
-------------------------------------------
Post-merge verification loop for Auto-Fix Route B history records.

Checks whether a fix's PR has merged, then inspects Mistral Observability spans recorded
after `merged_at` for the same component and failure fingerprint:
  - matching_failures > 0                  -> status `regressed`
  - matching_failures == 0 and enough runs -> status `verified_in_prod`
  - PR open or fewer than min_traces       -> stays `pr_open` with progress saved
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.identity import SYSTEM_ACTOR
from app.repositories import autofix_history_repository as repo
from app.services.autofix.apply_service import get_pr_merge_info
from app.services.autofix.verification import runs as verification_runs

log = logging.getLogger("mistral_obs.services.post_merge_verifier")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _short_type(name: Any) -> str:
    return str(name or "").rsplit(".", 1)[-1].strip().lower()


def _extract_fingerprint(record: Dict[str, Any]) -> Dict[str, Any]:
    """Reads the failure fingerprint from the stored verification run, else from the record."""
    run_id = ((record.get("verification") or {}).get("run_id")
              or (record.get("commit") or {}).get("verification_run_id"))
    expected: Dict[str, Any] = {}
    if run_id:
        try:
            run = verification_runs.load_run(str(run_id))
            expected = (((run.get("result") or {}).get("calibration") or {}).get("expected") or {})
        except (FileNotFoundError, ValueError):
            expected = {}
    return {
        "failing_component": str(record.get("failing_component") or "").strip(),
        "kind": str(expected.get("kind") or "").strip().lower(),
        "exc_type": _short_type(expected.get("exc_type")),
        "anomaly_category": str(record.get("anomaly_category") or "").strip(),
    }


def _span_attrs(span: Dict[str, Any]) -> Dict[str, Any]:
    attrs = span.get("attributes")
    return attrs if isinstance(attrs, dict) else {}


def _span_start(span: Dict[str, Any]) -> Optional[datetime]:
    for key in ("start_time", "startTime", "timestamp", "created_at"):
        dt = _parse_iso(span.get(key))
        if dt:
            return dt
    return None


def _span_is_error(span: Dict[str, Any]) -> bool:
    attrs = _span_attrs(span)
    status = str(span.get("status_code") or span.get("status") or attrs.get("status_code") or "").upper()
    if "ERROR" in status or "FAIL" in status:
        return True
    return bool(attrs.get("error.type") or attrs.get("exception.type"))


def _span_matches_component(span: Dict[str, Any], component: str) -> bool:
    if not component:
        return False
    target = component.lower()
    attrs = _span_attrs(span)
    candidates = (
        span.get("name"),
        span.get("span_name"),
        attrs.get("gen_ai.activity.name"),
        attrs.get("gen_ai.agent.name"),
        attrs.get("tool.name"),
    )
    return any(str(c or "").strip().lower() == target for c in candidates)


def _span_matches_defect(span: Dict[str, Any], fp: Dict[str, Any]) -> bool:
    if not _span_is_error(span):
        return False
    exc_type = fp.get("exc_type") or ""
    if fp.get("kind") == "crash" and exc_type:
        attrs = _span_attrs(span)
        actual_exc = _short_type(attrs.get("exception.type") or attrs.get("error.type"))
        if actual_exc:
            return actual_exc == exc_type
        msg = str(span.get("status_message") or attrs.get("exception.message") or "").lower()
        return exc_type in msg
    return True


def _fetch_post_merge_spans(component: str, lookback_hours: int) -> List[Dict[str, Any]]:
    from app.integrations.mistral.observability import quote_search_value, search_spans_raw

    days_back = max(1, math.ceil(lookback_hours / 24))
    expr = f"name = {quote_search_value(component)}"
    return search_spans_raw(expr, page_size=100, days_back=days_back)


def verify_record(
    record: Dict[str, Any],
    *,
    min_traces: int = 3,
    lookback_hours: int = 72,
) -> Dict[str, Any]:
    """Checks one history record against its PR merge status and post-merge spans."""
    record_id = str(record.get("id") or "")
    pr = record.get("pr") or {}
    commit = record.get("commit") or {}
    pr_number = pr.get("number")
    target_repo = commit.get("repo")

    if record.get("route") != "code":
        return {"record_id": record_id, "outcome": "skipped", "status": record.get("status"), "detail": "Not a code fix."}
    if not pr_number or not target_repo:
        return {"record_id": record_id, "outcome": "skipped", "status": record.get("status"), "detail": "Missing PR number or repo."}

    merge_info = get_pr_merge_info(target_repo, int(pr_number))
    if not merge_info.get("merged"):
        prod = {
            "checked_at": _now(),
            "pr_merged": False,
            "merged_at": None,
            "traces_checked": 0,
            "matching_failures": 0,
            "sample_trace_ids": [],
            "verdict": "pending_merge",
            "detail": f"PR #{pr_number} is not merged yet ({merge_info.get('state')}).",
        }
        updated = repo.transition(
            record_id,
            record["status"],
            event="prod_check_pending_merge",
            actor=SYSTEM_ACTOR,
            detail=prod["detail"],
            fields={"prod_verification": prod},
        )
        return {"record_id": record_id, "outcome": "pending_merge", "status": updated["status"], "prod_verification": prod}

    merged_at_str = merge_info.get("merged_at")
    merged_at = _parse_iso(merged_at_str)
    fp = _extract_fingerprint(record)
    component = fp["failing_component"]
    spans = _fetch_post_merge_spans(component, lookback_hours)

    seen_traces: set[str] = set()
    failing_trace_ids: List[str] = []
    matching_failures = 0
    for span in spans:
        if not _span_matches_component(span, component):
            continue
        start_dt = _span_start(span)
        if merged_at and start_dt and start_dt < merged_at:
            continue
        tid = str(span.get("trace_id") or span.get("span_id") or "")
        if tid:
            seen_traces.add(tid)
        if _span_matches_defect(span, fp):
            matching_failures += 1
            if tid and tid not in failing_trace_ids and len(failing_trace_ids) < 5:
                failing_trace_ids.append(tid)

    traces_checked = len(seen_traces)
    if matching_failures > 0:
        new_status = "regressed"
        verdict = "regressed"
        event = "regressed"
        detail = f"Found {matching_failures} matching failure(s) in {traces_checked} post-merge trace(s) for `{component}`."
    elif traces_checked >= max(1, min_traces) or record.get("status") == "verified_in_prod":
        new_status = "verified_in_prod"
        verdict = "verified_in_prod"
        event = "verified_in_prod"
        detail = f"Checked {traces_checked} post-merge trace(s) for `{component}` with 0 matching failures."
    else:
        new_status = str(record["status"])
        verdict = "waiting_for_traces"
        event = "prod_check_waiting"
        detail = f"Only {traces_checked}/{min_traces} post-merge trace(s) observed for `{component}` so far."

    prod = {
        "checked_at": _now(),
        "pr_merged": True,
        "merged_at": merged_at_str,
        "traces_checked": traces_checked,
        "matching_failures": matching_failures,
        "sample_trace_ids": failing_trace_ids,
        "verdict": verdict,
        "detail": detail,
    }
    updated = repo.transition(
        record_id,
        new_status,
        event=event,
        actor=SYSTEM_ACTOR,
        detail=detail,
        fields={"prod_verification": prod},
    )
    log.info("[post_merge_verifier] %s -> %s (%s)", record_id, updated["status"], verdict)
    return {"record_id": record_id, "outcome": verdict, "status": updated["status"], "prod_verification": prod}


def verify_open_records(
    *,
    record_id: Optional[str] = None,
    min_traces: int = 3,
    lookback_hours: int = 72,
) -> Dict[str, Any]:
    """Checks one record by id, or every `pr_open` / `verified_in_prod` code record."""
    if record_id:
        record = repo.get_record(record_id)
        if not record:
            raise LookupError(f"History record {record_id!r} not found")
        targets = [record]
    else:
        targets = (
            repo.list_records(limit=500, status="pr_open", route="code")
            + repo.list_records(limit=500, status="verified_in_prod", route="code")
        )

    results: List[Dict[str, Any]] = []
    for rec in targets:
        try:
            results.append(verify_record(rec, min_traces=min_traces, lookback_hours=lookback_hours))
        except Exception as exc:
            log.warning("[post_merge_verifier] Check failed for %s: %s", rec.get("id"), exc)
            results.append({
                "record_id": rec.get("id"),
                "outcome": "error",
                "status": rec.get("status"),
                "detail": str(exc),
            })
    return {
        "checked": len(results),
        "verified_in_prod": sum(1 for r in results if r.get("outcome") == "verified_in_prod"),
        "regressed": sum(1 for r in results if r.get("outcome") == "regressed"),
        "results": results,
    }
