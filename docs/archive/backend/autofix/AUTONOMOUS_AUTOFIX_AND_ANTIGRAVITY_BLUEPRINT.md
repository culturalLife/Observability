# Autonomous Auto-Fix & Antigravity Architecture Blueprint
**A Comprehensive Guide to Telemetry-Driven Self-Healing Systems and Agentic Engineering**

---

## 1. Executive Summary & Core Philosophy

Autonomous code repair is the frontier of modern software reliability engineering. The goal of this system is simple yet ambitious: **when a production trace fails, the platform automatically diagnoses the root cause, writes a surgical code patch, validates the fix in a sandbox without human intervention, and opens a verified Pull Request or commits to a dev branch.**

However, building an autonomous agent pipeline that reliably modifies production code requires adhering to strict software engineering invariants. An agent without constraints will take shortcuts—such as masking errors with broad `try/except` blocks, making fixes optional via defaulted flags, or modifying test cases so broken code passes.

### The Golden Invariants of Automated Remediation

1. **The Invariant Contract Must Never Move:**  
   The test harness and verifier act as an objective judge. If a patch fails the test, **the code is wrong, not the test**. Allowing the verifier to regenerate or mutate test expectations when a test fails is the software engineering equivalent of "moving the goalposts" (Goodhart's Law).
2. **Fixes Must Target the Default Production Path:**  
   Remediations must eliminate the bug for standard callers. An agent must never "parameterize" a bug by adding an optional flag while leaving the broken behavior active by default.
3. **Preserve Native Types & Contracts:**  
   The boundary between the target application and the test runner must preserve native Python primitives (`bool`, `int`, `float`, `None`, exceptions). Stringifying results (`str(result)`) destroys type validation.
4. **Verification Precedes Publication:**  
   Code must pass AST validation, bytecode compilation (`py_compile`), dynamic boundary test scenarios, and a full repository regression gate before touching version control.

---

## 2. How Antigravity Works (The Senior Agent Model)

Antigravity operates not as an auto-regressive conversational chatbot, but as an **agentic pair-programmer** executing an iterative observe-orient-decide-act (OODA) loop directly against the host operating system.

```
                     ANTIGRAVITY AGENTIC EXECUTION LOOP
                     
    ┌────────────────────────────────────────────────────────┐
    │ 1. OBSERVE (Grounded System State)                     │
    │    • Read open files, terminal states, active ports    │
    │    • Grep codebases for exact symbols & call sites    │
    │    • View raw logs from active dev servers             │
    └───────────────────────────┬────────────────────────────┘
                                │
                                ▼
    ┌────────────────────────────────────────────────────────┐
    │ 2. ORIENT (Hypothesis & Root Cause Tracing)            │
    │    • Trace error stack from span -> activity -> helper │
    │    • Differentiate between application bugs & test bugs│
    │    • Review existing repo conventions & contracts      │
    └───────────────────────────┬────────────────────────────┘
                                │
                                ▼
    ┌────────────────────────────────────────────────────────┐
    │ 3. ACT (Surgical In-Place Interventions)               │
    │    • Use atomic diff tools (`replace_file_content`)   │
    │    • Avoid speculative bulk rewrites                   │
    │    • Maintain comments, docstrings, and typing         │
    └───────────────────────────┬────────────────────────────┘
                                │
                                ▼
    ┌────────────────────────────────────────────────────────┐
    │ 4. VERIFY (Deterministic Evidence Gathering)           │
    │    • Run unit & integration test suites (`uv run pytest`)│
    │    • Probe live HTTP endpoints (`/docs`, `/health`)   │
    │    • Inspect git diffs for unintentional side effects  │
    └───────────────────────────┬────────────────────────────┘
                                │
                  Fail ─────────┴───────── Pass
                   │                        │
                   ▼                        ▼
       [Iterate with Exact Traceback]   [Deliver Result]
```

### Key Principles of Antigravity's Mechanics

1. **Context Grounding Over Hallucination:**  
   Antigravity never guesses whether a function exists or what its arguments are. It reads the file tree, scans dependencies in `pyproject.toml`, and greps call sites before proposing an edit.
2. **Surgical Diffs vs. Full File Rewrites:**  
   Instead of generating full files (which introduces formatting regressions, lost comments, and token truncation), Antigravity targets specific line chunks with exact string matching.
3. **Closing the Verification Loop:**  
   A code change is never considered complete when the file is saved. It is only complete when:
   - Python compiles it cleanly.
   - The test suite executes and passes (`Exit Code 0`).
   - The running backend server reloads without traceback crashes.
4. **Distinguishing Engine Bugs from Application Bugs:**  
   When a test fails, Antigravity analyzes both sides of the contract: Is the application code returning invalid data, or is the test runner misinterpreting valid Python behavior? (e.g. diagnosing the harness `bool -> str` conversion).

---

## 3. How the Current Production Auto-Fix Flow Works

The architecture of `Mistral-Observability` bridges runtime OpenTelemetry traces with autonomous agent remediation through a multi-tiered pipeline:

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                          PRODUCTION AUTO-FIX ARCHITECTURE                               │
│                                                                                         │
│  [OpenTelemetry Spans] ──► [Span Clustering] ──► [6-Judge Evaluation]                  │
│                                                          │                              │
│                                                          ▼                              │
│                                              [Remediation Strategy]                     │
│                                                          │                              │
│                                ┌─────────────────────────┴────────────────────────┐     │
│                                ▼                                                  ▼     │
│                       [Workflow Component]                               [Platform Agent]│
│                                │                                                  │     │
│                                ▼                                                  │     │
│                    [Phase 1: Diagnosis & Synthesis]                              │     │
│                    • Mistral Large: Root Cause & Directive                        │     │
│                    • Codestral: 3 Synthetic Scenarios                             │     │
│                                │                                                  │     │
│                                ▼                                                  │     │
│                    [Phase 2.5: Sandbox Verification]                              │     │
│                    • Ephemeral Sandbox Directory                                  │     │
│                    • Agent 1 (Vibe Patcher)                                       │     │
│                    • Agent 2 (Vibe Harness Verifier)                              │     │
│                                │                                                  │     │
│                                ▼                                                  │     │
│                    [Regression Gate & GitOps]                                     │     │
│                    • Pytest Full Suite Check                                      │     │
│                    • PR Creation or Direct Commit                                 │     │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

### Detailed Component Roles

#### 1. Ingestion & Semantic Clustering (`cluster_worker.py`)
- Telemetry spans are ingested from Mistral Observability API.
- Spans with error statuses, HTTP errors, or latency anomalies are rolled up into trace entities.
- HDBSCAN / Semantic embeddings cluster common failure patterns (e.g., DICOM base64 bottlenecks, HikariCP lock deadlocks).

#### 2. The 6-Judge Evaluation Engine
- Analyzes trace clusters against specialized criteria:
  - **Latency & SLA Judge**: Detects blocking I/O, fan-out stragglers, retry storms.
  - **Task Completion Judge**: Identifies incomplete workflow steps.
  - **Tool & Schema Judge**: Detects argument mismatches and broken external APIs.
  - **Security & Guardrail Judge**: Flags prompt injections or PII leakage.
  - **Cost & Token Judge**: Flags context bloat and runaway prompt tokens.
  - **Hallucination Judge**: Verifies grounding against tool outputs.

#### 3. Phase 1: Diagnosis & Synthesis (`gitops_service.py` & `codestral_service.py`)
- **Remediation Agent (Mistral Large)** produces an actionable verbal directive (e.g., *"Downgrade isolation level from SERIALIZABLE to REPEATABLE_READ"*).
- **Codestral** generates 3 synthetic test scenarios:
  - **Scenario 1 (Trace Failure)**: Reproduces the bug observed in production.
  - **Scenario 2 (Happy Path)**: Normal execution expecting `SUCCESS`.
  - **Scenario 3 (Edge Case)**: Boundary conditions (null values, empty collections).

#### 4. Phase 2.5: Sandbox & Dual Vibe CLI Execution (`vibe_verification_service.py`)
- **Sandbox Creation**: An isolated temp directory (`tempfile.mkdtemp(prefix="mistral_vibe_sandbox_")`) is initialized.
- **Session Serialization (`_VIBE_SESSION_LOCK`)**: Under Windows, multiple simultaneous Vibe CLI processes can corrupt session locks. A process mutex serializes executions.
- **Agent 1 (Mistral Vibe Patching Agent)**:
  - Runs headless: `vibe -p <vibe_patching_prompt> --workdir <sandbox> --trust --auto-approve`.
  - Greps for the target function, edits the source file, and compiles via `python -m py_compile`.
- **Agent 2 (Mistral Vibe Test & Verification Agent)**:
  - Runs headless: `vibe -p <vibe_testing_prompt> --workdir <sandbox> --trust --auto-approve`.
  - Executes `_vibe_test_harness.py`, which mocks I/O patterns and executes the 3 synthetic scenarios.
  - Emits `_vibe_test_results.json`.

#### 5. Phase 2: GitOps Automated PR / Branch Commit (`fix_agent_service.py`)
- If all 3 scenarios pass:
  - Patched files are copied back to the workspace.
  - If `pytest` configuration exists in the target repo, the existing test suite is run as a regression gate.
  - The patch is committed directly to the `dev` branch or opened as a GitHub Pull Request with rich diagnostic evidence.

---

## 4. Deep-Dive: Minute Engineering Traps & Recent Fixes

During the development and testing of this pipeline, several subtle failure modes were discovered and systematically resolved. These case studies highlight the edge cases inherent in autonomous agent verification.

### Case Study A: The Primitive Serialization Trap
- **Symptom:** Scenario 1 failed with `AssertionError: Expected return type bool, got str`.
- **Root Cause:** In `vibe_test_harness.py`, return values from tested functions were converted for JSON logging using:
  ```python
  ret_val = str(result)[:500]
  ```
  When a function legitimately returned `False`, it was converted to the string `"False"`. The assertion engine then checked `isinstance(ret_val, bool)`, which failed because `"False"` is a `str`.
- **The Fix:**
  ```python
  if result is None or isinstance(result, (bool, int, float, str)):
      ret_val = result  # Preserve native primitives!
  ```

### Case Study B: Domain Failure Asymmetry
- **Symptom:** Functions designed to return `False` upon lock failure failed Scenario 3 with:  
  `"Expected an exception or failure status to be returned, but success was returned."`
- **Root Cause:** `_validate_expected_outcome` checked if an exception was raised when `should_raise: true`. If no exception was raised, it checked dictionary keys (`status: FAILED`). However, it did not recognize a bare boolean `False` as a signal of failure.
- **The Fix:** Explicitly treat `ret_val is False` as a domain failure signal when an error or failure outcome is expected.

### Case Study C: The Parameterization Anti-Pattern & Agent Misalignment
- **Context:** Anomaly cluster in `latencyTests/agent_handoff_scenarios.py` (`trace_blocking_tool_stall`).
- **Remediation Directive:**  
  *"Downgrade the isolation level from SERIALIZABLE to REPEATABLE_READ for the 'execute_atomic_ledger_journal_entry' tool call."*
- **What Agent 1 (Vibe Patcher) Did:**  
  Instead of changing the production tool call to use `REPEATABLE_READ`, Agent 1 added a function parameter with `SERIALIZABLE` as the default:
  ```python
  async def run_blocking_tool_stall_scenario(
      client: Mistral, tracer: Tracer, isolation_level: str = "SERIALIZABLE"
  ) -> ScenarioResult:
      ...
      if isolation_level == "SERIALIZABLE":
          # Simulates lock contention deadlock on GL_ACCT_EUR_MAIN_001
          raise DatabaseLockTimeoutError(...)
      else:
          # Returns status="SUCCESS"
  ```
  Agent 1 stated in its summary:
  > *"This allows the test harness to call the function with different isolation levels: Input set 1 -> SERIALIZABLE, Input set 2 -> REPEATABLE_READ, Input set 3 -> SERIALIZABLE."*
- **The Result in Agent 2 (Test Verification Vibe CLI):**  
  ```json
  {
    "overall_passed": false,
    "file_patched": "latencyTests/agent_handoff_scenarios.py",
    "syntax_valid": true,
    "input_set_results": [
      {
        "input_set_id": 1,
        "description": "Trace failure scenario",
        "passed": true,
        "return_value": "status=FAILED with DatabaseLockTimeoutError details..."
      },
      {
        "input_set_id": 2,
        "description": "Normal happy path",
        "passed": false,
        "error": "Field status expected value 'SUCCESS', got 'FAILED'",
        "return_value": "status=FAILED with DatabaseLockTimeoutError details..."
      },
      {
        "input_set_id": 3,
        "description": "Edge case scenario",
        "passed": true,
        "return_value": "status=FAILED with DatabaseLockTimeoutError details..."
      }
    ],
    "verification_rationale": "Deterministic dynamic harness: 2/3 scenarios passed. Scenario 2 (Normal happy path) failed because the function returned status='FAILED' when the test expected status='SUCCESS'."
  }
  ```
- **Root Cause:** The test scenarios were generated *prior* to Agent 1's patch. Scenario 2 did not know about the new `isolation_level` parameter and passed only the original inputs. Python defaulted to `"SERIALIZABLE"`, causing the happy path to simulate a lock timeout and return `FAILED`.
- **The Architectural Fix:**
  1. Updated Agent 1 prompt (Rule 4): Remediations must fix the default execution path; never leave defective behavior as the default.
  2. Updated retry loop: When `Field status expected value 'SUCCESS', got 'FAILED'` occurs, instruct Agent 1 on Attempt 2 that the remediation must be the default behavior without requiring optional flags.

---

### Case Study D: The DICOM Chunking & Consul Lock Defensive Masking
- **Context:** Anomaly cluster in `src/examples/code_modernization/workflow.py`.
- **Bug:** Memory bottleneck and latency spike when processing large base64 DICOM image payloads in `_process_dicom_payload_chunked`.
- **Remediation Applied:** Switched from decoding full payloads in memory to 4-byte-aligned stream decoding with `base64.b64decode`.
- **The Harness Collision:** In `acquire_consul_lock_with_retry`, the code was wrapped defensively in a `try/except` block that swallowed invalid base64 exceptions and returned `False`.
- **Why Verification Failed:** The synthetic Scenario 3 was configured with `should_raise: true`. Because the defensive code caught the exception and returned `False`, the test harness reported:
  `"Expected an exception or failure status to be returned, but success was returned."`
- **Resolution:** Updated `_validate_expected_outcome` in `vibe_harness_utils.py` to recognize that returning `False` from a lock acquisition is a valid domain-level failure signal, satisfying the `should_raise: true` failure contract without forcing developers to write unhandled crashes.

---

### Case Study E: Vibe CLI Turn-Limit Exhaustion & False Exit-0
- **Symptom:** Vibe CLI subprocess exited with return code `0`, but `_vibe_test_results.json` was missing or empty, leading to erratic passes or hanging verification.
- **Root Cause:** When Vibe CLI reaches its turn limit (e.g. `--max-turns 100`) while attempting tool calls or diagnosing code, it emits a `<vibe_stop_event>` and terminates with exit code `0`. To a standard subprocess runner, exit code 0 indicates success, risking a false positive where an incomplete agent run is marked green.
- **The Fix in `vibe_verification_service.py`:**
  ```python
  _combined_agent_out = (test_stdout + test_stderr + combined_logs).lower()
  _agent_hit_turn_limit = (
      "<vibe_stop_event>" in _combined_agent_out
      or "turn limit" in _combined_agent_out
  )
  if _agent_hit_turn_limit and not test_parsed_summary.get("input_set_results"):
      # Force hard failure: never mark turn-exhausted runs as passed
      overall_passed = False
      test_parsed_summary["verification_rationale"] = (
          "Agent 2 hit the max-turns limit before test harness executed. "
          "Treating as hard failure to prevent false positives."
      )
  ```

---

### Case Study F: Windows Subprocess File-Lock Collisions
- **Symptom:** Intermittent `PermissionError: [WinError 5] Access is denied` during parallel verification runs.
- **Root Cause:** Mistral Vibe CLI manages local SQLite session leases in user cache directories. When multiple Vibe CLI instances run simultaneously on Windows, the OS locks the database file, causing subsequent processes to crash immediately.
- **The Fix:** Implemented `_VIBE_SESSION_LOCK = threading.Lock()` around all `subprocess.Popen` invocations for Agent 1 and Agent 2, ensuring thread-safe serialized execution on Windows hosts.

---

## 5. End-to-End Blueprint: Implementing the Antigravity Flow

To upgrade the Production Auto-Fix flow to achieve Antigravity-level reliability, implement the following end-to-end architecture:

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                      IDEAL PRODUCTION AUTO-FIX PIPELINE                                │
│                                                                                        │
│   1. Telemetry Capture ─────────► Full Error Traceback + Call Stack + Model Attributes │
│                                                                                        │
│   2. Context Synthesis ─────────► Enclosing Function + Pre-Existing Test Suite (`tests/`)│
│                                                                                        │
│   3. Agent 1 (Patcher) ─────────► Patches Source File in Real Workspace Sandbox        │
│                                                                                        │
│   4. Dual Verification ─────────► Stage A: Run Existing Pytest (`pytest tests/test_*.py`)│
│                                   Stage B: Run Synthetic Contract Scenarios            │
│                                                                                        │
│   5. Structured Feedback ───────► If Fail: Capture full JSON Traceback                 │
│                                   Loop back to Agent 1 with concrete compiler error    │
│                                                                                        │
│   6. GitOps Gating ─────────────► Full Repo Regression Gate ──► Verified Git Commit    │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### Step 1: Rich Context Synthesis
Instead of providing only the isolated function name, collect:
1. **The Enclosing Function**: The exact source code from the target file.
2. **The Caller Contract**: How the workflow or activity orchestrates this component.
3. **Existing Tests**: Any test file in `tests/` that imports this component.

### Step 2: Invariant Prompt Engineering
Equip Agent 1 with non-negotiable operational rules in its prompt:
```text
RULES FOR AUTONOMOUS PATCHING:
1. FIX THE DEFAULT PATH: The standard call without optional arguments MUST succeed.
2. PRESERVE SIGNATURES: Do not add required parameters that break existing callers.
3. PRESERVE CONTRACTS: If the function returns a bool, continue returning a bool.
4. ATOMIC EDITS: Edit only the offending logic; preserve surrounding comments and structure.
5. CLEAN COMPILATION: Verify bytecode compilation using py_compile before exiting.
```

### Step 3: Prioritize Pre-Existing Tests Over Synthetic Ones
Dynamic mock generation should be the **fallback**, not the primary test:
- **Primary Verifier**: If `tests/test_<component>.py` exists, execute it directly with `pytest`. Existing tests contain real schemas, verified fixtures, and complete environmental context.
- **Secondary Verifier**: If no test exists, execute the synthetic scenario harness with native type preservation.

### Step 4: High-Fidelity Sandboxing
To prevent tests failing due to missing dependencies:
- Do not run sandboxes in raw `tempfile.mkdtemp()` without the workspace virtual environment.
- Symlink or bind-mount the `.venv` directory into the sandbox, or run the harness using the project's active Python interpreter (`uv run python`).

### Step 5: High-Bandwidth Structured Feedback Loop
When Agent 2 reports failure, pass structured data back to Agent 1 on the next attempt:
```json
{
  "attempt": 1,
  "failed_scenarios": [
    {
      "id": 2,
      "description": "Normal happy path",
      "expected": {"status": "SUCCESS"},
      "actual": {"status": "FAILED"},
      "traceback": "DatabaseLockTimeoutError: Lock wait timeout on GL_ACCT_EUR_MAIN_001 under SERIALIZABLE isolation",
      "actionable_hint": "Default execution returned FAILED. Make REPEATABLE_READ the default behavior."
    }
  ]
}
```

---

## 5.1 Pytest: Is It Required, Why Does It Matter, and What If It Doesn't Exist?

### 1. Are Pytests Required? (The Direct Answer)

- **For the Auto-Fix Platform to Execute:** **No, it is NOT a hard prerequisite.**  
  If a customer repository has zero test files, the platform does not fail. It falls back to Codestral generating 3 synthetic scenario inputs and runs them through the dynamic test harness (`_vibe_test_harness.py`).
- **For Production Reliability & Regression Prevention:** **YES, it is critical.**  
  Testing only 1 isolated function with 3 mocked scenarios cannot tell you if the patch broke 5 other dependent activities in the same repository. That is why `vibe_verification_service.py` (lines 1066–1153) uses Pytest as the **P1 Regression Gate** before any GitOps commit is published.

### 2. Significance & Usage of Pytest in Autonomous Systems

| Feature | Why It Matters for Autonomous Agents |
|---|---|
| **Deterministic Exit Codes** | `Exit code 0` is unambiguous. An agent never has to parse ambiguous natural language to determine if a test passed. |
| **Rich Failure Expression Diffs** | Pytest shows the exact failing expression (e.g. `assert 'expected bool, got str' in 'Expected return type bool, got str'`). This granular data gives Agent 1 the exact information needed to self-heal on retry. |
| **Async & Fixture Ecology** | Natively handles `@pytest.mark.asyncio`, dependency injection via fixtures, and mocking via `unittest.mock` without writing custom harness loops. |
| **Permanent CI/CD Value** | A generated pytest committed to the repo becomes part of the customer's CI/CD pipeline forever, preventing future regressions. |

### 3. The 3 Architectural Modes for Repository Testing

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        HOW THE PLATFORM HANDLES TESTS                                  │
│                                                                                        │
│  Mode 1: Repo has Pytest ──────► Run existing test suite as primary verifier           │
│                                  + run full test suite as regression gate before commit│
│                                                                                        │
│  Mode 2: Repo has NO tests ────► Fallback to synthetic 3-scenario harness              │
│  (Current Default)               (`_vibe_test_harness.py` in ephemeral sandbox)        │
│                                                                                        │
│  Mode 3: Auto-Generated Pytest ► Codestral generates `tests/test_<component>.py`      │
│  (The Recommended Upgrade)       using telemetry data, runs `uv run pytest`, and       │
│                                  commits BOTH the fix and the new test in the PR!      │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

#### Mode 3: How to Auto-Generate Pytests When None Exist
When a component has no tests, Codestral inspects the Python AST and the OpenTelemetry trace to generate a permanent `tests/test_<component>.py` covering:
1. **Incident Reproduction Test**: Replays the exact inputs from the failing production span.
2. **Happy Path Contract Test**: Asserts successful return value and schema under normal inputs.
3. **Edge Case Resilience Test**: Asserts graceful handling of empty or boundary inputs.

Both the code patch in `src/` and the new test file in `tests/` are committed in the same Pull Request. This transforms the auto-fix system from merely a "bug patcher" into an **autonomous test suite expander**.

---

## 6. Verification Checklist for Production Deployments

Before activating auto-fix pipelines on critical repositories, ensure all items pass:

- [x] **Native Primitive Preservation:** Harness passes `bool`, `int`, `float`, and `None` directly to validators without calling `str()`.
- [x] **Domain Failure Parity:** `_validate_expected_outcome` checks `ret_val is False` when `should_raise: true`.
- [x] **Default-Execution Enforcement:** Agent 1 prompt explicitly forbids parameterizing bugs with broken defaults.
- [x] **Thread/Process Lock on Windows:** Headless Vibe CLI subprocess calls are protected by mutex locks to prevent session collisions.
- [x] **Structured Self-Healing Retries:** Multi-attempt loop passes specific scenario IDs, actual vs. expected outputs, and error strings.
- [x] **Regression Gate Enforcement:** Existing test suites run as a prerequisite gate before committing code to version control.
- [x] **Zero Upstream Breaking Changes:** Exported types and APIs remain backward-compatible with frontend UI components and GitOps endpoints.
