"""
app/services/autofix/post_merge_verifier.py
-------------------------------------------
Post-merge verification loop for Auto-Fix Route B history records.

Checks whether a fix's PR has merged, waits for the deploy (AUTOFIX_PROD_WAIT_MINUTES), then
inspects the component's Mistral Observability spans that started after the wait. Verdicts:
  - regressed          the original exception appeared again           -> status `regressed`
  - verified_in_prod   at least min_traces clean traces, none failing -> status `verified_in_prod`
  - pending_merge, waiting_for_deploy, waiting_for_traces             -> status unchanged
  - cannot_confirm     spans cannot answer the question               -> status unchanged

Only crashes can be decided: a wrong output or a slow run finishes without an error on the
span, so an error-free trace says nothing about logic and latency defects.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.core.identity import SYSTEM_ACTOR
from app.repositories import autofix_history_repository as repo
from app.services.autofix.apply_service import get_pr_merge_info
from app.services.autofix.verification import runs as verification_runs
from app.services.autofix.verification.fingerprint import _messages_match
from app.services.autofix.verification.replay import _is_error, _name, _split_exception

log = logging.getLogger("mistral_obs.services.post_merge_verifier")

_MAX_SPAN_PAGES = 10  # 100 spans each, newest first


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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
    return str(name or "").rsplit(".", 1)[-1].strip()


def _extract_fingerprint(record: Dict[str, Any]) -> Dict[str, str]:
    """The failure to look for, from the stored verification run (empty kind when it is gone)."""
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
        "kind": str(expected.get("kind") or "").strip().lower(),
        "exc_type": _short_type(expected.get("exc_type")),
        "exc_message": str(expected.get("exc_message") or "").strip(),
    }


def _undecidable_reason(fp: Dict[str, str]) -> Optional[str]:
    """Why spans cannot show whether this defect is gone, or None when they can."""
    kind = fp["kind"]
    if kind in ("logic", "latency"):
        what = "wrong-output" if kind == "logic" else "latency"
        return f"This is a {what} defect, which leaves no error on the span. Check recent traces by hand."
    if kind != "crash" or not fp["exc_type"]:
        return "The original exception is not on record, so there is nothing to compare new failures with."
    return None


def _component_needle(component: str) -> str:
    return component.replace("tool:", "").replace("agent::", "").strip()


def _span_matches_component(span: Dict[str, Any], component: str) -> bool:
    """True when the component is a whole word of a span name ('step X', 'execute_tool X')."""
    needle = _component_needle(component)
    if not needle:
        return False
    attrs = span.get("span_attributes") or {}
    pattern = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)", re.IGNORECASE)
    names = (
        _name(span),
        span.get("tool_name") or attrs.get("gen_ai.tool.name"),
        span.get("agent_name") or attrs.get("gen_ai.agent.name"),
        attrs.get("gen_ai.activity.name"),
    )
    return any(pattern.search(str(n)) for n in names if n)


def _failure_match(span: Dict[str, Any], fp: Dict[str, str]) -> str:
    """
    Compares an error span with the original crash: "same", "different" or "unknown".
    Many spans carry only a generic code (`step_failed`) and a message instead of an exception
    class; those are "unknown" unless the message identifies the original failure.
    """
    attrs = span.get("span_attributes") or {}
    expected = fp["exc_type"].lower()
    message = str(attrs.get("exception.message") or span.get("status_message") or "")
    actual = _short_type(attrs.get("exception.type") or _split_exception(message)[0]).lower()
    if actual and actual == expected:
        return "same"
    if fp["exc_message"] and _messages_match(message, fp["exc_message"]):
        return "same"
    if re.search(rf"(?<!\w){re.escape(expected)}(?!\w)", message.lower()):
        return "same"
    # A recorded code such as `step_failed` is not a class, so a class name cannot rule it out.
    expected_is_class = not ("_" in expected and fp["exc_type"].islower())
    return "different" if actual and expected_is_class else "unknown"


def _fetch_post_merge_spans(component: str, since: datetime) -> List[Dict[str, Any]]:
    from app.integrations.mistral.observability import quote_search_value, search_spans_raw

    like = quote_search_value(f"%{_component_needle(component)}%")
    fields = ("span_name", "tool_name", "agent_name", "span_attributes['gen_ai.activity.name']")
    expr = "(" + " OR ".join(f"{f} ILIKE '{like}'" for f in fields) + ")"
    return search_spans_raw(expr, page_size=100, from_=since, max_pages=_MAX_SPAN_PAGES)


def verify_record(
    record: Dict[str, Any],
    *,
    min_traces: int = 3,
    lookback_hours: int = 72,
    wait_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Checks one history record against its PR merge status and post-merge spans."""
    from app.core.config import AUTOFIX_PROD_WAIT_MINUTES

    record_id = str(record.get("id") or "")
    status = record.get("status")
    pr_number = (record.get("pr") or {}).get("number")
    target_repo = (record.get("commit") or {}).get("repo")
    component = str(record.get("failing_component") or "").strip()

    if record.get("route") != "code":
        return {"record_id": record_id, "outcome": "skipped", "status": status, "detail": "Not a code fix."}
    if not pr_number or not target_repo:
        return {"record_id": record_id, "outcome": "skipped", "status": status, "detail": "Missing PR number or repo."}

    now = _utcnow()
    wait = AUTOFIX_PROD_WAIT_MINUTES if wait_minutes is None else max(0, wait_minutes)
    merge_info = get_pr_merge_info(target_repo, int(pr_number))
    prod: Dict[str, Any] = {
        "checked_at": now.isoformat(),
        "pr_merged": bool(merge_info.get("merged")),
        "merged_at": merge_info.get("merged_at") if merge_info.get("merged") else None,
        "wait_minutes": wait,
        "counted_from": None,
        "traces_checked": 0,
        "matching_failures": 0,
        "sample_trace_ids": [],
    }

    def finish(verdict: str, event: str, detail: str, new_status: Optional[str] = None) -> Dict[str, Any]:
        prod.update(verdict=verdict, detail=detail)
        updated = repo.transition(
            record_id, new_status or str(status), event=event, actor=SYSTEM_ACTOR,
            detail=detail, fields={"prod_verification": prod},
        )
        log.info("[post_merge_verifier] %s -> %s (%s)", record_id, updated["status"], verdict)
        return {"record_id": record_id, "outcome": verdict, "status": updated["status"], "prod_verification": prod}

    if not prod["pr_merged"]:
        return finish("pending_merge", "prod_check_pending_merge",
                      f"PR #{pr_number} is not merged yet ({merge_info.get('state')}).")

    fp = _extract_fingerprint(record)
    reason = _undecidable_reason(fp)
    if reason:
        return finish("cannot_confirm", "prod_check_unconfirmed", reason)

    merged_at = _parse_iso(prod["merged_at"])
    if merged_at is None:
        raise ValueError(f"GitHub returned no merge time for PR #{pr_number}.")
    count_from = merged_at + timedelta(minutes=wait)
    prod["counted_from"] = count_from.isoformat()
    if now < count_from:
        return finish("waiting_for_deploy", "prod_check_waiting_deploy",
                      f"PR #{pr_number} merged; traces count from {count_from:%Y-%m-%d %H:%M} UTC "
                      f"({wait} min after the merge).")

    since = max(count_from, now - timedelta(hours=lookback_hours))
    seen: set[str] = set()
    failing: List[str] = []
    unidentified: set[str] = set()
    for span in _fetch_post_merge_spans(component, since):
        started = _parse_iso(span.get("start_time"))
        tid = str(span.get("trace_id") or "")
        if not tid or started is None or started < since or not _span_matches_component(span, component):
            continue
        seen.add(tid)
        if not _is_error(span):
            continue
        match = _failure_match(span, fp)
        if match == "same" and tid not in failing:
            failing.append(tid)
        elif match == "unknown":
            unidentified.add(tid)

    unidentified -= set(failing)
    clean = len(seen) - len(failing) - len(unidentified)
    prod.update(traces_checked=len(seen), matching_failures=len(failing), sample_trace_ids=failing[:5])
    if failing:
        return finish("regressed", "regressed",
                      f"{fp['exc_type']} appeared again in {len(failing)} of {len(seen)} post-merge trace(s) "
                      f"for `{component}`.", "regressed")
    if unidentified:
        prod["sample_trace_ids"] = sorted(unidentified)[:5]
        return finish("cannot_confirm", "prod_check_unconfirmed",
                      f"{len(unidentified)} of {len(seen)} post-merge trace(s) for `{component}` failed without a "
                      f"recognisable exception, so they may or may not be the original {fp['exc_type']}.")
    if clean >= max(1, min_traces) or status == "verified_in_prod":
        return finish("verified_in_prod", "verified_in_prod",
                      f"Checked {len(seen)} post-merge trace(s) for `{component}`; {fp['exc_type']} did not appear.",
                      "verified_in_prod")
    return finish("waiting_for_traces", "prod_check_waiting",
                  f"Only {clean}/{min_traces} post-merge trace(s) observed for `{component}` so far.")


def verify_open_records(
    *,
    record_id: Optional[str] = None,
    min_traces: int = 3,
    lookback_hours: int = 72,
    wait_minutes: Optional[int] = None,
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
            results.append(verify_record(
                rec, min_traces=min_traces, lookback_hours=lookback_hours, wait_minutes=wait_minutes,
            ))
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
