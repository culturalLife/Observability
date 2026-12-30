# 🚀 Mistral Observability Workflow Reliability

> **An End-to-End Enterprise Observability, Multi-Judge Telemetry Evaluation, and Autonomous GitOps Remediation Platform powered by Mistral AI, Codestral, and Mistral Vibe.**

---

## 🏛️ System Architecture & Execution Lifecycle

```mermaid
graph TB
    subgraph Client_Layer ["Client & Interface Layer"]
        UI["Auto-Fix Studio & Trace UI<br/>(React + Vite + TanStack Query)"]
        CLI_Dev["Developer Terminal & CLI Verifiers"]
    end

    subgraph API_Gateway ["FastAPI Gateway (/api/v1)"]
        R_Tel["/api/telemetry<br/>(Traces, Spans, Waterfall)"]
        R_Eval["/api/evaluations<br/>(Single & Batch Sweeps)"]
        R_Agent["/api/agents<br/>(Cloud Agents CRUD & Sync)"]
        R_GitOps["/api/gitops<br/>(propose, verify, apply)"]
    end

    subgraph Core_Services ["Backend Service & Orchestration Engine"]
        S_Eval["Trace Evaluation Engine<br/>(trace_eval_service.py)<br/>• 8 Workspace LLM Judges"]
        S_GitOps["GitOps Coordinator<br/>(gitops_service.py)<br/>• Dual-Track Remediation Router"]
        S_Local["Local Code Reader<br/>(local_code_reader.py)<br/>• Direct Filesystem AST & Grep"]
        S_Code["Codestral Remediation Service<br/>(codestral_service.py)<br/>• codestral-latest (2-5s)"]
        S_Fix["Fix Agent Service<br/>(fix_agent_service.py)<br/>• In-Process Remediation Agent (mistralai-agents)<br/>• REST Apply & PR Automation"]
        S_Vibe["Pytest Verification Engine<br/>(services/autofix/verification/)<br/>• Repro Test Calibration & Fixer"]
        S_AgVer["Agent Instruction Eval<br/>(agent_instruction_eval/)<br/>• Recommendation-Only Matrix"]
    end

    subgraph External_Integrations ["External Integrations & Toolchains"]
        Mistral_API["Mistral Cloud AI Platform<br/>• mistral-medium-latest (Judges & Diagnosis)<br/>• codestral-latest (Patches)<br/>• /v2/agents & legacy ag_ Reads"]
        GH_REST["GitHub REST API<br/>(Branches, Commits & PRs)"]
        Vibe_CLI["Mistral Vibe CLI Executable<br/>(vibe 2.24.1)"]
    end

    subgraph Target_Environments ["Target Repositories & Execution Runtimes"]
        Local_Repo["Target Local Codebase<br/>(LOCAL_REPO_PATH: trial-workflow)<br/>• .venv / uv environment<br/>• Direct Filesystem Access"]
        Remote_GH["Target GitHub Repository<br/>(culturalLife/fixAgentTesting)<br/>• Pull Requests & Branches"]
    end

    %% Client to API
    UI --> R_Tel
    UI --> R_Eval
    UI --> R_Agent
    UI --> R_GitOps
    CLI_Dev --> S_Vibe

    %% API to Services
    R_Eval --> S_Eval
    R_GitOps --> S_GitOps
    S_GitOps --> S_Local
    S_GitOps --> S_Code
    S_GitOps --> S_Fix
    S_GitOps --> S_Vibe
    S_GitOps --> S_AgVer

    %% Local Code Reader
    S_Local -->|Direct fs read| Local_Repo
    S_Local --> S_Code

    %% Services to External
    S_Eval --> Mistral_API
    S_Code --> Mistral_API
    S_GitOps -->|Route A: Read Agent Metadata| Mistral_API
    S_Fix -->|Route B Apply: REST API| GH_REST
    GH_REST --> Remote_GH

    %% Vibe CLI Execution
    S_Vibe --> Vibe_CLI
    Vibe_CLI -->|Autonomous Self-Healing Execution| Local_Repo

    %% Agent Verification
    S_AgVer --> Mistral_API
```

---

## 🌟 Key Capabilities & Innovations

### 1. Dual-Track Remediation Architecture
The backend automatically identifies the failing component layer and routes fixes through two distinct pathways:

```
                            ┌──────────────────────────────────┐
                            │   Target Remediation Anomaly     │
                            └────────────────┬─────────────────┘
                                             │
                                             ▼
                             Is `target_agent_id` present?
                             (`ag_...` or `/v2/agents` UUID)
                                     /                 \
                                   YES                  NO
                                   /                     \
                                  ▼                       ▼
                    ┌───────────────────────────┐   ┌───────────────────────────┐
                    │    Route A (Recommend)    │   │   Python Workflow Route   │
                    │(agent_instruction_eval/)  │   │(local_code_reader.py +    │
                    │                           │   │ verification/ + fix_agent)│
                    ├───────────────────────────┤   ├───────────────────────────┤
                    │ • Reads config via v2/v1  │   │ • Direct local fs read    │
                    │ • Evaluates candidates    │   │ • mistralai-agents diag   │
                    │   in-process (no clones)  │   │ • Pytest repro + fixer    │
                    │ • Recommends winning      │   │ • GitHub REST API for PR  │
                    │   instructions (read-only)│   │                           │
                    └───────────────────────────┘   └───────────────────────────┘
```

### 2. In-Process Remediation Agent & Diagnosis
* **In-Process Execution via `mistralai-agents`**: Fix proposals run `MistralRemediationAgent` in-process via `agents.Agent` (`app/integrations/mistral/agents_runtime.py`), delivering verified root-cause analysis, actionable directives, and preventative measures without cloud agent registration or `.env` IDs.
* **3 Synthesized Test Scenarios**: The Codestral Agent synthesizes 3 dynamic, Pydantic-compatible test scenarios during the proposal phase:
  1. **Standard Happy Path**: Asserts that normal workflows execute without regression.
  2. **Edge Case & Boundary Scenario**: Tests extreme values, empty payloads, and boundary conditions.
  3. **Trace Defect Reproduction**: Explicitly reproduces the failing telemetry condition to verify the fix eliminates the anomaly.
* **Strict Division of Labor**: Test scenarios are defined *before* execution by the platform agent; Mistral Vibe CLI serves as the sandbox worker executing against this contract.

### 3. Strict 5-Stage Gated Pipeline & Autonomous Vibe Verification
* **5-Stage Pipeline (`[1] Diagnose ➔ [2] Propose ➔ [3] Vibe Fix ➔ [4] Apply ➔ [5] PR`)**:
  - **Stage 1 (Diagnose)**: Displays verbal diagnosis and strategy. The Vibe CLI execution button is strictly locked with helpful guidance to prevent premature execution.
  - **Stage 2 (Propose)**: Unlocks upon clicking "Propose Code Fix", rendering resolved target file, platform directives, and the 3 Codestral test scenarios.
  - **Stage 3 (Vibe Fix)**: Runs isolated Mistral Vibe CLI (`vibe -p`) in an ephemeral workspace, performs AST surgical modifications, and executes test harness verifications against all 3 scenarios.
  - **Stage 4 (Apply)**: Renders unified diff viewer for human review, committing approved patches to the `dev` branch.
  - **Stage 5 (PR)**: Publishes the commit to GitHub and opens a Pull Request (`dev ➔ main`).
* **Zero-Hardcoding Pydantic Coercion**: Runtime Python introspection dynamically inspects `typing.get_type_hints` and maps raw test dictionaries into required Pydantic `BaseModel` objects (`CustomerClaimInput`, `IntakeClassification`, `ToolExecutionResult`).
* **Self-Healing Loop**: If Vibe CLI detects a syntax or logic error during test execution, it reads the traceback, modifies the code, and re-executes until all 3 scenarios pass.
* **Verbose Terminal Streaming**: Every tool execution, bash command, and test result is streamed live into the UI terminal drawer.

### 4. 8-Judge Telemetry Evaluation Suite & 8 Token Detectors
* **8 Specialized Workspace Judges** (`mistral-medium-latest` / `mistral-large-latest`): Workflow Goal Attainment, Tool Invocation Accuracy, Agent Handoff & State Integrity, Schema & Extraction Grounding, Safety & Content Moderation, PII & Data Leakage Protection, Response Quality, Latency & SLA Breach.
* **8 Behavioral Token Detectors (D1–D8)**: Redundant Tool Calls, Repetitive Reasoning Loops, Token Inflation, Zombie Output Generation, Cache Collapse, Uncompressed Context, Tool Output Bloat, Semantic Chatter.
* **Unified Bridge**: Findings from Token Efficiency triage seamlessly route into the Auto-Fix Studio without redundant re-evaluation.

---

## 🔄 End-to-End Auto-Fix Sequence Flow (The 5 Stages)

```mermaid
sequenceDiagram
    autonumber
    actor User as Developer / Operator
    participant UI as React Auto-Fix Studio
    participant API as FastAPI Gateway (/api/v1)
    participant Judges as 8 Judges / 8 Detectors
    participant PlatformAgent as Mistral Platform Agent (ag_...)
    participant CodestralAgent as Codestral Scenario Agent
    participant VibeCLI as Mistral Vibe CLI (Sandbox)
    participant GitHub as Remote GitHub (REST API)

    Note over User, GitHub: STAGE 1: DIAGNOSE (QA & TELEMETRY ANOMALY)
    User->>UI: Selects Trace / Token Finding
    UI->>API: POST /api/evaluations/batch or /api/token-detectors
    API->>Judges: Evaluate telemetry against rubrics & detectors
    Judges-->>API: Returns Anomaly Card (Root Cause + Strategy)
    API-->>UI: Renders Stage 1 (Vibe CLI Button Strictly Locked)

    Note over User, GitHub: STAGE 2: PROPOSE (IN-PROCESS REMEDIATION AGENT)
    User->>UI: Clicks "Propose Code Fix"
    UI->>API: POST /api/gitops/propose-fix
    API->>PlatformAgent: agents_runtime.run_agent_turn (MistralRemediationAgent)
    PlatformAgent-->>API: Returns Verbal Directives & Preventative Rules
    API->>CodestralAgent: Synthesize 3 Pydantic Test Scenarios
    CodestralAgent-->>API: Returns Scenarios (Happy Path, Boundary, Reproduction)
    API-->>UI: Renders Stage 2 (Target File, Directives, 3 Scenarios, Vibe Unlocked)

    Note over User, GitHub: STAGE 3: VIBE FIX & VERIFICATION (ISOLATED SANDBOX)
    User->>UI: Clicks "Launch Mistral Vibe Fix Agent"
    UI->>API: POST /api/gitops/verify-fix (with 3 Scenarios)
    API->>VibeCLI: Spawn Agent 1: Inspect AST & write surgical patch
    VibeCLI-->>API: Files modified in sandbox
    API->>VibeCLI: Spawn Agent 2: Run test harness against 3 Scenarios
    VibeCLI-->>API: All 3 Scenarios Pass (overall_passed = True)
    API-->>UI: Unlocks Stage 4 & Displays Real Unified Diff

    Note over User, GitHub: STAGE 4: APPROVE & APPLY
    User->>UI: Inspects Diff & clicks "Approve & Apply Fix"
    UI->>API: POST /api/gitops/apply-fix
    API->>GitHub: Commits verified patch to target repo (dev branch)
    API-->>UI: Commit successful, unlocks Stage 5

    Note over User, GitHub: STAGE 5: GENERATE PULL REQUEST
    API->>GitHub: Opens Pull Request (dev ➔ main)
    GitHub-->>API: Returns PR URL & Number
    API-->>UI: Renders Live GitHub PR Badge & Link
```

---

## 📂 Project Structure

```text
observability-auto-fix/
├── backend/                         # FastAPI + PySpark + Mistral AI Gateway
│   ├── app/
│   │   ├── api/v1/routes/           # API Route Handlers (gitops, telemetry, evaluations, tokens)
│   │   ├── core/                    # Configuration, lifespan, logging, exceptions
│   │   ├── integrations/            # Mistral Client & PySpark Pipeline
│   │   ├── repositories/            # JSON Persistence (custom_judges, autofix_history)
│   │   ├── schemas/                 # Pydantic validation models
│   │   └── services/
│   │       ├── autofix/             # GitOps propose → verify → apply (Codestral, Vibe, Fix Agent)
│   │       ├── evaluation/          # Judges, multi-provider eval, batch trace eval, datasets
│   │       ├── telemetry/           # Traces, span cache, overview KPIs, logs, events, workflows
│   │       └── tokens/              # 8-detector token efficiency agent
│   ├── data/                        # pricing_catalog.json, custom_judges.json, autofix_history.json
│   ├── scripts/                     # Judge provisioning scripts (call the live Mistral API)
│   └── tests/                       # Automated pytest test suites
├── frontend/                        # React + Vite + TanStack Query UI Console
│   └── src/
│       ├── api/                     # client.ts (typed backend client) & queries.ts (TanStack Query hooks)
│       ├── components/
│       │   ├── layout/              # AppShell, navigation
│       │   ├── shared/              # Cross-page UI primitives
│       │   ├── traces/              # Waterfall timeline & transcript inspectors
│       │   ├── workflows/           # Agent flow graphs, swimlanes, health panels
│       │   └── autofix/             # VerificationPanel & Auto-Fix Studio components
│       ├── context/                 # FilterProvider (global time range & filters)
│       ├── hooks/                   # use-stream, use-mobile
│       ├── mocks/                   # Observability demo data
│       ├── routes/                  # /traces, /evaluations, /judges, /workflows, /tokens
│       └── types/                   # TypeScript domain models
├── docs/                            # Comprehensive Architecture Specs, Journals & References
└── tools/
    └── latency_tests/               # Standalone latency & agent-handoff trace generator
```

---

## 🚀 Quick Start Guide

### Prerequisites
* Python 3.10+ / `uv` package manager
* Node.js 18+ / `npm` or `bun`
* Mistral API Key (`MISTRAL_API_KEY`)
* GitHub Personal Access Token (`GITHUB_PAT`)

### 1. Backend Setup
```bash
cd backend
cp .env.example .env
# Set MISTRAL_API_KEY, GITHUB_PAT, LOCAL_REPO_PATH in .env
# Set ADMIN_EMAIL and ADMIN_PASSWORD: the first start creates this administrator account
uv run uvicorn main:app --reload --port 8000
```

### 2. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

Visit **`http://localhost:5173`** to access the Auto-Fix Studio. Sign in with the administrator account, then add the
other users on the page **Users and roles**.

---

## 📜 Documentation Index

* [🛠️ Auto-Fix Explained (Route B, batch, setup)](docs/AUTOFIX_EXPLAINED.md)
* [🧪 Route B Pytest Verification Engine](docs/backend/autofix/PYTEST_VERIFICATION_ENGINE.md)
* [🤖 How Route A Works (agent instruction fix)](docs/backend/autofix/ROUTE_A_HOW_IT_WORKS.md)
* [📖 Complete Platform Knowledge Base](docs/README.md)
* [🗄️ Archived docs (historical only)](docs/archive/)
