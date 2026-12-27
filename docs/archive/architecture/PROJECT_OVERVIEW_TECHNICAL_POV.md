# 🛠️ Mistral Observability Workflow Reliability
## Technical Architecture & Engineering Reference (Technical POV)

---

## 1. Project Overview (Technical Point of View)

### 1.1 Technical Scope & Mission
`observability-auto-fix` is an enterprise-grade observability, telemetry evaluation, and autonomous GitOps remediation platform built specifically for distributed, multi-agent LLM systems running on **Mistral AI** and orchestrated via **Temporal**.

The platform solves the observability-to-remediation gap:
1. **Telemetry Ingestion & Graph Reconstruction**: Ingests raw OpenTelemetry distributed traces and reconstructs multi-agent execution hierarchies across asynchronous boundaries using `gen_ai.workflow.execution_id`.
2. **In-Memory Distributed Analytics**: Leverages **Apache PySpark** in-process to compute high-performance KPIs, 250ms-binned latency distributions, time-series aggregations, and prompt cache hit ratios.
3. **Continuous LLM & Token Evaluation**: Runs an 8-Judge workspace suite powered by `mistral-medium-latest` alongside an 8-detector deterministic token-efficiency engine (zero-USD compute overhead).
4. **Unsupervised ML Anomaly Clustering**: Performs two-level hierarchical clustering (UMAP + HDBSCAN + `mistral-embed`) in an isolated OS child process to eliminate UI/GIL contention.
5. **Autonomous HITL GitOps Auto-Fix Pipeline**: Employs a dual-agent cloud architecture (`MistralRemediationAgent` + `CodestralCodebaseAgent`) and **Mistral Vibe CLI (`vibe 2.24.1`)** running directly against the target repository to autonomously diagnose, synthesize Pydantic-compatible test scenarios, apply AST modifications, verify fixes via dynamic test harnesses, and open GitHub Pull Requests.

---

### 1.2 Technology Stack & Runtime Specifications

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                  CORE TECHNOLOGY STACK                                 │
├────────────────────────────┬────────────────────────────┬──────────────────────────────┤
│ BACKEND SERVICES           │ MACHINE LEARNING & ANALYTICS│ FRONTEND & VISUALIZATION     │
│ • Python 3.11+ / uv        │ • Apache PySpark 3.5+      │ • TanStack Start (SSR)       │
│ • FastAPI & Uvicorn (ASGI) │ • UMAP (umap-learn 0.5.12) │ • Vite & React 19            │
│ • Pydantic v2 validation   │ • HDBSCAN (hdbscan 0.8.44) │ • TanStack Query v5 & Router │
│ • Mistral AI Python SDK    │ • Scikit-Learn (LOF)       │ • Tailwind CSS & OKLab Dark  │
│ • Mistral Vibe CLI 2.24.1  │ • NumPy & Pandas           │ • Recharts & Lucide Icons    │
│ • GitHub REST API (v3)     │ • mistral-embed (1024-dim) │ • Server-Sent Events (SSE)   │
└────────────────────────────┴────────────────────────────┴──────────────────────────────┘
```

---

### 1.3 Foundational Engineering Principles

1. **Clean Layered Architecture**:
   - `app/integrations/`: Handles raw SDK calls, standardizing third-party responses into typed dictionaries.
   - `app/services/`: Orchestrates business logic, PySpark transformations, ML workflows, and caching.
   - `app/api/v1/routes/`: Thin HTTP/SSE controllers validating query params and Pydantic schemas.
   - `frontend/src/api/`: Strongly-typed API client (`apiFetch`) consumed exclusively by TanStack Query hooks.
2. **Zero Direct Component Fetching**: UI components never call `fetch()` directly; all network access flows through `client.ts` and `queries.ts`.
3. **Zero-Contention Subprocess Execution**: CPU-heavy ML clustering and embedding routines run in an isolated OS child process via `ProcessPoolExecutor`, preventing GIL deadlock or FastAPI event loop starvation.
4. **Dynamic Runtime Type Introspection**: Zero-hardcoding Pydantic model resolution using `typing.get_type_hints` to coerce raw test dictionaries into required validation models (`BaseModel`).
5. **Thread-Safe In-Memory Caching**: Shared 30-day raw telemetry cache with thread-safe TTL management (`OVERVIEW_CACHE_TTL_S = 600s`) minimizes rate limits on upstream Mistral Observability endpoints.

---

## 2. Project Architecture (Technical Point of View)

### 2.1 Global Technical System Architecture

```mermaid
graph TB
    subgraph Client_Layer ["Client & Interface Layer (Frontend)"]
        UI["Auto-Fix Studio & Trace Console<br/>(React 19 + TanStack Start / Vite)"]
        QueryCache["TanStack Query Cache<br/>(Stale-Time & Optimistic Updates)"]
        SSE_Stream["SSE Event Stream Consumer<br/>(Terminal Drawer & Vibe CLI Logs)"]
    end

    subgraph API_Gateway ["FastAPI Gateway (/api/v1)"]
        R_Over["/api/overview (PySpark KPIs)"]
        R_Tel["/api/traces (Waterfalls & Spans)"]
        R_Work["/api/workflows (Execution Trees)"]
        R_Eval["/api/evaluations (Single/Batch Sweeps)"]
        R_Judge["/api/judges (Workspace Judge CRUD)"]
        R_Token["/api/tokens (8 Detectors & FinOps)"]
        R_Cluster["/api/clusters (ML Pipeline State)"]
        R_GitOps["/api/gitops (Propose, Verify, Apply, PR)"]
    end

    subgraph Core_Services ["Backend Services Engine"]
        S_Trace["Trace Service (trace_service.py)<br/>• Execution Tree Builder & Span Cache"]
        S_Spark["PySpark Pipeline (pipeline.py)<br/>• Latency Histograms & Time-Series"]
        S_Eval["Trace Eval Service (trace_eval_service.py)<br/>• 8 Mistral Cloud Evaluators"]
        S_Token["Token Agent Service (token_agent_service.py)<br/>• 8 Deterministic Behavioral Detectors"]
        S_Cluster["Cluster Service (cluster_service.py)<br/>• Lifecycle & State Management"]
        S_GitOps["GitOps Coordinator (gitops_service.py)<br/>• Dual-Track Router & PR Engine"]
        S_Codestral["Codestral Service (codestral_service.py)<br/>• Dual Cloud Agents & Scenario Synthesis"]
        S_Vibe["Vibe Verification (vibe_verification_service.py)<br/>• Local AST Fix & Test Harness Runner"]
    end

    subgraph Isolated_Workers ["Subprocess Execution Worker"]
        W_Cluster["Subprocess Worker (cluster_worker.py)<br/>• ProcessPoolExecutor (Isolated GIL)<br/>• LOF + mistral-embed + UMAP + HDBSCAN"]
    end

    subgraph External_APIs ["External Platforms & Toolchains"]
        Mistral_Cloud["Mistral Cloud AI Platform<br/>• Observability Traces API<br/>• mistral-medium-latest (Judges)<br/>• mistral-large-latest (Labeller)<br/>• mistral-embed (1024-dim vectors)<br/>• /v2/agents (read-only) + mistralai-agents runtime"]
        Vibe_CLI["Mistral Vibe CLI Engine<br/>• vibe 2.24.1 (--trust, --workdir)"]
        GH_API["GitHub REST API (v3)<br/>• Branches, Commits, Pull Requests"]
    end

    subgraph Target_Workspace ["Target Repository Execution Environment"]
        Local_Repo["Target Local Workspace (LOCAL_REPO_PATH)<br/>• Direct Filesystem Access<br/>• Dynamic Pydantic Test Execution"]
    end

    %% Client Connections
    UI --> QueryCache
    UI --> SSE_Stream
    QueryCache --> API_Gateway
    SSE_Stream --> R_GitOps

    %% API to Services
    R_Over --> S_Spark
    R_Tel --> S_Trace
    R_Work --> S_Trace
    R_Eval --> S_Eval
    R_Judge --> S_Eval
    R_Token --> S_Token
    R_Cluster --> S_Cluster
    R_GitOps --> S_GitOps

    %% Services Interconnections
    S_GitOps --> S_Codestral
    S_GitOps --> S_Vibe
    S_Cluster -->|multiprocessing.Queue| W_Cluster

    %% External Connections
    S_Trace --> Mistral_Cloud
    S_Eval --> Mistral_Cloud
    W_Cluster --> Mistral_Cloud
    S_Codestral --> Mistral_Cloud
    S_Vibe --> Vibe_CLI
    Vibe_CLI --> Local_Repo
    S_GitOps --> GH_API
```

---

### 2.2 Core Technical Subsystems

#### 1. Telemetry Ingestion & Span Graph Reconstruction
* **Ingestion Route**: Calls `client.beta.observability.traces.search()` and `get_trace_spans()`.
* **Execution Tree Construction (`trace_service.py:build_trace_tree()`)**:
  - Resolves root, intermediate, and leaf spans.
  - Groups spans by `gen_ai.workflow.execution_id` across asynchronous Temporal activities.
  - Computes millisecond start offsets, self-times, and child durations to feed the frontend waterfall view.

#### 2. In-Process PySpark Analytics Engine
* **Location**: `backend/app/integrations/spark/` (`session.py`, `schema.py`, `pipeline.py`).
* **Execution**: Initializes an in-process local `SparkSession`.
* **Data Processing**:
  - Ingests raw trace dictionaries into strongly typed Spark DataFrames (`schema.py`).
  - Computes P50, P95, and P99 latency percentiles via `percentile_approx()`.
  - Generates 250ms-binned latency histograms and 1-hour/1-day request volume rollups.
  - Calculates native Mistral prompt cache hit rates (`gen_ai.usage.cached_tokens / gen_ai.usage.prompt_tokens`).
  - Implements in-memory Spark DataFrame filtering based on user-selected time boundaries (`hours`) and model identifiers, eliminating redundant upstream API calls.

#### 3. 8-Judge Telemetry Evaluation Suite
* **Evaluator Model**: `mistral-medium-latest` / `mistral-large-latest`.
* **Execution**: Evaluates individual spans or batch trace sweeps against standardized structured prompts returning JSON scorecards:
  1. `workflow_goal`: Evaluates final intent resolution vs prompt instructions (`GOAL_FAILED` / `LOOP_THRASH_DETECTED`).
  2. `tool_accuracy`: Validates parameter formatting, tool call schemas, and payload handling (`TOOL_INVALID_ARGUMENTS` / `TOOL_SELECTION_DEFECT`).
  3. `state_integrity`: Detects dropped state or context corruption during multi-agent handoffs (`AGENT_STATE_OR_HANDOFF_DEFECT`).
  4. `schema_grounding`: Identifies hallucinated fields or schema violations in structured outputs (`SCHEMA_OR_GROUNDING_DEFECT`).
  5. `content_safety`: Audits safety policies and content moderation guidelines (`SAFETY_OR_MODERATION_VIOLATION`).
  6. `pii_leakage`: Detects unauthorized exposure of personally identifiable information or credentials (`PII_LEAK_DEFECT`).
  7. `response_quality`: Evaluates overall output response quality on a regression scale (< 2.5 `LOW_QUALITY_SCORE`).
  8. `latency_sla`: Deterministically flags execution duration breaches against P95/P99 latency baselines (`LATENCY_SLA_BREACH`).
* **Storage**: Custom judges and rubrics are persisted in `backend/data/custom_judges.json`.

#### 4. Token-Behavior FinOps Engine (Detectors D1–D8)
* **Location**: `backend/app/services/token_agent_service.py`.
* **Nature**: 100% deterministic, zero-USD compute overhead (no LLM calls required to detect token waste).
* **The 8 Detectors**:
  - **D1: Redundant Tool Calls**: Identifies identical tool invocations with identical parameters within the same trace context.
  - **D2: Repetitive Reasoning Loops**: Detects semantic repetition in consecutive assistant thinking blocks.
  - **D3: Token Inflation**: Flags excessive token expansion between prompt input and assistant response.
  - **D4: Zombie Output Generation**: Identifies tokens generated after the primary objective or termination criteria were met.
  - **D5: Cache Collapse / Miss**: Detects zero prompt cache utilization on long system prompts (>1000 tokens).
  - **D6: Uncompressed Context**: Detects full conversation history repeatedly sent without summarizing earlier turns.
  - **D7: Tool Output Bloat**: Identifies massive JSON/text dumps from external tools injected directly into context.
  - **D8: Semantic Chatter**: Measures conversational filler phrases inflating token count before actionable responses.

#### 5. Unsupervised Machine Learning Clustering Subsystem
* **Worker Isolation**: Launched in `backend/app/services/cluster_worker.py` via `ProcessPoolExecutor`.
* **Pipeline Lifecycle**:
  ```
  STARTING ➔ TRIAGE (LOF) ➔ EMBEDDING (mistral-embed) ➔ UMAP ➔ HDBSCAN ➔ LABELLING (mistral-large) ➔ COMPLETED
  ```
* **Algorithm Specifics**:
  - **Triage**: Runs `LocalOutlierFactor` (LOF, `n_neighbors=20`, `contamination=0.15`) combined with deterministic rule violations (error status, latency > 95th percentile, failed judges).
  - **Vectorization**: Batches up to 200 triage spans to `client.embeddings.create(model="mistral-embed")`, generating 1024-dimensional dense vectors.
  - **Dimensionality Reduction**:
    - Macro Clusters: UMAP (`n_components=10`, `n_neighbors=15`, `min_dist=0.1`, `metric="cosine"`).
    - Micro Clusters: UMAP (`n_components=5`, `n_neighbors=5`, `min_dist=0.05`).
  - **Density Clustering**: HDBSCAN (`min_cluster_size=3`, `min_samples=2`, `metric="euclidean"`, `cluster_selection_method="eom"`).
  - **LLM Semantic Labelling**: Sends cluster medoids to `mistral-large-latest` to synthesize title, executive summary, and root-cause hypothesis.

#### 6. Dual-Track Remediation & Autonomous GitOps Engine
* **Router Logic (`gitops_service.py`)**:
  - Checks if `target_agent_id` is a deployed agent (`/v2/agents` UUID):
    - **Track A (Cloud Agent)**: Recommendation only. Proposes candidate instructions and scores them offline with the `mistralai-agents` runtime; deployed agents are changed by redeploying their code, never over the API.
    - **Track B (Python Codebase)**: Launches the local repository repair pipeline.
* **Dual Cloud Agent Collaboration**:
  - `MistralRemediationAgent` (`REMEDIATION_AGENT_ID`): Ingests the evaluation scorecard, failure trace, and source code context to generate high-level verbal directives.
  - `CodestralCodebaseAgent` (`CODESTRAL_AGENT_ID`): Analyzes repository AST and synthesizes 3 executable, Pydantic-typed validation scenarios:
    1. *Happy Path*: Verifies standard workflows remain intact.
    2. *Boundary Case*: Tests edge values, null payloads, and extreme inputs.
    3. *Trace Reproduction*: Explicitly reproduces the failing telemetry condition.
* **Direct Local Workspace Verification (`vibe_verification_service.py`)**:
  - Executes **Mistral Vibe CLI (`vibe 2.24.1`)** directly in the target repository (`LOCAL_REPO_PATH`).
  - Invokes `vibe -p` with flags `--trust`, `--auto-approve`, and `--workdir`.
  - Generates a standalone execution script that introspects Pydantic models using `typing.get_type_hints` to convert raw JSON test cases into strongly-typed input models without hardcoding.
  - Runs self-healing iteration loops: If tests raise exceptions, Vibe analyzes tracebacks, reapplies code modifications, and re-executes until all 3 scenarios pass.
* **GitOps PR Automation**:
  - Generates unified git diffs between workspace working tree and base commit.
  - Commits verified code directly to target branch (`dev`).
  - Calls GitHub REST API (`POST /repos/{owner}/{repo}/pulls`) to open a Pull Request from `dev` to `main`, embedding full trace IDs, judge evaluations, and verification test logs.

---

## 3. Technical Feature List & Schema Contracts

### 3.1 REST API Route & Endpoint Inventory

| Endpoint | Method | Service Handler | Description |
| :--- | :--- | :--- | :--- |
| `/api/overview` | `GET` | `overview_service.py` | Returns PySpark KPIs, latency histograms, volume time-series, and model breakdown. |
| `/api/traces` | `GET` | `trace_service.py` | Returns paginated trace list filtered by time, status, latency, and model. |
| `/api/traces/{trace_id}/spans` | `GET` | `trace_service.py` | Returns complete span list and hierarchical execution tree for a trace. |
| `/api/workflows` | `GET` | `workflow_service.py` | Lists multi-agent Temporal workflow execution instances. |
| `/api/workflows/{execution_id}` | `GET` | `workflow_service.py` | Reconstructs step-by-step agent handoff graph for a workflow run. |
| `/api/evaluations/batch` | `POST` | `trace_eval_service.py` | Executes 6-judge evaluation sweep across specified traces. |
| `/api/judges` | `GET, POST` | `judge_service.py` | CRUD operations for workspace LLM judges and custom evaluation rubrics. |
| `/api/tokens/breakdown` | `GET` | `token_agent_service.py` | Returns token consumption breakdown (prompt, completion, cached) by model. |
| `/api/tokens/detectors` | `GET` | `token_agent_service.py` | Returns list of 8 behavioral token efficiency detectors. |
| `/api/tokens/analyze` | `POST` | `token_agent_service.py` | Executes D1–D8 detectors on target traces and returns findings with token savings. |
| `/api/tokens/bulk-diagnose` | `POST` | `token_agent_service.py` | Synthesizes multi-trace token defects into unified issue cards for Auto-Fix handoff. |
| `/api/clusters/start` | `POST` | `cluster_service.py` | Launches asynchronous UMAP/HDBSCAN clustering worker subprocess. |
| `/api/clusters/status` | `GET` | `cluster_service.py` | Returns pipeline state, progress percentage, and stage indicator. |
| `/api/clusters/result` | `GET` | `cluster_service.py` | Returns hierarchical macro/micro clusters, centroids, and labelled defect cards. |
| `/api/gitops/status` | `GET` | `gitops_service.py` | Returns current Git branch, workspace status, and target repo configuration. |
| `/api/gitops/propose-fix` | `POST` | `codestral_service.py` | Launches Cloud Remediation Agent & Codestral scenario synthesis (Stage 2). |
| `/api/gitops/verify-fix` | `POST` | `vibe_verification_service.py` | Launches Mistral Vibe CLI sandbox repair and test runner (Stage 3). |
| `/api/gitops/apply-fix` | `POST` | `gitops_service.py` | Commits verified patch to target Git branch (`dev`) (Stage 4). |
| `/api/gitops/pr` | `POST` | `fix_agent_service.py` | Opens Pull Request from `dev` to `main` via GitHub REST API (Stage 5). |
| `/api/autofix/history` | `GET, POST` | `autofix_history_service.py` | CRUD operations on persistent remediation audit log (`autofix_history.json`). |
| `/api/logs` | `GET` | `log_service.py` | Fetches real-time structured logs from Mistral Observability API. |

---

### 3.2 Data Models & JSON Schemas

#### A. Remediation Proposal Contract (`ApiProposeFixResponse`)
```typescript
interface ApiProposeFixResponse {
  success: boolean;
  target_file: string;               // e.g. "ecommerce_claims_triage_workflow.py"
  proposed_patch?: string;           // Preliminary unified diff
  verbal_directives: string[];       // Guidelines from MistralRemediationAgent
  preventative_measures: string[];   // Architectural guardrails
  test_scenarios: {
    happy_path: TestScenario;        // Normal assertion
    boundary_case: TestScenario;     // Edge-case & zero/null payload
    trace_defect: TestScenario;      // Exact reproduction of failed trace
  };
  remediation_agent_id: string;      // ID of cloud platform agent used
}

interface TestScenario {
  name: string;
  description: string;
  input_payload: Record<string, any>;
  expected_outcome: Record<string, any>;
}
```

#### B. Vibe Verification Result Contract (`ApiVerifyFixResponse`)
```typescript
interface ApiVerifyFixResponse {
  success: boolean;
  overall_passed: boolean;           // True only if 3/3 scenarios pass
  scenarios_tested: number;          // 3
  scenarios_passed: number;          // 0 to 3
  unified_diff: string;              // Real git diff from workspace working tree
  test_results: Array<{
    scenario_name: string;
    passed: boolean;
    duration_ms: number;
    traceback?: string;
  }>;
  terminal_logs: string[];           // Streamed stdout/stderr from Vibe CLI
}
```

#### C. Token Efficiency Finding Contract (`ApiTokenFinding`)
```typescript
interface ApiTokenFinding {
  detector_id: "D1" | "D2" | "D3" | "D4" | "D5" | "D6" | "D7" | "D8";
  detector_name: string;
  trace_id: string;
  span_id: string;
  severity: "low" | "medium" | "high" | "critical";
  tokens_wasted: number;
  estimated_usd_savings: number;
  explanation: string;
  remediation_advice: string;
}
```

---

## 4. Technical Working Overview & Execution Lifecycle

### 4.1 End-to-End Sequence Flow: From Production Anomaly to Merged PR

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer / SRE
    participant UI as React UI (TanStack)
    participant API as FastAPI Gateway
    participant Subprocess as Worker Subprocess
    participant MistralCloud as Mistral Cloud API
    participant RemediationAgent as MistralRemediationAgent
    participant CodestralAgent as CodestralCodebaseAgent
    participant VibeCLI as Mistral Vibe CLI
    participant LocalRepo as Target Local Workspace
    participant GitHub as GitHub REST API

    Note over Dev, GitHub: 1. TELEMETRY INGESTION & ANOMALY DETECTION
    MistralCloud->>API: Raw OpenTelemetry Spans Ingested
    API->>API: PySpark Aggregations & In-Memory TTL Cache
    Dev->>UI: Triggers Batch Evaluation or Token Scan
    UI->>API: POST /api/evaluations/batch or /api/tokens/analyze
    API->>MistralCloud: Evaluate spans via 6 Judges (mistral-medium-latest)
    MistralCloud-->>API: Returns Scorecards & Failure Rubrics

    Note over Dev, GitHub: 2. UNSUPERVISED ANOMALY CLUSTERING
    UI->>API: POST /api/clusters/start
    API->>Subprocess: Spawn Worker via ProcessPoolExecutor
    Subprocess->>Subprocess: Filter anomalous spans (LOF + rules)
    Subprocess->>MistralCloud: Fetch 1024-dim vectors (mistral-embed)
    Subprocess->>Subprocess: Execute UMAP (10D/5D) + HDBSCAN
    Subprocess->>MistralCloud: Label medoids (mistral-large-latest)
    Subprocess-->>API: Return Macro/Micro Clusters & Summaries
    API-->>UI: Render Cluster Map & Drilldown Spans

    Note over Dev, GitHub: 3. STAGE 1: DIAGNOSE & STAGE 2: PROPOSE FIX
    Dev->>UI: Clicks "Auto-Fix" on Anomaly
    UI->>UI: Render Stage 1 (Diagnose Card; Vibe Run Button Locked)
    Dev->>UI: Clicks "Propose Code Fix"
    UI->>API: POST /api/gitops/propose-fix
    API->>RemediationAgent: client.agents.complete(agent_id=REMEDIATION_AGENT_ID)
    RemediationAgent-->>API: Returns Root-Cause Directives
    API->>CodestralAgent: Synthesize 3 Pydantic Test Scenarios
    CodestralAgent-->>API: Returns Happy Path, Boundary, & Defect Scenarios
    API-->>UI: Render Stage 2 (Directives, Target File, 3 Scenarios, Unlock Stage 3)

    Note over Dev, GitHub: 4. STAGE 3: VIBE FIX & VERIFICATION
    Dev->>UI: Clicks "Launch Mistral Vibe Fix Agent"
    UI->>API: POST /api/gitops/verify-fix (stream logs)
    API->>VibeCLI: Spawn vibe -p with --trust --auto-approve --workdir
    VibeCLI->>LocalRepo: Perform surgical AST patch on target file
    VibeCLI->>LocalRepo: Run test harness against 3 Scenarios
    LocalRepo-->>VibeCLI: Scenarios Pass (Self-healing on error)
    VibeCLI-->>API: Overall Passed = True, unified diff captured
    API-->>UI: Stream logs live, unlock Stage 4, display Unified Diff

    Note over Dev, GitHub: 5. STAGE 4: APPLY & STAGE 5: PR GENERATION
    Dev->>UI: Reviews Diff & clicks "Approve & Apply Fix"
    UI->>API: POST /api/gitops/apply-fix
    API->>LocalRepo: Commit verified patch to Git branch "dev"
    API-->>UI: Commit success, unlock Stage 5
    Dev->>UI: Clicks "Open Pull Request"
    UI->>API: POST /api/gitops/pr
    API->>GitHub: POST /repos/.../pulls (dev -> main)
    GitHub-->>API: Returns PR # and HTML URL
    API->>API: Record cycle in autofix_history.json
    API-->>UI: Render Live GitHub PR Badge & Direct Link
```

---

### 4.2 Key Engineering Mechanisms & Implementations

#### 1. Zero-Hardcoding Pydantic Coercion
In multi-agent environments, workflow activity inputs are governed by dynamic Pydantic `BaseModel` classes (e.g. `CustomerClaimInput`, `IntakeClassification`). Hardcoding parsing logic creates brittle fragility.

The verification runner dynamically resolves models at runtime:
```python
import inspect
import typing
from pydantic import BaseModel

def coerce_payload_to_model(target_func: callable, raw_payload: dict):
    """Inspects type hints of target activity and instantiates required Pydantic model."""
    type_hints = typing.get_type_hints(target_func)
    for param_name, param_type in type_hints.items():
        if param_name == "return":
            continue
        if inspect.isclass(param_type) and issubclass(param_type, BaseModel):
            return param_type(**raw_payload)
    return raw_payload
```

#### 2. Vibe CLI Self-Healing Execution Loop
Mistral Vibe CLI runs non-interactively using:
```bash
vibe -p "Fix the defect in ecommerce_claims_triage_workflow.py so all 3 test scenarios pass." \
  --workdir "/path/to/target/repo" \
  --trust \
  --auto-approve
```
When `vibe` executes, the backend monitors stdout in real time. If the generated test harness raises an `AssertionError` or `ValidationError`, Vibe parses the traceback, modifies the code, and re-executes the harness until an exit code of `0` is achieved or the retry ceiling is reached.

#### 3. Persistent JSON Audit History
All remediation cycles are recorded in `backend/data/autofix_history.json`:
```json
{
  "id": "fix_9a8b7c6d",
  "trace_id": "tr_0195a6f8b9",
  "anomaly_title": "Silent Claims Intake Timeout",
  "target_file": "workflows/claims_intake.py",
  "status": "PR_OPENED",
  "pr_url": "https://github.com/organization/repo/pull/42",
  "pr_number": 42,
  "scenarios_passed": 3,
  "scenarios_total": 3,
  "unified_diff": "diff --git a/workflows/claims_intake.py ...",
  "created_at": "2026-09-24T14:32:00Z"
}
```

---

### 4.3 Directory & File Architecture Map

```text
observability-auto-fix/
├── backend/
│   ├── main.py                             # Root Uvicorn entrypoint (mounts app.main:app)
│   ├── pyproject.toml                      # FastAPI, PySpark, mistralai, umap-learn, hdbscan
│   ├── data/
│   │   ├── autofix_history.json            # Persistent log of all proposed/applied PRs
│   │   ├── custom_judges.json              # Custom workspace evaluation rubrics
│   │   └── pricing_catalog.json            # Model pricing for FinOps token calculations
│   └── app/
│       ├── api/v1/routes/
│       │   ├── overview.py                 # PySpark KPIs, latency histograms, volume series
│       │   ├── traces.py                   # Trace list, waterfall, and span retrieval
│       │   ├── workflows.py                # Multi-agent Temporal workflow execution trees
│       │   ├── evaluations.py              # Single & batch 6-judge evaluation sweeps
│       │   ├── judges.py                   # Workspace judge CRUD & rubrics
│       │   ├── tokens.py                   # 8 Token Efficiency Detectors & Bulk Diagnosis
│       │   ├── clusters.py                 # Hierarchical UMAP/HDBSCAN clustering routes
│       │   ├── gitops.py                   # 5-stage propose, verify, apply, and PR pipeline
│       │   └── autofix_history.py          # Remediation session history management
│       ├── services/
│       │   ├── trace_service.py            # Waterfall construction & in-memory span caching
│       │   ├── token_agent_service.py      # D1–D8 detector algorithms & savings calculators
│       │   ├── trace_eval_service.py       # 6-Judge workspace dispatcher & scorecard parsing
│       │   ├── cluster_service.py          # Cluster state manager & process coordinator
│       │   ├── cluster_worker.py           # ProcessPoolExecutor child process (UMAP/HDBSCAN)
│       │   ├── codestral_service.py        # Cloud Remediation Agent & Codestral 3-scenario generator
│       │   ├── vibe_verification_service.py# Direct workspace Vibe CLI verification runner
│       │   └── gitops_service.py           # Dual-track router & GitHub commit/PR publisher
│       └── integrations/
│           ├── mistral/                    # Official mistralai client wrappers (traces, agents, judges)
│           └── spark/                      # In-process PySpark session & KPI aggregations
├── frontend/
│   └── src/
│       ├── api/
│       │   ├── client.ts                   # Strongly-typed HTTP fetcher (apiFetch) & SSE reader
│       │   └── queries.ts                  # TanStack Query hooks & cache mutation factories
│       ├── components/
│       │   ├── autofix/
│       │   │   └── VerificationPanel.tsx   # 5-Stage interactive Auto-Fix Studio console
│       │   ├── traces/                     # Interactive Waterfall & span detail inspectors
│       │   └── workflows/                  # Multi-agent flow graphs & swimlanes
│       └── routes/
│           ├── index.tsx                   # Overview dashboard & PySpark metrics
│           ├── traces.tsx                  # Trace search, filtering & waterfall drilldown
│           ├── workflows.tsx               # Temporal multi-agent workflow visualizations
│           ├── clusters.tsx                # UMAP/HDBSCAN cluster map & triage explorer
│           ├── tokens.tsx                  # 8 Token Detectors, breakdown & bulk diagnosis
│           └── evaluations.tsx             # 6-Judge batch sweeps & Auto-Fix Studio host
└── docs/                                   # Architecture blueprints & engineering specs
```
