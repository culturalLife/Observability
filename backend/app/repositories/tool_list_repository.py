"""
app/repositories/tool_list_repository.py
----------------------------------------
Persistent JSON-file store for tool lists: where the code of an agent's tools is (real tool replay).

One list per agent and repository. The agent's name is the key, not its id, so an approved list
stays valid when the agent is created again.

Stored at <backend_root>/data/tool_lists.json. Unlike the other stores, a failed write or an
unreadable file raises: a lost approval must not pass unnoticed.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_STORE_FILE = _DATA_DIR / "tool_lists.json"

_lock = threading.Lock()


def _load() -> List[Dict[str, Any]]:
    if not _STORE_FILE.exists():
        return []
    return json.loads(_STORE_FILE.read_text(encoding="utf-8"))


def get_list(repo_path: str, agent_name: str) -> Optional[Dict[str, Any]]:
    with _lock:
        lists = _load()
    return next((x for x in lists if x["repo_path"] == repo_path and x["agent_name"] == agent_name), None)


def save_list(repo_path: str, agent_name: str, tools: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Creates or replaces the list of one agent."""
    entry = {
        "repo_path": repo_path,
        "agent_name": agent_name,
        "tools": tools,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with _lock:
        lists = [x for x in _load() if not (x["repo_path"] == repo_path and x["agent_name"] == agent_name)]
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _STORE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps([entry, *lists], indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_STORE_FILE)
    return entry
