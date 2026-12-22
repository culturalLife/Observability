"""
app/services/evaluation/judge_input.py
--------------------------------------
The text the judges read for each trace in a batch scan, kept so a reviewer's annotation can
save an exact copy of it.

The scan stores one input per execution (in memory, newest MAX_ENTRIES). When an annotation
is saved after the backend restarted, the input is rebuilt from the trace instead; the copy is
then marked "rebuilt", because the fleet latency baseline in it may have moved since the scan.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, Optional

log = logging.getLogger("mistral_obs.services.judge_input")

MAX_ENTRIES = 500

_cache: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def remember(execution_id: str, trace_id: Optional[str], payload: str) -> None:
    """Stores the judge input a scan built for one execution."""
    with _lock:
        _cache[execution_id] = {
            "text": payload,
            "trace_id": trace_id,
            "source": "scan",
            "built_at": _now(),
        }
        _cache.move_to_end(execution_id)
        while len(_cache) > MAX_ENTRIES:
            _cache.popitem(last=False)


def recall(execution_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        entry = _cache.get(execution_id)
        return dict(entry) if entry else None


def get_or_rebuild(execution_id: str, trace_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    The judge input of an execution: from the last scan when it is still held, otherwise rebuilt
    from the trace. Returns {"text", "trace_id", "source": "scan" | "rebuilt", "built_at"}, or None
    when neither works.
    """
    cached = recall(execution_id)
    if cached:
        return cached
    trace = trace_id or execution_id
    try:
        from app.services.evaluation.trace_eval_service import build_judge_input_for_trace

        built = build_judge_input_for_trace(trace)
    except Exception as exc:
        log.warning("judge_input: could not rebuild the input of %s: %s", trace, exc)
        return None
    if not built:
        return None
    return {"text": built["payload"], "trace_id": built["trace_id"], "source": "rebuilt", "built_at": _now()}


def clear() -> None:
    with _lock:
        _cache.clear()
