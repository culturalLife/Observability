# The Journey: Building the Self-Evolving Observability & Remediation Engine

---

## 📖 Chapter 1: The Vision & Starting Point

Our mission was to transform an experimental backend script into a fully autonomous, **Self-Evolving Multi-Agent Observability & Auto-Remediation Platform**.

### Key Realizations
1. **Telemetry Ingestion**: Mistral agents capture OpenTelemetry traces automatically during workflow execution and stream them to the Mistral Cloud Observability API (`GET /v1/observability/traces`, `GET /v1/observability/traces/{id}/spans`).
2. **The Gap**: The backend had early evaluation code in `trace_eval_service.py`, but it was disconnected from the frontend, ran outdated judges, lacked correlation grouping, and had no automated mechanism to modify or fix failing agent prompts.
3. **The Goal**: Build a closed loop:
   $$\text{Telemetry Ingestion} \longrightarrow \text{6 Scoped Judges} \longrightarrow \text{Anomaly Pinpointing} \longrightarrow \text{Codestral Patch Synthesis} \longrightarrow \text{1-Click Live Agent Patching}$$

---

## 🧹 Chapter 2: Repository Knowledge Consolidation & Cleanup

Before expanding the codebase, we audited and cleaned up the repository:
1. **Centralized Knowledge Base**: Gathered fragmented markdown files across `backend/knowledge/`, `backend/knowledge/judgesDesign/`, and the root directory into a structured root `docs/` directory:
   - `docs/backend/judges/`
   - `docs/backend/telemetry/`
   - `docs/backend/workflows/`
   - `docs/frontend/`
2. **Removed Redundant Legacy Files**: Deleted obsolete standalone scripts and legacy routers (`spark_engine.py`, `pipeline.py`, `fetch_mistral_data.py`, `mistral_client.py`, `workflow_client.py`).

---

## ⚖️ Chapter 3: Auditing & Upgrading the Judge Suite to `mistral-medium-latest`

We audited the existing judges, pruned redundant ones, and re-architected the suite:

1. **Deleted the Legacy "Correctness" Judge** (`4a125497-6ea7-47a6-b0d1-8b52f0af5685`): It was subjective, redundant with Adherence and Completeness, and lacked actionable rubrics.
2. **Standardized Regression Scales**: Updated regression metrics (Adherence, Completeness) to an updated **1.0 to 5.0** standard scale.
3. **Migrated All Judges to `mistral-medium-latest`**: Upgraded the 4 core judges to leverage Mistral's latest medium reasoning model.
4. **Created 2 New Specialized Judges**:
   - **`Agent Handoff & State Integrity`** (`c3fbce09-d92e-4f9b-92f2-2896af080d87`, Session Scope) — Detects dropped context, missing payload keys, and broken transitions across multi-agent handoffs.
   - **`Schema & Extraction Grounding`** (`822a3901-0e6b-4378-a1c3-5e5ae85ead7b`, Span Scope) — Detects hallucinated fields, schema violations, and ungrounded structured JSON extractions.
5. **The Final 6 Active Workspace Judges**:
   - `Workflow Goal Attainment` (Session / Execution)
   - `Agent Handoff & State Integrity` (Session / Workflow)
   - `Tool-Call & Parameter Validity` (Span)
   - `Schema & Extraction Grounding` (Span)
   - `Answer Completeness & Response Quality` (Trace)
   - `Instruction Adherence & Format Conformance` (Trace)

---

# Walkthrough: Mistral Observability Workflow Reliability

The repository and architecture have been committed and pushed to branch `himanshu-v2` at [`YASHGUPTA9063/Mistral-Observability`](https://github.com/YASHGUPTA9063/Mistral-Observability/tree/himanshu-v2).

---

## 🏛️ System Architecture Summary

```mermaid
graph TB
    subgraph Client_Layer ["Client & Interface Layer"]
        UI["Auto-Fix Studio (React + Vite + TanStack Query)"]
    end

    subgraph API_Layer ["FastAPI Gateway (/api/v1)"]
        R_GitOps["/api/gitops (propose, verify, apply)"]
        R_Eval["/api/evaluations (6-judge batch sweeps)"]
    end

    subgraph Core_Services ["Remediation & Execution Engine"]
        S_Local["Local Code Reader (local_code_reader.py)"]
        S_Code["Codestral Service (codestral_service.py)"]
        S_Vibe["Vibe Verification Engine (vibe_verification_service.py)"]
        S_AgVer["Agent Verification Service (agent_verification_service.py)"]
        S_Fix["Fix Agent Service (fix_agent_service.py)"]
    end

    subgraph Target_Environments ["Execution Sandbox & GitHub"]
        Local_Repo["Target Local Repo (trial-workflow)"]
        GH_REST["Remote GitHub REST API (Pull Requests)"]
        Mistral_Cloud["Mistral Cloud Platform (Agents & Models)"]
    end

    UI --> R_GitOps
    UI --> R_Eval
    R_GitOps --> S_Local
    R_GitOps --> S_Code
    R_GitOps --> S_Vibe
    R_GitOps --> S_AgVer
    R_GitOps --> S_Fix

    S_Local --> Local_Repo
    S_Code --> Mistral_Cloud
    S_Vibe --> Local_Repo
    S_AgVer --> Mistral_Cloud
    S_Fix --> GH_REST
```

---

## 🚀 Key Milestones Delivered & Pushed

1. **Dual-Track Remediation Router**:
   - **Route A (Cloud Agents `ag_...`)**: Direct in-place updates via `client.beta.agents.update()`. Real conversation verification against ephemeral `[TEMP-VERIFY]` clones.
   - **Route B (Python Workflow Activities)**: Direct filesystem reading (`local_code_reader.py`), 2–5s patch synthesis with `codestral-latest`, and GitHub REST PR creation.
2. **Deterministic Type Coercion & Autonomous Vibe Runner**:
   - Dynamic introspection of Pydantic type hints (`typing.get_type_hints`).
   - Autonomous self-healing prompt: Vibe inspects test exceptions and adjusts code until all 3 scenarios pass.
   - Verbose terminal output streamed live to the UI.
3. **Comprehensive Documentation & GitHub Homepage**:
   - Top-level `README.md` with system architecture diagrams, sequence flows, and quickstart guide.
   - Detailed specification documents in `docs/`.

---

## 🤖 Chapter 4: Mistral Platform Agents Integration Layer

[`backend/app/integrations/mistral/agents.py`](file:///backend/app/integrations/mistral/agents.py)

We implemented an integration layer to interact directly with Mistral Platform Agents (`client.beta.agents`):
- `list_agents(page_size, page_token)`: Lists workspace agents.
- `fetch_agent_config(agent_id)`: Fetches full agent definitions including system instructions, model, and tool schemas.
- `update_agent_config(agent_id, ...)`: Updates live agent configurations directly on Mistral Cloud.
- Added custom domain exceptions (`AgentError`, `AgentNotFoundError`, `AgentAPIError`) in `backend/app/core/exceptions.py`.

---

## 🧠 Chapter 5: Codestral Patch Synthesis Service

[`backend/app/services/codestral_service.py`](file:///backend/app/services/codestral_service.py)

We built an automated remediation engine powered by `codestral-latest` with `response_format={"type": "json_object"}`. When any judge flags an anomaly:
1. Codestral receives the judge verdicts, trace prerequisite context, and live agent configuration.
2. It pinpoints the root cause and synthesizes a structured patch proposal:
   - `patch_type` (`PROMPT_INSTRUCTION_FIX`, `TOOL_SCHEMA_OR_PARAMETER_FIX`, `HANDOFF_STATE_FIX`, `GROUNDING_OR_OUTPUT_SCHEMA_FIX`)
   - `original_snippet` vs `proposed_snippet` diff
   - `confidence_score` (e.g. 0.95)
   - `preventative_measures`

---

## ⚡ Chapter 6: Trace Evaluation Engine & Telemetry Ingestion

[`backend/app/services/trace_eval_service.py`](file:///backend/app/services/trace_eval_service.py)

1. **Span Clustering**: Groups spans across traces into multi-agent execution units by `gen_ai.workflow.execution_id`.
2. **Prerequisite Extraction**: Assembles workflow goals, chronological agent handoffs, tool calls, final results, and agent IDs.
3. **Conditional Skip Rules**: Intelligent rules skip irrelevant judges (e.g., skips tool judge if no tools were called, skips handoff judge for single-step runs).
4. **Optimized Pagination**: Patched `fetch_traces_raw` in `observability.py` to stop fetching immediately once the requested trace limit is reached.

---

## 🌐 Chapter 7: API Layer & Endpoints

- `POST /api/evaluations/batch`: Runs the full batch scan, evaluates all 6 judges, and generates Codestral remediation cards.
- `GET /api/agents`: Lists workspace agents.
- `GET /api/agents/{agent_id}`: Fetches specific agent details.
- `PATCH /api/agents/{agent_id}`: Updates agent instructions/tools live.
- Updated CORS configuration in `backend/app/main.py` to allow `PATCH` and `DELETE` requests.

---

## 💻 Chapter 8: Frontend Auto-Remediation UI (`/evaluations`)

[`frontend/src/routes/evaluations.tsx`](file:///frontend/src/routes/evaluations.tsx)

We designed and built a dedicated Auto-Remediation console:
- **Scan Toolbar**: Trace sample size selector (2, 5, 10, 20 traces), service/status filter, specific trace ID filter.
- **KPI Summary Banner**: Scanned units, anomalies detected, remediation readiness, active judges count.
- **Codestral Remediation Action Cards**:
  - Root Cause & Actionable Strategy cards.
  - Side-by-side Codestral Patch Diff viewer with copy buttons.
  - One-click **"Apply Patch to Agent"** button.
  - **"Inspect Live Agent"** modal with raw prompt/schema viewer.
- **6-Judge Evaluation Matrix**: Color-coded verdict badges with expandable reasoning accordions.
- **Navigation**: Added to sidebar navigation in `AppShell.tsx`.

---

## 🔧 Chapter 9: Debugging & Validation

1. **Socket Collision (WinError 10013 / 10048)**:
   - Diagnosed that port 8000 was bound by `language_server_windows_x64` (IDE process).
   - Configured backend to port 8001 (`BACKEND_PORT=8001` in `backend/.env`) and set `VITE_API_URL=http://localhost:8001` in `frontend/.env`.
2. **TanStack Router Hydration**:
   - Removed `export default` from `EvaluationsPage` to conform with TanStack Router code-splitting conventions.
3. **API Namespace Method Binding**:
   - Added evaluation and agent methods to the `export const api = { ... }` object in `frontend/src/lib/obs/api.ts`.
4. **Live End-to-End Stress Test**:
   - Scanned live telemetry traces from Mistral Cloud.
   - Evaluated all 5 execution units across the 6 judges.
   - Successfully flagged `TOOL_INVALID_ARGUMENTS` on `exec-local-9a94e274`.
   - Codestral synthesized a **95%-confidence `HANDOFF_STATE_FIX`** for `VerificationToolAgent`.

---

## 🚀 Chapter 10: GitHub Synchronization (v1)

Committed and pushed to GitHub branch **`himanshu`**:
- Cleaned and organized documentation in `docs/`.
- Backend agents integration, Codestral service, and evaluation routes.
- Frontend `/evaluations` Auto-Remediation console and query hooks.
- Migration and validation scripts in `scratch/`.

---

## 🔄 Chapter 11: GitOps Auto-Fix Pipeline & Dual-Track Remediation (`himanshu-v2`)

In v2, we evolved from single-agent prompt patching into a full **Two-Phase Human-In-The-Loop (HITL) GitOps Code Remediation Pipeline**:

1. **Dual-Track Differentiation**:
   - **Mistral Cloud Agents (`ag_...`)**: Remediation targets the Mistral Platform Agent configuration via `PATCH /api/agents/{id}` (updating system instructions, tools, handoffs, and hyperparameters) + optional local repo sync.
   - **Python Code Components / Activities**: Pure Python workflow activities (e.g. `activities.py`, `VerificationToolAgent`) target the GitHub repository via GitOps Pull Requests (`POST /api/gitops/propose-fix` ➔ `POST /api/gitops/apply-fix`).
2. **Two-Phase HITL Safety Gate**:
   - **Phase 1 (`propose-fix`)**: Strictly read-only analysis. The Mistral Fix Agent reads the source code from GitHub, diagnoses root cause against judge verdicts, and generates a surgical `before`/`after` diff preview.
   - **Phase 2 (`apply-fix`)**: Gated behind explicit human approval (`[Approve & Open PR]`). On confirmation, creates a branch `autofix/{component}-{short_id}`, commits the surgical patch, and opens a Pull Request with full diagnostic provenance.

---

## 🛠️ Chapter 12: Mistral Platform Fix Agent with MCP Connector & Deterministic Fallbacks

We provisioned a persistent `mistral-medium-latest` agent with the official GitHub MCP Connector tool attached:
1. **Agent Self-Discovery & Persistence**:
   - `ensure_fix_agent()` searches for existing agents by `MISTRAL_FIX_AGENT_ID` or name (`Mistral Observability Auto-Fix Agent`), automatically persisting the ID to `.env`.
2. **Deterministic REST Fallbacks**:
   - **Phase 1 Fallback**: If the agent's proposal lacks verbatim file matching, the backend fetches file contents directly via GitHub REST API and triggers `synthesize_code_patch()` via `codestral-latest`.
   - **Phase 2 Fallback**: If the agent conversation does not invoke the GitHub MCP tool to open the PR, `_apply_fix_via_github_api()` directly executes branch creation, commit, and Pull Request creation via GitHub REST API using `GITHUB_PAT`. Verified live with Pull Requests published successfully on GitHub.

---

## ❓ Chapter 13: Architectural Q&A Reference & Operational FAQ

For ongoing reference, the key architectural questions and answers are compiled in **[`docs/ARCHITECTURE_QNA_FAQ.md`](docs/ARCHITECTURE_QNA_FAQ.md)**:
- **Trace Ingestion & Span Metadata**: Differentiating between Workflow Activities (`gen_ai.activity.name`), Cloud Agents (`mistral.agent.id`), and Tool calls (`gen_ai.tool.name`).
- **Mistral Beta Agents API**: Complete capabilities including prompt instructions, function tools, connectors, hyperparameters (`completion_args`), handoffs (`handoffs: List[str]`), and version history (`list_versions`).
- **Dual-Update Mechanics**: Updating live Cloud agents while simultaneously committing local repository sync PRs.
- **Workflow Activity GitOps Lifecycle**: Automated code retrieval, surgical diff generation, and Pull Request orchestration.

---

## 🧪 Chapter 14: Test-Driven GitOps — Local Verification Before PR (Planned)

**Design Decision**: Remove the direct `[Update Agent (Mistral API)]` button. All remediation — whether targeting Cloud Agent configurations or Python activity code — must flow through the GitOps PR pipeline. This ensures every change is version-controlled, peer-reviewable, and the repo owner retains final authority.

### The Problem with 2-Phase (Current)
Phase 1 proposes a surgical diff. Phase 2 immediately opens a PR. But nobody has verified that the proposed code actually works. The agent might generate syntactically invalid Python, reference undefined variables, or break existing tests. The PR reviewer has to manually check all this.

### The 3-Phase Pipeline (Planned)

```
[Phase 1: Propose Fix]     →  [Phase 2.5: Verify Locally]  →  [Phase 3: Open PR]
 Agent reads GitHub repo,       Apply patch to LOCAL clone,      Only unlocked after
 proposes before/after           run syntax + lint + tests,       verification passes
 + exact file path               capture logs, REVERT file        (includes test evidence)
```

### Verification Levels
1. **Level 0 — Syntax (Always)**: `ast.parse()` — proves the patched Python file is syntactically valid.
2. **Level 1 — Static Analysis**: `ruff check` — catches undefined variables, unused imports, type issues.
3. **Level 2 — Test Execution**: `pytest` with auto-discovered test files related to the changed module.

### Key Safety Mechanism
The local file is always reverted via a `try/finally` pattern, even if tests crash, timeout, or the server is killed. The verification is non-destructive.

### New Backend Endpoint
`POST /api/gitops/verify-fix` — accepts the proposal, applies it locally, runs checks, reverts, returns pass/fail evidence.

### New Frontend State
The remediation card gains a `[🧪 Run Local Verification]` button after Phase 1. The `[Approve & Open PR]` button is gated behind successful verification. PR body includes embedded test logs.

### New `.env` Configuration
```env
LOCAL_REPO_PATH=C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow
VERIFY_COMMAND=pytest tests/ -x -q --tb=short  # optional
```

---

## Chapter 14: The Mistral Vibe CLI Verification Engine & Live GitOps PR Publication (August 18, 2026)

### The Vision
Replace bespoke, brittle AST regex/anchor matching and static runner scripts with **Mistral Vibe (`vibe 2.24.1`)** — Mistral's native automated CLI coding agent.

### Technical Breakthrough
1. **Direct Repository Execution**: Mistral Vibe operates directly in `LOCAL_REPO_PATH` (`trial-workflow`), leveraging its existing `.venv` dependencies, models, and virtual environment without file copy latency.
2. **Tool Permissions & Security**: Headless execution driven via `--trust --auto-approve --workdir "<repo_path>" --output text`.
3. **Dynamic 3-Scenario Verification**: Vibe executes the affected workflow activity against 3 dynamic synthetic test inputs using `uv run python` (with `src/` on `sys.path`).
4. **Live Verification Milestone**:
   - Trace anomaly: `SPAN_EXCEPTION_ERROR` on `compliance_reasoning_span`.
   - Bug: `reasoning_summary` list returned from LLM crashed Pydantic `str` validation.
   - Vibe verified the fix in 128.5s across all 3 scenarios (`overall_passed: true`).
   - Operator clicked "Approve & Open PR", publishing **[Pull Request #5 on GitHub](https://github.com/culturalLife/fixAgentTesting/pull/5)** (`autofix/compliance_reasoning_spa-exec-l-67170`, commit `80b62af`).

---

## 🏢 Chapter 15: Migration to TCS Dev Org (Workspace: `mistral ai coe`) & Custom Server Endpoint (August 20, 2026)

### 1. The Migration Context
To support enterprise-grade isolation and dedicated model hosting, we migrated the entire platform from the public endpoint to the **TCS Developer Organisation (`workspace: mistral ai coe`)** with a dedicated Mistral server URL and credentials:
- **Base URL**: `https://api.f418c72b5f65.dc.mistral.ai`
- **SDK Instantiation**: `Mistral(server_url="https://api.f418c72b5f65.dc.mistral.ai", api_key="...")`
- **Active Workspace**: `TCS dev organisation -> mistral ai coe`
- **Available Models**: `codestral-2508`, `codestral-small-latest`, `mistral-medium-latest`, `mistral-large-latest`, `mistral-small-latest`, `codestral-embed-2505`, etc.

### 2. Architectural & Codebase Updates

1. **SDK Client Singleton ([`backend/app/integrations/mistral/client.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/mistral/client.py))**:
   - Centralized `server_url` injection into `Mistral(**kwargs)` whenever `MISTRAL_BASE_URL` is defined.
   - Updated core default settings in [`backend/app/core/config.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py).

2. **Model Alignment for Codestral Remediation ([`backend/app/services/codestral_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/codestral_service.py))**:
   - Mapped the remediation and scenario generation agents to **`codestral-2508`** (the active Codestral model version hosted on the custom endpoint).

3. **Provisioning of 6 Workspace LLM Judges**:
   - Successfully created and registered the full 6-judge evaluation suite on `https://api.f418c72b5f65.dc.mistral.ai` using `mistral-medium-latest`:
     * `Instruction Adherence & Format Conformance` (`85d0b4b0-b2d5-4ecf-a87d-73427d5f9ff7`)
     * `Answer Completeness & Response Quality` (`265a1f4f-ad0a-4400-ac89-67a367d2fd8d`)
     * `Tool-Call & Parameter Validity` (`e2bd573e-d910-4071-9b67-8090ccb88f1d`)
     * `Workflow Goal Attainment` (`fc23d47a-20e6-4d88-b4cd-af4d6c611a0f`)
     * `Agent Handoff & State Integrity` (`9795c26a-e11f-4de2-b587-8b1edc3094dc`)
     * `Schema & Extraction Grounding` (`04677086-afbd-4c12-9b2b-7d4b36b6700e`)

4. **Auto-Fix Platform Agent Provisioning ([`backend/app/services/fix_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/fix_agent_service.py))**:
   - Provisioned **Mistral Observability Auto-Fix Agent** (`ag_01a01b7b368c730692573971ae490fdf`) on the new endpoint, configured with the GitHub MCP Connector (`019d8b52-6f1c-72db-97bf-7284f2bf5ead`).

5. **Mistral Vibe CLI (`vibe 2.24.2`) Integration & Verification**:
   - Resolved TOML schema for `C:\Users\Himanshu\.vibe\config.toml` (using `[[providers]]` array of tables and `[models.codestral-2508]`).
   - Updated [`vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py) with `stdin=subprocess.DEVNULL` and `codestral-2508` environment variables.
   - Executed live end-to-end test verification in **12.8 seconds** with 100% scenario pass rate.

---

## ⚡ Chapter 16: Real-Time Step-by-Step Vibe Execution Streaming in Frontend (August 20, 2026)

### 1. The Challenge
Previously, when the operator clicked "Run Mistral Vibe Verification", the UI displayed a static purple placeholder banner while the backend executed Vibe CLI in the background. The operator had to wait for the entire process to complete before seeing any output.

### 2. The Solution: Live Telemetry & Event Streaming Architecture
We upgraded the verification architecture to stream step-by-step progress, real-time reasoning, tool calls, and test results live into the browser:

```
[Mistral Vibe CLI] (vibe 2.24.2)
       │ (writes session events to ~/.vibe/logs/session/*.jsonl)
       ▼
[_tail_vibe_session_events] (Background Thread)
       │ (extracts reasoning, tool_calls, assertions)
       ▼
[POST /api/gitops/verify-fix-stream] (FastAPI StreamingResponse application/x-ndjson)
       │ (ReadableStream HTTP chunking)
       ▼
[Frontend: verifyGitOpsFixStream & React State]
       │
       ├── 1. Interactive 4-Step Stepper (Init ➔ AST ➔ Harness ➔ uv run)
       ├── 2. Live Action Banner (Active file / function inspection)
       ├── 3. Dynamic Pydantic Scenarios Grid (Scenario 1, 2, 3 live pass/fail)
       └── 4. Real-Time Monospace Terminal Console (auto-scrolling live logs)
```

### 3. Key Components Implemented
1. **Backend Event Callback Generator ([`vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py))**:
   - `_tail_vibe_session_events()` parses `read_file`, `write_file`, `bash`, reasoning, and `[PASS]/[FAIL]` assertions in real time.
   - Emits structured events: `step`, `log`, `scenario_result`, and `done`.
2. **FastAPI Streaming Endpoint ([`backend/app/api/v1/routes/gitops.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/gitops.py))**:
   - `POST /api/gitops/verify-fix-stream` running a worker thread and streaming NDJSON chunks via `StreamingResponse`.
3. **Frontend API Stream Consumer ([`frontend/src/lib/obs/api.ts`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/lib/obs/api.ts))**:
   - `verifyGitOpsFixStream()` using browser native `ReadableStream` and `TextDecoder`.
4. **Interactive Auto-Fix Studio UI ([`frontend/src/routes/evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx))**:
   - Rendered a live interactive console with 4-step milestones, active action ticker, dynamic scenario checkmarks, and a dark-glass terminal drawer with real-time log streaming.




