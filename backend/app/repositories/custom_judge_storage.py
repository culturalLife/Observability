"""
app/repositories/custom_judge_storage.py
----------------------------------------
File-based persistence for non-Mistral external judges in JSON format.
Ensures external judges survive server restarts and seamlessly merge with native judges.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("mistral_obs.services.custom_judge_storage")

_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_STORAGE_FILE = _DATA_DIR / "custom_judges.json"


def _ensure_storage() -> None:
    """Ensures data directory and custom_judges.json exist."""
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not _STORAGE_FILE.exists():
        _STORAGE_FILE.write_text("[]", encoding="utf-8")


def load_custom_judges() -> List[Dict[str, Any]]:
    """Loads all persisted custom judges."""
    _ensure_storage()
    try:
        data = json.loads(_STORAGE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        return []
    except Exception as exc:
        log.error("Failed to load custom judges from %s: %s", _STORAGE_FILE, exc)
        return []


def get_custom_judge(judge_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves a single custom judge by ID."""
    judges = load_custom_judges()
    for j in judges:
        if j.get("id") == judge_id:
            return j
    return None


def save_custom_judge(judge_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Saves a new custom judge or updates an existing one.
    """
    _ensure_storage()
    judges = load_custom_judges()

    judge_id = judge_data.get("id")
    now_iso = datetime.now(timezone.utc).isoformat()

    if not judge_id:
        judge_id = f"custom_jdg_{uuid.uuid4().hex[:12]}"
        judge_data["id"] = judge_id
        judge_data["created_at"] = now_iso

    judge_data["updated_at"] = now_iso
    judge_data["is_custom_provider"] = True

    # Check if already exists for update
    existing_idx = None
    for idx, j in enumerate(judges):
        if j.get("id") == judge_id:
            existing_idx = idx
            break

    if existing_idx is not None:
        judges[existing_idx] = judge_data
    else:
        judges.append(judge_data)

    try:
        _STORAGE_FILE.write_text(json.dumps(judges, indent=2), encoding="utf-8")
    except Exception as exc:
        log.error("Failed to save custom judge %s: %s", judge_id, exc)
        raise

    return judge_data


def delete_custom_judge(judge_id: str) -> bool:
    """Deletes a custom judge by ID. Returns True if deleted, False if not found."""
    _ensure_storage()
    judges = load_custom_judges()
    initial_len = len(judges)
    judges = [j for j in judges if j.get("id") != judge_id]

    if len(judges) < initial_len:
        try:
            _STORAGE_FILE.write_text(json.dumps(judges, indent=2), encoding="utf-8")
            return True
        except Exception as exc:
            log.error("Failed to update storage after deleting %s: %s", judge_id, exc)
            raise
    return False
