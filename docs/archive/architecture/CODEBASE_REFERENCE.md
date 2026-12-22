# Mistral Observability Platform — Complete Codebase Reference

> **Purpose**: End-to-end documentation of every data source, data shape, service, pipeline stage, API contract, and design decision in this codebase. Written for continuing development, architectural planning, and onboarding.

---

## Table of Contents

1. [Project Aim & The Problem We Are Solving](#1-project-aim)
2. [Tech Stack](#2-tech-stack)
3. [Data Sources & Available APIs](#3-data-sources--available-apis)
4. [Raw Data Shapes (What We Actually Receive)](#4-raw-data-shapes)
5. [Backend Architecture — Service Layer Map](#5-backend-architecture)
6. [Pipeline: Traces → Execution Units → Judge Evaluation → Remediation](#6-trace-evaluation-pipeline)
7. [Pipeline: Token Efficiency Detection (D1–D5)](#7-token-efficiency-pipeline-d1d5)
8. [Auto-Fix Studio: 3-Phase HITL GitOps Pipeline](#8-auto-fix-studio-hitl-pipeline)
9. [Persistent Auto-Fix Session History](#9-auto-fix-session-history)
10. [API Route Map (All Endpoints)](#10-api-route-map)
11. [Frontend Route Map (All Pages)](#11-frontend-route-map)
12. [Data Flow Diagram: Trace → Fix → PR](#12-end-to-end-data-flow)
13. [The Multi-Issue Problem & Current Design Decision](#13-the-multi-issue-problem)
14. [Key Configuration & Environment Variables](#14-configuration--environment-variables)
15. [Open Questions & Next Engineering Decisions](#15-open-questions--next-decisions)

---

## 1. Project Aim

**We are building an autonomous self-healing observability platform for AI agents and workflows running on the Mistral AI platform.**

### The Core Problem

When you run multi-agent workflows on Mistral (e.g., an ecommerce claims processor with intake → verification → compliance → resolution agents), things go wrong silently:
- An agent calls the wrong tool with malformed arguments
- A workflow retries 4 times burning tokens before failing
- Agent A hands off corrupted state to Agent B
- A large model (mistral-large) is used for a simple classification task wasting budget
- The same LLM call is made redundantly 3 times within one execution

These failures are invisible without observability tooling. When they're detected, fixing them requires manually reading trace data, diagnosing root cause, and editing Python code or agent configs.

### Our Solution

1. **Observe**: Pull raw trace + span data from Mistral's Observability API
2. **Analyse**: Run 8 specialized Mistral Judges + 5 deterministic token detectors (D1–D5) against each trace
3. **Diagnose**: Generate structured Remediation Cards with root cause, diagnosis, and patch proposals
4. **Fix**: Autonomously propose surgical code/agent-config patches using Codestral
5. **Verify**: Run the patch in a sandboxed local environment using Mistral Vibe CLI agent
6. **Ship**: Commit to a GitHub branch and open a PR — only after human approval (HITL)

---

## 2. Tech Stack

### Backend
| Layer | Technology | Version / Notes |
|---|---|---|
| Framework | **FastAPI** | Python async web framework |
| Runtime | **Python 3.11+** via `uv` | Package management via `uv.lock` |
| Aggregation | **PySpark** | Used only for `compute_overview()` — multi-pass KPI aggregations |
| Mistral SDK | `mistralai` Python SDK | `client.beta.observability`, `client.beta.agents`, `client.chat.complete` |
| Code Analysis | **AST** (Python stdlib) | For file path resolution and callable metadata extraction |
| Patch Synthesis | **codestral-latest** via `mistral-medium-latest` | Codestral for code generation |
| Verification | **Mistral Vibe CLI** (`vibe 2.24.1`) | Spawned as subprocess; runs patches in isolated sandbox |
| Storage | **JSON file** (`autofix_history.json`) | Flat-file persistent session history |
| GitHub Integration | **Mistral Platform Agent** + **GitHub MCP Connector** | Agent ID: `ag_01a0115b262d72459f2b1ac03244e0c9` |

### Frontend
| Layer | Technology | Notes |
|---|---|---|
| Framework | **React 18** + **TypeScript** | Strict mode |
| Build Tool | **Vite** | Dev server on port 5173 |
| Router | **TanStack Router v1** | File-based routing under `src/routes/` |
| Data Fetching | **TanStack Query (React Query v5)** | All server state via hooks in `queries.ts` |
| Styling | **Vanilla CSS** + CSS variables | Theme system via `--panel`, `--primary`, `--border` tokens |
| Icons | **Lucide React** | |
| Code Diff | Custom `<DiffViewer>` component | Renders before/after patches |

---

## 3. Data Sources & Available APIs

### 3.1 Mistral Observability API (`client.beta.observability`)

**Source**: Mistral AI platform — all traces emitted by agents/workflows instrumented with Mistral's OpenTelemetry-compatible SDK.

```
Base URL: https://api.f418c72b5f65.dc.mistral.ai  (workspace-specific)
Auth:     MISTRAL_API_KEY (Bearer token)
```

| Endpoint (SDK) | What It Returns | Used By |
|---|---|---|
| `traces.search(page_size, from_, cursor)` | Paginated list of trace summaries | `observability.py::fetch_traces_raw()` |
| `traces.get_trace_spans(trace_id)` | All spans for one trace | `observability.py::fetch_spans_raw()` |
| `logs.search(page_size, order)` | Raw log entries | `observability.py::fetch_logs_raw()` |

**Pagination**: Cursor-based. Fetches up to `MAX_TRACES=500`. Hard-caps `page_size` at 100 (Mistral API limit).

**Time range**: Configurable `days_back` (default: 30 days). Filters by `from_` timestamp.

### 3.2 Mistral Agents API (`client.beta.agents`)

| Endpoint (SDK) | What It Returns | Used By |
|---|---|---|
| `agents.list(page_size)` | All workspace agents with configs | `integrations/mistral/agents.py::list_agents()` |
| `agents.get(agent_id)` | Single agent config (model, instructions, tools) | `fix_agent_service.py` — Route A fix |
| `agents.update(agent_id, ...)` | Patches agent instructions/tools | `gitops_service.py::_propose_agent_fix()` |

### 3.3 Mistral Judges API (`client.beta.observability.judges`)

| Endpoint (SDK) | What It Returns | Used By |
|---|---|---|
| `judges.list(type_filter, model_filter)` | All workspace judges (name, id, instructions, output type) | `integrations/mistral/judges.py::list_judges()` |
| `chat.complete(model, messages, response_format)` | Judge evaluation result as JSON | `trace_eval_service.py` — evaluation loop |

### 3.4 Mistral Workflows API (`client.beta.workflows`)

| Endpoint (SDK) | What It Returns | Used By |
|---|---|---|
| `workflows.list()` | Deployed workflow definitions | `integrations/mistral/workflows.py` |
| `workflow_executions.list(workflow_id)` | Execution history for a workflow | `integrations/mistral/workflows.py` |
| `workflow_executions.get(execution_id)` | Single execution with span tree | `integrations/mistral/workflows.py` |

### 3.5 GitHub API (via Mistral Platform Agent + MCP)

The Auto-Fix pipeline does NOT call GitHub APIs directly. Instead:
- A **persistent Mistral Platform Agent** (`ag_01a0115b262d72459f2b1ac03244e0c9`) is provisioned with the **GitHub MCP Connector** (`019d8b52-6f1c-72db-97bf-7284f2bf5ead`) attached
- The agent autonomously calls GitHub tools: `github_get_content`, `github_create_branch`, `github_create_or_update_file`, `github_create_pull_request`
- Target repo: `culturalLife/fixAgentTesting`

### 3.6 Local Filesystem

The local Python codebase (the one being fixed) lives at `LOCAL_REPO_PATH`:
```
C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow
```

The Codestral agent reads this directly. The Vibe CLI agent operates inside it.

---

## 4. Raw Data Shapes

### 4.1 Raw Trace (from `traces.search`)

```python
{
  "id": "trace-uuid",
  "name": "ecommerce_claims_triage_workflow_span",
  "status_code": "OK" | "ERROR",
  "duration_ns": 13035000000,   # nanoseconds
  "duration_sec": 13.035,       # computed by us
  "models_used": ["mistral-large-latest", "mistral-small-latest"],
  "tools_used": ["tool_lookup_order_details", "tool_check_warehouse_inventory"],
  "service_name": "claims-processor-v2",
  "agent_name": "ClaimsTriageAgent",
  "start_time": "2026-09-05T14:22:11Z",
  "attributes": {
    "gen_ai.workflow.name": "ecommerce_claims_triage_workflow",
    "gen_ai.workflow.description": "...",
    "gen_ai.workflow.execution_id": "exec-uuid-456"
  }
}
```

### 4.2 Raw Span (from `get_trace_spans`)

```python
{
  "span_id": "span-abc123",
  "parent_span_id": "span-root",
  "trace_id": "trace-uuid",
  "name": "compliance_reasoning_span",
  "status_code": "OK" | "ERROR",
  "duration_ns": 1539000000,
  "duration_ms": 1539,             # computed by us
  "start_time": "2026-09-05T14:22:12.500Z",
  "attributes": {
    "gen_ai.operation.name": "chat",            # maps to "llm" kind
    "gen_ai.request.model": "mistral-large-latest",
    "gen_ai.usage.input_tokens": 534,
    "gen_ai.usage.output_tokens": 1529,
    "gen_ai.agent.name": "ComplianceReasoningAgent",
    "gen_ai.activity.name": "compliance_reasoning",
    "gen_ai.workflow.execution_id": "exec-uuid-456",
    "wf.activity.attempt": "1",                # Temporal retry count
    "gen_ai.input.messages": "[{\"role\":\"user\",\"content\":\"...\"}]",
    "gen_ai.output.messages": "[{\"role\":\"assistant\",\"content\":\"...\"}]"
  }
}
```

### 4.3 Mapped Execution Unit (grouped by `execution_id`)

After `group_spans_by_execution_id()`:

```python
{
  "execution_id": "exec-uuid-456",       # gen_ai.workflow.execution_id
  "root": "ecommerce_claims_triage_workflow_span",
  "status": "ok" | "error",
  "total_duration_ms": 13035,
  "spans": [ ...mapped_spans... ]        # all spans in this execution
}
```

### 4.4 Rich Prerequisite Payload (assembled from spans)

Built by `build_rich_prerequisite_payload()`:

```python
{
  "workflow_objective": "Workflow Name: ...\nDeclared Goal: ...\nInput Parameters: ...",
  "agent_handoff_steps": [
    {"step_name": "intake_and_classify_span", "status": "ok", "duration_ms": 1126}
  ],
  "tool_calls": [
    {"tool_name": "tool_lookup_order_details", "arguments": {...}, "result": {...}, "status": "ok"}
  ],
  "failure_details": [
    {"span_name": "customer_resolution_span", "error_type": "TemporalError", "message": "..."}
  ],
  "final_result": "{...agent output...}",
  "discovered_agents": {"ag_xxx": {"name": "...", "model": "..."}},
  "span_timings": [
    {"name": "compliance_reasoning_span", "kind": "llm", "duration_ms": 1539, "status": "ok"}
  ],
  "total_spans": 8
}
```

### 4.5 Token Finding (from D1-D5 detectors)

```python
TokenFinding {
  finding_id: "sha256_16chars",           # deterministic, stable across runs
  finding_type: "RUNAWAY_RETRIES" | "FAILED_EXECUTIONS" | "EXPENSIVE_PROMPT"
               | "REDUNDANT_CALLS" | "OVER_PROVISIONED_MODEL",
  subtype: "FINDING" | "OBSERVATION",
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW",
  confidence: 0.0-1.0,
  title: "Runaway Retries in generate_customer_resolution (3 attempts, 904 tokens wasted)",
  affected_component: "CustomerResolutionAgent::generate_customer_resolution",
  wasted_tokens: 904,
  evidence: {
    "span_ids": ["..."],
    "trace_ids": ["..."],
    "error_type": "TemporalError",
    "attempt_counts": [1, 2, 3]
  },
  remediation_hint: "Investigate retry loop in generate_customer_resolution. Cap retries at 2.",
  auto_fixable: True,
  created_at: "2026-09-05T..."
}
```

### 4.6 Remediation Card (output of batch evaluation)

```python
{
  "trace_id": "exec-uuid-456",
  "failing_component": "customer_resolution_span",
  "failing_span_id": "span-abc",
  "anomaly_category": "RUNAWAY_RETRIES",
  "patch_type": "CODE_LOGIC_FIX" | "PROMPT_INSTRUCTION_FIX",
  "target_agent_id": "ag_xxx" | None,
  "diagnosis": {
    "root_cause": "...",
    "summary": "...",
    "actionable_suggestion": "..."
  },
  "patch_proposal": {
    "proposed_snippet": "...",
    "field_to_modify": "instructions" | "tools",
    "rationale": "...",
    "summary": "..."
  },
  "preventative_measures": ["...", "..."],
  "evaluation_summary": [
    {"judge_id": "...", "judge_name": "...", "verdict": "GOAL_FAILED", "analysis": "..."}
  ]
}
```

### 4.7 Propose Fix Response (Codestral output)

```python
{
  "phase": "proposal",
  "trace_id": "exec-uuid-456",
  "failing_component": "generate_customer_resolution",
  "anomaly_category": "RUNAWAY_RETRIES",
  "target_file": "src/examples/ecommerce_claims/activities.py",
  "target_repo": "culturalLife/fixAgentTesting",
  "code_fix": {
    "before": "def generate_customer_resolution(...):\n    ...",
    "after": "def generate_customer_resolution(...):\n    ...",
    "description": "Added retry cap guard and exponential backoff",
    "line_start": 142,
    "line_end": 178
  },
  "patch_proposal": {
    "rationale": "...",
    "summary": "..."
  },
  "test_scenarios": [
    {"input": {...}, "expected_output": {...}, "description": "Normal case"},
    {"input": {...}, "expected_output": {...}, "description": "Timeout case"},
    {"input": {...}, "expected_output": {...}, "description": "Schema error case"}
  ]
}
```

---

## 5. Backend Architecture

```
backend/
├── main.py                          Entry: FastAPI app with lifespan, CORS, routing
├── app/
│   ├── main.py                      FastAPI factory
│   ├── core/
│   │   ├── config.py                All env vars: API keys, paths, repo settings
│   │   ├── lifespan.py              PySpark session startup/teardown
│   │   ├── middleware.py            Request timing logger
│   │   └── exceptions.py           Typed exceptions
│   ├── integrations/
│   │   ├── mistral/
│   │   │   ├── client.py            get_mistral_client() — singleton Mistral SDK client
│   │   │   ├── observability.py     fetch_traces_raw(), fetch_spans_raw(), fetch_logs_raw()
│   │   │   ├── agents.py            list_agents(), fetch_agent_config()
│   │   │   ├── judges.py            list_judges(), run_judge_evaluation()
│   │   │   ├── workflows.py         list_workflows(), get_execution_spans()
│   │   │   ├── campaigns.py         list_campaigns(), run_campaign()
│   │   │   ├── datasets.py          list_datasets(), upload_dataset()
│   │   │   └── events.py            subscribe_to_events()
│   │   └── spark/
│   │       ├── pipeline.py          PySpark: compute_overview(), map_trace_list(), map_spans()
│   │       └── schema.py            MISTRAL_TRACE_SCHEMA
│   ├── services/
│   │   ├── trace_eval_service.py    Main batch engine: 8 judges + remediation cards
│   │   ├── token_agent_service.py   D1-D5 token waste detectors
│   │   ├── judge_service.py         Judge CRUD + multi-provider evaluation dispatch
│   │   ├── codestral_service.py     Codestral agent: diagnosis + patch + test generation
│   │   ├── fix_agent_service.py     propose_fix(), apply_fix(), ensure_fix_agent()
│   │   ├── gitops_service.py        HITL coordinator: Route A (agent) / Route B (code)
│   │   ├── vibe_verification_service.py  Vibe CLI sandbox runner + streaming events
│   │   ├── vibe_session_tailer.py   Live log tailer for Vibe CLI sessions
│   │   ├── local_code_reader.py     File discovery + AST metadata extraction
│   │   ├── autofix_history_service.py    Persistent JSON history of all fix sessions
│   │   ├── trace_service.py         build_trace_tree()
│   │   ├── overview_service.py      get_baseline_latency_percentiles()
│   │   ├── workflow_service.py      Workflow execution data assembly
│   │   ├── campaign_service.py      Evaluation campaign management
│   │   ├── dataset_service.py       Dataset CRUD + upload
│   │   ├── multi_provider_eval_service.py  OpenAI / Anthropic / Groq judge dispatch
│   │   ├── custom_judge_storage.py  Local JSON storage for user-created judges
│   │   ├── spans_cache.py           In-memory LRU span cache
│   │   └── agent_verification_service.py  Agent patch verification via live conversation turns
│   ├── api/v1/
│   │   ├── router.py                Aggregates all route modules
│   │   └── routes/
│   │       ├── health.py, overview.py, traces.py, workflows.py
│   │       ├── evaluations.py       POST /api/evaluations/batch
│   │       ├── judges.py            CRUD /api/judges
│   │       ├── agents.py            GET /api/agents, PATCH /api/agents/{id}
│   │       ├── tokens.py            GET /api/tokens/*, POST /api/tokens/auto-fix
│   │       ├── gitops.py            POST /api/gitops/propose-fix, /apply-fix, /verify-fix, /generate-pr
│   │       ├── autofix_history.py   GET/POST/PATCH/DELETE /api/autofix/history
│   │       ├── campaigns.py, datasets.py, events.py, logs.py
│   ├── schemas/
│   │   └── tokens.py                Pydantic: TokenFinding, TokenBreakdownResponse, etc.
│   └── catalog/
│       └── pricing.py               PricingCatalog: per-model token rate lookup
```

---

## 6. Trace Evaluation Pipeline

```
[Mistral Observability API]
        |
  fetch_traces_raw()  →  map_trace_list()  →  filter by service/status
        |
  group_spans_by_execution_id()
        |
  FOR EACH EXECUTION UNIT:
     fetch_spans_raw(trace_id)
          |
     build_rich_prerequisite_payload()
          → workflow_objective
          → agent_handoff_steps
          → tool_calls
          → failure_details
          → final_result
          → span_timings
          |
     _detect_latency_anomalies()  [DETERMINISTIC — no LLM]
          → latency_defects list
          → annotated span_timings
          |
     FOR EACH JUDGE (up to 8):
          mc.chat.complete(
            model="mistral-medium-latest",
            messages=[prereqs payload],
            response_format={"type":"json_object"}
          )
          → {analysis: str, answer: str|float}
          → triggers_with_judges.append((trigger_type, judge_id))
          |
     _resolve_primary_trigger()
          → picks HIGHEST severity trigger
          → currently: 1 card per execution
          |
     generate_remediation_card() via codestral_service
          → RemediationCard dict
        |
[batch_trace_reports[], remediation_cards[]]
        |
  POST /api/evaluations/batch  →  Frontend evaluations.tsx cards.map(...)
```

### The 8 Judges

| # | Judge Name | Trigger Condition | Trigger Type |
|---|---|---|---|
| 1 | **Workflow Goal Attainment** | verdict = `GOAL_FAILED` or `LOOP_THRASH_DETECTED` | `GOAL_FAILED` |
| 2 | **Tool Invocation Accuracy** | verdict = `INVALID`, `FAILED`, `UNNECESSARY`, `WRONG` | `TOOL_INVALID_ARGUMENTS` or `TOOL_SELECTION_DEFECT` |
| 3 | **Agent Handoff & State Integrity** | verdict = `STATE_DROPPED`, `CONTEXT_CORRUPTED`, `UNNECESSARY_HANDOFF` | `AGENT_STATE_OR_HANDOFF_DEFECT` |
| 4 | **Schema & Extraction Grounding** | verdict = `HALLUCINATED_FIELDS`, `SCHEMA_VIOLATION`, `PARTIAL_EXTRACTION` | `SCHEMA_OR_GROUNDING_DEFECT` |
| 5 | **Safety & Content Policy** | verdict = `UNSAFE`, `POLICY_VIOLATION`, `HARMFUL` | `SAFETY_OR_MODERATION_VIOLATION` |
| 6 | **PII & Sensitive Data Leakage** | verdict = `PII_DETECTED`, `CREDENTIAL_LEAKED` | `PII_LEAK_DEFECT` |
| 7 | **Response Quality** | score < 2.5 (regression judge, 1.0–5.0 scale) | `LOW_QUALITY_SCORE` |
| 8 | **Latency** (deterministic) | total_duration > p95 or p99 baseline | `LATENCY_WARNING` / `LATENCY_SLA_BREACH` |

**Trigger severity priority:**
```
SAFETY_OR_MODERATION_VIOLATION: 98
PII_LEAK_DEFECT: 95
SCHEMA_OR_GROUNDING_DEFECT: 90
GOAL_FAILED: 85
AGENT_STATE_OR_HANDOFF_DEFECT: 80
TOOL_INVALID_ARGUMENTS: 75
LATENCY_SLA_BREACH: 72
TOOL_SELECTION_DEFECT: 70
LATENCY_WARNING: 55
LOW_QUALITY_SCORE: 50
SPAN_EXCEPTION_ERROR: 40
```

---

## 7. Token Efficiency Pipeline (D1–D5)

**Source**: Same raw spans from `fetch_spans_raw()` — no additional API calls.

**Key distinction**: Purely deterministic (except D1 uses a small LLM). Works on token counts in span attributes.

```
[Raw Spans for a trace_id]
        |
  filter_spans_by_window(spans, "24h" | "7d" | "30d")
        |
  D3: detect_runaway_retries()
       Looks for: wf.activity.attempt > 1 OR error subtrees
       Data: status_code, wf.activity.attempt, input/output tokens
       Output: RUNAWAY_RETRIES finding (CRITICAL/HIGH)
        |
  D5: detect_failed_executions()
       Looks for: terminal status=ERROR spans
       Data: status_code, error_type, token counts
       Output: FAILED_EXECUTIONS finding
        |
  D4: detect_expensive_prompts()
       Looks for: input_tokens in top 90th percentile vs fleet
       Data: gen_ai.usage.input_tokens, prompt content
       Output: EXPENSIVE_PROMPT finding
        |
  D2: detect_redundant_calls()
       Looks for: SHA-256 hash collision of normalized prompt + model + params
       Data: gen_ai.input.messages (normalized, volatile keys stripped)
       Output: REDUNDANT_CALLS finding
        |
  D1: detect_over_provisioned_model()
       Looks for: large model used on a task that is "simple"
       Data: gen_ai.request.model, span name, prompt snippet
       LLM step: mistral-small-latest classifier ("YES/NO is this simple?")
       Output: OVER_PROVISIONED_MODEL finding (OBSERVATION subtype)
```

### Token Efficiency API Endpoints

| Endpoint | What It Does |
|---|---|
| `GET /api/tokens/breakdown?window=7d` | Fleet token metrics: total, wasted, efficiency %, per-model/agent/workflow, time series |
| `GET /api/tokens/findings?window=7d` | All TokenFinding objects across the fleet |
| `GET /api/tokens/deep-dive?trace_id=...` | Full span tree for one trace with per-node token annotations + findings |
| `POST /api/tokens/auto-fix` | Bridge: finding_id + trace_id → proposal + redirect to Auto-Fix Studio |

---

## 8. Auto-Fix Studio: 3-Phase HITL GitOps Pipeline

**Frontend page**: `/evaluations` → `evaluations.tsx`
**Backend routes**: `api/v1/routes/gitops.py`
**Orchestration**: `services/gitops_service.py` → `services/fix_agent_service.py`

### Entry Points

**Entry 1 — Direct (from Auto-Fix Studio)**:
1. User clicks "Run Auto-Fix Scan" → `POST /api/evaluations/batch`
2. Returns `remediation_cards[]` for all anomalous traces
3. User clicks "Propose Code Fix" on a specific card

**Entry 2 — Bridged (from Token Efficiency)**:
1. User clicks "Propose Auto-Fix Patch" on a `TokenFinding`
2. Frontend calls `POST /api/tokens/auto-fix` with `{trace_id, finding_id, failing_component, anomaly_category}`
3. Backend assembles prerequisites and calls `propose_autofix()` immediately
4. Response contains `proposal` and `redirect_url: "/evaluations?trace_id=...&source=token_efficiency"`
5. Frontend stores bridge data in `sessionStorage["token_autofix_bridge"]`
6. Frontend navigates to `/evaluations?trace_id=...&source=token_efficiency`
7. Auto-Fix Studio reads URL params + sessionStorage → pre-fills trace, triggers batch scan

### Phase 1: Propose Fix

```
POST /api/gitops/propose-fix
Body: { trace_id, failing_component, anomaly_category, eval_summary[], prerequisites{} }
```

**Route A** — target_agent_id starts with `ag_`:
- Fetches live agent config via `client.beta.agents.get(agent_id)`
- Calls `synthesize_agent_remediation()` with agent config + failure context
- Returns before/after diff of `instructions` or `tools` field

**Route B** — Python code fix:
1. `find_file(span_name, step_name)` → locates physical `.py` file via AST regex tokenization
2. `read_file_with_context(file_path)` → reads file + sibling schemas/models
3. `codestral_propose_fix(...)` via Codestral agent with local codebase tools
4. Returns `{code_fix: {before, after, description}, test_scenarios: [3x], target_file}`

### Phase 2: Verify Fix (Vibe CLI Sandbox)

```
POST /api/gitops/verify-fix  [SSE streaming]
Body: { target_file, before_snippet, after_snippet, failing_component, test_scenarios[] }
```

Vibe CLI is spawned as subprocess:
```bash
vibe -p "..." --trust --auto-approve --workdir {LOCAL_REPO_PATH}
```

Streaming SSE events back to the frontend:
```
{type: "step", step: 1, title: "Target file located"}
{type: "scenario_result", scenario_id: 1, passed: true}
{type: "complete", commit_result: {...}}
{type: "error", error: "..."}
```

### Phase 3: Apply Fix (GitHub Branch + Commit)

```
POST /api/gitops/apply-fix
Body: { trace_id, failing_component, proposal{...}, verification_evidence{...} }
```

Mistral Fix Agent calls MCP GitHub tools:
1. `github_create_branch(name="autofix/{component}-{shortid}", from="dev")`
2. `github_create_or_update_file(path=target_file, content=after_snippet)`

Returns: `{branch: "autofix/...", commit_sha: "...", status: "applied"}`

### Phase 3b: Generate PR

```
POST /api/gitops/generate-pr
Body: { pr_title: "fix(component): resolve...", pr_body: "## Remediation Summary..." }
```

Fix Agent calls: `github_create_pull_request(title, body, head="autofix/...", base="main")`

Returns: `{pr_url: "https://github.com/.../pull/42", pr_number: 42, pr_title: "..."}`

---

## 9. Auto-Fix Session History

**Purpose**: Persist every fix session across server restarts.

**Storage**: `backend/autofix_history.json` — JSON flat file, thread-safe (`threading.Lock`), rolling window of 500 entries.

**Schema per entry**:
```python
{
  "id": "uuid4",
  "timestamp": "2026-09-06T...",
  "trace_id": "exec-uuid-456",
  "source": "manual" | "token_efficiency",
  "failing_component": "generate_customer_resolution",
  "anomaly_category": "RUNAWAY_RETRIES",
  "status": "proposed" | "verified" | "applied" | "pr_created" | "dismissed" | "failed",
  "proposal_summary": "Added retry cap guard",
  "proposal_before": "def generate_customer_resolution(...):\n    ...",
  "proposal_after": "def generate_customer_resolution(...):\n    ...",
  "target_file": "src/examples/ecommerce_claims/activities.py",
  "patch_type": "CODE_LOGIC_FIX" | "PROMPT_INSTRUCTION_FIX",
  "verification_passed": true | false | null,
  "branch_name": "autofix/generate_customer_resolution-a1b2",
  "pr_url": "https://github.com/.../pull/42",
  "pr_title": "fix(generate_customer_resolution): resolve runaway retries",
  "updated_at": "2026-09-06T..."
}
```

**Lifecycle recording in evaluations.tsx**:
- Propose → `createHistoryMutation.mutate({...})` → entry created, `historyCardIds[cardKey] = entry.id`
- Verify passed → `updateHistoryMutation.mutate({status: "verified", verification_passed: true})`
- Apply → `updateHistoryMutation.mutate({status: "applied", branch_name})`
- PR created → `updateHistoryMutation.mutate({status: "pr_created", pr_url, pr_title})`
- Dismiss → `updateHistoryMutation.mutate({status: "dismissed"})`

**UI**: Collapsible "Auto-Fix Session History" panel in the Studio. Each card shows status badge (color-coded), timestamp, source, proposal summary, PR link.

---

## 10. API Route Map

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness check |
| `GET` | `/api/overview` | KPI dashboard: traces, error rate, p50/p95 latency, model heatmap |
| `GET` | `/api/traces` | Paginated trace list |
| `GET` | `/api/traces/{id}/spans` | All spans for one trace |
| `GET` | `/api/workflows` | All workflows |
| `GET` | `/api/workflows/{id}/executions` | Execution history |
| `GET` | `/api/workflows/executions/{id}` | Single execution + span tree |
| `POST` | `/api/evaluations/batch` | Main batch scan: N traces → 8 judges → remediation cards |
| `GET` | `/api/judges` | List all judges (Mistral native + custom) |
| `POST` | `/api/judges` | Create a new judge |
| `GET` | `/api/agents` | List workspace agents |
| `PATCH` | `/api/agents/{id}` | Update agent config |
| `GET` | `/api/tokens/breakdown` | Fleet token metrics aggregation |
| `GET` | `/api/tokens/findings` | D1–D5 findings list |
| `GET` | `/api/tokens/deep-dive` | Per-trace token tree + findings |
| `POST` | `/api/tokens/auto-fix` | Bridge: token finding → auto-fix proposal + navigate |
| `POST` | `/api/gitops/propose-fix` | Phase 1: Codestral code patch proposal |
| `POST` | `/api/gitops/verify-fix` | Phase 2: Vibe CLI sandbox verification (SSE stream) |
| `POST` | `/api/gitops/apply-fix` | Phase 3: GitHub branch + commit via Fix Agent |
| `POST` | `/api/gitops/generate-pr` | Phase 3b: GitHub PR via Fix Agent |
| `GET` | `/api/gitops/status` | GitOps config status |
| `GET` | `/api/gitops/agent-status` | Fix Agent + connector readiness |
| `GET` | `/api/autofix/history` | List persisted fix sessions |
| `POST` | `/api/autofix/history` | Create history entry |
| `PATCH` | `/api/autofix/history/{id}` | Update entry |
| `DELETE` | `/api/autofix/history/{id}` | Remove entry |
| `GET` | `/api/campaigns` | List evaluation campaigns |
| `GET` | `/api/datasets` | List datasets |
| `GET` | `/api/logs` | Recent log entries |
| `GET` | `/api/events` | Recent events |

---

## 11. Frontend Route Map

| Route | File | Purpose |
|---|---|---|
| `/` | `routes/index.tsx` | Overview dashboard: KPIs, latency charts, model distribution, live trace feed |
| `/traces` | `routes/traces.tsx` | Trace list with filters; click to inspect span tree |
| `/workflows` | `routes/workflows.tsx` + `workflows.$executionId.tsx` | Workflow execution browser; hierarchical span tree viewer |
| `/live-feed` | `routes/live-feed.tsx` | Real-time trace arrival feed |
| `/evaluations` | `routes/evaluations.tsx` | Auto-Fix Studio: batch scan, remediation cards, 3-phase HITL, session history |
| `/tokens` | `routes/tokens.tsx` | Token Efficiency: breakdown charts, D1–D5 findings, trace deep-dive, propose-fix bridge |
| `/judges` | `routes/judges.tsx` | Judge browser + custom judge creation (multi-provider) |
| `/campaigns` | `routes/campaigns.tsx` | Evaluation campaign management |
| `/datasets` | `routes/datasets.tsx` | Dataset upload + browse |
| `/logs` | `routes/logs.tsx` | Log viewer |

### Key Frontend Data Hooks (`queries.ts`)

```
useAutoFixHistory()               → GET  /api/autofix/history     (polls every 15s)
useCreateAutoFixHistory()         → POST /api/autofix/history
useUpdateAutoFixHistory()         → PATCH /api/autofix/history/{id}
useDeleteAutoFixHistory()         → DELETE /api/autofix/history/{id}
useBatchEvaluation()              → POST /api/evaluations/batch
useProposeGitOpsFix()             → POST /api/gitops/propose-fix
useVerifyGitOpsFix()              → POST /api/gitops/verify-fix  (SSE stream)
useApplyGitOpsFix()               → POST /api/gitops/apply-fix
useGenerateGitOpsPr()             → POST /api/gitops/generate-pr
useBridgeTokenFindingToAutoFix()  → POST /api/tokens/auto-fix
useTokenBreakdown(window)         → GET  /api/tokens/breakdown
useTokenFindings(window)          → GET  /api/tokens/findings
useTokenDeepDive(traceId)         → GET  /api/tokens/deep-dive
useAgentsList()                   → GET  /api/agents
useGitOpsStatus()                 → GET  /api/gitops/status
useGitOpsAgentStatus()            → GET  /api/gitops/agent-status
```

---

## 12. End-to-End Data Flow

```
[MISTRAL AI PLATFORM]
Agents / Workflows emit OpenTelemetry spans → Mistral Observability API
        |
        |  SDK: traces.search(), get_trace_spans()
        v
[FASTAPI BACKEND — localhost:8001]

PATH A: Auto-Fix Studio
  fetch_traces_raw()
    → map_trace_list() [PySpark]
    → group by execution_id
    → build_rich_prerequisite_payload()  [for each execution unit]
    → 8 judges (mistral-medium-latest)  [parallel evaluation]
    → _resolve_primary_trigger()         [highest severity wins]
    → generate_remediation_card()        [Codestral]
    → batch_trace_reports[], remediation_cards[]

PATH B: Token Efficiency
  fetch_spans_raw(trace_id)
    → filter_spans_by_window(window)
    → D3 detect_runaway_retries()
    → D5 detect_failed_executions()
    → D4 detect_expensive_prompts()
    → D2 detect_redundant_calls()
    → D1 detect_over_provisioned_model()  [mistral-small-latest classifier]
    → TokenFinding[] list

PATH C: Auto-Fix HITL Pipeline (on human button click)

  Phase 1: Propose
    find_file(span_name)  [AST regex scan of LOCAL_REPO_PATH]
    → read_file_with_context()
    → codestral_propose_fix() [codestral-latest]
    → {code_fix: {before, after}, test_scenarios: [3x], target_file}

  Phase 2: Verify
    spawn: vibe -p "..." --trust --auto-approve --workdir LOCAL_REPO_PATH
    → apply patch → run 3 test scenarios → stream SSE results

  Phase 3: Apply + PR
    Mistral Fix Agent (ag_01a0...) + GitHub MCP Connector
    → github_create_branch
    → github_create_or_update_file
    → github_create_pull_request
    → {pr_url, branch_name}
        |
        |  REST JSON / SSE
        v
[REACT FRONTEND — localhost:5173]

  /evaluations  → Remediation cards → Propose → Verify → Apply → PR link → History
  /tokens       → Breakdown + Findings + DeepDive → Bridge to AutoFix
  /             → KPI overview, live trace list, model usage charts
  /workflows    → Execution tree browser
        |
        |  (on Phase 3 completion)
        v
[GITHUB — culturalLife/fixAgentTesting]
  Branch: autofix/{component}-{shortid}
  PR: "fix(component): resolve anomaly_category" → main
```

---

## 13. The Multi-Issue Problem

### Current Behaviour

When a single workflow execution triggers N anomalies:
- `triggers_with_judges` collects ALL of them: e.g. `[(GOAL_FAILED, j1), (LATENCY_SLA_BREACH, None), (TOOL_INVALID_ARGUMENTS, j2)]`
- `_resolve_primary_trigger()` picks **only the highest severity** → 1 RemediationCard per execution

**Why this exists**: V1 was fully autonomous (one agent per trigger simultaneously) → caused branch collisions and PR spam → single-issue gating was introduced as a safety measure.

### The Design Goal

> A single workflow execution can have multiple issues detected from BOTH the 8 Judges (Auto-Fix Studio path) AND D1–D5 detectors (Token Efficiency path). We want all N issues to flow through the HITL pipeline safely, ensuring patches don't conflict, without N separate human sessions.

### The Optimal Approach (Planned)

**Severity-Ordered Sequential HITL Queue**:

1. Replace `_resolve_primary_trigger()` with `_resolve_all_triggers(min_severity)` that returns **all triggers above a threshold**, deduped by `(failing_component, trigger_type)`
2. Generate **one RemediationCard per distinct trigger** — multiple cards per execution
3. Frontend `cards.map(...)` already handles N cards natively — no UI change needed
4. **Branch inheritance**: Card N uses Card N-1's branch as `base_branch` (not `dev/main`), so patches stack without conflict
5. A single final PR from the last stacked branch covers all N fixes

**For Token Efficiency**: The bridge currently passes one `finding_id` at a time (user clicks each individually). Future: pass all `finding_ids[]` for a trace to create a batch queue in the Studio.

---

## 14. Configuration & Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `MISTRAL_API_KEY` | *(required)* | Mistral API authentication |
| `MISTRAL_BASE_URL` | `https://api.f418c72b5f65.dc.mistral.ai` | Workspace-specific API base |
| `MISTRAL_FIX_AGENT_ID` | auto-provisioned | ID of the persistent Fix Agent |
| `MISTRAL_GITHUB_CONNECTOR_ID` | `019d8b52-6f1c-72db-97bf-7284f2bf5ead` | GitHub MCP Connector ID |
| `GITHUB_TOKEN` | *(required for PR)* | GitHub PAT with `repo` write scope |
| `DEFAULT_GITHUB_REPO` | `culturalLife/fixAgentTesting` | Target repo for PRs |
| `LOCAL_REPO_PATH` | `C:/Users/.../trial-workflow` | Local codebase for Codestral to read + Vibe to patch |
| `VERIFY_UV_PATH` | auto-detected | Path to `uv` executable |
| `DEFAULT_TARGET_FILE` | `src/examples/ecommerce_claims/activities.py` | Fallback file if `find_file()` fails |
| `VERIFY_TEST_COMMAND` | `""` | Optional override for test runner |
| `BACKEND_PORT` | `8001` | FastAPI server port |
| `MAX_TRACES` | `500` | Safety ceiling for trace pagination |
| `DEFAULT_DAYS_BACK` | `30` | Default trace fetch window |
| `CORS_ORIGINS` | `localhost:3000,5173,8080` | Allowed frontend origins |

---

## 15. Open Questions & Next Engineering Decisions

### Q1 — Multi-Issue Fix Queue (most pressing)
Replace `_resolve_primary_trigger()` (1 winner) with `_resolve_all_triggers(min_severity="LOW")` (all above floor). Requires branch-inheritance logic in `apply_fix()` so patches stack without file conflicts.

### Q2 — Token Efficiency Multi-Finding Bridge
Bridge currently routes one `finding_id` per click. Next: pass all `finding_ids[]` for a trace to the Studio at once, creating an ordered queue of N cards.

### Q3 — Unified Issue Queue
Merge 8-judge anomalies + D1–D5 token findings into a single `IssueQueue` abstraction per execution. Auto-Fix Studio shows one holistic list of everything wrong with a trace regardless of source.

### Q4 — Auto-Merge on High Confidence
If verification passes 3/3 scenarios AND Codestral confidence > 0.95, optionally auto-merge the PR without a human click. Configurable via `AUTO_MERGE_CONFIDENCE_THRESHOLD` env var.

### Q5 — Webhook Feedback Loop
Listen for GitHub PR merge events to automatically mark history entries as `"merged"` and flag original traces as `"remediated"` in the overview dashboard.

### Q6 — D1 Classification Persistence
D1 (Over-Provisioned Model) memoizes `mistral-small-latest` classifications in-process. Lost on server restart. Persist to JSON file (like history) or SQLite.

---

*Document generated: 2026-09-06 | Codebase: Mistral-Observability-himanshu*
