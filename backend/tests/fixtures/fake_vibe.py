"""
Stand-in for the Mistral Vibe CLI used by the Auto-Fix engine tests (no LLM, no network).

Invoked like Vibe: fake_vibe.py -p "<prompt>" --workdir <dir> ...
It reads the machine-readable header of the prompt (AUTOFIX_ROLE, AUTOFIX_TEST_FILE,
AUTOFIX_ROUND / AUTOFIX_ATTEMPT, AUTOFIX_FIXTURE) and replays the scripted actions for that
role and round from the JSON file named by FAKE_VIBE_SCRIPT:

  {"test_author": [[action, ...], ...], "fixer": [[action, ...], ...]}

The n-th invocation of a role uses the n-th list (the last one repeats). Actions:
  {"op": "write",   "path": "...", "content": "..."}
  {"op": "replace", "path": "...", "old": "...", "new": "..."}
  {"op": "sleep",   "seconds": 5}
  {"op": "exit",    "code": 1}
"{test_file}" and "{fixture}" in paths and contents are replaced from the prompt header.
Every prompt is appended to FAKE_VIBE_LOG (when set) so tests can inspect them.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    prompt = args[args.index("-p") + 1] if "-p" in args else ""
    workdir = Path(args[args.index("--workdir") + 1]) if "--workdir" in args else Path.cwd()
    header = dict(re.findall(r"^AUTOFIX_([A-Z_]+): (.*)$", prompt, flags=re.M))
    role = header.get("ROLE", "")
    index = int(header.get("ROUND") or header.get("ATTEMPT") or "1") - 1

    log_path = os.environ.get("FAKE_VIBE_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"role": role, "index": index, "prompt": prompt}) + "\n")

    script = json.loads(Path(os.environ["FAKE_VIBE_SCRIPT"]).read_text(encoding="utf-8"))
    rounds = script.get(role) or [[]]
    actions = rounds[min(index, len(rounds) - 1)]

    def fill(text: str) -> str:
        return text.replace("{test_file}", header.get("TEST_FILE", "")).replace("{fixture}", header.get("FIXTURE", ""))

    for action in actions:
        op = action["op"]
        if op == "sleep":
            time.sleep(float(action["seconds"]))
            continue
        if op == "exit":
            return int(action.get("code", 1))
        path = workdir / fill(action["path"])
        if op == "write":
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                path.write_text(fill(action["content"]), encoding="utf-8")
            except PermissionError as exc:
                print(f"write failed: {exc}")
        elif op == "replace":
            try:
                text = path.read_text(encoding="utf-8")
                path.write_text(text.replace(action["old"], action["new"], 1), encoding="utf-8")
            except (OSError, PermissionError) as exc:
                print(f"replace failed: {exc}")
    print(f"fake vibe: {role} #{index + 1} done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
