# Mistral Vibe CLI Integration, Troubleshooting & Dynamic I/O Mocking Guide

## 1. Executive Architecture Overview

The **Observability Auto-Fix Engine** employs a dual-agent autonomous loop powered by Mistral Vibe CLI and Codestral to remediate production failures detected from OpenTelemetry traces.

```
                  +----------------------------------------------+
                  |  OTEL Trace Anomaly Detected (e.g., 500/503) |
                  +----------------------------------------------+
                                         |
                                         v
                  +----------------------------------------------+
                  |   Codestral Agent: Root-Cause & 3 Scenarios  |
                  +----------------------------------------------+
                                         |
                       +-----------------+-----------------+
                       | (Loop: Up to 3 Self-Healing Turns)|
                       v                                   |
    +--------------------------------------+               |
    | Vibe Agent 1: Code Patching Agent    |               |
    | (Applies surgical fix to target file)|               |
    +--------------------------------------+               |
                       |                                   |
                       v                                   |
    +--------------------------------------+               |
    | Vibe Agent 2: Verification Engine    |               |
    | (Runs disk-based _vibe_test_harness) |               |
    +--------------------------------------+               |
                       |                                   |
        [Pass 3/3?] ---+--- [Fail?] -----------------------+
              |              (Feeds test errors back to Agent 1)
              v
    +--------------------------------------+
    | GitOps: Auto-Commit to `dev` Branch  |
    | + Frontend "Raise PR to main" Button |
    +--------------------------------------+
```

---

## 2. Issues Encountered with Mistral Vibe CLI & How They Were Overcome

### Issue 1: `edit` Tool Failure ("String to replace not found in file")
* **Root Cause**: In Mistral Vibe CLI (`vibe.core.tools.builtins.edit`), the `edit` tool performs a strict byte-for-byte substring replacement (`original.replace(old_string, new_string, 1)`). When the agent included large comment blocks (e.g. `# Intentional Bug 1: ...`), blank lines, and multi-line statements in `old_string`, the leading indentation in its context window (often 4 spaces) failed to match the actual file indentation (which was nested 16 spaces deep inside `with` and `try` blocks).
* **Resolution**: Updated the Vibe Agent 1 prompt to enforce a **minimal target string strategy**:
  - Target strictly 1–3 lines of actual code without comments or surrounding padding.
  - Count leading indentation spaces precisely as rendered by `read_file`.

---

### Issue 2: `write_file` Rejection ("File already exists. Use edit to modify it")
* **Root Cause**: In Vibe CLI (`vibe.core.tools.builtins.write_file`), the `write_file` tool contains a hard safety guard:
  ```python
  if file_path.exists():
      raise ToolError(f"File '{file_path}' already exists. Use edit to modify it.")
  ```
  `write_file` is strictly designed for creating **new files** and will unconditionally raise a `ToolError` if called on an existing file.
* **Resolution**: Clarified in the prompt that `write_file` cannot overwrite existing files. If multi-line replacements fail via `edit`, the agent uses `write_file` to create a temporary Python script (`_apply_patch.py`), executes it with `uv run python _apply_patch.py`, and cleans it up.

---

### Issue 3: Windows Shell Command Line Escaping (`bash` Tool)
* **Root Cause**: When the agent attempted `bash: python -c "open(r'...').write('''...full content...''')"` on Windows:
  1. The command is passed through `cmd.exe`, which mangles nested single/double quotes and newlines.
  2. Windows command prompt enforces an 8,191-character command line buffer limit. A full 200+ line Python file in a single `-c` argument caused `bash failed: Command failed: 'python -c ...'`.
* **Resolution**: Prohibited inline multi-line Python scripts in `bash` tool calls. Instructed the agent to write standalone `.py` scripts to disk and execute them via `uv run python`.

---

### Issue 4: Dynamic LLM Auto-Mocking Bypassed by Local Variables
* **Root Cause**: In workflow activities (e.g. `generate_customer_resolution`), the Mistral client is instantiated locally inside the function body (`client = _get_mistral_client()`). The test harness previously inspected module globals (`hasattr(mod, "client")`), which returned `False` and skipped mock injection.
* **Symptom**: The unmocked activity attempted live network calls during test execution, resulting in `503 Service Unavailable` API errors.
* **Resolution**: Refactored the auto-mocking engine to patch at the **SDK Class Level** (`mistralai.client.chat.Chat.complete`, `mistralai.client.agents.Agents.complete`, and `openai.resources.chat.completions.Completions.create`). Class-level patching intercepts all client instances regardless of whether they are local variables, globals, or factory-generated.

---

### Issue 5: False Negatives on Domain-Handled Errors (Scenario 3 Edge Cases)
* **Root Cause**: For edge-case scenarios, the scenario generator configured `should_raise: true`. However, robust workflow activities catch tool errors internally and return domain failure records rather than crashing:
  ```python
  ToolExecutionResult(tool_name="lookup_booking_db", status="FAILED", error="...")
  ```
  Because no unhandled exception crashed the activity, the test validator flagged the scenario with: `Expected an exception to be raised, but none was.`
* **Resolution**: Updated `_validate_expected_outcome` to accept domain-level error structures (lists containing items with `status == "FAILED"` or `error` strings, or dictionaries with error statuses) as satisfying `should_raise: true`.

---

### Issue 6: GitHub REST API 404 on New Local Example Directories
* **Root Cause**: When a workflow example was created locally (e.g. `hotel_booking_cancellation`) but had not yet been committed to the remote GitHub repository, the GitOps auto-commit routine called `GET /repos/{owner}/{repo}/contents/{path}?ref=dev` to fetch the file's SHA. GitHub returned `404 Not Found`, which was previously treated as an unhandled error.
* **Resolution**: Updated `_apply_fix_to_dev_branch_via_github_api` to treat `404` as a **new file creation**, omitting the `sha` field from the subsequent `PUT` payload so GitHub creates the file directly on the `dev` branch.

---

## 3. Dynamic I/O Signal Detection & Auto-Mocking Engine

### Why We Mock External I/O During Verification
Automated code verification is designed to validate **Application Logic Boundaries**, not third-party infrastructure:
1. **Determinism**: Isolates Python syntax, JSON serialization/deserialization, and Pydantic validation from LLM non-determinism.
2. **Resilience**: Prevents network timeouts, rate limits (429), and server outages (503) from falsely failing valid code patches.
3. **Speed**: Executes test suites in milliseconds instead of waiting for multi-second LLM inference round trips.

---

### How the Auto-Mocking Engine Works

The test harness dynamically analyzes the target function before execution using AST and signature inspection:

```
                  +-----------------------------------------+
                  |  Target Activity / Function Inspection  |
                  +-----------------------------------------+
                                       |
                   _detect_io_patterns(target_obj)
                                       |
        +------------------------------+------------------------------+
        |                              |                              |
        v                              v                              v
  [ "llm_chat" ]              [ "http_requests" ]             [ "database_sql" ]
        |                              |                              |
        v                              v                              v
 Class-Level SDK Mock         `requests.*` Mock             SQLAlchemy / DB Mock
 (Chat.complete, Agents)     (Status 200, Mock JSON)        (In-Memory MagicMock)
        |                              |                              |
        +------------------------------+------------------------------+
                                       |
                                       v
                    +-------------------------------------+
                    |   Execute Scenarios 1, 2, and 3     |
                    +-------------------------------------+
```

#### 1. Signal Detection (`_detect_io_patterns`)
Inspects the source code of the target function for signature I/O patterns:
* **`llm_chat`**: `.chat.complete(`, `.agents.complete(`, `.chat.completions.create(`, `Mistral(`, `OpenAI(`
* **`http_requests`**: `requests.get(`, `requests.post(`, `requests.put(`, `requests.delete(`
* **`http_httpx`**: `httpx.get(`, `httpx.post(`, `httpx.AsyncClient(`, `httpx.Client(`
* **`database_sql`**: `session.query(`, `session.execute(`, `cursor.execute(`, `select(`
* **`redis_kv`**: `redis_client.get(`, `redis_client.set(`, `redis.Redis(`

#### 2. Automatic Schema-Aware Mock Generation
If the activity returns or consumes a Pydantic model, `_create_llm_mock_response` inspects the model's fields and dynamically constructs synthetic valid mock JSON matching the expected return schema:
```python
def _build_mock_pydantic_instance(model_cls):
    """Recursively constructs valid dummy data adhering to Pydantic field definitions."""
    mock_data = {}
    for field_name, field_info in model_cls.model_fields.items():
        annotation = field_info.annotation
        if annotation is str:
            mock_data[field_name] = f"mock_{field_name}"
        elif annotation is int:
            mock_data[field_name] = 1
        elif annotation is float:
            mock_data[field_name] = 1.0
        elif annotation is bool:
            mock_data[field_name] = True
        elif typing.get_origin(annotation) is list:
            mock_data[field_name] = []
        elif hasattr(annotation, "model_fields"):
            mock_data[field_name] = _build_mock_pydantic_instance(annotation)
    return mock_data
```

#### 3. Class-Level SDK Interception
Applies `unittest.mock.patch` to the global class definitions rather than variable names:
```python
known_llm_targets = [
    "mistralai.client.chat.Chat.complete",
    "mistralai.client.agents.Agents.complete",
    "mistralai.client.MistralClient.chat",
    "openai.resources.chat.completions.Completions.create",
    "openai.resources.chat.completions.AsyncCompletions.create",
]
```

---

## 4. End-to-End Verification Lifecycle

1. **Step 1 — AST Inspection**: Target function is loaded dynamically via `importlib`. I/O categories are detected and auto-mocked.
2. **Step 2 — Scenario 1 (Mirror Failure)**: Feeds the exact input parameters recorded in the failed OpenTelemetry trace to verify the fix resolves the root cause.
3. **Step 3 — Scenario 2 (Happy Path)**: Feeds clean standard inputs to verify no regressions were introduced.
4. **Step 4 — Scenario 3 (Edge Case Boundary)**: Feeds boundary conditions (e.g. missing keys, unknown IDs) to verify defensive handling.
5. **Step 5 — GitOps Publishing**: If all 3 scenarios pass, the fix is committed to `dev`, and the UI presents a **Raise PR to main** action link.
