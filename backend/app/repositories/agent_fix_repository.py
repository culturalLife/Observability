"""
app/repositories/agent_fix_repository.py
----------------------------------------
Persistent JSON-file store for agent instruction fixes (Route A of Auto-Fix).

One record per proposal: the candidate instruction sets, the test cases, the scored metric
matrix, the decision, and the applied/previous agent versions needed for rollback.
Instruction texts and matrices are too large for the autofix history store, which keeps a
summary entry linked by `history_entry_id`.

Stored at <backend_root>/data/agent_fix_runs.json.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("mistral_obs.repositories.agent_fix")

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_STORE_FILE = _DATA_DIR / "agent_fix_runs.json"
_MAX_RECORDS = 100

_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> List[Dict[str, Any]]:
    try:
        if _STORE_FILE.exists():
            data = json.loads(_STORE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception as exc:
        log.warning("agent_fix: failed to load store: %s", exc)
    return []


def _save(records: List[Dict[str, Any]]) -> None:
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _STORE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(_STORE_FILE)
    except Exception as exc:
        log.error("agent_fix: failed to save to %s: %s", _STORE_FILE, exc)


def create_record(fields: Dict[str, Any]) -> Dict[str, Any]:
    record = {"id": str(uuid.uuid4()), "created_at": _now(), "updated_at": None, **fields}
    with _lock:
        records = _load()
        records.insert(0, record)
        _save(records[:_MAX_RECORDS])
    return record


def update_record(record_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _lock:
        records = _load()
        for i, r in enumerate(records):
            if r.get("id") == record_id:
                records[i] = {**r, **patch, "updated_at": _now()}
                _save(records)
                return records[i]
    return None


def get_record(record_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        records = _load()
    return next((r for r in records if r.get("id") == record_id), None)


def list_records(
    limit: int = 50, agent_id: Optional[str] = None, trace_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Records newest first, optionally only those for one agent and/or one trace."""
    with _lock:
        records = _load()
    if agent_id:
        records = [r for r in records if r.get("agent_id") == agent_id]
    if trace_id:
        records = [r for r in records if r.get("trace_id") == trace_id]
    return records[:limit]
