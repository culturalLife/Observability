"""
app/services/autofix/vibe_session_tailer.py
-------------------------------------------
Background worker for real-time streaming of Vibe CLI session events and token usage lookup.

Supports both Vibe 3.2.7's unified session store (`<VIBE_HOME>/logs/session/unified/<id>/`)
and legacy session folders (`<VIBE_HOME>/logs/session/session_*/messages.jsonl`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("mistral_obs.services.vibe_session_tailer")


def _safe_live_log(tag: str, msg: str) -> None:
    """Safely emits live streaming logs via standard logger and unbuffered stdout."""
    clean_msg = msg.encode("ascii", errors="replace").decode("ascii")
    log.info("[%s] %s", tag, clean_msg)
    try:
        print(f"[{tag}] {clean_msg}", flush=True)
    except Exception:
        pass


def _emit(event_callback: Optional[Any], event: Dict[str, Any]) -> None:
    if not event_callback:
        return
    try:
        event_callback(event)
    except Exception:
        pass


def _session_root(vibe_home: Optional[Path] = None) -> Path:
    base = Path(vibe_home) if vibe_home else Path(os.path.expanduser("~/.vibe"))
    return base / "logs" / "session"


def _find_session_dir(
    session_root: Path,
    start_timestamp: float,
    *,
    isolated: bool = False,
) -> Tuple[Optional[Path], str]:
    """
    Returns `(session_dir, layout)` where layout is `"unified"` or `"legacy"`.
    When `isolated` is True (per-try VIBE_HOME), any matching directory is accepted.
    """
    cutoff = 0.0 if isolated else start_timestamp - 10.0

    unified_root = session_root / "unified"
    if unified_root.exists():
        dirs = [p for p in unified_root.iterdir() if p.is_dir() and not p.name.startswith(".")]
        candidates = sorted(dirs, key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates and candidates[0].stat().st_mtime >= cutoff:
            return candidates[0], "unified"

    if session_root.exists():
        dirs = [p for p in session_root.glob("session_*") if p.is_dir()]
        candidates = sorted(dirs, key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates and candidates[0].stat().st_mtime >= cutoff:
            return candidates[0], "legacy"

    return None, ""


def _extract_reasoning_text(part: Dict[str, Any]) -> str:
    content = part.get("content")
    if isinstance(content, list):
        chunks = [str(item.get("text") or "") for item in content if isinstance(item, dict)]
        return "\n".join(c for c in chunks if c).strip()
    if isinstance(content, str):
        return content.strip()
    return str(part.get("text") or "").strip()


def _emit_unified_journal_line(raw_line: str, event_callback: Optional[Any]) -> None:
    try:
        record = json.loads(raw_line)
    except json.JSONDecodeError:
        return
    if record.get("type") != "action_result":
        return

    payload = record.get("payload") or {}
    outer = payload.get("result") or {}
    inner = outer.get("result") if isinstance(outer, dict) else None
    if not isinstance(inner, dict):
        return

    parts = inner.get("parts") or []
    for part in parts:
        if not isinstance(part, dict):
            continue
        part_type = part.get("type")
        if part_type == "reasoning":
            text = _extract_reasoning_text(part)
            if text:
                first_sentence = text.split("\n")[0][:160]
                _safe_live_log("Vibe Live Reasoning", first_sentence)
                _emit(event_callback, {"type": "log", "kind": "reasoning", "message": first_sentence})
        elif part_type == "tool_call":
            fn_name = str(part.get("name") or "tool")
            fn_args = part.get("arguments_json") or part.get("arguments") or ""
            preview = f"{fn_name}: {str(fn_args)[:160]}"
            _safe_live_log("Vibe Live ToolCall", preview[:160])
            _emit(event_callback, {"type": "log", "kind": "tool_call", "message": preview})
        elif part_type == "tool_result":
            content = str(part.get("content") or part.get("text") or "").strip()
            if content:
                preview = " ".join(content.split())[:150]
                _safe_live_log("Vibe Live ToolOutput", preview)
                _emit(event_callback, {"type": "log", "kind": "tool_output", "message": preview})


def _emit_legacy_message_line(raw_line: str, event_callback: Optional[Any]) -> None:
    try:
        data = json.loads(raw_line)
    except json.JSONDecodeError:
        return

    role = data.get("role")
    reasoning = (data.get("reasoning_content") or "").strip()
    tool_calls = data.get("tool_calls", [])
    content_str = (data.get("content") or "").strip()

    if reasoning:
        first_sentence = reasoning.split("\n")[0][:160]
        _safe_live_log("Vibe Live Reasoning", first_sentence)
        _emit(event_callback, {"type": "log", "kind": "reasoning", "message": first_sentence})

    if tool_calls:
        for tc in tool_calls:
            fn = tc.get("function", {})
            fn_name = fn.get("name", "tool")
            fn_args = fn.get("arguments", "")
            if isinstance(fn_args, str):
                try:
                    fn_args = json.dumps(json.loads(fn_args))
                except Exception:
                    pass
            elif isinstance(fn_args, dict):
                fn_args = json.dumps(fn_args)
            _safe_live_log("Vibe Live ToolCall", f"{fn_name}: {str(fn_args)[:140]}")
            _emit(event_callback, {"type": "log", "kind": "tool_call", "message": f"{fn_name}: {str(fn_args)[:160]}"})

    if role == "tool" and content_str:
        preview = " ".join(content_str.split())[:150]
        _safe_live_log("Vibe Live ToolOutput", preview)
        _emit(event_callback, {"type": "log", "kind": "tool_output", "message": preview})


def _tail_unified_session(
    session_dir: Path,
    stop_event: threading.Event,
    event_callback: Optional[Any],
) -> None:
    journal_dir = session_dir / "journal"
    processed: Dict[str, int] = {}
    while not stop_event.is_set():
        if journal_dir.exists():
            files: List[Path] = sorted(p for p in journal_dir.glob("*.jsonl") if p.is_file())
            for jf in files:
                key = jf.name
                seen = processed.get(key, 0)
                try:
                    lines = jf.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                while seen < len(lines):
                    raw_line = lines[seen]
                    seen += 1
                    if raw_line.strip():
                        _emit_unified_journal_line(raw_line, event_callback)
                processed[key] = seen
        time.sleep(0.25)


def _tail_legacy_session(
    session_dir: Path,
    stop_event: threading.Event,
    event_callback: Optional[Any],
) -> None:
    msg_file = session_dir / "messages.jsonl"
    processed_lines = 0
    while not stop_event.is_set():
        if msg_file.exists():
            try:
                lines = msg_file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                time.sleep(0.25)
                continue
            while processed_lines < len(lines):
                raw_line = lines[processed_lines]
                processed_lines += 1
                if raw_line.strip():
                    _emit_legacy_message_line(raw_line, event_callback)
        time.sleep(0.25)


def read_session_usage(
    vibe_home: Optional[Path],
    start_timestamp: float = 0.0,
) -> Dict[str, Any]:
    """
    Reads model metadata and token usage from the session's meta.json.
    Returns `{}` when no session metadata or token_usage block is found.
    """
    session_root = _session_root(vibe_home)
    session_dir, _layout = _find_session_dir(
        session_root,
        start_timestamp,
        isolated=vibe_home is not None,
    )
    if not session_dir:
        return {}
    meta_path = session_dir / "meta.json"
    if not meta_path.exists():
        return {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(meta, dict):
        return {}

    usage = meta.get("token_usage") or {}
    cfg = meta.get("config") or {}
    out: Dict[str, Any] = {
        "session_id": meta.get("session_id") or session_dir.name,
        "active_model": cfg.get("active_model"),
        "model_name": cfg.get("model_name"),
    }
    if isinstance(usage, dict):
        inp = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        cached = int(usage.get("cached_input_tokens") or 0)
        total = int(usage.get("total_tokens") or (inp + out_tok))
        out.update({
            "input_tokens": inp,
            "output_tokens": out_tok,
            "cached_input_tokens": cached,
            "total_tokens": total,
        })
    return out


def _tail_vibe_session_events(
    start_timestamp: float,
    stop_event: threading.Event,
    event_callback: Optional[Any] = None,
    vibe_home: Optional[Path] = None,
) -> None:
    """
    Background worker that watches `<VIBE_HOME>/logs/session/unified/<id>/journal/*.jsonl`
    (with fallback to legacy `session_*/messages.jsonl`) and streams reasoning and tool calls.
    """
    session_root = _session_root(vibe_home)
    isolated = vibe_home is not None
    target_session_dir: Optional[Path] = None
    layout = ""
    t0 = time.time()
    # On Windows, launching the Vibe CLI subprocess and initializing its session can take 10-15s.
    while not stop_event.is_set() and (time.time() - t0 < 45):
        target_session_dir, layout = _find_session_dir(session_root, start_timestamp, isolated=isolated)
        if target_session_dir:
            break
        time.sleep(0.3)

    if not target_session_dir:
        _safe_live_log("Vibe Stream", "Warning: Active Vibe session directory not detected within 45s window.")
        return

    _safe_live_log("Vibe Stream", f"Connected to session ({layout}): {target_session_dir.name}")
    _emit(event_callback, {
        "type": "log",
        "kind": "session_connected",
        "message": f"Connected to session: {target_session_dir.name}",
    })

    if layout == "unified":
        _tail_unified_session(target_session_dir, stop_event, event_callback)
    else:
        _tail_legacy_session(target_session_dir, stop_event, event_callback)
