"""
app/repositories/annotations_repository.py
------------------------------------------
Persistent JSON store for reviewer annotations: a person's rating and note on something the
product produced.

Two kinds of target exist in v1:
  judge_verdict  target_id = execution id of the scanned trace, sub_id = judge id
  fix_card       target_id = trace id of the fix card,  sub_id = "failing_component|anomaly_category"

There is one annotation per target per author; saving again updates it. The service layer
(app/services/evaluation/annotation_service.py) decides what goes in a record.

Stored at <backend_root>/data/annotations.json as {"version": 1, "annotations": [...]}.
An unreadable file is moved to data/archive/ and the store starts empty.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("mistral_obs.repositories.annotations")

SCHEMA_VERSION = 1

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_STORE_FILE = _DATA_DIR / "annotations.json"
_ARCHIVE_DIR = _DATA_DIR / "archive"

TARGET_TYPES = ("judge_verdict", "fix_card")
RATINGS = ("agree", "partial", "disagree")

# Fields update() may set. Identity (id, target, author, created_at) never changes.
_UPDATABLE_FIELDS = frozenset({"rating", "comment", "corrected_verdict", "snapshot", "recheck"})

_lock = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def card_sub_id(failing_component: str, anomaly_category: Optional[str]) -> str:
    """sub_id of a fix card: the same component + category pair Auto-Fix history keys fixes by."""
    return f"{(failing_component or '').strip()}|{(anomaly_category or 'OTHER').strip()}"


# ── Low-level I/O ──────────────────────────────────────────────────────────────

def _write_json(path: Path, data: Any) -> None:
    """Writes atomically (write-then-rename) so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


def _quarantine(reason: str) -> None:
    """Moves an unreadable store aside so the next save does not overwrite it."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = _ARCHIVE_DIR / f"annotations.unreadable.{stamp}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    _STORE_FILE.replace(target)
    log.error("annotations: %s; moved the file to %s and started an empty store", reason, target)


def _load() -> List[Dict[str, Any]]:
    if not _STORE_FILE.exists():
        return []
    try:
        data = json.loads(_STORE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        _quarantine(f"could not parse {_STORE_FILE.name}: {exc}")
        return []
    if isinstance(data, dict) and isinstance(data.get("annotations"), list):
        return data["annotations"]
    _quarantine(f"{_STORE_FILE.name} has an unrecognised shape")
    return []


def _save(annotations: List[Dict[str, Any]]) -> None:
    _write_json(_STORE_FILE, {"version": SCHEMA_VERSION, "annotations": annotations})


# ── Public API ─────────────────────────────────────────────────────────────────

def list_annotations(
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    limit: int = 2000,
) -> List[Dict[str, Any]]:
    """Annotations, most recently updated first, optionally filtered."""
    with _lock:
        annotations = _load()
    if target_type:
        annotations = [a for a in annotations if a.get("target_type") == target_type]
    if target_id:
        annotations = [a for a in annotations if a.get("target_id") == target_id]
    annotations.sort(key=lambda a: a.get("updated_at") or "", reverse=True)
    return annotations[:limit]


def get_annotation(annotation_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        return next((a for a in _load() if a.get("id") == annotation_id), None)


def find(target_type: str, target_id: str, sub_id: str, author: str) -> Optional[Dict[str, Any]]:
    with _lock:
        return next(
            (
                a for a in _load()
                if a.get("target_type") == target_type and a.get("target_id") == target_id
                and a.get("sub_id") == sub_id and a.get("author") == author
            ),
            None,
        )


def upsert(
    *, target_type: str, target_id: str, sub_id: str, author: str, fields: Dict[str, Any]
) -> Tuple[Dict[str, Any], bool]:
    """Creates the author's annotation of a target, or updates it. Returns (record, created)."""
    if target_type not in TARGET_TYPES:
        raise ValueError(f"Unknown target_type {target_type!r}")
    rating = fields.get("rating")
    if rating is not None and rating not in RATINGS:
        raise ValueError(f"Unknown rating {rating!r}")
    changes = {k: v for k, v in fields.items() if k in _UPDATABLE_FIELDS}
    now = _now()
    with _lock:
        annotations = _load()
        for a in annotations:
            if (a.get("target_type"), a.get("target_id"), a.get("sub_id"), a.get("author")) == (
                target_type, target_id, sub_id, author
            ):
                a.update(changes)
                a["updated_at"] = now
                _save(annotations)
                return dict(a), False
        record: Dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "target_type": target_type,
            "target_id": target_id,
            "sub_id": sub_id,
            "rating": None,
            "comment": None,
            "corrected_verdict": None,
            "snapshot": None,
            "recheck": None,
            "author": author,
            "created_at": now,
            "updated_at": now,
            **changes,
        }
        annotations.insert(0, record)
        _save(annotations)
        return dict(record), True


def update(annotation_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    changes = {k: v for k, v in fields.items() if k in _UPDATABLE_FIELDS}
    with _lock:
        annotations = _load()
        for a in annotations:
            if a.get("id") == annotation_id:
                a.update(changes)
                a["updated_at"] = _now()
                _save(annotations)
                return dict(a)
    return None


def delete(annotation_id: str) -> bool:
    with _lock:
        annotations = _load()
        kept = [a for a in annotations if a.get("id") != annotation_id]
        if len(kept) == len(annotations):
            return False
        _save(kept)
        return True
