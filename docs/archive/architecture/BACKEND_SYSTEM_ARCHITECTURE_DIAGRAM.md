# 🏛️ Mistral Observability Workflow Reliability: End-to-End Architecture Specification

> **Route B changed.** The Codestral test generator and the Vibe test harness shown in the Route B diagrams below were replaced by the pytest engine (trace replay → reproduction test → fixer → gates → human-approved commit of fix + test). See [AUTOFIX_EXPLAINED.md](../AUTOFIX_EXPLAINED.md) Part 2 for the current flow.


---

## 1. Global System Architecture Diagram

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
        R_AgentFix["/api/agent-fix<br/>(propose, evaluate, apply, rollback)"]
    end

    subgraph Core_Services ["Backend Service & Orchestration Engine"]
        S_Eval["Trace Evaluation Engine<br/>(trace_eval_service.py)<br/>• 8 Workspace LLM Judges"]
        S_RemAgent["Mistral Remediation Agent<br/>(codestral_service.py)<br/>• Diagnostic & Recommendation Engine"]
        S_GitOps["GitOps Coordinator<br/>(gitops_service.py)<br/>• Dual-Track Remediation Router"]
        S_Local["Local Code Reader<br/>(local_code_reader.py)<br/>• Direct Filesystem AST & Grep"]
        S_Code["Codestral Patch Synthesis<br/>(codestral_service.py)<br/>• codestral-latest (2-5s)"]
        S_Fix["Fix Agent Service<br/>(fix_agent_service.py)<br/>• GitHub REST PR Publisher"]
        S_Vibe["Vibe Verification Engine<br/>(vibe_verification_service.py)<br/>• Autonomous Self-Healing Runner"]
        S_AgVer["Agent Instruction Eval (Route A)<br/>(agent_instruction_eval/)<br/>• Candidates, metric matrix, DSPy/GEPA"]
    end

    subgraph External_Integrations ["External Integrations & Toolchains"]
        Mistral_API["Mistral Cloud AI Platform<br/>• mistral-medium-latest (8 Judges)<br/>• codestral-latest (Remediation & Patches)<br/>• /v2/agents & legacy ag_ Reads"]
        GH_REST["GitHub REST API<br/>(Branches, Commits & PRs)"]
        Vibe_CLI["Mistral Vibe CLI Executable<br/>(vibe 2.24.1 / Codestral Model)"]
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

    %% API to Core Services
    R_Eval --> S_Eval
    S_Eval --> S_RemAgent
    R_GitOps --> S_GitOps
    S_GitOps --> S_Local
    S_GitOps --> S_Code
    S_GitOps --> S_Fix
    S_GitOps --> S_Vibe
    R_AgentFix --> S_AgVer

    %% Local Code Reader
    S_Local -->|Direct fs read| Local_Repo
    S_Local --> S_Code

    %% Services to External APIs
    S_Eval --> Mistral_API
    S_RemAgent --> Mistral_API
    S_Code --> Mistral_API
    S_AgVer -->|Route A: In-process eval| Mistral_API
    S_Fix -->|Route B Apply: REST API| GH_REST
    GH_REST --> Remote_GH

    %% Vibe CLI Autonomous Execution
    S_Vibe --> Vibe_CLI
    Vibe_CLI -->|Autonomous Self-Healing Loop| Local_Repo

    %% Agent Verification
    S_AgVer --> Mistral_API
```

---

## 2. Dual-Track Remediation Router

```mermaid
graph TD
    Anomaly["Telemetry Anomaly Detected (8 Judges + Remediation Agent)"] --> Router{"Is `target_agent_id` present?<br/>('ag_...' or '/v2/agents' UUID)"}

    subgraph Route_A ["Route A: Agent Instruction Recommendation"]
        Router -->|YES| A1["Fetch agent config via `AgentsClient.get_agent()` or legacy `beta.agents.get()`"]
        A1 --> A2["Write candidates: A (small edit), B (rewrite), D (DSPy/GEPA, optional)"]
        A2 --> A3["Run Original + candidates in-process via `mistralai-agents` (`agents_runtime`, no clones)"]
        A3 --> A4["Score on the metric matrix + gates<br/>(Defect resolved, No regression, Rules kept)"]
        A4 --> A5["Output `RECOMMENDED` / `NEEDS_REVIEW` / `KEEP_ORIGINAL` with tested diff & instructions (no remote mutation)"]
    end

    subgraph Route_B ["Route B: Python Workflow Activity / Tool Code"]
        Router -->|NO (Python Code)| B1["Local Code Reader reads file + sibling models from disk"]
        B1 --> B2["Codestral synthesizes before/after diff + 3 Pydantic test sets (2-5s)"]
        B2 --> B3["Developer reviews Diff Card & Test Plan in UI"]
        B3 --> B4["Mistral Vibe CLI (Codestral-Powered):<br/>1. Locates function in local codebase<br/>2. Applies patch cleanly in place<br/>3. Writes dynamic test harness (_vibe_test_harness.py)<br/>4. Executes `uv run python _vibe_test_harness.py`<br/>5. Self-heals on errors and re-runs until 3 scenarios pass"]
        B4 --> B5["Developer clicks 'Approve & Open PR'<br/>➔ Direct GitHub REST API creates branch & opens PR"]
    end
```

---

## 3. End-to-End Execution Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer / Operator
    participant UI as Auto-Fix Studio UI
    participant Gateway as FastAPI Gateway (/api/v1)
    participant Judges as 6-Judge Suite (mistral-medium)
    participant RemAgent as Mistral Remediation Agent
    participant LocalReader as Local Code Reader
    participant Codestral as Codestral Model
    participant Vibe as Mistral Vibe Engine (CLI)
    participant LocalRepo as Target Repo (trial-workflow)
    participant GitHub as Remote GitHub (REST API)

    Note over Dev, GitHub: 1. TELEMETRY SCAN & REMEDIATION RECOMMENDATION
    Dev->>UI: Triggers trace evaluation sweep
    UI->>Gateway: POST /api/evaluations/batch
    Gateway->>Judges: Evaluates OpenTelemetry traces against 6 rubrics
    Judges-->>RemAgent: Anomaly scorecards & failure tracebacks
    RemAgent->>RemAgent: Diagnoses root cause & categorizes patch_type
    RemAgent-->>Gateway: Actionable Remediation Card
    Gateway-->>UI: Renders Diagnosis & Recommendation Card

    Note over Dev, GitHub: 2. PHASE 1: PROPOSE SURGICAL PATCH
    Dev->>UI: Clicks "Propose Code Fix"
    UI->>Gateway: POST /api/gitops/propose-fix
    Gateway->>LocalReader: Reads target file + sibling models from LOCAL_REPO_PATH
    LocalReader-->>Codestral: Passes source code + schema context + judge diagnosis
    Codestral-->>Gateway: Before/After code diff + 3 Pydantic test input sets (2-5s)
    Gateway-->>UI: Renders Comparative Diff & Dynamic Test Scenario Cards

    Note over Dev, GitHub: 3. PHASE 2.5: AUTONOMOUS VIBE VERIFICATION
    Dev->>UI: Clicks "Run Local Verification"
    UI->>Gateway: POST /api/gitops/verify-fix
    Gateway->>Vibe: Spawns Vibe CLI (vibe -p ... --workdir trial-workflow --trust --auto-approve)
    Vibe->>LocalRepo: Opens file and applies patch in-place
    Vibe->>LocalRepo: Writes _vibe_test_harness.py
    Vibe->>LocalRepo: Runs `uv run python _vibe_test_harness.py`
    
    alt If any test throws an error or fails
        LocalRepo-->>Vibe: Error Traceback (ValidationError / TypeError)
        Vibe->>LocalRepo: Self-heals: edits code to fix root cause and re-runs test
    end
    
    LocalRepo-->>Vibe: All 3 scenarios passed (0 exceptions)
    Vibe-->>Gateway: Verification summary + full terminal output
    Gateway-->>UI: Displays green "All Checks Passed" Badge + Terminal Drawer

    Note over Dev, GitHub: 4. PHASE 2: APPROVAL & GITOPS PR CREATION
    Dev->>UI: Clicks "Approve & Open PR"
    UI->>Gateway: POST /api/gitops/apply-fix
    Gateway->>GitHub: Creates branch `autofix/compliance_reasoning_spa-...`
    Gateway->>GitHub: Commits modified file
    Gateway->>GitHub: Opens Pull Request with verification evidence table
    GitHub-->>Gateway: Pull Request URL (e.g. PR #6)
    Gateway-->>UI: Renders Live GitHub PR Outcome Card
```
