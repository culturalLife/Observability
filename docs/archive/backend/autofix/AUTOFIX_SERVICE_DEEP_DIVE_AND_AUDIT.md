# 🛠️ Mistral Observability Auto-Fix Service: Deep-Dive Architecture, Operational Lifecycle, and Documentation Audit

**Date:** October 16, 2026  
**Source of Truth:** Active backend codebase (`backend/app/services/autofix/`, `backend/app/api/v1/routes/`, and `backend/app/services/evaluation/`)  
**Target Repository:** `mistralObservability/observability-auto-fix`  
**Latest Reference Commits:** `dca59ca` (Auto-Fix Trace-Hydrated Replay, Vibe harness resilience, Cluster scaling, Spatial Scatter Plot v3) and parent `d1fdf17`  

---

## 1. Executive Summary & Objective

The **Mistral Observability Auto-Fix Service** is an autonomous, closed-loop diagnostic and self-healing subsystem designed for production multi-agent workflows and LLM applications. When runtime execution traces fail or exhibit quality/efficiency degradation (e.g., schema validation crashes, token waste, latency bottlenecks, agent handoff drops), the platform automatically:

1. **Ingests & Evaluates**: Groups OpenTelemetry spans into workflow execution units, runs an 8-Judge evaluation matrix and 8 deterministic token detectors, and prioritizes anomalies using a strict diagnostic severity hierarchy.
2. **Diagnoses & Directs**: Uses a persistent cloud-hosted diagnostic agent (`MistralRemediationAgent`) to determine the root cause, remediation directive, and preventative guardrails.
3. **Inspects Code & Hydrates Scenarios**: Deploys an autonomous codebase agent (`CodestralCodebaseAgent`) equipped with local AST inspection tools to analyze target Python files and Pydantic schemas. It synthesizes 3 dynamic contract-testing scenarios using **Trace-Hydrated Replay**—extracting actual production payloads and exception fingerprints from the failing trace rather than inventing synthetic inputs.
4. **Verifies in an Isolated Sandbox**: Spins up an ephemeral sandbox (reusing the target repo's installed `.venv` via Windows directory junctions/symlinks), launches a dual-agent Mistral Vibe CLI sequence (**Agent 1: Patching Agent** with AST compile self-healing, followed by **Agent 2: Test Verification Agent** running a deterministic test harness), with an outer 3-attempt self-healing retry loop.
5. **Human-In-The-Loop (HITL) GitOps Delivery**: Commits verified patches directly to a unified `dev` branch via the GitHub REST API and generates structured Pull Requests against `main`, eliminating branch clutter and self-inflicted merge conflicts.

---

## 2. Technology Stack & Operational Constraints

### 2.1 Core Technology Stack

| Layer | Technologies & Frameworks | Primary Responsibilities |
| :--- | :--- | :--- |
| **Backend Core** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2 | High-performance asynchronous REST API, streaming SSE endpoints (`/gitops/verify-fix-stream`), data validation schemas. |
| **Data & Analytics Engine** | PySpark (Catalyst Optimizer), HDBSCAN, Scikit-learn (PCA) | Multi-trace aggregation, duration/token KPI rollups, density-based trace clustering, and spatial outlier projection. |
| **Mistral AI Platform** | Mistral Agents API (`client.beta.agents`), Conversations API (`client.beta.conversations`), Mistral Chat Completions | Persistent platform agents (`MistralRemediationAgent`, `CodestralCodebaseAgent`, `BatchRemediationAgent`, `BatchCodestralAgent`), 8 LLM evaluation judges. |
| **Autonomous Coding CLI** | Mistral Vibe CLI (`vibe 2.24.1`) | Native repository terminal agent executed with `--trust`, `--auto-approve`, `--workdir`, and `--max-turns 100` for surgical patching and testing. |
| **Source Control & GitOps** | GitHub REST API v3 via `httpx`, Git CLI | Direct repository commits to `dev`, tree BLOB creation, branch management, and PR authoring using `GITHUB_PAT`. |
| **Frontend Console** | React 18/19, TypeScript (strict mode with `noUncheckedIndexedAccess`), TanStack Router/Start, Vite, TailwindCSS | Auto-Fix Studio (`/evaluations`), Token Efficiency Inspector (`/tokens`), Cluster Topology Manifold (`/clusters`). |

---

### 2.2 System & Environmental Constraints

Operating an autonomous code-modifying agent within developer environments presents severe operational constraints that the backend is explicitly engineered to handle:

1. **Windows OS & Concurrency Constraints**:
   - **Vibe CLI Session Lock Contention**: On Windows, concurrent Mistral Vibe subprocesses attempt to access the same session-lease lock file, raising `PermissionError`. The backend serializes all Vibe CLI launches via a global threading lock (`_VIBE_SESSION_LOCK` in `vibe_verification_service.py`).
   - **Symlink Privileges on Windows**: Creating directory symlinks requires elevated administrator privileges or Windows Developer Mode. `_create_sandbox()` detects Windows (`os.name == 'nt'`) and executes `cmd /c mklink /J` to establish a directory junction to `.venv`, avoiding costly multi-gigabyte dependency copying.
   - **Bash Path Incompatibilities**: Windows backslashes (`\`) corrupt Git Bash escape sequences. All generated prompt directives explicitly require forward slashes (`/`) for shell commands.
   - **Slow CLI Initialization**: Windows process creation is significantly slower than Linux `fork()`. The session tailer wait window is calibrated to 45 seconds to prevent premature timeout before the CLI output stream attaches.

2. **Vibe CLI Execution Constraints**:
   - **50 KiB `read_file` Boundary**: Vibe's `read_file` tool aborts if file output exceeds 50 KiB. Prompts enforce a mandatory two-step grep-and-slice protocol: locate the function line with `grep`, then read with `offset` and `limit`.
   - **Zero-Exit Turn Exhaustion**: The Vibe CLI returns exit code 0 even when it hits `--max-turns 100` without accomplishing its task. The backend inspects stdout/stderr for `<vibe_stop_event>` and `"turn limit"` tokens, strictly overriding verdicts to `overall_passed = False` to prevent silent false passes.
   - **Process Abortion on `SystemExit`**: Target Python code that validates inputs via `raise SystemExit(...)` bypasses standard `except Exception:` blocks (since `SystemExit` inherits directly from `BaseException`), crashing the runner process without emitting JSON verdicts. Prompts and harnesses enforce `ValueError` for input validation.

3. **LLM & Tool-Calling Constraints**:
   - **Cloud API Rate Limits (HTTP 429)**: The judge evaluation loop wraps completions in exponential backoff retries (`time.sleep(2 ** attempt)`).
   - **Input Hallucination & Phantom Schemas**: Generic prompts lead code models to invent fake dictionary wrappers (`{"input": ...}`). The service enforces strict AST parameter extraction and pre-hydrates real production payloads.

---

## 3. End-to-End Service Architecture & Working

The Auto-Fix pipeline operates across five coordinated architectural stages:

```
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ 1. TELEMETRY INGESTION & ANOMALY DETECTION                                                 │
│    OTel Traces & Spans ➔ PySpark Aggregation ➔ 8-Judge Matrix + 8 Token Detectors           │
│    ➔ Priority Ranking via TRIGGER_SEVERITY ➔ Remediation Card Synthesized                  │
└──────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                               │
                                               ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ 2. DUAL-TRACK REMEDIATION ROUTING                                                           │
│    ├─ Route A (target_agent_id = 'ag_...'): Cloud Agent Prompt / Tool Schema Fix            │
│    └─ Route B (Python Code Component): Local Repository GitOps Fix                         │
└──────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                               │
                                               ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ 3. PHASE 1: DISCIPLINED PROPOSAL SYNTHESIS (Read-Only)                                      │
│    Step A: MistralRemediationAgent (La Plateforme) ➔ Root Cause & Verbal Remediation        │
│    Step B: CodestralCodebaseAgent (4 AST Tools) ➔ Trace-Hydrated Replay ➔ 3 Test Scenarios   │
└──────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                               │
                                               ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ 4. PHASE 1.5: ISOLATED PRE-FLIGHT VERIFICATION                                              │
│    • Ephemeral Sandbox Cloned with .venv Junction                                           │
│    • Outer 3-Attempt Self-Healing Retry Loop                                                │
│    • Agent 1 (Patching): Surgical file edit + py_compile bytecode validation                │
│    • Agent 2 (Verification): Executes _vibe_test_harness.py with Dynamic Auto-Mocks         │
│    • Success: Verified file copied back from sandbox ➔ Auto-committed to 'dev' branch       │
└──────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                               │
                                               ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ 5. PHASE 2: HUMAN-IN-THE-LOOP (HITL) GITOPS DELIVERY                                        │
│    Operator clicks "Approve & Open PR" ➔ Single compound PR opened from 'dev' to 'main'     │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

### 3.1 Telemetry Ingestion & Anomaly Prioritization

Traces are ingested from the Mistral Observability API and grouped into cohesive execution units by `gen_ai.workflow.execution_id`. For each unit, five prerequisites are assembled:
- Root workflow objective
- Agent handoff execution tree
- Tool call execution records and payloads
- Span latency timings (with p95/p99 baseline breach annotations)
- Failure events and error stack traces

#### The Anomaly Severity Hierarchy (`TRIGGER_SEVERITY`)
To prevent generic runtime exceptions from overwriting specific, actionable judge findings, `trace_eval_service.py` evaluates all active triggers against a calibrated severity scale:

```python
TRIGGER_SEVERITY = {
    "SAFETY_OR_MODERATION_VIOLATION": 98,
    "PII_LEAK_DEFECT":                95,
    "SCHEMA_OR_GROUNDING_DEFECT":     90,
    "GOAL_FAILED":                    85,
    "AGENT_STATE_OR_HANDOFF_DEFECT":  80,
    "TOOL_INVALID_ARGUMENTS":         75,
    "LATENCY_SLA_BREACH":             72,
    "TOOL_SELECTION_DEFECT":          70,
    "LATENCY_WARNING":                55,
    "LOW_QUALITY_SCORE":              50,
    "SPAN_EXCEPTION_ERROR":           40,  # Generic exception lowest priority
}
```
`_resolve_primary_trigger()` selects the highest-severity trigger to ensure Codestral fixes the underlying root cause rather than a superficial symptom.

---

### 3.2 Dual-Track Remediation Architecture

The service explicitly differentiates between **Cloud Platform Agents** and **Local Python Code**:

| Track | Target Identifier | Remediation Target | Verification Engine | Output Action |
| :--- | :--- | :--- | :--- | :--- |
| **Route A: Cloud Agent** | `target_agent_id` starts with `ag_` | Mistral Cloud Agent instructions, tools, model configuration | `AgentConversationVerifier`: Ephemeral `[TEMP-VERIFY]` agent clone on Mistral Cloud with 3 live conversation turns | `PATCH /api/agents/{id}` via Mistral Platform API |
| **Route B: Code Activity** | `target_agent_id` is `None` (Python functions) | Local source repository (`LOCAL_REPO_PATH`) | `VibeVerificationEngine`: Ephemeral sandbox, Vibe CLI Agent 1 (patch) + Agent 2 (deterministic harness) | Direct commit to GitHub `dev` branch + PR to `main` |

---

### 3.3 Phase 1: Disciplined Two-Step Proposal Synthesis

In `fix_agent_service.py:propose_fix()`, proposal generation is split into two specialized AI agents:

#### Step A: Root Cause Diagnosis (`MistralRemediationAgent`)
The diagnostic agent is registered on La Plateforme (`REMEDIATION_AGENT_ID`). It receives the judge evaluation scorecard, latency timings, and trace prerequisites. Because it operates on telemetry rather than source files, it delivers an authoritative, high-level verbal diagnosis, a proposed fix strategy, and architectural preventative guardrails without hallucinating codebase line numbers.

#### Step B: Codebase Inspection & Scenario Generation (`CodestralCodebaseAgent`)
The codebase agent (`CODESTRAL_AGENT_ID`) is equipped with 4 local AST inspection tools:
1. `get_local_codebase_context(file_path, span_name)`: Reads target source code, sibling schema files (`models.py`, `schemas.py`), and extracts function signatures.
2. `search_local_codebase(query)`: Searches across `src/` for symbol definitions.
3. `read_codebase_file(file_path)`: Reads raw contents of imported helper modules.
4. `list_codebase_files(directory)`: Explores repository directory trees.

#### Trace-Hydrated Replay (Latest Commit `dca59ca`)
Historically, Codestral hallucinated dummy test inputs (e.g., `"claim_id": "string"`, missing required Pydantic fields, or invalid enum values). With **Trace-Hydrated Replay** (`build_trace_tree_context()`):
- **ASCII Execution Tree**: Injects the full hierarchical call tree of the failing trace.
- **Real Production Payload Extraction**: Captures all `input.*` attributes and business parameters from the failing span.
- **Captured Exception Fingerprint**: Injects the exact runtime exception type and error message.
- **Scenario Structuring**:
  - **Scenario 1 (Trace Failure Replay)**: Binds the exact production payload extracted from telemetry.
  - **Scenario 2 (Normal Happy Path)**: Perturbs the payload using the same schema with standard valid values.
  - **Scenario 3 (Defensive Boundary)**: Supplies boundary values with an explicit `should_raise: true/false` contract based on whether the target function uses exceptions or graceful error return dictionaries.

---

### 3.4 Phase 1.5: Pre-Flight Verification & Sandbox Execution

Verification is executed by `VibeVerificationEngine.verify_patch_with_vibe()` in `vibe_verification_service.py`:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        EPHEMERAL SANDBOX                               │
│                                                                        │
│   Target Repo Copy  ───►  .venv (Windows Directory Junction / mklink) │
│                                                                        │
│   ┌────────────────────────────────────────────────────────────────┐   │
│   │ OUTER RETRY LOOP (Max 3 Attempts)                              │   │
│   │                                                                │   │
│   │  [Agent 1: Patching]                                           │   │
│   │   • Grep line bounds ➔ Read slice (offset/limit)               │   │
│   │   • Resilient edit (Python script fallback)                    │   │
│   │   • Mandatory: py_compile bytecode validation                  │   │
│   │                                                                │   │
│   │  [Harness Deployment]                                          │   │
│   │   • Write _vibe_test_harness_utils.py & _vibe_test_harness.py  │   │
│   │   • Clean stale _vibe_test_results.json                        │   │
│   │                                                                │   │
│   │  [Agent 2: Verification]                                       │   │
│   │   • Execute harness via uv run python / existing venv          │   │
│   │   • Dynamic Auto-Mocks (LLM SDK, HTTP, DB, AsyncMock)          │   │
│   │   • Assert return types, expected_fields, domain failures      │   │
│   │   • Emit structured JSON to _vibe_test_results.json            │   │
│   │                                                                │   │
│   │  [Evaluation & Feedback]                                       │   │
│   │   • Pass? ➔ Break loop & copy file back to real repo           │   │
│   │   • Fail? ➔ Inject error output into Agent 1 prompt & retry    │   │
│   └────────────────────────────────────────────────────────────────┘   │
└────────────────────────────────────────────────────────────────────────┘
```

#### Deterministic Test Harness Capabilities
The harness template (`vibe_test_harness.py`) and validator (`vibe_harness_utils.py`) provide comprehensive contract testing:
- **Zero-Hardcoding Argument Coercion**: Inspects `typing.get_type_hints` and automatically converts input dictionaries into Pydantic models (v1 and v2), dataclasses, or primitives.
- **Dynamic Auto-Mock Engine**: Scans AST source for external I/O patterns (LLM completion calls, HTTP clients, databases) and applies automatic mock contexts (`AsyncMock`, `MagicMock`), constructing mock Pydantic responses using schema defaults.
- **Domain Failure Recognition**: Detects domain-level failure dictionaries (e.g. `{"status": "FAILED"}`, `"error": ...`, `ret_val is False`) when evaluating `should_raise: true` edge cases.
- **Auto-Pass on Clean Execution**: Smoke tests lacking explicit `expected_outcome` pass if execution finishes without unhandled exceptions.

#### Auto-Commit on Verification Pass
When all 3 scenarios pass (`overall_passed == True`):
1. The verified file is copied from the ephemeral sandbox back to `LOCAL_REPO_PATH`.
2. `apply_fix()` commits the change directly to the remote GitHub `dev` branch via the GitHub REST API using `GITHUB_PAT`.
3. The frontend displays the verified unified diff, test scenario pills, and commit SHA.

---

### 3.4.1 In-Depth: The Deterministic Test Harness (`vibe_test_harness.py` & `vibe_harness_utils.py`)

The deterministic test harness is the cornerstone of the pre-flight verification system. It acts as an objective, unyielding software engineering judge inside the ephemeral sandbox. It is entirely self-contained, using only the Python standard library to ensure full compatibility with the target repository's virtual environment.

```
                               TEST HARNESS EXECUTION PIPELINE
                               
  Template Generation                 Sandbox Deployment                 Test Execution
  ───────────────────                 ──────────────────                 ──────────────
  _generate_test_harness()            Writes files to sandbox:           Agent 2 invokes:
  ├── Injects module path             ├── _vibe_test_harness.py          `uv run python _vibe_test_harness.py`
  ├── Injects function name           ├── _vibe_test_harness_utils.py    ├── Dynamic Target Resolution
  └── Injects 3 scenarios JSON        └── Deletes stale results          ├── Dynamic AST Auto-Mocking
                                                                         ├── Pydantic Coercion & P0 Guard
                                                                         ├── Sync / Async Invocation
                                                                         ├── Native Type Verification
                                                                         └── Emits _vibe_test_results.json
```

#### 1. Dynamic Code Generation & Template Injection
In `vibe_verification_service.py:_generate_test_harness()`, the backend reads the template from `harness_templates/vibe_test_harness.py` and renders four critical injection tokens via regex:
- `__VIBE_MODULE_PATH__`: The dotted Python module path of the target file (e.g., `src.examples.ecommerce_claims.activities`).
- `__VIBE_ACTIVITY_MODULE_PATH__`: Fallback path redirecting schema files (`models.py`) to their associated activity implementation (`activities.py`).
- `__VIBE_FUNCTION_NAME__`: The exact function or callable name under test (e.g., `evaluate_claim_policy`).
- `__VIBE_TEST_INPUTS_JSON__`: The raw JSON array containing the 3 dynamic scenarios synthesized by `CodestralCodebaseAgent`.

#### 2. Callable & Schema Target Resolution Engine (`_find_target_target`)
Real-world traces often identify components by OTel span names (e.g., `compliance_reasoning_span` or `DocumentIngestionAgent`) rather than raw Python function names. The harness employs an intelligent resolution cascade:
1. **Exact Attribute Match**: Checks if `hasattr(module, target_name)` is a callable.
2. **Token Overlap Heuristic**: Filters out common noise words (`span`, `activity`, `tool`, `step`, `agent`, `task`, `workflow`, `fn`, `function`) and tokenizes the target name. It compares token intersections against all public callables in the module (e.g., matching `compliance_reasoning_span` to `evaluate_compliance_and_policy`).
3. **Model-to-Activity Automatic Redirect**: If the target resolves to a Pydantic `BaseModel` class in `models.py`, but the test scenario inputs contain activity parameters (such as `claim`, `order_id`, `tools`), the harness automatically imports the sibling `activities.py` module and resolves the corresponding activity function.
4. **BaseModel Class Fallback**: If the target is indeed a Pydantic schema validation test, it resolves the class for direct `model_validate()` execution.

#### 3. Dynamic AST Auto-Mock Engine (`_detect_io_patterns` & `_setup_auto_mocks`)
Sandbox environments lack access to external networks, cloud credentials, live databases, and production LLM endpoints. The harness scans the function's AST source code at runtime using regular expressions across 6 external I/O categories:
- `llm_chat`: Matches `client.chat.complete()`, `client.agents.complete()`, `openai.completions.create()`.
- `http_requests`: Matches `requests.get()`, `requests.post()`, etc.
- `http_httpx`: Matches `httpx.get()`, `httpx.AsyncClient()`.
- `database`: Matches `cursor.execute()`, `session.query()`, `engine.connect()`.
- `subprocess`: Matches `subprocess.run()`, `subprocess.Popen()`.
- `file_io`: Matches `open(...)` calls.

##### How Mocks Are Synthesized:
- **Pydantic Model Discovery (`_find_return_model`)**: Inspects `typing.get_type_hints(fn)["return"]` or scans AST regex for instantiated models (`ModelName(...)`) to discover what model the function expects back from external calls.
- **Synthetic Instance Generation (`_build_mock_pydantic_instance`)**: Iterates through `model_cls.model_fields`, extracting type annotations (handling `Optional`, `Union`, `Literal`, `Enum`, `list`, `dict`), and generates valid synthetic values matching the schema.
- **LLM SDK Mock Structure (`_create_llm_mock_response`)**: Constructs a full mock object mimicking Mistral and OpenAI SDK structures, supporting `.choices[0].message.content`, `.text`, `.tool_calls`, `.usage`, and overlays any `expected_fields` declared by the test scenario.
- **SDK Constructor No-Op Patches**: In modern `mistralai` v2.x, `Chat.__init__` expects `(sdk_config, parent_ref)` rather than `(api_key, server_url)`. The harness patches `mistralai.client.chat.Chat.__init__` and `Agents.__init__` with `new=lambda self, *a, **kw: None` to prevent constructor signature mismatches from crashing before completion methods are called.
- **Per-Scenario State Sensitivity**:
  - In **Scenarios 1 & 2 (`should_raise: false`)**: Mocks return valid synthetic completions.
  - In **Scenario 3 (`should_raise: true`)**: LLM and HTTP mocks configure `side_effect = Exception("Simulated API timeout")` to force the function into its defensive exception-handling branch.

#### 4. Argument Coercion & Schema Validation (`_coerce_arg`)
Test inputs arrive from the LLM as raw JSON dictionaries. Python functions, however, expect typed parameters:
- **String Hint Resolution**: Resolves stringified type annotations created by `from __future__ import annotations`.
- **Union & Optional Unwrapping**: Extracts the concrete type from `Union[T, None]` or `Optional[T]`.
- **Pydantic Validation**: Automatically calls `hint.model_validate(val)` for Pydantic v2 (or `hint(**val)` for v1 and dataclasses).
- **Nested Collections**: Iterates through lists of dictionaries and coerces each element into `List[PydanticModel]`.

#### 5. Defensive Harness Guards
The harness implements three crucial defensive guardrails to eliminate false failures:
1. **The P0 Guard (Impossible Should-Raise Override)**: If Codestral sets `should_raise: true` on a function that takes *zero business-domain parameters* (e.g., takes only `client: Mistral`, `tracer: Tracer`, or takes no arguments), it is structurally impossible for test inputs to trigger an exception. The P0 Guard detects this via signature inspection, automatically overrides `should_raise = False`, sets `_p0_auto_adjusted = True`, and prints an honest rationale annotation.
2. **Auto-Repair for Null Pydantic Inputs**: If Codestral accidentally generated `None` for a required Pydantic parameter in Scenarios 1 or 2, the harness auto-synthesizes a valid model instance using `_build_mock_pydantic_instance()`, preventing premature `"X must not be None"` validator crashes from masking the real bug under test.
3. **ExplodingMock Injection for Edge Cases**: In `should_raise: true` scenarios, infrastructure parameters (`client`, `tracer`) are injected with `_ExplodingMock`—an object that raises `AttributeError` on any attribute access. This ensures that functions with defective error handling cannot silently swallow errors through fallback defaults.

#### 6. Synchronous & Asynchronous Execution
The harness inspects `inspect.iscoroutinefunction(active_target)`:
- Async workflow activities (`async def`) are executed safely within a freshly spawned event loop via `asyncio.run(active_target(**kwargs))`.
- Synchronous functions are invoked directly: `active_target(**kwargs)`.

#### 7. Outcome Validation Logic (`_validate_expected_outcome` in `vibe_harness_utils.py`)
Contract compliance is validated against the actual return value without loss of type fidelity:

| Assertion Contract | Evaluation Mechanism | Failure Condition |
| :--- | :--- | :--- |
| **Smoke Test Auto-Pass** | If `expected_outcome` is null/omitted | Fails if unhandled exception is raised; passes if call returns cleanly. |
| **Exception Expected (`should_raise: true`)** | Checks if exception was raised, OR checks for domain-level failure | Fails if function returns clean success without domain failure. |
| **Domain Failure Fallback** | `_detect_domain_failure_dict()` checks `status in ("FAILED", "ERROR")`, `ret_val is False`, `ret_val is None`, or stringified `"FALSE"` | Recognized as valid edge-case handling even if no exception was thrown. |
| **Unexpected Exception** | `should_raise: false` but exception raised | Fails immediately, logging exception stack trace. |
| **Top-Level Type Check** | `expected_type` against `str`, `int`, `float`, `bool`, `list`, `dict` | Fails if `not isinstance(ret_val, expected_cls)`. |
| **Direct Equality** | `expected_value` check | Fails if `ret_val != expected_val`. |
| **Substring Match** | `expected_contains` check on string returns | Fails if substring is not in `ret_val`. |
| **Field-Level Type Check** | Iterates `expected_fields`, checking type on dict keys | Fails if field missing or type mismatch (`float`, `int`, `str`, `bool`, etc.). |
| **Enum Categorical Match** | If field is an Enum (or Enum value in model) | Case-insensitively verifies that both actual and expected values are valid enum members (e.g., `"high"` vs `UrgencyLevel.HIGH`). |

#### 8. Structured Result Persistence & Agent 2 Capture
1. Results are saved directly to disk as `_vibe_test_results.json` inside the sandbox:
   ```json
   {
     "overall_passed": true,
     "file_patched": true,
     "syntax_valid": true,
     "input_set_results": [
       {
         "input_set_id": 1,
         "description": "Trace failure scenario",
         "passed": true,
         "error": null,
         "return_value": { "status": "SUCCESS", "claim_id": "CLM-001" },
         "verification_rationale": "Passed assertions."
       }
     ],
     "verification_rationale": "Deterministic dynamic harness: 3/3 scenarios passed successfully."
   }
   ```
2. The harness prints ` ```json verification_summary ` to stdout.
3. `VibeVerificationEngine` reads `_vibe_test_results.json` directly from disk as the primary ground truth, falling back to regex parsing of Agent 2's stdout.
4. The harness and utils files are deleted from the sandbox in the `finally:` block.

---

### 3.5 Consolidated Multi-Error Batch Architecture

To prevent merge collisions and fragmented PRs when multiple errors occur across a workflow, `batch_fix_service.py` provides consolidated batch orchestration:
1. `group_errors_by_file()`: Buckets all detected anomalies by their resolved target source file.
2. `chunk_file_groups()`: Splits file buckets into sub-batches capped at `AUTOFIX_BATCH_SIZE`.
3. `propose_fix_batch()`:
   - `BatchRemediationAgent`: Diagnoses all errors in a single LLM turn.
   - `BatchCodestralAgent`: Synthesizes test scenarios for all components in one conversation.
4. `apply_fix_batch()`: Commits all verified fixes sequentially to the `dev` branch and opens a single, unified PR against `main`.

---

## 4. Challenges Faced & Solutions Implemented

| # | Challenge / Defect | Root Cause | Implemented Solution |
| :--- | :--- | :--- | :--- |
| **1** | **Vibe CLI Infinite Loop on `SystemExit`** | Target code used `raise SystemExit(...)` for input validation. Because `SystemExit` inherits from `BaseException` rather than `Exception`, it bypassed the test harness catch block and abruptly killed the process with zero output. | Replaced `SystemExit` with `ValueError` and enhanced harness to intercept base domain failures (`vibe_harness_utils.py:15-28`). |
| **2** | **Hallucinated Scenario Inputs** | Codestral invented dummy input strings from scratch, failing Pydantic validators on required fields before reaching the patched logic. | Implemented **Trace-Hydrated Replay** (`build_trace_tree_context` in `codestral_service.py:362-454`), pre-loading exact production attributes and error fingerprints. |
| **3** | **Windows CLI Session Contention** | Concurrent Vibe CLI subprocesses collided on the session-lease lock file, raising `PermissionError` at startup. | Introduced global `_VIBE_SESSION_LOCK = threading.Lock()` to serialize all Vibe process launches on Windows. |
| **4** | **Missing Dependencies in Sandboxes** | Copying `.venv` was too slow, but excluding it caused tests to run against bare system Python missing project dependencies. | Implemented Windows directory junctions (`mklink /J`) and Unix symlinks in `_create_sandbox()` (`vibe_verification_service.py:137-142`). |
| **5** | **Generic Exception Overwriting Judges** | `has_error_status` unconditionally set `primary_trigger_type = "SPAN_EXCEPTION_ERROR"`, overwriting specific judge diagnoses. | Replaced with `_resolve_primary_trigger()` and `TRIGGER_SEVERITY` priority mapping (`trace_eval_service.py:39-51, 970`). |
| **6** | **Silent Passes on Turn Exhaustion** | Vibe CLI exited with code 0 even when hitting `--max-turns 100` before writing test results. | Added explicit stdout parsing for `<vibe_stop_event>` and `"turn limit"`, forcing `overall_passed = False` (`vibe_verification_service.py:1010-1053`). |
| **7** | **False Passes from Stale Results** | Partial or previous test runs left `_vibe_test_results.json` on disk, which subsequent runs mistakenly read as valid passes. | Added explicit file cleanup immediately before launching Agent 1 AND Agent 2 (`vibe_verification_service.py:746-753, 900-911`). |
| **8** | **Cluster Ingestion Data Truncation** | `CLUSTER_MAX_SPANS = 200` prematurely cancelled trace fetch futures once 200 spans (~29 traces) were fetched, hiding 18 traces. | Split configuration into `CLUSTER_MAX_TRACES = 500` and `CLUSTER_MAX_SPANS = 5000` safety ceiling (`cluster_service.py:81-82, 560-600`). |
| **9** | **Branch Pollution & PR Collisions** | Individual branches for each finding caused self-inflicted merge conflicts when multiple fixes touched the same file. | Consolidated commits into a shared `dev` branch with a single compound PR to `main` (`fix_agent_service.py:304-370`). |
| **10** | **404 Errors on Code Activity Fixes** | Workflow activities were assigned string component names as `target_agent_id`, causing the UI to attempt Mistral API agent updates. | Strictly validated `target_agent_id` to require `ag_` prefix; Python activities are routed to local code GitOps (`fix_agent_service.py:84-116`). |

---

## 5. Documentation Audit: Outdated Files Inventory

The following documentation files in `docs/` and `docs/backend/autofix/` contain obsolete paths, outdated architecture assumptions, or solved action items when compared against the active backend codebase:

```
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│ DOCUMENTATION AUDIT SUMMARY                                                                     │
├────────────────────────────────────────┬──────────────┬─────────────────────────────────────────┤
│ File Path                              │ Status       │ Specific Outdated Content               │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ OUTDATED     │ Action Items 1-3 are now resolved.      │
│ AUDIT_AND_ACTION_ITEMS.md              │              │ References old path 'Mistral-Observability-│
│                                        │              │ himanshu'. Pre-dates dual Vibe CLI.     │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ OUTDATED     │ References old 'backendForTracing/' path.│
│ AUTOFIX_GITOPS_AGENT_ARCHITECTURE.md   │              │ Assumes single-pass Codestral commit    │
│                                        │              │ without Vibe CLI sandbox verification.   │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ SEMI-        │ Historical snapshot from August 2026.    │
│ AUTOFIX_HITL_GITOPS_PIPELINE.md        │ OUTDATED     │ References hardcoded agent ag_01a0115b...│
│                                        │              │ Pre-dates Trace-Hydrated Replay.        │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ SOLVED /     │ Documents Issues 1-4 as open bugs.      │
│ autofix_pipeline_audit.md              │ HISTORICAL   │ All 4 issues (assertions, severity,     │
│                                        │              │ sandbox venv, retries) are now solved!  │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ SEMI-        │ References obsolete 'frontend/' routes   │
│ token_autofix_architecture.md          │ OUTDATED     │ instead of active 'frontend-3/'.         │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ SEMI-        │ References obsolete 'frontend/' routes.  │
│ token_autofix_studio_bridge_integration│ OUTDATED     │ Describes legacy sessionStorage single- │
│ .md                                    │              │ card bridge.                            │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/backend/autofix/                  │ SEMI-        │ References obsolete 'frontend/' and      │
│ token_efficiency_and_autofix_          │ OUTDATED     │ 'backendForTracing/' directory paths.   │
│ architecture.md                        │              │                                         │
├────────────────────────────────────────┼──────────────┼─────────────────────────────────────────┤
│ docs/                                  │ OUTDATED     │ References obsolete 'frontend/' paths.   │
│ AUTOFIX_EXPLAINED.md                   │              │ Pre-dates Trace-Hydrated Replay.        │
└────────────────────────────────────────┴──────────────┴─────────────────────────────────────────┘
```

### Detailed Breakdown of Outdated Documentation

1. **`docs/backend/autofix/AUDIT_AND_ACTION_ITEMS.md`**:
   - **Outdated Points**: Contains file paths pointing to `c:/Users/himan/Downloads/Mistral-Observability-himanshu/backend/...`. Lists `synthesize_code_patch()` as dead code needing connection (the service now uses `CodestralCodebaseAgent` with local tools and Trace-Hydrated Replay). Action Item 2 (Dual-Track routing) and Action Item 3 (Deterministic GitHub PR fallback) are described as pending/recent action items, whereas both are fully standardized in the active codebase.

2. **`docs/backend/autofix/AUTOFIX_GITOPS_AGENT_ARCHITECTURE.md`**:
   - **Outdated Points**: File table references `backendForTracing/fullApp/backend/...`. The architecture diagram shows a simplistic 4-step sequence where `codestral-latest` directly replaces code and opens a PR without any local pre-flight sandbox verification, AST compilation, dynamic test harness execution, or dual-agent Vibe CLI flow.

3. **`docs/backend/autofix/AUTOFIX_HITL_GITOPS_PIPELINE.md`**:
   - **Outdated Points**: Dated August 18, 2026. Hardcodes specific temporary agent IDs (`ag_01a0115b262d72459f2b1ac03244e0c9`) and connector IDs (`019d8b52...`). Describes Phase 2.5 as launching Vibe directly inside the root repository without ephemeral sandbox directory junctions or Trace-Hydrated Replay.

4. **`docs/backend/autofix/autofix_pipeline_audit.md`**:
   - **Outdated Points**: Tracks 4 critical issues as active defects:
     - *Issue 1 (Harness has no real assertions)*: **SOLVED** via `expected_outcome` (`expected_fields`, `expected_type`, `expected_value`, domain failure dictionary detection in `vibe_harness_utils.py`).
     - *Issue 2 (`has_error_status` overwriting judges)*: **SOLVED** via `TRIGGER_SEVERITY` mapping and `_resolve_primary_trigger()` in `trace_eval_service.py`.
     - *Issue 3 (Sandbox excludes venv)*: **SOLVED** via `_create_sandbox()` `.venv` directory junction / symlink support.
     - *Issue 4 (No retry loop between Patch and Test agents)*: **SOLVED** via `MAX_ATTEMPTS = 3` self-healing feedback loop in `vibe_verification_service.py:715-1188`.
   - *Recommendation*: Retain file for historical audit traceability, but mark top banner as `[STATUS: RESOLVED IN CODEBASE]`.

5. **`docs/backend/autofix/token_autofix_architecture.md`, `token_autofix_studio_bridge_integration.md`, and `token_efficiency_and_autofix_architecture.md`**:
   - **Outdated Points**: All three files repeatedly cite paths in `frontend/src/routes/` and `backendForTracing/`. The active frontend is `frontend-3/src/routes/`. They also describe single-proposal `sessionStorage` handoffs as the primary bridge, whereas the codebase now supports batch diagnosis handoffs and consolidated file-based grouping.

6. **`docs/backend/autofix/autofix_health_assessment.md` & `docs/backend/autofix/autofix_studio_v2_flow_and_agent_launch.md`**:
   - **Current Status**: **CURRENT & ACCURATE**. These documents correctly reflect the 5-layer pipeline model, Trace-Hydrated Replay, and 5-stage Studio lifecycle.

---

## 6. Verification and Validation Evidence

All components and workflows documented above have been verified directly against the active repository implementation:

| Subsystem / Feature | Active Code Location | Verification Evidence |
| :--- | :--- | :--- |
| **Trace-Hydrated Replay** | `backend/app/services/autofix/codestral_service.py:362-454` | `build_trace_tree_context()` successfully extracts real `input.*` attributes and exception fingerprints from raw OTel trace spans. |
| **Pydantic Contract Assertions** | `backend/app/services/autofix/vibe_harness_utils.py:30-178` | Evaluates `should_raise`, `expected_type`, `expected_value`, `expected_contains`, `expected_fields`, and domain failure indicators. |
| **Dual Vibe Agent Execution** | `backend/app/services/autofix/vibe_verification_service.py:758-980` | Spawns Agent 1 (patching with `py_compile` self-healing) and Agent 2 (test harness verification). |
| **Windows Sandbox Junction** | `backend/app/services/autofix/vibe_verification_service.py:137-142` | Uses `cmd /c mklink /J` to mount `.venv` without duplicating files or requiring admin privileges. |
| **Outer 3-Attempt Retry Loop** | `backend/app/services/autofix/vibe_verification_service.py:715-1188` | Re-prompts Agent 1 with failed scenario breakdown from Agent 2 up to 3 times before failing. |
| **Auto-Commit to Dev Branch** | `backend/app/services/autofix/fix_agent_service.py:304-370` | Commits verified full file content directly to `dev` branch using GitHub Contents API. |
| **Compound PR to Main** | `backend/app/services/autofix/fix_agent_service.py:429-470` | `create_pr_from_dev_to_main()` opens single reviewable PR with audit-ready markdown body. |
| **Anomaly Severity Ranking** | `backend/app/services/evaluation/trace_eval_service.py:39-51, 970` | `_resolve_primary_trigger()` prioritizes specific judge classifications over generic span errors. |
| **Cluster Trace Capacity** | `backend/app/services/clustering/cluster_service.py:81-82, 560-600` | `CLUSTER_MAX_TRACES = 500` ensures all traces are processed without premature ThreadPool cancellation. |
