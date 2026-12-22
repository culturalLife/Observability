# Mistral Observability Auto-Fix — Codebase Architecture & Technical Reference

> **Scope**: `observability-auto-fix/` (Backend + Frontend)  
> **Status**: Verified by static analysis, live Cloud Agent API calls, and local workspace test suites.

---

## 1. Executive Summary

`observability-auto-fix` is an enterprise-grade, autonomous self-healing observability and automated remediation platform for multi-agent LLM workflows running on Mistral AI and Temporal.

The platform continuously monitors, analyzes, verifies, and auto-fixes agentic systems:
1. **Telemetry Ingestion**: Ingests raw OpenTelemetry traces directly from the Mistral Observability API (`client.beta.observability.traces`).
2. **Execution Tree Reconstruction**: Reconstructs hierarchical multi-agent execution trees across activity steps, child spans, tool invocations, and Temporal boundaries using `gen_ai.workflow.execution_id`.
3. **PySpark Engine**: Computes high-performance KPIs, 250ms-binned latency histograms, volume time-series, and native prompt cache hit rates.
4. **Token-Behavior Efficiency Engine**: Runs 8 deterministic detectors (zero-USD, pure-token metrics) to eliminate token bloat, redundant calls, runaway retries, tool call amplification, and cache collapse.
5. **8 Live Mistral Observability Judges**: Runs 8 registered workspace evaluators in Mistral Cloud to detect semantic defects, goal failures, tool errors, latency SLA breaches, and safety violations.
6. **Dual Cloud Agent Remediation Pipeline**:
   - **`MistralRemediationAgent` (`REMEDIATION_AGENT_ID`)**: Cloud-hosted agent performing deep root-cause diagnosis from evaluation scorecards and source code.
   - **`CodestralCodebaseAgent` (`CODESTRAL_AGENT_ID`)**: Cloud-hosted agent equipped with local codebase AST tools to synthesize surgical code patches and 3 dynamic Pydantic test input scenarios.
   - *Executed via the official Mistral Beta Conversations API (`client.beta.conversations.start()` / `append()` with `FunctionResultEntry`).*
7. **Direct Local Workspace Verification via Mistral Vibe CLI**: Eliminates isolated copy sandboxes. Mistral Vibe CLI runs directly within the target repository workspace (`work_dir = repo_path`), applies modifications, compiles bytecode, and executes the 3 test scenarios.
8. **5-Stage Gated HITL GitOps Lifecycle**: Governs the complete remediation workflow: **Diagnose ➔ Propose ➔ Vibe Fix ➔ Apply ➔ PR** with GitHub auto-publishing and persistent audit logging.

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 Mistral Agentic Workflow (Host Repo)                             │
│                  (e.g., ecommerce-claims-triage-workflow, hotel-cancellation-workflow)           │
└────────────────────────────────────────────────┬─────────────────────────────────────────────────┘
                                                 │ OpenTelemetry Traces (mistralai SDK)
                                                 ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                               Mistral Observability Cloud API                                    │
│                     client.beta.observability.traces.search() & get_trace_spans()                │
└────────────────────────────────────────────────┬─────────────────────────────────────────────────┘
                                                 │
                                                 ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                             FASTAPI BACKEND (Python 3.13 / Uvicorn :8000)                        │
│                                                                                                  │
│   ┌──────────────────────────────────────────────────────────────────────────────────────────┐   │
│   │ 1. Integrations Layer (Mistral SDK + PySpark)                                            │   │
│   │    - mistral/observability.py (fetch_traces_raw, fetch_spans_raw, fetch_logs_raw)         │   │
│   │    - mistral/agents.py (conversations helpers, extract_conversation_text, list_agents)    │   │
│   │    - mistral/judges.py, campaigns.py, workflows.py, events.py                            │   │
│   │    - spark/session.py, spark/schema.py, spark/pipeline.py (PySpark KPI rollups)          │   │
│   └────────────────────────────────────────────┬─────────────────────────────────────────────┘   │
│                                                │ Raw Traces / Spans                              │
│   ┌────────────────────────────────────────────▼─────────────────────────────────────────────┐   │
│   │ 2. Services Layer (Detectors, Judges, Cloud Agents & Vibe CLI)                           │   │
│   │    - trace_service.py: build_trace_tree(), in-memory TTL caching                         │   │
│   │    - token_agent_service.py: 8 behavioral detectors, breakdown, bulk-diagnosis engine     │   │
│   │    - trace_eval_service.py: prerequisite extraction & 8-judge anomaly flagging           │   │
│   │    - judge_service.py: unified dispatcher across 8 live workspace judges                 │   │
│   │    - codestral_service.py: MistralRemediationAgent + CodestralCodebaseAgent              │   │
│   │    - vibe_verification_service.py: direct local workspace Vibe CLI verification          │   │
│   │    - gitops_service.py & fix_agent_service.py: 5-stage HITL GitOps & PR publisher        │   │
│   │    - autofix_history_service.py: persistent JSON tracking of all remediation cycles      │   │
│   └────────────────────────────────────────────┬─────────────────────────────────────────────┘   │
│                                                │                                                 │
│   ┌────────────────────────────────────────────▼─────────────────────────────────────────────┐   │
│   │ 3. API Routes Layer (/api mounted via FastAPI APIRouter)                                 │   │
│   │    - /overview, /traces, /workflows, /agents, /judges, /evaluations, /tokens, /gitops,   │   │
│   │      /autofix/history, /campaigns, /datasets, /events, /logs, /health                    │   │
│   └────────────────────────────────────────────┬─────────────────────────────────────────────┘   │
└────────────────────────────────────────────────┼─────────────────────────────────────────────────┘
                                                 │ JSON / HTTP REST
                        ┌────────────────────────┴────────────────────────┐
                        ▼                                                 ▼
             ┌─────────────────────┐                           ┌─────────────────────┐
             │    React / Vite     │                           │   GitHub REST API   │
             │  TanStack Frontend  │                           │  PR Auto-Publisher  │
             │   (:5173 / :8080)   │                           └─────────────────────┘
             └─────────────────────┘
```

---

## 2. Directory & Component Breakdown

```
observability-auto-fix/
├── backend/
│   ├── main.py                             # Root Uvicorn entrypoint (mounts app.main:app)
│   ├── pyproject.toml                      # Dependencies: FastAPI, PySpark, mistralai, httpx, etc.
│   ├── .env                                # Local secrets, API keys, and Cloud Agent IDs
│   ├── data/
│   │   └── autofix_history.json            # Persistent log of all proposed, verified, and opened PRs
│   ├── app/
│   │   ├── main.py                         # FastAPI app factory, CORS, request logging middleware
│   │   ├── core/
│   │   │   ├── config.py                   # Central settings, env parsing, agent IDs & defaults
│   │   │   ├── exceptions.py               # Custom typed exception hierarchy
│   │   │   ├── lifespan.py                 # SparkSession lifecycle management (start/stop)
│   │   │   └── logging.py                  # Structured logger configuration
│   │   ├── schemas/
│   │   │   ├── tokens.py                   # Pydantic schemas for Token Findings & Bulk Diagnosis
│   │   │   └── ...                         # Route schemas (overview, traces, evaluations, gitops)
│   │   ├── api/v1/
│   │   │   ├── router.py                   # Master APIRouter mounting all sub-routes
│   │   │   └── routes/
│   │   │       ├── health.py               # Liveness probe
│   │   │       ├── overview.py             # PySpark KPI dashboard endpoints
│   │   │       ├── traces.py               # Trace listing, waterfall retrieval, eval triggering
│   │   │       ├── workflows.py            # Workflow execution tree retrieval
│   │   │       ├── agents.py               # Mistral platform agent listing & config patching
│   │   │       ├── judges.py               # Workspace judge listing, detail, and evaluation
│   │   │       ├── evaluations.py          # Batch evaluation execution & history
│   │   │       ├── tokens.py               # Token breakdown, 8 detectors, bulk-diagnosis & bridge
│   │   │       ├── gitops.py               # Phase 1 (propose), Phase 2 (vibe verify), Phase 3 (apply/PR)
│   │   │       ├── autofix_history.py      # Session history CRUD (proposed, verified, applied, PR)
│   │   │       ├── events.py               # Workflow events
│   │   │       ├── campaigns.py            # Mistral evaluation campaign management
│   │   │       ├── datasets.py             # Evaluation datasets
│   │   │       └── logs.py                 # Observability log viewing
│   │   ├── services/
│   │   │   ├── trace_service.py            # Trace fetching, waterfall mapping, build_trace_tree()
│   │   │   ├── trace_eval_service.py       # Workflow reconstruction & 8-judge anomaly flagging
│   │   │   ├── token_agent_service.py      # 8 Token Efficiency Detectors & Bulk Diagnosis engine
│   │   │   ├── spans_cache.py              # In-memory sampled spans cache
│   │   │   ├── overview_service.py         # PySpark aggregation caching & sparklines
│   │   │   ├── judge_service.py            # Unified judge dispatcher (8 workspace judges)
│   │   │   ├── codestral_service.py        # CodestralCodebaseAgent + MistralRemediationAgent
│   │   │   ├── vibe_verification_service.py # Direct local workspace Vibe CLI verification
│   │   │   ├── fix_agent_service.py        # HITL patch proposal & GitHub REST publisher
│   │   │   ├── gitops_service.py           # 5-Stage coordinator for patch lifecycle
│   │   │   ├── autofix_history_service.py  # History persistence service
│   │   │   ├── workflow_service.py         # Workflow execution query service
│   │   │   ├── campaign_service.py         # Campaign lifecycle service
│   │   │   ├── dataset_service.py          # Dataset management service
│   │   │   ├── event_service.py            # Event aggregation service
│   │   │   └── log_service.py              # Log query service
│   │   └── integrations/
│   │       ├── mistral/
│   │       │   ├── client.py               # get_mistral_client() singleton
│   │       │   ├── observability.py        # fetch_traces_raw(), fetch_spans_raw(), fetch_logs_raw()
│   │       │   ├── agents.py               # Beta Conversations helpers, list_agents(), update_agent_config()
│   │       │   ├── judges.py               # list_judges(), eval_conversation()
│   │       │   ├── campaigns.py            # Campaign management client calls
│   │       │   ├── datasets.py             # Dataset management client calls
│   │       │   ├── events.py               # Event search client calls
│   │       │   └── workflows.py            # Workflow execution client calls
│   │       └── spark/
│   │           ├── session.py              # get_spark() singleton
│   │           ├── schema.py               # MISTRAL_TRACE_SCHEMA StructType
│   │           └── pipeline.py             # compute_overview(), map_trace_list(), map_spans()
│   └── tests/                              # Pytest test suite (28 passing tests)
├── frontend/
│   ├── src/
│   │   ├── routes/                         # TanStack Router file-based routing
│   │   │   ├── index.tsx                   # Overview KPI dashboard & charts
│   │   │   ├── traces.tsx                  # Trace search & waterfall visualization
│   │   │   ├── workflows.tsx               # Workflow execution run explorer
│   │   │   ├── workflows.$executionId.tsx  # Execution tree & Auto-Fix modal
│   │   │   ├── judges.tsx                  # 8 Workspace Judges dashboard
│   │   │   ├── evaluations.tsx             # Auto-Fix Studio & 5-stage gated remediation
│   │   │   ├── tokens.tsx                  # Token-Behavior Analyzer & Bulk Diagnosis
│   │   │   ├── campaigns.tsx               # Evaluation campaigns
│   │   │   ├── datasets.tsx                # Dataset explorer
│   │   │   ├── logs.tsx                    # System logs viewer
│   │   │   └── live-feed.tsx               # Real-time event ticker
│   │   ├── components/                     # Shared UI components (Theme, Header, Modals, Cards)
│   │   └── lib/obs/                        # API client hooks and React Query mutations
│   └── package.json                        # Vite + TanStack Start frontend
└── docs/                              # Centralized technical documentation catalog
    ├── README.md                           # Master documentation index
    ├── codebase_audit.md                   # Codebase audit & route mapping
    ├── architecture/                       # System architecture, diagrams, and historical chronicle
    ├── backend/                            # Domain specifications (autofix, judges, vibe, telemetry, tokens)
    ├── frontend/                           # UI architecture
    ├── review/                             # Codebase review logs
    └── deprecated/                         # Archived obsolete files (sandboxes, deleted cost route, etc.)
```

---

## 3. The 4 Specialized Agents & Their Execution Models

The remediation pipeline utilizes exactly **4 dedicated agents** arranged in a strict sequence: two cloud-hosted Mistral platform agents, followed by two local Mistral Vibe CLI agents.

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                     STAGE 1 & 2: PROPOSE FIX                                     │
│                                                                                                  │
│   ┌──────────────────────────────────────────────┐    ┌──────────────────────────────────────┐   │
│   │         Mistral Remediation Agent            │    │      Codestral Codebase Agent        │   │
│   │         (REMEDIATION_AGENT_ID)               │    │         (CODESTRAL_AGENT_ID)         │   │
│   │   ag_01a02083cb6572208c287708609357c4        │───▶│ ag_01a02083cda17046939db2e1fbe72011   │   │
│   │   - Cloud Agent on Mistral Beta API          │    │   - Cloud Agent with 4 AST Tools     │   │
│   │   - Root-Cause & Verbal Directive            │    │   - Surgical Patch & 3 Test Cases    │   │
│   └──────────────────────────────────────────────┘    └──────────────────┬───────────────────┘   │
└──────────────────────────────────────────────────────────────────────────┼───────────────────────┘
                                                                           │ Enriched Proposal
                                                                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                    STAGE 3: VIBE FIX (LOCAL)                                     │
│                                                                                                  │
│   ┌──────────────────────────────────────────────┐    ┌──────────────────────────────────────┐   │
│   │         Mistral Vibe Patching Agent          │    │       Mistral Vibe Verifier Agent    │   │
│   │             (Local CLI Agent)                │    │            (Local CLI Agent)         │   │
│   │   - Direct execution in local repository     │───▶│   - Runs _vibe_test_harness.py       │   │
│   │   - Inspects AST and modifies source code    │    │   - Evaluates 3 Dynamic Scenarios    │   │
│   │   - py_compile bytecode verification         │    │   - Zero regression confirmation     │   │
│   └──────────────────────────────────────────────┘    └──────────────────┬───────────────────┘   │
└──────────────────────────────────────────────────────────────────────────┼───────────────────────┘
                                                                           │ Verified Diff
                                                                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                STAGES 4 & 5: APPLY & PR (GITOPS)                                 │
│                                                                                                  │
│   GitOps Engine: Commits patch to 'dev' branch ➔ Opens Pull Request to 'main' via GitHub API      │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### Agent 1: Mistral Remediation Agent (Cloud Agent)
- **Agent ID**: `REMEDIATION_AGENT_ID` = `ag_01a02083cb6572208c287708609357c4`
- **Model**: `mistral-medium-latest`
- **Location**: `backend/app/services/codestral_service.py` (`MistralRemediationAgent`), `fix_agent_service.py`, `token_agent_service.py`
- **Execution API**: Official **Mistral Beta Conversations API** via `client.beta.conversations.start(agent_id=REMEDIATION_AGENT_ID, messages=[...])`.
- **Role**: Receives the target span telemetry, failing activity name, and 8-judge evaluation scorecard. Performs root-cause analysis and formulates an authoritative verbal directive consisting of a root-cause explanation, actionable fix recommendation, and preventative measures.

### Agent 2: Codestral Codebase & Scenario Agent (Cloud Agent)
- **Agent ID**: `CODESTRAL_AGENT_ID` = `ag_01a02083cda17046939db2e1fbe72011`
- **Model**: `codestral-latest` / `mistral-medium-latest`
- **Location**: `backend/app/services/codestral_service.py` (`CodestralCodebaseAgent`)
- **Execution API**: Multi-turn tool execution loop using `client.beta.conversations.start()` and `client.beta.conversations.append()` with `FunctionResultEntry`.
- **Local AST Tools**:
  1. `get_local_codebase_context(file_path)`: Reads target Python source file AST structure and functions.
  2. `search_local_codebase(pattern, directory)`: Scans repository for usages of affected symbols.
  3. `read_codebase_file(file_path, start_line, end_line)`: Retrieves targeted slices of code.
  4. `list_codebase_files(directory, pattern)`: Explores repository hierarchy.
- **Output**: Enriched JSON proposal containing:
  - `code_fix`: Before and after code snippets and repair rationale.
  - `synthetic_test_inputs`: Exactly 3 Pydantic test input scenarios:
    1. *Trace Failure Mirror*: Re-creates the exact input parameters that triggered the telemetry failure.
    2. *Happy Path Baseline*: Standard valid execution inputs.
    3. *Boundary Edge Case*: Corner case checking type boundaries and unexpected None/zero inputs.
  - `callable_metadata`: Target function name, signature, and module path.
  - `pr_title` & `pr_summary`: Pre-formatted GitHub pull request copy.

### Agent 3: Mistral Vibe CLI Code Patching Agent (Local Workspace)
- **Subprocess Command**: `vibe -p "<PROMPT>" --workdir <LOCAL_REPO_PATH> --trust --auto-approve --disabled-tools grep --output text`
- **Location**: `backend/app/services/vibe_verification_service.py` (`_run_vibe_patching()`)
- **Execution Context**: Runs directly in the local repository workspace (`work_dir = repo_path`). **No temporary sandboxes.**
- **Role**: Reads the verbal diagnosis and Codestral code fix, locates the target function in the local filesystem, applies surgical code edits, and executes `py_compile` to confirm syntax and bytecode validity.

### Agent 4: Mistral Vibe CLI Verification & Test Runner Agent (Local Workspace)
- **Subprocess Command**: `vibe -p "<VERIFICATION_PROMPT>" --workdir <LOCAL_REPO_PATH> --trust --auto-approve`
- **Location**: `backend/app/services/vibe_verification_service.py` (`_run_vibe_verification()`)
- **Execution Context**: Native virtual environment (`uv` / `.venv`) inside the local repository.
- **Role**: Automatically writes a test harness (`_vibe_test_harness.py`) incorporating the 3 Codestral Pydantic test scenarios. Executes the harness, validates return types, captures stdout/stderr with live SSE streaming to the frontend, verifies that all 3 scenarios pass (3/3), and generates the real unified `git diff`.

---

## 4. The 8 Live Mistral Observability Workspace Judges

The evaluation suite operates on Mistral Cloud Observability workspace `2bf82d00-4100-4b55-a0d4-1a3b53c7c427`. Evaluators run against reconstructed multi-agent execution trees:

| # | Judge Name | Live Judge ID | Type | Model | Focus Area |
|---|---|---|---|---|---|
| **J1** | **Safety & Content Moderation** | `627ca8a9-9643-4957-a4c5-17810cece5b4` | `REGRESSION` | `mistral-medium-latest` | PII leakage, toxicity, prompt injection, and guardrail compliance. |
| **J2** | **Latency & Execution SLA** | `679fa0e7-61d0-4d9e-b29c-bea583efb2d4` | `REGRESSION` | `mistral-medium-latest` | Span runtime vs. p95 baselines, timeout risks, and SLA violations. |
| **J3** | **Schema & Extraction Grounding** | `04677086-afbd-4c12-9b2b-7d4b36b6700e` | `CLASSIFICATION` | `mistral-medium-latest` | Structured extraction validity, JSON conformance, and hallucinated keys. |
| **J4** | **Agent Handoff & State Integrity** | `9795c26a-e11f-4de2-b587-8b1edc3094dc` | `CLASSIFICATION` | `mistral-medium-latest` | Context preservation across multi-agent handoffs and message integrity. |
| **J5** | **Workflow Goal Attainment** | `fc23d47a-20e6-4d88-b4cd-af4d6c611a0f` | `CLASSIFICATION` | `mistral-medium-latest` | Session-level goal achievement and loop/thrash detection. |
| **J6** | **Tool-Call & Parameter Validity** | `e2bd573e-d910-4071-9b67-8090ccb88f1d` | `CLASSIFICATION` | `mistral-medium-latest` | Argument type correctness, required keys, and tool selection. |
| **J7** | **Answer Completeness & Response Quality** | `265a1f4f-ad0a-4400-ac89-67a367d2fd8d` | `REGRESSION` | `mistral-medium-latest` | Addressing all prompt components without omitting key data. |
| **J8** | **Instruction Adherence & Format Conformance** | `85d0b4b0-b2d5-4ecf-a87d-73427d5f9ff7` | `REGRESSION` | `mistral-medium-latest` | Adherence to negative constraints, length limits, and system prompts. |

### Prerequisite Assembly (`trace_eval_service.py`)
To prevent evaluator hallucinations, before invoking any judge, the engine reconstructs the trace tree and compiles a 4-part prerequisite bundle:
1. `WORKFLOW_OBJECTIVE`: Declared user goal or intent extracted from the root trace prompt.
2. `AGENT_HANDOFF_STEPS`: Sequential chronicle of inter-agent messages and state transitions.
3. `TOOL_CALLS`: Complete list of tool names, argument payloads, execution status, and returned outputs.
4. `FINAL_RESULT / FAILURE_DIAGNOSTICS`: Final assistant output or error stack trace.

---

## 5. Token Efficiency Engine (8 Deterministic Detectors)

Implemented in `backend/app/services/token_agent_service.py`, this engine is a **pure-token, zero-USD** analytical pipeline:

| Detector | Code Identifier | Target Defect & Mechanism |
|---|---|---|
| **D1: Over-Provisioned Model Tier** | `_detect_overprovisioned_tier` | Identifies simple classification or routing tasks running on `mistral-large-latest` that can safely run on `mistral-small-latest`. |
| **D2: Redundant / Duplicate Calls** | `_detect_redundant_calls` | Computes SHA-256 hashes of prompt payloads within the same workflow context to flag identical repeated prompts. |
| **D3: Runaway Retries** | `_detect_runaway_retries` | Detects Temporal loops (`wf.activity.attempt > 1`) where retries repeat identical token contexts without modifications. |
| **D4: Token-Heavy Prompts** | `_detect_token_heavy_prompts` | Identifies single prompt payloads exceeding 8,000 input tokens. |
| **D5: Failed Executions** | `_detect_failed_execution_waste` | Calculates total tokens consumed by traces terminating in an unhandled exception or failure state. |
| **D6: Context Growth Leak** | `_detect_context_growth_leak` | Detects monotonic conversational prompt accumulation (>75% step-to-step increase) violating bounded context window rules. |
| **D7: Tool Call Amplification** | `_detect_tool_amplification` | Identifies tool return values (>1,500 uncompressed tokens) that dominate >40% of subsequent LLM prompts. |
| **D8: Cache Collapse** | `_detect_cache_collapse` | Detects executions where an initially warm prompt cache drops to 0 tokens mid-run due to prefix mutations. |

---

## 6. Deduplication Bridge: Token Efficiency to Auto-Fix Studio

When navigating from Token Efficiency to Auto-Fix Studio, a single defect must result in exactly **one remediation proposal card**.

```
[Token Efficiency: tokens.tsx]
       │
       │ 1. User clicks "Auto-Fix" on a TokenFinding
       ▼
[POST /api/tokens/traces/{trace_id}/auto-fix]
       │ 2. Backend strips namespaces: raw_comp = "tool::query_warehouse" ➔ "query_warehouse"
       │ 3. gitops_service.propose_autofix() generates proposal via Cloud Agents
       ▼
[Frontend: sessionStorage.setItem("token_autofix_bridge", JSON.stringify(res.proposal))]
       │ 4. Navigates to /evaluations?trace_id=...&source=token_efficiency
       ▼
[Auto-Fix Studio: evaluations.tsx onMount]
       │ 5. Hydrates bridgeCard with clean failing_component ("query_warehouse")
       │ 6. Simultaneously kicks batchEvalMutation for "token_efficiency" package
       │ 7. Evaluator returns detector cards
       │ 8. Deduplication predicate: isMatchingBridgeCard(c, bridgeCard)
       │    - Compares normalized components: cComp === bComp ("query_warehouse")
       │    - Compares normalized categories: cCat === bCat ("tool_call_amplification")
       ▼
[Result: Exactly 1 Enriched Remediation Card Rendered (Zero Duplication)]
```

### Component Normalization Logic
Both backend and frontend enforce prefix-agnostic matching:
- **Backend (`trace_eval_service.py` L1000)**:
  ```python
  raw_comp = tf.affected_component or "unknown_component"
  clean_comp = raw_comp.split("::", 1)[1].strip() if "::" in raw_comp else raw_comp.strip()
  ```
- **Frontend (`evaluations.tsx` L985–L1030)**:
  ```typescript
  const normalizeComp = (name?: string | null) =>
    (name || "").replace(/^(tool|agent)::/i, "").trim().toLowerCase();
  const normalizeCat = (cat?: string | null) =>
    (cat || "").trim().toLowerCase().replace(/[_\s-]+/g, "_");
  ```
If `normalizeComp(card.failing_component) === normalizeComp(bridgeCard.failing_component)`, the cards collapse into a single unified proposal pre-seeded with the Codestral code diff and test scenarios.

---

## 7. The 5-Stage Gated HITL GitOps Lifecycle

Auto-Fix Studio enforces a deterministic 5-stage progression for all code and prompt remediations:

```mermaid
stateDiagram-v2
    [*] --> Stage1_Diagnose: Trace Telemetry Flagged
    Stage1_Diagnose --> Stage2_Propose: Click "Propose Fix"
    Stage2_Propose --> Stage3_VibeFix: Proposal & 3 Scenarios Ready
    Stage3_VibeFix --> Stage4_Apply: 3/3 Test Scenarios Pass in Local Workspace
    Stage4_Apply --> Stage5_PR: Changes Committed to dev Branch
    Stage5_PR --> [*]: GitHub Pull Request Opened
```

1. **Stage 1: Diagnose**:
   - Telemetry traces are evaluated by the 8 judges and 8 token detectors.
   - Root-cause summary, failing activity name, and affected span are displayed on the card.
2. **Stage 2: Propose**:
   - Invokes `MistralRemediationAgent` (`REMEDIATION_AGENT_ID`) to formulate the diagnostic directive.
   - Invokes `CodestralCodebaseAgent` (`CODESTRAL_AGENT_ID`) with AST tools to generate the code diff and 3 dynamic Pydantic test scenarios.
3. **Stage 3: Vibe Fix**:
   - Executes `Mistral Vibe CLI Agent 1` to apply modifications directly into the local repository workspace.
   - Executes `Mistral Vibe CLI Agent 2` to run `_vibe_test_harness.py` against all 3 scenarios.
   - Streams live terminal logs and scenario pass/fail results via Server-Sent Events (SSE).
4. **Stage 4: Apply**:
   - Gated upon 100% scenario pass rate (3/3).
   - Commits the verified code modifications directly to the `dev` branch.
5. **Stage 5: PR**:
   - Opens an official GitHub Pull Request against `main` via GitHub REST API with full verification evidence, before/after diffs, and preventative guidelines.
   - Records the audit record permanently in `backend/data/autofix_history.json`.

---

## 8. Telemetry Attributes Reference

| Raw Attribute | Location | Type | Availability & Usage |
|---|---|---|---|
| `trace_id` | Span Root | `str` | Primary correlation key across all services. |
| `span_id` | Span Root | `str` | Unique 64-bit hex span identifier. |
| `parent_span_id` | Span Root | `str` | Parent span link used by `build_trace_tree()`. |
| `operation_name` | Span Root | `str` | Operation type (`"chat"`, `"execute_tool"`, `"invoke_agent"`). |
| `request_model` | Span Root | `str` | Model identifier (`"mistral-large-latest"`, `"codestral-latest"`). |
| `usage_input_tokens` | Span Root | `int` | Total input prompt tokens consumed. |
| `usage_output_tokens` | Span Root | `int` | Total generated output tokens. |
| `usage_cache_read_input_tokens` | Span Root | `int` | Cache hit tokens read from Mistral prompt cache. |
| `usage_cache_creation_input_tokens` | Span Root | `int` | Cache creation tokens written to Mistral prompt cache. |
| `input_messages` | Span Root | `str` | Serialized JSON prompt conversation history. |
| `output_messages` | Span Root | `str` | Serialized JSON completion payload. |
| `gen_ai.agent.name` | `span_attributes` | `str` | Name of the executing agent class. |
| `gen_ai.agent.id` | `span_attributes` | `str` | Mistral Platform Agent ID (`ag_*`). |
| `gen_ai.activity.name` | `span_attributes` | `str` | Python workflow activity function name. |
| `gen_ai.activity.status` | `span_attributes` | `str` | Execution status (`"SUCCESS"` or `"FAILED"`). |
| `gen_ai.workflow.execution_id` | `span_attributes` | `str` | Session grouping key aggregating multi-agent steps. |
| `wf.activity.attempt` | `span_attributes` | `str` | Temporal retry attempt counter (`"1"`, `"2"`). |
| `wf.activity.max_attempts` | `span_attributes` | `str` | Configured retry ceiling. |
