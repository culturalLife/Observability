# 🚀 Mistral Observability: Autonomous Auto-Fix & Mistral Vibe Verification Engineering Journal

- **Project**: Mistral Observability Workflow Reliability
- **Branch**: `himanshu-v2` (`https://github.com/YASHGUPTA9063/Mistral-Observability/tree/himanshu-v2`)
- **Target Managed Repository**: `culturalLife/fixAgentTesting` / `trial-workflow`
- **Latest Verified Milestone**: **PR #5 Published Successfully** ([View PR #5 on GitHub](https://github.com/culturalLife/fixAgentTesting/pull/5))
- **Date**: August 18, 2026
- **Time**: 21:17 IST (UTC+05:30)

---

## 1. Executive Summary & How the Entire System Works

The **Mistral Observability Self-Healing Platform** autonomously bridges the gap between production telemetry anomalies and git codebase remediation.

```
                           ┌────────────────────────────────────────────────────────┐
                           │      1. Multi-Judge Telemetry & Anomaly Scan           │
                           │   • 6 Workspace Judges evaluate traces & spans         │
                           │   • Detects schema errors, crashes, latency spikes     │
                           └───────────────────────────┬────────────────────────────┘
                                                       │
                                                       ▼
                           ┌────────────────────────────────────────────────────────┐
                           │      2. Phase 1: Propose Fix (Codestral / Agent)       │
                           │   • In-context surgical patch (before ➔ after)          │
                           │   • Synthesizes 3 dynamic Pydantic test input sets     │
                           └───────────────────────────┬────────────────────────────┘
                                                       │
                                                       ▼
                           ┌────────────────────────────────────────────────────────┐
                           │      3. Phase 2.5: Mistral Vibe Pre-Flight Verification│
                           │   • Spawns Mistral Vibe CLI (`vibe 2.24.1`)            │
                           │   • Applies code fix semantically in target repo       │
                           │   • Runs 3 dynamic test scenarios via `uv run python`  │
                           │   • Asserts Pydantic validation & zero exceptions      │
                           └───────────────────────────┬────────────────────────────┘
                                                       │
                                                       ▼
                           ┌────────────────────────────────────────────────────────┐
                           │      4. Phase 2: Human-In-The-Loop Approval & GitOps   │
                           │   • Operator clicks "Approve & Open PR"                │
                           │   • Mistral GitHub MCP Connector creates branch        │
                           │   • Commits patched code & publishes rich GitHub PR    │
                           └────────────────────────────────────────────────────────┘
```

---

## 2. End-to-End System Components & Architecture

### A. Telemetry & Multi-Judge Evaluation Engine
* **File**: [`backend/app/services/trace_eval_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/trace_eval_service.py)
* Runs 6 domain judges across workflow telemetry:
  1. *Goal Completion Judge*
  2. *Tool Calling Correctness Judge*
  3. *Error & Exception Judge*
  4. *Latency & Performance Judge*
  5. *State & Context Consistency Judge*
  6. *Domain Rule Compliance Judge*
* Automatically flags root causes such as `SPAN_EXCEPTION_ERROR` and `TOOL_INVALID_ARGUMENTS`.

### B. In-Context Fix Synthesis (Phase 1)
* **File**: [`backend/app/services/fix_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/fix_agent_service.py)
* Generates surgical `before` and `after` code replacements and synthesizes **3 dynamic semantic test input sets**:
  - **Set 1 (Trace Failure Scenario)**: Mirrors the exact failure payload from the trace.
  - **Set 2 (Happy Path Flow)**: Normal standard workflow execution to prevent regressions.
  - **Set 3 (Boundary Edge Case)**: Stress-tests boundary inputs (e.g. $0.00 claim, empty tool lists).

### C. Mistral Vibe CLI Automated Verification Engine (Phase 2.5)
* **File**: [`backend/app/services/vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py)
* Directly operates in the developer's target repository (`LOCAL_REPO_PATH`):
  - Spawns `vibe -p "<imperative_prompt>" --workdir "<repo_path>" --trust --auto-approve --output text`.
  - Reuses the existing `.venv` / `uv` runtime environment.
  - Locates the target file, replaces the code snippet, verifies Python syntax, and runs all 3 synthetic scenarios using `uv run python`.
  - Returns a structured `ApiVerifyFixResponse` (`overall_passed`, `checks`, `input_set_results`, `combined_logs`).

### D. Human-In-The-Loop GitOps & PR Publication (Phase 2)
* **Files**: [`backend/app/services/gitops_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/gitops_service.py) & [`backend/app/api/v1/routes/gitops.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/gitops.py)
* When approved by the developer in the UI, uses the **Mistral MCP GitHub Connector (`019d8b52-6f1c-72db-97bf-7284f2bf5ead`)** to create an isolated branch (e.g. `autofix/compliance_reasoning_spa-exec-l-67170`), commit the verified code, and publish the Pull Request on GitHub.

---

## 3. Engineering History: What We Tried, What Failed & What Worked

| Date & Time | Component / Location | Attempted Strategy | Failure / Blocker Encountered | Resolution Applied (What Worked) |
| :--- | :--- | :--- | :--- | :--- |
| **Aug 18, 02:00 IST** | `backend/app/services/verification_service.py` | Bespoke 3-stage substring/regex anchor matching + static `_sandbox_runner.py` script generation. | Brittle substring matching failed on minor line wraps/comments. Dynamic runner generation could not adapt to cross-file imports or decorator wrappers. | Marked legacy engine as **DEPRECATED / NOT USABLE** and designed the Mistral Vibe CLI autonomous agent. |
| **Aug 18, 18:12 IST** | `backend/.env` & `C:\Users\Himanshu\.vibe\config.toml` | Initial Mistral Vibe CLI integration. | `Error: API error from tcs (model: codestral-2508): Invalid API key`. The `.env` file had inline comments `#document ai workspace`, and `~/.vibe/config.toml` had an obsolete `tcs` profile. | Sanitized `backend/.env` with clean `MISTRAL_API_KEY=XrMp2ZC7GpZrJp8nDTt6Miz5dY0LwE3E`, and updated `config.toml` to point directly to `https://api.mistral.ai/v1`. |
| **Aug 18, 19:48 IST** | `C:\Users\Himanshu\.vibe\config.toml` | Writing config using PowerShell `Set-Content`. | `tomllib.TOMLDecodeError: Invalid statement (at line 1, column 1)`. PowerShell 5.1 added a UTF-8 BOM (`\xef\xbb\xbf`) which Python 3.11+ `tomllib` rejects. | Created [`scratch/fix_vibe_config.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/scratch/fix_vibe_config.py) to write UTF-8 without BOM and validated it with `tomllib.load()`. |
| **Aug 18, 20:03 IST** | `backend/app/services/vibe_verification_service.py` | Running Vibe with passive/conversational prompt. | Vibe output: *"I'm sorry, but I currently don't have the capability to access or modify files in your workspace..."* The prompt was framed conversationally rather than imperatively. | Rewrote task prompt with explicit, imperative tool instructions: `USE YOUR FILE TOOLS to...` and passed `--trust --auto-approve`. |
| **Aug 18, 20:40 IST** | `backend/app/services/vibe_verification_service.py` | Running Vibe in target repository with bare `python`. | Vibe test failed with `ModuleNotFoundError: No module named 'mistralai.workflows'` because system python was invoked instead of the project's `uv` environment. | Updated `_detect_python_executable()` to prioritize `uv run python` and added strict prompt requirements to execute all tests with `uv run python` and `sys.path.insert(0, 'src')`. |
| **Aug 18, 20:59 IST** | Target Repo & UI (`evaluations.tsx`) | Direct repository execution with `uv run python`. | **SUCCESS (100% PASS in 128.5s)**: Vibe located `src/examples/ecommerce_claims/activities.py`, applied string concatenation to `reasoning_summary`, and passed all 3 dynamic scenarios! | Enabled the **"Approve & Open PR (GitHub)"** action in the UI. |
| **Aug 18, 21:10 IST** | GitHub Repository `culturalLife/fixAgentTesting` | Operator clicked "Approve & Open PR". | **PR #5 PUBLISHED SUCCESSFULLY**: Created branch `autofix/compliance_reasoning_spa-exec-l-67170`, committed fix `80b62af`, and published [Pull Request #5](https://github.com/culturalLife/fixAgentTesting/pull/5). | Verified that the code change in `trial-workflow/src/examples/ecommerce_claims/activities.py` resolved the Pydantic type error. |
| **Aug 20, 00:50 IST** | `backend/.env`, `config.py`, `client.py` | Migration to TCS Dev Organisation (`workspace: mistral ai coe`) with custom server endpoint `https://api.f418c72b5f65.dc.mistral.ai`. | `client.beta.observability.traces.search()` returned `403 AUTH_FORBIDDEN_NOT_WORKSPACE_ADMIN`, and `codestral-latest` returned `400 invalid_model`. | Parameterized `server_url` across all `Mistral()` client instantiations; updated default Codestral model to `codestral-2508`; provisioned all 6 Workspace Judges (`mistral-medium-latest`) and the Auto-Fix Platform Agent (`ag_01a01b7b368c730692573971ae490fdf`). |
| **Aug 20, 01:05 IST** | `C:\Users\Himanshu\.vibe\config.toml` & `vibe_verification_service.py` | Vibe CLI integration on custom server endpoint. | Vibe hung on Windows standard streams and failed parsing when `providers` was formatted as a TOML dict instead of an array of tables (`[[providers]]`). | Formatted `config.toml` with `[[providers]]` and `[models.codestral-2508]`; added `stdin=subprocess.DEVNULL` to `vibe_verification_service.py`. Verified live test run in **12.8 seconds** with 100% scenario pass rate. |

---

## 4. Live Verification Evidence: Target Codebase & GitHub PR #5

### A. Live Codebase Verification
* **Target File**: `C:\Users\Himanshu\Downloads\Document-Ai-branch-vm2\backend-v2\trial-workflow\src\examples\ecommerce_claims\activities.py` (Lines 219–224):
```python
raw_summary = parsed.get("reasoning_summary", "Claim evaluated under store policy.")
if isinstance(raw_summary, (dict, list)):
    raw_summary = " ".join(str(item) for item in (raw_summary if isinstance(raw_summary, list) else [raw_summary]))
elif not isinstance(raw_summary, str):
    raw_summary = str(raw_summary)

result = ComplianceReasoningResult(
    is_eligible=bool(parsed.get("is_eligible", True)),
    risk_score=float(parsed.get("risk_score", 0.0)),
    applicable_clauses=clauses if isinstance(clauses, list) else [str(clauses)],
    reasoning_summary=raw_summary,
)
```

### B. Published GitHub Pull Request
* **PR Link**: [https://github.com/culturalLife/fixAgentTesting/pull/5](https://github.com/culturalLife/fixAgentTesting/pull/5)
* **Branch**: `autofix/compliance_reasoning_spa-exec-l-67170`
* **Commit SHA**: `80b62af`
* **Title**: `fix(compliance_reasoning_span): enforce reasoning_summary as string`

### C. Live Verification Evidence: TCS Dev Org (`mistral ai coe`) & Custom Server
* **Server URL**: `https://api.f418c72b5f65.dc.mistral.ai`
* **Organization & Workspace**: TCS Dev Organisation ➔ `mistral ai coe`
* **Active Models**: `codestral-2508`, `mistral-medium-latest`, `mistral-large-latest`
* **Autonomous Vibe Verification Run**:
  ```text
  [Vibe Stream] Connected to session: session_20260819_140135_e48036fd
  [Vibe Live ToolCall] read_file: {"file_path": "src/examples/ecommerce_claims/activities.py"}
  [Vibe Live ToolCall] write_file: {"file_path": "_vibe_test_harness.py"}
  [Vibe Live ToolCall] bash: uv run python _vibe_test_harness.py
  [Vibe Live Assertion] [PASS] Scenario 1: Trace failure scenario
  [Vibe Live Assertion] [PASS] Scenario 2: Normal happy path
  [Vibe Live Assertion] [PASS] Scenario 3: Edge case scenario
  [Vibe Live ToolCall] bash: rm -f _vibe_test_harness.py
  Overall Duration: 12,882 ms (12.8s) | Status: 100% Passed
  ```

### D. Real-Time Frontend Streaming Architecture (August 20, 2026)
* **Endpoint**: `POST /api/gitops/verify-fix-stream`
* **Transport**: `application/x-ndjson` streamed over HTTP via `StreamingResponse`
* **UI Features**:
  1. **Dynamic Stepper**: Real-time progress across 4 verification milestones (Init ➔ AST ➔ Harness ➔ uv run).
  2. **Active Action Indicator**: Shows current function AST inspection or test execution.
  3. **Live Scenario Checkmarks**: Instant green pills as each dynamic scenario passes.
  4. **Dark Glass Terminal Console**: Monospace auto-scrolling terminal window displaying live reasoning, tool calls (`read_file`, `write_file`, `bash`), and test tracebacks.

---

## 5. Developer Guide: How to Use the System

1. **Start the Servers**:
   ```bash
   # Backend:
   cd backend
   uv run uvicorn main:app --reload --port 8001

   # Frontend:
   cd frontend
   npm run dev
   ```
2. **Scan Telemetry**: Open `http://localhost:5173/evaluations` and click **"Run Auto-Fix Scan"**.
3. **Propose Code Fix**: On any anomaly card, click **"Propose Code Fix (Mistral Agent)"**.
4. **Pre-Flight Verify with Mistral Vibe**: Click **"Run Mistral Vibe Verification"** (watch real-time 4-step execution and live terminal logs stream).
5. **Approve & Publish**: Once all 3 dynamic scenarios show green checkmarks (`All Checks Passed`), click **"Approve & Open PR (GitHub)"**.
