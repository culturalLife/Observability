"""
app/repositories/autofix_history_repository.py
----------------------------------------------
Persistent JSON store for Auto-Fix history: one record per fix, each with a timeline.

A fix is identified by trace_id + failing_component + anomaly_category. Proposing the
same fix again adds an attempt to its existing record, unless that record has already
shipped (committed, PR open, or applied to a live agent); then the new proposal starts
a new record.

Only the backend writes records (app/services/autofix/fix_history.py); the browser
reads them. Every status change must be allowed by TRANSITIONS and is appended to the
record's `events` timeline.

Stored at <backend_root>/data/autofix_history.json as {"version": 2, "records": [...]},
newest first. A version 1 file (a bare list the browser used to write) is migrated the
first time it is loaded: the original entries are copied to data/archive/ first.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("mistral_obs.repositories.autofix_history")

SCHEMA_VERSION = 2

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_HISTORY_FILE = _DATA_DIR / "autofix_history.json"
_ARCHIVE_DIR = _DATA_DIR / "archive"

# Longest before/after snippet kept per proposal. Longer ones are cut and flagged `truncated`.
MAX_SNIPPET_CHARS = 20_000

STATUSES = (
    "proposed",
    "verification_passed",
    "verification_failed",
    "verification_unverified",  # patch passed every gate, but no test reproduced the defect
    "committed",        # code fix committed to the dev branch
    "pr_open",          # the dev -> main PR containing the commit is open
    "verified_in_prod", # post-merge traces checked with no matching defect
    "regressed",        # post-merge trace reproduced the defect after merge
    "applied",          # agent instructions uploaded to the live agent (Route A)
    "rolled_back",      # Route A: the previous agent version was restored
    "dismissed",
    "error",            # the last step failed to run (not a failed test: see verification_failed)
)

# Once a record reaches one of these, proposing the same fix again starts a new record.
SHIPPED = frozenset({"committed", "pr_open", "verified_in_prod", "applied"})

_FROM_WORKING = frozenset(
    {"proposed", "verification_passed", "verification_failed", "verification_unverified",
     "committed", "applied", "dismissed", "error"}
)

# Allowed status changes: current status -> statuses it may move to.
TRANSITIONS: Dict[str, frozenset] = {
    "proposed": _FROM_WORKING,
    "verification_passed": _FROM_WORKING,
    "verification_failed": _FROM_WORKING,
    "verification_unverified": _FROM_WORKING,
    "error": _FROM_WORKING,
    "dismissed": frozenset({"proposed"}),
    "committed": frozenset({"committed", "pr_open"}),
    "pr_open": frozenset({"pr_open", "verified_in_prod", "regressed"}),
    "verified_in_prod": frozenset({"verified_in_prod", "regressed"}),
    "regressed": frozenset({"proposed", "verified_in_prod", "regressed"}),
    "applied": frozenset({"rolled_back"}),
    "rolled_back": frozenset(
        {"proposed", "verification_passed", "verification_failed", "verification_unverified",
         "applied", "dismissed", "error"}
    ),
}

# Top-level fields transition() may set. Identity, status, attempts and events are managed here.
_UPDATABLE_FIELDS = frozenset(
    {"target", "target_agent_id", "patch_type", "proposal", "verification", "commit", "pr",
     "prod_verification", "agent_fix_id", "agent_version", "dismiss_reason"}
)


class InvalidTransitionError(ValueError):
    """A status change that TRANSITIONS does not allow."""


_lock = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def fix_key(trace_id: str, failing_component: str, anomaly_category: Optional[str]) -> str:
    """The identity of a fix: one record per key until it ships."""
    return "|".join((p or "").strip() for p in (trace_id, failing_component, anomaly_category or "OTHER"))


def make_event(event: str, status: str, actor: str, detail: Optional[str] = None, at: Optional[str] = None) -> Dict[str, Any]:
    return {"at": at or _now(), "event": event, "status": status, "actor": actor, "detail": detail}


def _clip(text: Optional[str]) -> tuple[str, bool]:
    text = text or ""
    if len(text) > MAX_SNIPPET_CHARS:
        return text[:MAX_SNIPPET_CHARS], True
    return text, False


def make_proposal(
    summary: Optional[str] = None,
    root_cause: Optional[str] = None,
    before: Optional[str] = None,
    after: Optional[str] = None,
) -> Dict[str, Any]:
    """Proposal block of a record. Long snippets are cut and flagged rather than silently dropped."""
    before_txt, before_cut = _clip(before)
    after_txt, after_cut = _clip(after)
    return {
        "summary": summary or None,
        "root_cause": root_cause or None,
        "before": before_txt or None,
        "after": after_txt or None,
        "truncated": before_cut or after_cut,
    }


# ── Low-level I/O ──────────────────────────────────────────────────────────────

def _write_json(path: Path, data: Any) -> None:
    """Writes atomically (write-then-rename) so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


def _archive_path(stem: str) -> Path:
    """A path in data/archive/ that does not overwrite an earlier archive of the same name."""
    path = _ARCHIVE_DIR / f"{stem}.json"
    if path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = _ARCHIVE_DIR / f"{stem}.{stamp}.json"
    return path


def _quarantine(reason: str) -> None:
    """Moves an unreadable history file aside so the next save does not overwrite it."""
    target = _archive_path("autofix_history.unreadable")
    target.parent.mkdir(parents=True, exist_ok=True)
    _HISTORY_FILE.replace(target)
    log.error("autofix_history: %s; moved the file to %s and started an empty history", reason, target)


def _migrate_v1(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from app.services.autofix.fix_history import migrate_v1_entries

    records, archive_doc = migrate_v1_entries(entries)
    archive_file = _archive_path("autofix_history_v1")
    _write_json(archive_file, archive_doc)
    _save(records)
    log.warning(
        "autofix_history: migrated %d v1 entries (%d carried over, the rest archived) — originals in %s",
        len(entries), len(records), archive_file,
    )
    return records


def _load() -> List[Dict[str, Any]]:
    if not _HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(_HISTORY_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        _quarantine(f"could not parse {_HISTORY_FILE.name}: {exc}")
        return []
    if isinstance(data, list):
        return _migrate_v1(data)
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        return data["records"]
    _quarantine(f"{_HISTORY_FILE.name} has an unrecognised shape")
    return []


def _save(records: List[Dict[str, Any]]) -> None:
    _write_json(_HISTORY_FILE, {"version": SCHEMA_VERSION, "records": records})


# ── Public API ─────────────────────────────────────────────────────────────────

def list_records(
    limit: int = 500,
    status: Optional[str] = None,
    route: Optional[str] = None,
    source: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Records, most recently updated first, optionally filtered."""
    with _lock:
        records = _load()
    if status:
        records = [r for r in records if r.get("status") == status]
    if route:
        records = [r for r in records if r.get("route") == route]
    if source:
        records = [r for r in records if r.get("source") == source]
    if trace_id:
        records = [r for r in records if r.get("trace_id") == trace_id]
    records.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)
    return records[:limit]


def get_record(record_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        records = _load()
    return next((r for r in records if r.get("id") == record_id), None)


def find_latest(
    trace_id: str, failing_component: str, anomaly_category: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Newest record for this trace and component. When the category is known it must match too;
    verify and apply requests sometimes omit it, and then trace + component decide.
    """
    with _lock:
        records = _load()
    matches = [
        r for r in records
        if r.get("trace_id") == trace_id
        and r.get("failing_component") == failing_component
        and (not anomaly_category or r.get("anomaly_category") == anomaly_category)
    ]
    return max(matches, key=lambda r: r.get("created_at") or "", default=None)


def create_record(
    *,
    trace_id: str,
    failing_component: str,
    anomaly_category: Optional[str],
    route: str,
    source: str,
    actor: str,
    detail: Optional[str] = None,
    fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Creates a record in status `proposed`, with its first timeline event."""
    now = _now()
    category = anomaly_category or "OTHER"
    record: Dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "fix_key": fix_key(trace_id, failing_component, category),
        "trace_id": trace_id,
        "failing_component": failing_component,
        "anomaly_category": category,
        "route": route,
        "source": source,
        "status": "proposed",
        "attempts": 1,
        "target": None,
        "target_agent_id": None,
        "patch_type": None,
        "proposal": None,
        "verification": None,
        "commit": None,
        "pr": None,
        "agent_fix_id": None,
        "agent_version": None,
        "dismiss_reason": None,
        "events": [make_event("proposed", "proposed", actor, detail, at=now)],
        "created_at": now,
        "updated_at": now,
    }
    record.update({k: v for k, v in (fields or {}).items() if k in _UPDATABLE_FIELDS})
    with _lock:
        records = _load()
        records.insert(0, record)
        _save(records)
    log.info("autofix_history: created %s for %s / %s", record["id"], trace_id, failing_component)
    return record


def transition(
    record_id: str,
    to_status: str,
    *,
    event: str,
    actor: str,
    detail: Optional[str] = None,
    fields: Optional[Dict[str, Any]] = None,
    new_attempt: bool = False,
) -> Dict[str, Any]:
    """
    Moves a record to `to_status`, merges `fields`, and appends a timeline event.
    Raises KeyError if the record does not exist and InvalidTransitionError if the move is not allowed.
    """
    if to_status not in STATUSES:
        raise InvalidTransitionError(f"Unknown status '{to_status}'.")
    with _lock:
        records = _load()
        idx = next((i for i, r in enumerate(records) if r.get("id") == record_id), None)
        if idx is None:
            raise KeyError(record_id)
        record = dict(records[idx])
        current = str(record.get("status"))
        if to_status not in TRANSITIONS.get(current, frozenset()):
            raise InvalidTransitionError(f"A fix in status '{current}' cannot move to '{to_status}'.")
        now = _now()
        record.update({k: v for k, v in (fields or {}).items() if k in _UPDATABLE_FIELDS})
        if new_attempt:
            record["attempts"] = int(record.get("attempts") or 1) + 1
        record["status"] = to_status
        record["events"] = [*record.get("events", []), make_event(event, to_status, actor, detail, at=now)]
        record["updated_at"] = now
        records[idx] = record
        _save(records)
    log.info("autofix_history: %s %s -> %s (%s)", record_id, current, to_status, event)
    return record


def delete_record(record_id: str) -> bool:
    with _lock:
        records = _load()
        kept = [r for r in records if r.get("id") != record_id]
        if len(kept) == len(records):
            return False
        _save(kept)
    return True
