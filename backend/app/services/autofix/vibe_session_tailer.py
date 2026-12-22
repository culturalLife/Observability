"""
app/services/autofix/vibe_session_tailer.py
-------------------------------------------
Background worker for real-time streaming of Vibe CLI session events.

Watches ~/.vibe/logs/session/*.jsonl and streams the agent's reasoning, tool calls and
tool output as "log" events. Progress steps come from the verification engine, not from here.
"""

from __future__ import annotations

import json
import logging
import os
import time
import threading
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("mistral_obs.services.vibe_session_tailer")


def _safe_live_log(tag: str, msg: str) -> None:
    """Safely emits live streaming logs via standard logger and unbuffered stdout."""
    clean_msg = msg.encode("ascii", errors="replace").decode("ascii")
    log.info("[%s] %s", tag, clean_msg)
    try:
        print(f"[{tag}] {clean_msg}", flush=True)
    except Exception:
        pass


def _tail_vibe_session_events(
    start_timestamp: float,
    stop_event: threading.Event,
    event_callback: Optional[Any] = None,
) -> None:
    """
    Background worker that watches ~/.vibe/logs/session/*.jsonl in real-time
    and safely streams reasoning, tool calls, and test assertions.
    """
    session_root = Path(os.path.expanduser("~/.vibe/logs/session"))
    target_session_dir = None
    t0 = time.time()
    # On Windows, launching the Vibe CLI subprocess and initializing its session can take 10-15s.
    # Allow up to 45s for the new session directory to appear on disk.
    while not stop_event.is_set() and (time.time() - t0 < 45):
        if session_root.exists():
            dirs = [p for p in session_root.glob("session_*") if p.is_dir()]
            candidates = sorted(dirs, key=lambda p: p.stat().st_mtime, reverse=True)
            if candidates and candidates[0].stat().st_mtime >= start_timestamp - 10.0:
                target_session_dir = candidates[0]
                break
        time.sleep(0.3)

    if not target_session_dir:
        _safe_live_log("Vibe Stream", "Warning: Active Vibe session directory not detected within 45s window.")
        return

    msg_file = target_session_dir / "messages.jsonl"
    processed_lines = 0
    _safe_live_log("Vibe Stream", f"Connected to session: {target_session_dir.name}")
    if event_callback:
        try:
            event_callback({
                "type": "log",
                "kind": "session_connected",
                "message": f"Connected to session: {target_session_dir.name}",
            })
        except Exception:
            pass

    while not stop_event.is_set():
        if msg_file.exists():
            try:
                content = msg_file.read_text(encoding="utf-8", errors="replace")
                lines = content.splitlines()
                while processed_lines < len(lines):
                    raw_line = lines[processed_lines]
                    processed_lines += 1
                    if not raw_line.strip():
                        continue
                    try:
                        data = json.loads(raw_line)
                        role = data.get("role")
                        reasoning = (data.get("reasoning_content") or "").strip()
                        tool_calls = data.get("tool_calls", [])
                        content_str = (data.get("content") or "").strip()

                        if reasoning:
                            first_sentence = reasoning.split("\n")[0][:160]
                            _safe_live_log("Vibe Live Reasoning", first_sentence)
                            if event_callback:
                                try:
                                    event_callback({
                                        "type": "log",
                                        "kind": "reasoning",
                                        "message": first_sentence,
                                    })
                                except Exception:
                                    pass

                        if tool_calls:
                            for tc in tool_calls:
                                fn = tc.get("function", {})
                                fn_name = fn.get("name", "tool")
                                fn_args = fn.get("arguments", "")
                                fn_args_dict = {}
                                if isinstance(fn_args, str):
                                    try:
                                        fn_args_dict = json.loads(fn_args)
                                        fn_args = json.dumps(fn_args_dict)
                                    except Exception:
                                        pass
                                elif isinstance(fn_args, dict):
                                    fn_args_dict = fn_args
                                _safe_live_log("Vibe Live ToolCall", f"{fn_name}: {str(fn_args)[:140]}")
                                if event_callback:
                                    try:
                                        event_callback({
                                            "type": "log",
                                            "kind": "tool_call",
                                            "message": f"{fn_name}: {str(fn_args)[:160]}",
                                        })
                                    except Exception:
                                        pass

                        if role == "tool" and content_str:
                            preview = " ".join(content_str.split())[:150]
                            _safe_live_log("Vibe Live ToolOutput", preview)
                            if event_callback:
                                try:
                                    event_callback({"type": "log", "kind": "tool_output", "message": preview})
                                except Exception:
                                    pass
                    except Exception:
                        pass
            except Exception:
                pass
        time.sleep(0.25)
