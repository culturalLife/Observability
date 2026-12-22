"""
app/services/autofix/verification/runs.py
-----------------------------------------
Stored verification runs (backend/data/autofix_runs/<run_id>/).

A run keeps everything a person needs to review and apply a fix, and everything needed
to debug a failed one:

  run.json            request, verdict, target metadata, base-file hash, file list
  files/<repo path>   files to commit on apply: patched target, test, fixture, conftest
  logs/               prompts, Vibe transcripts, pytest output per step

Verification never commits; POST /gitops/apply-fix reads the run by id.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger("mistral_obs.verification.runs")

_RUN_ID = re.compile(r"^[0-9]{8}T[0-9]{6}-[0-9a-f]{8}$")


def _root() -> Path:
    from app.core.config import AUTOFIX_RUNS_DIR

    return Path(AUTOFIX_RUNS_DIR)


def new_run_id() -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"


def run_dir(run_id: str) -> Path:
    if not _RUN_ID.match(run_id or ""):
        raise ValueError(f"Invalid verification run id: {run_id!r}")
    return _root() / run_id


def _safe_child(base: Path, rel: str) -> Path:
    target = (base / rel).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError(f"Path escapes the run folder: {rel!r}")
    return target


def save_text(run_id: str, rel: str, text: str) -> Path:
    path = _safe_child(run_dir(run_id), rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def save_log(run_id: str, name: str, text: str) -> None:
    try:
        save_text(run_id, f"logs/{name}", text or "")
    except Exception as exc:  # logs must never break a run
        log.warning("[runs] Could not save log %s for %s: %s", name, run_id, exc)


def save_repo_file(run_id: str, repo_rel_path: str, text: str) -> None:
    save_text(run_id, f"files/{repo_rel_path}", text)


def read_repo_file(run_id: str, repo_rel_path: str) -> str:
    return _safe_child(run_dir(run_id), f"files/{repo_rel_path}").read_text(encoding="utf-8")


def write_run(run_id: str, data: Dict[str, Any]) -> None:
    save_text(run_id, "run.json", json.dumps(data, indent=2, ensure_ascii=False, default=str))


def load_run(run_id: str) -> Dict[str, Any]:
    path = run_dir(run_id) / "run.json"
    if not path.exists():
        raise FileNotFoundError(f"Verification run {run_id} not found (it may have been pruned).")
    return json.loads(path.read_text(encoding="utf-8"))


def update_run(run_id: str, **fields: Any) -> Dict[str, Any]:
    data = load_run(run_id)
    data.update(fields)
    write_run(run_id, data)
    return data


def prune(keep: Optional[int] = None) -> int:
    """Deletes the oldest unapplied runs beyond `keep`. Returns how many were removed."""
    from app.core.config import AUTOFIX_KEEP_RUNS

    limit = AUTOFIX_KEEP_RUNS if keep is None else keep
    root = _root()
    if not root.exists():
        return 0
    runs = sorted((p for p in root.iterdir() if p.is_dir() and _RUN_ID.match(p.name)), key=lambda p: p.name)
    removed = 0
    for old in runs[:-limit] if limit > 0 else runs:
        try:
            meta = json.loads((old / "run.json").read_text(encoding="utf-8")) if (old / "run.json").exists() else {}
            if meta.get("applied"):
                continue
            shutil.rmtree(old, ignore_errors=True)
            removed += 1
        except Exception as exc:
            log.warning("[runs] Could not prune %s: %s", old, exc)
    return removed


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def elapsed_ms(start: float) -> int:
    return int((time.time() - start) * 1000)
