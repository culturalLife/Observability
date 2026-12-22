# Autonomous Auto-Fix: Antigravity-Inspired Pytest Verification Architecture

**Engineering Specification: Transitioning from Brittle Synthetic Reflection to Calibrated Deterministic Pytest Verification**

---

## 1. Executive Summary & Objective

The objective of this architecture is to redesign the **Mistral Observability Auto-Fix Pipeline** ([`backend/app/services/autofix/`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix)) by adopting the engineering principles of **Antigravity** while enforcing strict trust, security, and verification boundaries.

### What We Are Trying to Achieve
1. **Eliminate False Greens and False Reds**: Discard brittle reflection-based mocking that misinterprets domain failures or coerces Python primitives.
2. **Deterministic, Cost-Effective Verification**: Replace Agent 2 (a headless Mistral Vibe LLM that spends hundreds of tokens running a test script) with a direct, native `pytest` subprocess runner (`uv run pytest --junitxml`).
3. **Calibrated Invariant Tests**: Verify that reproduction tests are **RED** (failing) on broken code before a patch is attempted, and that happy/edge tests are **GREEN** (passing characterization tests).
4. **Two-Layer Test Immutability**: Mount tests read-only outside the agent's writable workdir and verify SHA-256 hashes, preventing both persistent and transient test tampering.
5. **Strict AST Signature Invariance**: Disallow adding or removing parameters on existing callables, ensuring fixes repair the default execution path rather than parameterizing defects.
6. **Dual-Track Test Strategy**: Reconcile defect-specific reproduction tests with pre-existing repository regression tests, verifying both the specific fix and zero side-effects.
7. **Clean Baseline Retries**: Ensure multi-attempt retries reset `target_file` back to the pristine baseline instead of mutating an already-broken patch.
8. **Fail-Closed Security & Publication Gates**: Enforce containerized/path-confined isolation, prevent live cloud agent mutation during proposals, and block unverified patches from ever reaching GitHub.

---

## 2. The Problem: Breakdown of Current Production Bottlenecks

Based on analysis of [`backend/app/services/autofix/`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix), [`AUTONOMOUS_AUTOFIX_AND_ANTIGRAVITY_BLUEPRINT.md`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/docs/backend/AUTONOMOUS_AUTOFIX_AND_ANTIGRAVITY_BLUEPRINT.md), and code reviews:

```
[CURRENT ARCHITECTURE - FAILURE MODES]
Codestral ──► Generates JSON dicts (`synthetic_test_inputs`) with uncalibrated `should_raise` guesses
                     │
                     ▼
Sandbox ────► Generates `_vibe_test_harness.py` (650 lines of regex auto-mocking)
              - Insecure fallback to real workspace if sandbox setup fails
              - Copies live production `.env` credentials with `--trust --auto-approve`
                     │
                     ▼
Agent 1 ────► Mistral Vibe patches `target_file` (Retries mutate previous failed patch)
              - Vulnerable to parameterizing bugs with defaults (Case Study C)
                     │
                     ▼
Agent 2 ────► Second Mistral Vibe agent runs `python _vibe_test_harness.py`
              - Wastes 500s / 100 turns reading terminal output
              - Keyword-based fallback manufactures false "PASS" if errors not found
              - Windows SQLite session-lock collisions
                     │
                     ▼
Publication ─► `batch_fix_service.py` publishes any item with no `"error"` field,
              leaking failed verifications (`verification_passed=False`) directly to GitHub!
```

### Specific Structural & Security Defects:
1. **Failed Batch Verifications Reach GitHub ([`batch_fix_service.py:444-446`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/batch_fix_service.py#L444-L446))**:
   - `apply_candidates` filters items where `"error" not in item`. If verification fails normally without raising an unhandled Python exception, the failed item is still committed to GitHub!
2. **Live Cloud Agent Mutated During Proposal Phase ([`gitops_service.py:174`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/gitops_service.py#L174))**:
   - `_propose_agent_fix()` directly executes `client.beta.agents.update()`, modifying production agents before any human approval or sandbox verification occurs.
3. **Insecure Sandbox & Path Traversal ([`local_code_reader.py:38`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/local_code_reader.py#L38) & [`vibe_verification_service.py:591`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/vibe_verification_service.py#L591))**:
   - `read_file()` does not verify `is_relative_to(root)`, allowing path traversal escapes.
   - If sandbox creation fails, the verifier silently falls back to running directly in the real repository with production `.env` secrets.
4. **False-Positive Manufacture & Missing Runner ([`vibe_verification_service.py:480-498`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/vibe_verification_service.py#L480-L498))**:
   - When Agent 2 does not output formatted JSON, the fallback marks all scenarios as passed if words like `"error:"` or `"failed"` are absent from stdout.
   - If pytest raises `FileNotFoundError`, the regression gate is skipped while leaving `regression_passed = True`.
5. **The Synthetic Reflection Harness Trap ([`harness_templates/vibe_test_harness.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/harness_templates/vibe_test_harness.py))**:
   - Regex auto-mocking (`_IO_PATTERNS`) fails on async patterns, complex clients, and nested models.
   - Stringifies primitives (`str(False) == "False"`), destroying boolean checks.
6. **Mutated Retry Anti-Pattern**:
   - Attempt 2 re-reads `target_file` from the sandbox after Attempt 1 modified it, compounding syntax errors and corrupting git diffs.

---

## 3. What We Are Taking from Antigravity

Antigravity operates as an agentic pair-programmer executing an iterative OODA loop against the host OS. We borrow 5 core pillars:

```
                      THE ANTIGRAVITY ENGINEERING MODEL
                      
     ┌────────────────────────────────────────────────────────┐
     │ 1. OBSERVE (Grounded System State)                     │
     │    • Scan AST call-sites, path-confined file reading   │
     └───────────────────────────┬────────────────────────────┘
                                 ▼
     ┌────────────────────────────────────────────────────────┐
     │ 2. ORIENT (Hypothesis & Invariant Contract)            │
     │    • Calibrate: Prove repro fails and happy passes     │
     │    • Two-layer test immutability: read-only + SHA256   │
     └───────────────────────────┬────────────────────────────┘
                                 ▼
     ┌────────────────────────────────────────────────────────┐
     │ 3. ACT (Surgical In-Place Interventions)               │
     │    • Agent 1 targets default path with atomic diffs    │
     │    • Clean baseline: each retry starts from original   │
     └───────────────────────────┬────────────────────────────┘
                                 ▼
     ┌────────────────────────────────────────────────────────┐
     │ 4. VERIFY (Deterministic Evidence Gathering)           │
     │    • Direct execution: `uv run pytest --junitxml`      │
     │    • Strict signature invariance + repo regression     │
     └────────────────────────────────────────────────────────┘
```

1. **The Invariant Contract Must Never Move**:
   - Tests are written once, calibrated against the unpatched code, and protected by access controls and hashes. Patcher agents are strictly forbidden from modifying test assertions.
2. **Fix the Default Production Path**:
   - Remediations must eliminate the bug for standard callers without requiring new parameters or flags.
3. **Native Ecosystem Alignment (Pytest over JSON specs)**:
   - Real developers write Python test files using `pytest`, `unittest.mock`, and standard fixtures. Real test runners output structured JUnit XML and clear diffs.
4. **Deterministic Tooling Over Redundant LLM Layers**:
   - Use LLMs only where intelligence is required (diagnosing root causes, writing test scenarios, and editing source code). Use native OS binaries (`pytest`, `py_compile`, AST parsers) for evaluation.
5. **High-Bandwidth Terminal Feedback**:
   - On retry, feed the exact `pytest` terminal failure snippet (the assertion diff, line numbers, and traceback) back to the patcher rather than generic log headers.

---

## 4. The Three Core Architectural Corrections

### Correction A: Two-Layer Test Immutability (Preventing Transient & Persistent Tampering)
- **The Problem**: A post-patch SHA-256 hash check alone only detects persistent changes. If an agent modifies a test to pass during its session, executes `pytest`, and then restores the test before finishing, the post-patch hash check fails to detect the transient mutation.
- **The Solution (Two-Layer Security)**:
  1. **Layer 1 (Access Control / Isolation)**: Test files (`test_repro_*.py`), verification plugins, and test configuration are stored **outside the agent's writable workdir** (e.g. in a system-owned read-only directory or mounted read-only). The agent's tools are explicitly restricted to editing `target_file`.
  2. **Layer 2 (Cryptographic Integrity)**: Pre- and post-execution SHA-256 hash snapshots cover all files, configurations, and plugins to ensure total integrity.

### Correction B: Strict AST Signature Invariance & Default-Caller Path Enforcement
- **The Problem**: A naive AST rule that only forbids "adding parameters without defaults" fails to catch Case Study C, where the agent added `def func(..., isolation_level: str = "SERIALIZABLE")` (which *has* a default!).
- **The Solution**:
  1. **Structural AST Rule (Strict Invariance)**: Compare the AST of the target callable before and after patching. For existing public functions and workflow activities, **no parameters may be added (even with defaults) and no parameters may be removed** without an explicit migration policy.
  2. **Semantic Verification**: The reproduction test MUST invoke the target callable through its original production calling signature (default parameters only) and assert correct downstream behavior or return values.

### Correction C: Reconciled Dual-Track Test Policy (Repro Test + Pre-Existing Suites)
- **The Problem**: The Blueprint stated "prioritize pre-existing tests", while the Redesign stated "synthesize calibrated reproduction tests".
- **The Solution (Dual-Track Policy)**:
  1. **Defect-Specific Reproduction Test**: A dedicated test (`test_repro_<id>.py`) is calibrated to reproduce the failure. If an existing test in `tests/` already reproduces the failure (fails on unpatched code), that test serves as the contract; otherwise, Codestral synthesizes and calibrates a new test.
  2. **Repository Regression Gate**: The entire existing repository test suite is run as a differential baseline gate. Tests that already failed in the baseline are ignored; tests that newly fail block the fix.

---

## 5. End-to-End Redesigned Architecture

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                          REDESIGNED AUTO-FIX PIPELINE                                   │
│                                                                                         │
│  [Telemetry Incident]                                                                   │
│          │                                                                              │
│          ▼                                                                              │
│  Phase 1: Rich Context & Dual-Track Test Synthesis                                      │
│  • local_code_reader.py: Path-confined AST caller scanning & existing test discovery    │
│  • codestral_service.py: Synthesizes `test_repro_<id>.py` with Repro, Happy, Edge roles │
│          │                                                                              │
│          ▼                                                                              │
│  Phase 2: Fail-Closed Sandbox Setup & Calibration (verification/calibration.py)         │
│  • Creates isolated sandbox (fails closed if setup fails; no real-repo fallback)        │
│  • Redacts production secrets; sets PYTHONPATH prioritizing sandbox                     │
│  • _autofix_plugin.py attaches spy to target function and blocks outbound sockets       │
│  • CALIBRATION GATE: Repro must be RED; Happy/Edge must be GREEN on unpatched code      │
│          │                                                                              │
│          ▼                                                                              │
│  Phase 3: Sandbox Freeze & Baseline Regression                                          │
│  • Mounts/stores test suite read-only outside agent write-path                          │
│  • Baseline repo test run records pre-existing repository failures                      │
│  • frozen_tree.py takes cryptographic SHA256 snapshot of all files                      │
│          │                                                                              │
│          ▼                                                                              │
│  Phase 4: Agent 1 OODA Patch Loop (Mistral Vibe)                                        │
│  • Bound by _VIBE_SESSION_LOCK (Windows session safety)                                 │
│  • Given test path & `uv run pytest <test_path>`                                        │
│  • Permitted to edit ONLY `target_file`; self-verifies via compiler and test runner     │
│          │                                                                              │
│          ▼                                                                              │
│  Phase 5: Deterministic System Verification (Plain Python)                              │
│  • Scope Check: Read-only check + SHA256 diff ensures tests & outside files untouched   │
│  • Signature Guard: AST check enforces strict signature invariance                      │
│  • Frozen Test Run: `pytest --junitxml` validates all calibrated tests pass             │
│  • Differential Regression Gate: Ensures no newly broken tests in repo suite            │
│          │                                                                              │
│          ├── Pass ──► Phase 6: Publication Gate & Human-in-the-Loop PR                  │
│          │            - Requires verification_level == "reproduced_and_fixed"           │
│          │            - Opens PR for review (no unattended auto-commits initially)      │
│          │                                                                              │
│          └── Fail ──► Phase 7: Clean Baseline Retry (Max 3 attempts)                    │
│                       - Resets target_file to original unpatched code                   │
│                       - Passes trimmed pytest diff + traceback to Agent 1               │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 6. Component Responsibilities & Implementation Breakdown

All new deterministic modules reside in [`backend/app/services/autofix/verification/`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix).

```
backend/app/services/autofix/
├── verification/                 <-- NEW modular deterministic engine
│   ├── __init__.py
│   ├── sandbox.py                <-- Fail-closed sandbox & PYTHONPATH isolation
│   ├── _autofix_plugin.py        <-- Pytest plugin: target spy & network isolation
│   ├── calibration.py            <-- Validates Repro is RED, Happy/Edge are GREEN
│   ├── frozen_tree.py            <-- Read-only test protection & SHA256 verification
│   ├── signature_guard.py        <-- Strict AST signature invariance & caller check
│   ├── pytest_runner.py          <-- Subprocess runner with strict JUnit XML parser
│   ├── regression.py             <-- Baseline-aware differential regression suite
│   └── verdict.py                <-- Computes verification_level and enforces gates
├── codestral_service.py          <-- Updated: synthesizes pytest files, not JSON
├── local_code_reader.py          <-- Updated: path traversal guard + caller discovery
├── vibe_verification_service.py  <-- Updated: orchestrator using verification/ engine
├── fix_agent_service.py          <-- Updated: includes repro test in proposal
├── batch_fix_service.py          <-- Updated: strict publication gate on verification_passed
└── gitops_service.py             <-- Updated: in-memory agent clone; PR evidence
```

### Detailed Component Roles:

1. **[`verification/sandbox.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/sandbox.py)**:
   - Initializes an ephemeral directory (`tempfile.mkdtemp(prefix="mistral_vibe_sandbox_")`).
   - **Fail-Closed**: If sandbox creation fails, aborts immediately; never touches the real repository.
   - **Credential Redaction**: Redacts production `.env` secrets before copying to sandbox.
   - Forces `PYTHONPATH` so sandbox source precedes host packages.
2. **[`verification/_autofix_plugin.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/_autofix_plugin.py)**:
   - Pytest plugin loaded via `-p verification._autofix_plugin`.
   - Injects a function call spy into the target component to ensure tests actually execute the target logic.
   - Blocks outbound network sockets (except localhost) to ensure badly mocked tests cannot leak API keys or call live external services.
3. **[`verification/calibration.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/calibration.py)**:
   - Executes generated tests against the unpatched sandbox.
   - **Enforces rules**:
     - `repro`: MUST fail during test execution (call phase, not collection/import crash) with call count >= 1.
     - `happy`: MUST pass with call count >= 1.
     - `edge`: MUST pass with call count >= 1.
   - Flaky tests (changing result on immediate re-run) or unrepairable tests are discarded.
4. **[`verification/frozen_tree.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/frozen_tree.py)**:
   - **Read-Only Test Storage**: Writes the calibrated test suite to a read-only directory outside the agent's workdir.
   - Computes SHA256 hashes of all sandbox files (excluding `.git`, `__pycache__`, `.pytest_cache`).
   - Post-patch verification enforces that *only* `target_file` has changed.
5. **[`verification/signature_guard.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/signature_guard.py)**:
   - Parses AST of the target function before and after patching.
   - **Strict Signature Invariance**: Disallows adding new parameters (even with default values) and disallows removing parameters. Enforces identical async/sync semantics.
6. **[`verification/pytest_runner.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/pytest_runner.py)**:
   - Runs `uv run pytest <test_path> --junitxml=<path> -v`.
   - Parses JUnit XML for machine-readable status. If XML is missing, malformed, or timed out, marks run as `unverified` (no keyword fallback).
   - Extracts assertion failure lines and 50-line tracebacks for retry feedback.
7. **[`verification/regression.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/regression.py)**:
   - Runs `pytest` across the repository `tests/` directory prior to patching (baseline) and after patching.
   - Computes diff: fails *only* if tests that passed in baseline now fail. If runner is missing, marks run as unverified.
8. **[`verification/verdict.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/verification/verdict.py)**:
   - Computes honest `verification_level`:
     - `reproduced_and_fixed`: Repro was red before, green after; regression gate passed.
     - `contract_tested`: Only happy/edge tests passed; regression gate passed.
     - `compile_and_regression_only`: Non-reproducible latency/prompt issue; clean compile & regression gate passed.
     - `unverified`: Syntax errors, runner crashes, or test failures.
9. **[`batch_fix_service.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/batch_fix_service.py)**:
   - Updates `apply_candidates` filter:
     ```python
     apply_candidates = [
         item for item in verified_items
         if item.get("proposal")
         and item.get("verification_passed") is True
         and item.get("verification_result", {}).get("verification_level") == "reproduced_and_fixed"
         and "error" not in item
     ]
     ```
10. **[`gitops_service.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/himanshu-dev/backend/app/services/autofix/gitops_service.py)**:
    - In `_propose_agent_fix()`, removes `client.beta.agents.update()`. Constructs an in-memory clone for verification, ensuring production agents remain untouched until human approval.

---

## 7. Head-to-Head Comparison

| Feature / Dimension | Legacy Auto-Fix Pipeline | Redesigned Antigravity Pipeline |
|:---|:---|:---|
| **Test Representation** | JSON dictionary (`input_sets` + `expected_fields`) | Executable Python file (`test_repro_*.py`) with `pytest` |
| **Mocking Implementation** | 650 lines of regex auto-mocking in `vibe_test_harness.py` | Explicit `unittest.mock` / `pytest-mock` in test code |
| **Test Validation** | Never run on unpatched code (blind trust in LLM) | **Calibration step**: verifies Repro is RED, Happy is GREEN |
| **Test Runner** | Agent 2 (Headless Mistral Vibe LLM) | Native OS subprocess (`uv run pytest --junitxml`) |
| **Pass/Fail Verdict** | Keyword fallback ("no error words" = pass) | Strict JUnit XML parse; failures fail closed |
| **Test Immutability** | None (Agent can edit tests) | **Two-layer**: Read-only mount + SHA-256 snapshot |
| **Signature Safety** | Vulnerable to parameterization with buggy defaults | **Strict AST Invariance**: No added parameters allowed |
| **Batch Publication Gate** | Publishes any item with no Python exception | **Strict Gate**: Requires `verification_level == "reproduced_and_fixed"` |
| **Cloud Agent Proposals** | Mutates live production agent during proposal | **In-memory clone**: Production agent untouched |
| **Sandbox Security** | Falls back to real repo; leaks `.env` secrets | **Fail-closed**: Aborts on failure; credentials redacted |
| **Retry Starting Point** | Mutated baseline (edits broken patch from attempt 1) | **Clean baseline** (resets `target_file` to original code) |
| **Retry Feedback** | Truncated console logs (first 1000 chars of stdout) | Rich terminal pytest assertion diff & short traceback |
| **Concurrency on Windows** | Mutex lock wraps both Agent 1 and Agent 2 | Mutex lock wraps **only Agent 1** |
| **Publication Policy** | Auto-commits to `dev` branch | **Human-in-the-Loop PR**; auto-commit requires shadow rollout |

---

## 8. Prioritized Work Breakdown

### Priority 0: Hard Trust Boundaries & Publication Gates
- [ ] Fix `batch_fix_service.py` to gate on `verification_passed is True` and `verification_level == "reproduced_and_fixed"`.
- [ ] Isolate `_propose_agent_fix()` in `gitops_service.py` using in-memory agent configuration clones.
- [ ] Add path-traversal confinement (`is_relative_to(root)`) in `local_code_reader.py`.
- [ ] Make sandbox creation fail-closed (no real-repo fallback) and redact `.env` secrets.

### Priority 1: Deterministic Engine & Invariant Verification
- [ ] Build `backend/app/services/autofix/verification/` package (`sandbox.py`, `_autofix_plugin.py`, `calibration.py`, `frozen_tree.py`, `signature_guard.py`, `pytest_runner.py`, `regression.py`, `verdict.py`).
- [ ] Implement read-only test mount / external directory in `frozen_tree.py`.
- [ ] Implement strict AST signature invariance in `signature_guard.py`.
- [ ] Update `codestral_service.py` to synthesize executable `pytest` files instead of JSON.
- [ ] Implement clean baseline file restoration in `vibe_verification_service.py` retry loop.

### Priority 2: Shadow Rollout & Deprecation
- [ ] Execute shadow rollout against Blueprint Case Studies A through F.
- [ ] Measure false-green and false-red rates, latency, and token consumption.
- [ ] Deprecate `harness_templates/vibe_test_harness.py` and legacy Agent 2 execution.
