# Mistral Vibe CLI — Agent Tool Reference

> Authoritative reference for Vibe CLI builtin tools available to agents spawned via `vibe -p`.
> Based on source inspection of Vibe CLI v2.24.2 builtins + production session logs from 2026-08-31.

---

## Quick Summary Table

| Tool | What It Does | Key Limit | Most Common Failure |
|------|-------------|-----------|---------------------|
| `read_file` | Read a file by absolute path | **50 KiB per read** / 2000 lines | File > 50 KiB without offset = ToolError |
| `edit` | Replace exact text in a file | Exact match required | Windows CRLF vs LF mismatch; backslash in path |
| `write_file` | Write/overwrite a file | **64 KiB max** | Content > 64 KiB = ToolError |
| `bash` | Run a shell command | **300 s** timeout | `C:\path\` in bash fails; use forward slashes |
| `grep` | Regex search across files | 64 KiB output / 100 matches | exit code 1 on no-match treated as error |
| `todo` | Agent task list | None | Wastes turns unnecessarily |

---

## Tool: `read_file`

**Purpose:** Read a file from the local filesystem, output includes 1-indexed line numbers.

### Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `file_path` | string (absolute) | YES | Must be absolute path. Relative paths are rejected. |
| `offset` | int (1-indexed) | No | Start reading from this line number. |
| `limit` | int | No | Max lines (default: 2000). |

### Hard Limits

- **Maximum output: 50 KiB per call.** Exceeding returns:
  `<tool_error>read_file failed: Output (N KiB) exceeds maximum allowed size (50.0 KiB). Use offset and limit to read a smaller portion of the file.</tool_error>`

### Strategy for Large Files

`agent_handoff_scenarios.py` is **63 KiB** — ALWAYS use grep+offset:

```
# Step 1: find the line
grep: {"pattern": "def run_ping_pong_loop_scenario", "path": "."}
# Output: tools/latency_tests/agent_handoff_scenarios.py:245

# Step 2: read with offset
read_file: {"file_path": "C:/...repo/tools/latency_tests/agent_handoff_scenarios.py", "offset": 240, "limit": 80}
```

### Windows Path Format

- `C:/Users/...` WORKS
- `C:\\Users\\...` WORKS
- `C:\Users\...` MAY FAIL

---

## Tool: `edit`

**Purpose:** Replace exact substring in a file. NOT line-number based — substring matching only.

### Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `file_path` | string (absolute) | YES | Absolute path. |
| `old_string` | string | YES | Exact text to find (whitespace, newlines, indent must match exactly). |
| `new_string` | string | YES | Replacement text (must differ from old_string). |
| `replace_all` | boolean | No | Replace all occurrences (default: false). |

### Failure Modes

- Indentation or trailing space mismatch = silent fail.
- CRLF vs LF mismatch on Windows = silent fail.
- **Recovery:** read_file the exact bytes -> copy to old_string -> retry. If still failing -> write_file the whole file.

---

## Tool: `write_file`

**Purpose:** Create or overwrite a file. Best fallback when `edit` fails.

### Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `file_path` | string (absolute) | YES | Parent dirs auto-created. |
| `content` | string | YES | Full file content. |

### Limits

- **Max: 64 KiB.** For larger files must use `edit`.

---

## Tool: `bash`

**Purpose:** Run a shell command. Git Bash (POSIX), NOT cmd.exe or PowerShell.

### Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `command` | string | YES | Bash-compatible syntax only. |
| `timeout` | int | No | Default: 300 s. |

### Windows Gotchas (Source of ~80% of Observed Tool Failures)

| FAILING | CORRECT | Why |
|---------|---------|-----|
| `ls C:\Users\...` | `ls "C:/Users/..."` | Backslashes break bash |
| `grep "X" C:\file.py` | `grep "X" "C:/file.py"` | Same |
| `find C:\... -name "*.py"` | `find "C:/..." -name "*.py"` | Same |
| `grep -r "X" . \| head` | `grep -r "X" . 2>/dev/null \| head` | exit 1 on no-match = bash error |

### Recommended Patterns

```bash
# Search for function in repo
grep -rn "TriageAgent" . --include="*.py" 2>/dev/null | head -20

# Compile check
cd "C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow" && uv run python -m py_compile tools/latency_tests/agent_handoff_scenarios.py && echo "COMPILE_OK"

# Run test harness
cd "C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow" && uv run python _vibe_test_harness.py 2>&1
```

---

## Tool: `grep`

**Purpose:** Regex search. The correct first step before read_file on large files.

### Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `pattern` | string (regex) | YES | Regex pattern. |
| `path` | string | No | File or directory (default: `.`). |
| `max_matches` | int | No | Default: 100. |
| `use_default_ignore` | boolean | No | Respect .gitignore (default: true). |

### Limits

- Output cap: **64 KiB** / **100 matches**.
- exit code 1 on zero matches — NOT an agent error.

---

## Tool: `todo`

**Purpose:** Agent task list tracking. Each call costs one full turn.

### Warning

Only use `todo` for complex multi-step tasks with 5+ interdependent steps.
For simple patch->compile->test flows: **skip todo entirely**.

---

## Decision: `write_file` vs `edit`

```
File < 64 KiB?
  YES  => Prefer write_file (avoids match issues entirely)
  NO   => Use edit; if it fails twice, split old_string into smaller chunks
```

---

## Agent Turn Budget (Current Config)

| Setting | Value |
|---------|-------|
| --max-turns | 15 |
| Agent 1 timeout | 300 s |
| Agent 2 timeout | 300 s |

### Agent 1 (Patching) — Ideal Turn Flow

| Turn | Tool | Purpose |
|------|------|---------|
| 1 | `grep` | Find target function line |
| 2 | `read_file` (+ offset if >50 KiB) | Read function body |
| 3 | `edit` or `write_file` | Apply patch |
| 4 | `bash: py_compile` | Validate syntax |
| 5-6 | `edit` + `py_compile` | Self-heal if needed |

**STOP after py_compile exits 0. Do NOT call todo. Output short summary.**

### Agent 2 (Verification) — Ideal Turn Flow

| Turn | Tool | Purpose |
|------|------|---------|
| 1 | `read_file` | Confirm patch present |
| 2 | `bash: _vibe_test_harness.py` | Run 3 test scenarios |
| 3-4 | Fix + re-run | Only if import error |

**STOP immediately after outputting verification_summary JSON.**

---

## File Size Reference (trial-workflow)

| File | Approx Size | Strategy |
|------|-------------|----------|
| `tools/latency_tests/agent_handoff_scenarios.py` | **63 KiB** | grep for line number, then read_file with offset+limit |
| `src/examples/ecommerce_claims/activities.py` | ~21 KiB | Direct read_file (safe) |
| `_vibe_test_harness.py` | ~5-10 KiB | Direct read_file (safe) |
| `_vibe_test_harness_utils.py` | ~3 KiB | Direct read_file (safe) |

---

*Generated 2026-08-31. Source: Vibe CLI v2.24.2 at C:\Users\Himanshu\AppData\Roaming\uv\tools\mistral-vibe\Lib\site-packages\vibe\core\tools\builtins\*
