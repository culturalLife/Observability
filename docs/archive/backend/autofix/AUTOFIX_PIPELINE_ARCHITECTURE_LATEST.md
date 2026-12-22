# Mistral Observability: Auto-Fix Pipeline Architecture & Execution Guide (Latest)

This document provides a comprehensive technical reference for the auto-remediation subsystem in Mistral Observability. It details the problem statement, the complete inventory of components in the ecosystem, what challenges we were trying to solve, how the historical single-fix pipeline worked, how the consolidated multi-error batch pipeline operates, and the scenario-based execution model.

---

## 1. Problem Statement: Why We Needed a Multi-Error Architecture

### The Reality of Modern Multi-Agent Systems
In production LLM applications, autonomous agent workflows, and asynchronous task graphs (such as customer claims intake, ticket triage, order settlement), an execution run rarely produces just one isolated failure. A single workflow run or multi-agent handoff frequently surfaces **cascading anomalies across multiple components**:

1. **Token Inefficiency & Model Over-Provisioning**: An LLM agent (`Agent::chat mistral-large-latest`) uses a heavyweight frontier model for a routine classification or extraction task, burning tens of thousands of unnecessary tokens.
2. **Schema & Pydantic Validation Defects**: Downstream activities throw validation errors or `KeyError` exceptions when consuming upstream responses.
3. **Tool Call Amplification**: An autonomous tool (`tool::query_warehouse_database`) issues queries without `LIMIT` or projection clauses, flooding context windows with multi-megabyte payloads.
4. **Handoff State & Prompt Instruction Drift**: An agent fails to preserve essential state variables across handoffs, causing subsequent agents to hallucinate missing parameters.

### The Single-Error Bottleneck
Historically, our auto-remediation engine was designed strictly around a **1-to-1 linear pipeline**:
$$\text{Detect} \longrightarrow \text{Diagnose} \longrightarrow \text{Propose Fix} \longrightarrow \text{Synthesize 3 Test Scenarios} \longrightarrow \text{Vibe Pre-Flight Verification} \longrightarrow \text{Git Dev Commit} \longrightarrow \text{Open PR}$$

Every single finding had to be initiated, verified, and committed by the user **one at a time**.

### Critical Failure Modes of the Old Approach
* **Severe Latency Overhead**: Running 3 findings through the entire pipeline sequentially took $3 \times 2.5\text{ minutes} = \mathbf{7.5\text{ to }9\text{ minutes}}$ of manual waiting.
* **File Write Contention & Merge Collisions**: In many workflows, 2 or 3 distinct errors live in the *exact same source file* (e.g. `src/examples/ecommerce_claims/activities.py`). Running concurrent fixes on the same file led to:
  * Overwriting each other's edits.
  * Git lock collisions (`.git/index.lock`).
  * Syntax corruption due to out-of-order string replacements.
* **PR Clutter**: Opening a separate GitHub Pull Request for every single line fix created git log noise and burdened code reviewers with fragmented PRs for a single incident.
* **Frontend State Locking**: Dispatching multiple mutations simultaneously in the browser caused React Query mutation observers to drop earlier callbacks, leaving loading spinners frozen indefinitely in the UI.

---

## 2. System Components & Architecture Inventory

The Mistral Observability auto-remediation ecosystem consists of six tightly integrated components:

```mermaid
flowchart TD
    subgraph Observability ["1. Telemetry & Ingestion"]
        OTEL["OpenTelemetry Collector"] --> JUDGES["8-Judge Evaluation Matrix"]
        JUDGES --> DETECT["Token Efficiency & Anomaly Detectors"]
    end

    subgraph CloudAgents ["2 & 3. Mistral Cloud Agents"]
        DETECT --> DIAG["BatchRemediationAgent (ag_...)"]
        DIAG --> CODESTRAL["BatchCodestralAgent (ag_...)"]
        CODESTRAL -->|Inspects Codebase via Tools| TOOLS["Code Reader & AST Tools"]
    end

    subgraph Sandbox ["4. Local Sandbox Runner"]
        CODESTRAL --> VIBE["Mistral Vibe CLI Agent"]
        VIBE --> PYCOMPILE["AST Compilation (py_compile)"]
        VIBE --> SCENARIOS["3 Synthetic Test Scenarios"]
    end

    subgraph GitEngine ["5. GitOps Engine"]
        VIBE --> GITOPS["GitOpsService"]
        GITOPS --> DEV_BRANCH["Sequential Commits to dev Branch"]
        DEV_BRANCH --> COMPOUND_PR["Single Compound GitHub PR"]
    end

    subgraph FrontendUI ["6. Auto-Fix Studio"]
        FrontendUI_Dashboard["evaluations.tsx Dashboard"]
        FrontendUI_Dashboard -->|Granular Review| DIAG
        FrontendUI_Dashboard -->|Bulk Fleet Auto-Fix| GITOPS
    end
```

### Component Details

| Component | Responsibility | Tech Stack / Tooling |
| :--- | :--- | :--- |
| **1. Telemetry & Judge Evaluator** | Ingests distributed traces, runs 8 independent judges (hallucination, tool amplification, latency, cost, schema), and maps anomalies to remediation targets. | OpenTelemetry, FastAPI, Spark, Pydantic |
| **2. Mistral Cloud Diagnostic Agent** | Receives an array of $N$ errors, evaluation scorecards, and prerequisites; returns structured root-cause diagnoses and verbal remediation directives in 1 turn. | Mistral Beta Agents API (`BatchRemediationAgent`), model: `mistral-medium-latest` |
| **3. Mistral Cloud Codebase Agent** | Multi-turn coding agent equipped with function tools (`get_local_codebase_context`, `read_codebase_file`, `search_local_codebase`) to inspect repositories and synthesize 3 dynamic Pydantic test inputs per error. | Mistral Beta Conversations API (`BatchCodestralAgent`), Codestral |
| **4. Local Workspace Runner (Vibe CLI)** | Autonomous CLI subprocess that executes in the user's workspace, applies patches sequentially, runs AST syntax checks, and validates the 3 synthetic scenarios. | Mistral Vibe CLI (`vibe`), Python `ast` / `py_compile` |
| **5. GitOps Service** | Manages GitHub interactions via GitHub API: pulls target files, commits approved patches sequentially to avoid branch head conflicts, and opens a single Compound Pull Request with an evidence scorecard. | GitHub REST API, PyGithub, GitOpsService |
| **6. Auto-Fix Studio Frontend** | Reactive web UI supporting dual-mode execution (granular single-card inspection vs high-speed bulk batch execution) with real-time log streaming and escape hatches. | TanStack Router, TanStack Query, Tailwind CSS, Lucide |

---

## 3. What We Were Trying to Solve (Core Design Goals)

1. **Pack $N$ Errors into Consolidated Operations**:
   Instead of $N$ independent round-trips to the Cloud Agents, send all $N$ errors in **one single payload** so the LLM has global context over the entire incident.
2. **Guarantee File Lock Safety**:
   Automatically group errors by target file before execution. Errors targeting *different* files run in parallel; errors targeting the *same* file are chained sequentially inside a single Vibe session to prevent write conflicts.
3. **Compress Remediating Latency**:
   Cut the time needed to propose and verify 3 errors from **~150 seconds down to ~40 seconds** (a 60%+ speedup).
4. **Deliver Unified Git Hygiene**:
   Bundle all verified fixes for a trace into **one compound pull request** with clear, structured before/after diffs and verification evidence for code reviewers.
5. **Preserve Granular Human-in-the-Loop (HITL) Control**:
   Never force an "all-or-nothing" execution. Allow developers to inspect, reject, re-propose, or verify each card individually, while still offering a high-speed "Batch Propose All" button for fleet-level automation.

---

## 4. Part 1: How the Pipeline Worked Historically

Prior to the batch overhaul, every finding was treated as a completely isolated single-item lifecycle.

### The Historical Single-Item Flow

```mermaid
flowchart TD
    subgraph UI ["Frontend (evaluations.tsx)"]
        A["Click 'Propose Fix' (Card 1)"] --> B["useMutation: proposeGitOpsFix"]
        B --> C["Click 'Propose Fix' (Card 2)"]
    end
    subgraph Backend ["Single Route (gitops.py)"]
        B --> D["POST /api/gitops/propose-fix"]
        D --> E{"target_agent_id starts with 'ag_'?"}
        E -->|Yes: Route A| F["MistralRemediationAgent (Update Agent via API)"]
        E -->|No: Route B| G["CodestralCodebaseAgent (Inspect repo & synthesize patch)"]
        G --> H["Return 1 Proposal"]
    end
    subgraph Verification ["Single Vibe Fix"]
        H --> I["POST /api/gitops/verify-fix"]
        I --> J["Spawn Vibe CLI for 1 error"]
        J --> K["py_compile + 3 test scenarios"]
    end
```

### How Bulk Handled Multiple Cards Historically
When multiple findings existed on the page:
1. The frontend executed a client-side JavaScript loop:
   ```typescript
   // Old implementation in evaluations.tsx
   cards.slice(0, bulkBridgeIssues.length).forEach((card, idx) => {
     handleProposeGitOpsFix(card, idx);
   });
   ```
2. **The Race Condition Failure**: Because all iterations invoked `.mutate()` on the same TanStack `useMutation` hook instance, React Query dropped earlier observers. Card 0 remained stuck with `proposing: true` in state forever, leaving the UI spinner running indefinitely.
3. **Serial Cloud Agent Calls**: Proposing 3 errors required 3 separate cloud agent conversations and 3 separate tool-calling loops (~2.5 minutes).

---

## 5. Part 2: How the Consolidated Batch Pipeline Operates

The batch pipeline is designed to eliminate file write collisions, reduce token duplication, and minimize wall-clock latency by consolidating $N$ errors into file-grouped sub-batches.

### The Batch Pipeline Flow

```mermaid
flowchart TD
    subgraph Client ["Frontend"]
        UI_BTN["Click 'Batch Propose All Fixes'"] --> API_CALL["api.batchProposeGitOpsFix({ errors: [...] })"]
    end

    subgraph Orchestrator ["batch_fix_service.py"]
        API_CALL --> GRP["group_errors_by_file(errors)"]
        GRP --> CHK["chunk_file_groups(AUTOFIX_BATCH_SIZE=3)"]
        CHK --> POOL["ThreadPoolExecutor (1 Thread per Unique File)"]
    end

    subgraph FileWorker ["Per-File Thread (Sequential Chaining)"]
        POOL --> DIAG["BatchRemediationAgent.diagnose_batch(N errors)"]
        DIAG --> SCEN["BatchCodestralAgent.synthesize_batch_scenarios(N errors)"]
        SCEN --> PROP["Consolidated Proposals Dict"]
        PROP --> VIBE["verify_batch_with_vibe(proposals)"]
        VIBE --> CLIMOD["Vibe CLI: Applies fixes sequentially to file"]
        CLIMOD --> DELIM["Parses === RESULT {n} === blocks"]
    end

    subgraph GitOps ["Compound Commit & PR"]
        DELIM --> CMIT["apply_bulk_autofix: Sequential commits to branch"]
        CMIT --> PR["Open Single Unified Compound PR"]
    end
```

### Detailed Component Breakdown

#### 1. File Bucketing (`group_errors_by_file`)
* Defined in [`batch_fix_service.py` L62–106](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/batch_fix_service.py#L62-L106).
* Inspects each error's `failing_component`, `custom_file_path`, or `target_agent_id` to resolve its target file.
* Groups errors by their absolute target file path.

#### 2. Sub-Batch Capping (`chunk_file_groups`)
* Defined in [`batch_fix_service.py` L109–126](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/batch_fix_service.py#L109-L126).
* Splits each file group into chunks of $k \le \text{AUTOFIX\_BATCH\_SIZE}$ (default = 3).
* Guarantees that every sub-batch passed to the agents targets **one single file**.

#### 3. Agent 1: Batch Diagnosis (`BatchRemediationAgent`)
* Defined in [`codestral_service.py` L856–930](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/codestral_service.py#L856-L930).
* Dispatches a single API request: `client.beta.conversations.start(agent_id=BATCH_REMEDIATION_AGENT_ID, inputs=user_content)`.
* Injects all $k$ errors as a clean JSON array.
* The model returns `batch_diagnoses` containing $k$ diagnostic items indexed by `error_index`.

#### 4. Agent 2: Codebase Context & Scenario Synthesis (`BatchCodestralAgent`)
* Defined in [`codestral_service.py` L932–1040](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/codestral_service.py#L932-L1040).
* Dispatches a single conversation: `client.beta.conversations.start(agent_id=BATCH_CODESTRAL_AGENT_ID, inputs=user_objective)`.
* **Autonomous tool calling**: Reads the target file once and inspects Pydantic schemas across turns.
* Outputs `batch_scenarios` containing 3 synthetic test input scenarios for each of the $k$ errors.

#### 5. Local Sandbox Verification (`verify_batch_with_vibe`)
* Defined in [`vibe_verification_service.py` L1936–2075](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/vibe_verification_service.py#L1936-L2075).
* Combines all $k$ proposal directives into a single prompt separated by `── ERROR {idx} OF {k} ──`.
* Spawns a single `vibe` CLI subprocess with `--trust --auto-approve --max-turns 50`.
* Instructs Vibe to apply changes sequentially, run `py_compile`, and validate test scenarios.
* Emits delimiter blocks:
  ```text
  === RESULT {error_index} ===
  { "error_index": 1, "overall_passed": true, ... }
  === END RESULT {error_index} ===
  ```
* Regex extracts verdicts and maps them back to the corresponding proposals.

---

## 6. Part 3: Frontend Integration & User Options

The frontend employs a **Hybrid Pattern**:

```
Auto-Fix Studio UI
├── Top Bulk Bar: [ Batch Propose All Fixes (N) ]  ──► Hits /api/gitops/batch-propose (Consolidated)
└── Individual Cards:
    ├── Finding Chip 1: [ Propose Code Fix ]       ──► Hits /api/gitops/propose-fix (Single)
    ├── Finding Chip 2: [ Propose Code Fix ]       ──► Hits /api/gitops/propose-fix (Single)
    └── Inside Loading Card: [ Reset / Retry Card ] ──► Resets individual card state immediately
```

### Options Available to the User

1. **Option A: "Batch Propose All Fixes" (Bulk Fast-Path)**
   * **When visible**: When 2 or more findings exist and at least one is not yet proposed.
   * **Behavior**: Collects all unproposed findings, marks all of them as `proposing: true` simultaneously, and dispatches one `POST /api/gitops/batch-propose` call.
   * **Result**: All pending cards unlock their proposals, diffs, and test scenarios together in ~40 seconds.
2. **Option B: "Propose Code Fix" (Individual Card Path)**
   * **When visible**: Inside any finding card that has no proposal.
   * **Behavior**: Dispatches an isolated `POST /api/gitops/propose-fix` request specifically for that component.
   * **Result**: Does not disturb or trigger any other card.
3. **Option C: "Reset / Retry Card" (Escape Hatch)**
   * **When visible**: Inside any card currently in the `proposing` state.
   * **Behavior**: Clears the loading spinner and restores the button so the user can re-try without refreshing the page.

---

## 7. Part 4: Scenario-Based Decision Matrix

| Scenario | Input | Recommended Route | What Happens Behind the Scenes |
| :--- | :--- | :--- | :--- |
| **Scenario 1: Single Trace Anomaly** | 1 error (e.g. `activities.py:intake_and_classify_claim`) | Single Endpoint (`/propose-fix`) | Direct call to `CodestralCodebaseAgent`. Lowest latency for single-item reviews. |
| **Scenario 2: Multi-Anomaly on Same File** | 2–3 errors in `activities.py` (e.g. `OVER_PROVISIONED_MODEL` and `REDUNDANT_CALLS`) | Batch Propose (`/batch-propose`) | Grouped into 1 sub-batch. File is read once. Vibe CLI modifies file sequentially in 1 session. Zero merge conflicts. |
| **Scenario 3: Multi-Anomaly Across Different Files** | Error A in `activities.py`, Error B in `warehouse_db.py` | Batch Propose (`/batch-propose`) | Grouped into 2 file buckets. Orchestrator executes both buckets concurrently across worker threads. Total time = $\max(\text{Time}_A, \text{Time}_B)$. |
| **Scenario 4: Cloud Platform Agent Issue** | Error with `target_agent_id="ag_..."` | Cloud Agent Direct Update (Route A) | Bypasses local file system and Vibe CLI. Fetches remote agent config from Mistral, updates instructions via `client.beta.agents.update()`. |
| **Scenario 5: High-Volume Burst** ($N > 3$) | 7 errors across 2 files | Batch Pipeline (`/batch-pipeline`) | Chunked into sub-batches capped at 3 errors per file sub-batch ($3 + 3 + 1$). Sub-batches for the same file run sequentially; different files run concurrently. Opens 1 Compound PR. |

---

## 8. Verification and File Reference

* **Frontend Route Component**: [`frontend/src/routes/evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx)
* **Frontend API Client**: [`frontend/src/api/client.ts`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/api/client.ts)
* **Backend GitOps Routes**: [`backend/app/api/v1/routes/gitops.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/gitops.py)
* **Backend Batch Orchestrator**: [`backend/app/services/autofix/batch_fix_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/batch_fix_service.py)
* **Cloud Batch Agents**: [`backend/app/services/autofix/codestral_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/codestral_service.py)
* **Batch Vibe Sandbox**: [`backend/app/services/autofix/vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/vibe_verification_service.py)
