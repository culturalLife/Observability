"""
app/services/autofix/tool_replay/service.py
-------------------------------------------
The tool list of an agent instruction fix (Route A).

  draft()     finds the code behind the agent's tools and proposes a list; runs no repo code
  approve()   a person accepts or corrects the list
  check()     replays the trace's tool calls on the approved tools (fidelity.py)

An approval is kept: the next fix of the same agent asks only about tools that are new or whose
code has moved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.core.config import LOCAL_REPO_PATH
from app.core.identity import current_actor
from app.integrations.mistral.agents import fetch_agent_config
from app.integrations.mistral.observability import fetch_spans_raw
from app.repositories import agent_fix_repository, tool_list_repository
from app.services.autofix.agent_instruction_eval.runner import registered_tool_map
from app.services.autofix.tool_replay.discovery import Candidate, ToolSpec, find_tools, target_exists
from app.services.autofix.tool_replay.fidelity import check_tools
from app.services.autofix.tool_replay.recorded import recorded_calls

REAL = "real"  # run the repo's code in the sandbox
SIMULATED = "simulated"  # do not run it, e.g. because it needs an outside service


class ToolListNotApprovedError(RuntimeError):
    """The step needs a tool list that a person approved."""


def _fix(fix_id: str) -> Dict[str, Any]:
    record = agent_fix_repository.get_record(fix_id)
    if not record:
        raise LookupError(f"Agent fix '{fix_id}' not found")
    return record


def _repo() -> str:
    path = Path(LOCAL_REPO_PATH)
    if not path.is_dir():
        raise ValueError(f"The repository folder does not exist: {path} (LOCAL_REPO_PATH)")
    return path.resolve().as_posix()


def _view(entry: Optional[Dict[str, Any]], agent_name: str) -> Dict[str, Any]:
    """A list as the API shows it."""
    tools = (entry or {}).get("tools") or []
    return {
        "agent_name": agent_name,
        "status": "none" if entry is None else "approved" if all(t["approved_by"] for t in tools) else "draft",
        "tools": tools,
        "updated_at": (entry or {}).get("updated_at"),
    }


def _entry(name: str, candidates: Sequence[Candidate]) -> Dict[str, Any]:
    best = candidates[0] if candidates else None
    return {
        "tool": name,
        "kind": REAL if best and not best.problem else SIMULATED,
        "target": best.target if best else None,
        "style": best.style if best else "kwargs",
        "file": best.file if best else None,
        "line": best.line if best else None,
        # Why the draft does not run the real code
        "reason": best.problem if best else "Its code was not found in the repository",
        "alternatives": [{"target": c.target, "style": c.style, "file": c.file, "line": c.line}
                         for c in candidates[1:4]],
        "approved_by": None,
    }


def draft_list(repo_path: str, agent_name: str, tools: Sequence[ToolSpec]) -> Dict[str, Any]:
    """Proposes a list for the tools; approved entries stay as they are while their code exists."""
    saved = tool_list_repository.get_list(repo_path, agent_name) or {}
    approved = {
        t["tool"]: t for t in saved.get("tools") or []
        if t["approved_by"] and (t["kind"] == SIMULATED or target_exists(repo_path, t["target"]))
    }
    found = find_tools(repo_path, [t for t in tools if t.name not in approved], agent_name)
    entries = [approved.get(t.name) or _entry(t.name, found[t.name]) for t in tools]
    return tool_list_repository.save_list(repo_path, agent_name, entries)


def approve_list(repo_path: str, agent_name: str, choices: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Stores a person's choice {tool, kind, target, style} for every tool of the drafted list."""
    saved = tool_list_repository.get_list(repo_path, agent_name)
    if not saved:
        raise ValueError("Draft the tool list before you approve it.")
    chosen = {c["tool"]: c for c in choices}
    names = [t["tool"] for t in saved["tools"]]
    if len(chosen) != len(choices) or set(chosen) != set(names):
        raise ValueError(f"The approval must contain each tool of the agent one time: {', '.join(names)}")
    entries: List[Dict[str, Any]] = []
    for old in saved["tools"]:
        choice = chosen[old["tool"]]
        target = choice.get("target") or old["target"]
        if choice["kind"] == REAL and not (target and target_exists(repo_path, target)):
            raise ValueError(f"'{old['tool']}': there is no function '{target}' in the repository.")
        # The drafted places know how they are called; a place that a person typed is a plain function
        place = next((p for p in (old, *old["alternatives"]) if p["target"] == target), {})
        entries.append({
            **old, "kind": choice["kind"], "target": target,
            "style": choice.get("style") or place.get("style") or "kwargs",
            "file": place.get("file"), "line": place.get("line"),
            "approved_by": current_actor(),
        })
    return tool_list_repository.save_list(repo_path, agent_name, entries)


# ── For one agent fix ─────────────────────────────────────────────────────────

def get(fix_id: str) -> Dict[str, Any]:
    record = _fix(fix_id)
    view = _view(tool_list_repository.get_list(_repo(), record["agent_name"]), record["agent_name"])
    return {**view, "check": record.get("tool_check")}


def draft(fix_id: str) -> Dict[str, Any]:
    record = _fix(fix_id)
    tool_map = registered_tool_map(fetch_agent_config(record["agent_id"]).get("tools"))
    specs = [ToolSpec(name, set((schema or {}).get("properties") or {})) for name, schema in tool_map.items()]
    if not specs:
        raise ValueError(
            f"No tool definitions are known for {record['agent_name']}. If the agent has tools, record them on "
            "its span as 'gen_ai.tool.definitions'."
        )
    return _view(draft_list(_repo(), record["agent_name"], specs), record["agent_name"])


def approve(fix_id: str, choices: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    record = _fix(fix_id)
    return _view(approve_list(_repo(), record["agent_name"], choices), record["agent_name"])


def check(fix_id: str) -> Dict[str, Any]:
    record = _fix(fix_id)
    repo_path = _repo()
    view = _view(tool_list_repository.get_list(repo_path, record["agent_name"]), record["agent_name"])
    if view["status"] != "approved":
        raise ToolListNotApprovedError("A person must approve the tool list before its code runs.")
    result = check_tools(repo_path, view["tools"], recorded_calls(fetch_spans_raw(record["trace_id"])))
    agent_fix_repository.update_record(fix_id, {"tool_check": result})
    return result
