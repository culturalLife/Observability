# Token Efficiency & Auto-Fix Architecture Specification

> **Source of Truth**: Grounded 100% on the active codebase across `backend/app/` and `frontend/src/`. Zero assumptions, zero synthetic projections.

---

## 1. System Topology & End-to-End Data Pipeline

```mermaid
flowchart TD
    subgraph Mistral_Telemetry ["Mistral Observability & Telemetry"]
        M1["Mistral Observability API\n(traces.search & get_trace_spans)"]
        M2["Mistral Agents SDK\n(AgentsClient / legacy ag_)"]
    end

    subgraph Ingestion_Caching ["Ingestion & Span Caching Layer"]
        SC["spans_cache.py\n(Shared In-Memory Cache, TTL 60s,\nThreadPoolExecutor max 10 workers)"]
        M1 -->|Raw traces & spans| SC
    end

    subgraph Spark_Processing ["PySpark Aggregation Engine"]
        SP["spark/pipeline.py\n(PySpark Catalyst Aggregations,\nMISTRAL_TRACE_SCHEMA, Window Filters)"]
        SC -->|Raw Traces| SP
        SP -->|KPIs, Cache Hit Rate, Latency Buckets| OVR["Overview & Fleet Metrics"]
    end

    subgraph Token_Agent ["Token Efficiency Agent (token_agent_service.py)"]
        D1_D8["8 Pure-Token Detectors\n(D1 Overprovisioned, D2 Redundant,\nD3 Retries, D4 Expensive Prompt,\nD5 Failures, D6 Context Leak,\nD7 Tool Amplification, D8 Cache Collapse)"]
        TREE["build_trace_tree & Deep Dive\n(Hierarchical Token Trees)"]
        BULK["generate_workflow_bulk_diagnosis\n(Chronological Execution Path,\nVerbal Fixes, Unified Blueprint)"]
        
        SC -->|Windowed Spans| D1_D8
        SC -->|Trace Spans| TREE
        TREE --> BULK
    end

    subgraph API_Layer ["FastAPI Routes (api/v1/routes/)"]
        R_TOK["tokens.py\n- GET /api/tokens/breakdown\n- GET /api/tokens/findings\n- GET /api/tokens/traces/{id}/findings\n- GET /api/tokens/traces/{id}/bulk-diagnosis\n- POST /api/tokens/traces/{id}/auto-fix"]
        R_EVAL["evaluations.py\n- POST /api/evaluations/batch"]
        R_GITOPS["gitops.py\n- POST /api/gitops/verify\n- POST /api/gitops/apply\n- POST /api/gitops/pr"]
    end

    D1_D8 --> R_TOK
    TREE --> R_TOK
    BULK --> R_TOK

    subgraph Frontend ["Frontend Web Application (React + TanStack Start)"]
        UI_TOK["routes/tokens.tsx\n(KPI Cards, Allocation Bar, Anomaly Catalog,\nTrace Inspector, Auto-Fix Bridge Button)"]
        UI_EVAL["routes/evaluations.tsx\n(Auto-Fix Studio: Remediation Cards,\nDiff Viewer, Sandbox Verification, GitOps PR)"]
        S_STORE[("sessionStorage['token_autofix_bridge']\n{trace_id, proposal, failing_component}")]
    end

    R_TOK --> UI_TOK
    UI_TOK -->|Click 'Propose Auto-Fix'| R_TOK
    UI_TOK -->|Saves proposal| S_STORE
    S_STORE -->|Pre-seeds card_0| UI_EVAL

    subgraph Auto_Fix_Engine ["Auto-Fix & GitOps Engine (backend)"]
        GS["gitops_service.py & fix_agent_service.py\n(Dual-Track HITL Coordinator)"]
        CODESTRAL["codestral_service.py\n(Local Codebase Tools + Codestral Agent)"]
        VIBE["vibe_verification_service.py\n(Ephemeral Sandbox + Vibe CLI Agent)"]
        GH["GitHub REST API\n(PAT authenticated commit to dev & PR dev->main)"]

        R_TOK -->|Bridge Mutation| GS
        UI_EVAL -->|Verify Mutation| R_GITOPS
        UI_EVAL -->|Apply & PR Mutation| R_GITOPS
        R_GITOPS --> GS
        GS -->|Route B: Local Code| CODESTRAL
        GS -->|Route A: Cloud Agent| M2
        GS -->|Phase 2.5: Verify| VIBE
        GS -->|Phase 2: Publish| GH
    end
```

---

## 2. Ingestion & Data Sources

### Data Source 1: Mistral Observability API
- **Module**: [`app/integrations/mistral/observability.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/mistral/observability.py)
- **Functions**:
  - `fetch_traces_raw(page_size=100, days_back=30, limit=None)`: Fetches paginated trace summaries from `client.beta.observability.traces.search(page_size=..., from_=..., cursor=...)`. Normalizes each trace into a dict with `duration_sec`, `models_used`, `tools_used`, `service_name`, `agent_name`, `status_code`, and cache token attributes.
  - `fetch_spans_raw(trace_id)`: Fetches individual execution spans for a trace from `client.beta.observability.traces.get_trace_spans(trace_id=trace_id)`.
- **Intention**: Pull raw OpenTelemetry trace and span records directly from Mistral's cloud observability platform.

### Data Source 2: Shared In-Memory Span Cache
- **Module**: [`app/services/spans_cache.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/spans_cache.py)
- **Function**: `get_sampled_spans(limit=50)`
  - Reads the 50 most recent traces.
  - Uses `ThreadPoolExecutor(max_workers=10)` to concurrently fetch all child spans for those traces.
  - Stores them in a process-level cache guarded by `threading.Lock()` with a **60-second TTL** (`_CACHE_TTL_S = 60`).
- **Intention**: Eliminates duplicate network calls between `/api/tokens/breakdown`, `/api/tokens/findings`, and cost analysis endpoints.

### Data Source 3: Model Pricing Catalog
- **Module**: [`app/catalog/pricing.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/catalog/pricing.py)
- **Catalog Model**: `PricingCatalog` containing exact rate cards ($/M input tokens, $/M output tokens) for `mistral-large-latest`, `mistral-medium-latest`, `mistral-small-latest`, `codestral-latest`, etc.
- **Intention**: Used exclusively when projected financial impact is needed. The core detectors operate on pure token telemetry.

---

## 3. PySpark Aggregation Engine

- **Module**: [`app/integrations/spark/pipeline.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/pipeline.py)
- **Function**: `compute_overview(spark, raw_traces, hours=24, model=None)`
- **Transformation Pipeline**:
  1. Creates DataFrame via `spark.createDataFrame(raw_traces, schema=MISTRAL_TRACE_SCHEMA)`.
  2. Applies epoch timestamp cutoff filter: `F.unix_timestamp("start_time") >= cutoff_ts`.
  3. Applies model filter if requested: `F.array_contains(F.col("models_used"), model)`.
  4. Aggregates via Catalyst:
     ```python
     kpi_row = df.agg(
         F.count("trace_id").alias("total_traces"),
         F.sum("span_count").alias("total_spans"),
         F.sum("llm_call_count").alias("total_llm_calls"),
         F.sum("tool_call_count").alias("total_tool_calls"),
         F.sum("input_tokens").alias("total_input_tokens"),
         F.sum("output_tokens").alias("total_output_tokens"),
         (F.sum("input_tokens") + F.sum("output_tokens")).alias("total_tokens"),
         F.coalesce(F.sum("cache_read_input_tokens"), F.lit(0)).alias("total_cache_read_tokens"),
         F.coalesce(F.sum("cache_creation_input_tokens"), F.lit(0)).alias("total_cache_creation_tokens"),
         F.sum("error_count").alias("total_errors"),
         F.round(F.avg("duration_sec"), 3).alias("avg_duration_sec"),
         F.round(F.percentile_approx("duration_sec", 0.50), 3).alias("p50_duration_sec"),
         F.round(F.percentile_approx("duration_sec", 0.95), 3).alias("p95_duration_sec"),
         F.round(F.percentile_approx("duration_sec", 0.99), 3).alias("p99_duration_sec"),
     )
     ```
  5. Computes Cache Hit Rate dynamically:
     ```python
     F.when(
         (F.col("total_cache_read_tokens") + F.col("total_cache_creation_tokens")) > 0,
         F.round(
             (F.col("total_cache_read_tokens") / (F.col("total_cache_read_tokens") + F.col("total_cache_creation_tokens"))) * 100,
             1
         )
     ).otherwise(None)
     ```

---

## 4. Token Efficiency Agent: 8 Anomaly Detectors

Located in [`app/services/token_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py), all 8 detectors operate deterministically:

| Detector | Function Name | Trigger Condition & Mathematical Logic | Wasted Tokens Calculation |
|:---|:---|:---|:---|
| **D1: Over-Provisioned Model** | `detect_over_provisioned_models` | Tier-1 model (`mistral-large`) used for a classified simple task (classification, parsing, routing, extraction). Verified via LLM classifier (`mistral-small-latest`) or structural signals (input >> output, no tools used). | `total_tokens - projected_tokens_on_mistral_small` |
| **D2: Redundant / Duplicate Calls** | `detect_redundant_calls` | Identical canonical prompt hash (SHA-256 after stripping volatile keys: timestamps, trace IDs, request IDs) executed $>1$ time within the same execution unit. | $\sum_{i=2}^N \text{tokens}(call_i)$ (all tokens spent on duplicate calls beyond the first) |
| **D3: Runaway Retries** | `detect_runaway_retries` | Temporal workflow activity attempts $>1$ (`wf.activity.attempt > 1`) or repeated failed retry spans on the same activity. | All tokens consumed across attempts prior to the final attempt |
| **D4: Token-Heavy Prompts** | `detect_expensive_prompts` | Prompt token count exceeds the 90th percentile threshold across the workspace for that component. | $\text{prompt\_tokens} - \text{p50\_baseline}$ |
| **D5: Failed Executions** | `detect_failed_execution_waste` | Spans belonging to an execution tree that terminated in an unhandled error or exception (`status == "error"`). | 100% of tokens consumed by the failed subtree |
| **D6: Context Growth Leak** | `detect_context_growth_leak` | Sequential conversational turns where prompt tokens increase by $\ge 75\%$ turn-over-turn, and the final turn is $\ge 2\times$ the initial turn. | Accumulation of prompt tokens exceeding a bounded linear growth limit ($\sum \max(0, P_k - P_{\text{expected}})$) |
| **D7: Tool Amplification** | `detect_tool_amplification` | An `execute_tool` span returns $> 1,500$ uncompressed tokens, which subsequently makes up $\ge 40\%$ (`TOOL_AMPLIFICATION_RATIO_THRESHOLD`) of the downstream LLM input prompt. | Tool return tokens minus a 500-token compressed baseline |
| **D8: Cache Collapse** | `detect_cache_collapse` | A warm cache ($\ge 800$ tokens) is read on turn $N$, but suddenly collapses to 0 read tokens on turn $N+1$ within the same execution path due to prefix mutation. | Cache creation tokens re-billed due to the cache invalidation |

---

## 5. Trace Deep Dive & Execution Tree Reconstruction

- **Module**: [`app/services/token_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py) (`resolve_and_evaluate_token_deep_dive`)
- **Pipeline**:
  1. Accepts `trace_id` (or `gen_ai.workflow.execution_id`).
  2. Resolves all constituent spans via `fetch_spans_raw`.
  3. Reconstructs the recursive hierarchy into `TokenSpanTreeNode`:
     - Resolves parent-child links using `parent_span_id`.
     - Computes timing offsets relative to root start (`offset_ms`).
     - Extracts model names, agent names, input/output tokens, and cached tokens.
  4. Runs all 8 detectors specifically on this execution tree.
  5. Computes overall `efficiency_score_pct = 100 - (wasted_tokens / total_tokens * 100)`.
  6. Calls `_call_mistral_chat()` with a system prompt to synthesize `llm_root_cause`.

---

## 6. The Auto-Fix Bridge: Connecting Token Efficiency to GitOps

### Step 1: Frontend Trigger in `tokens.tsx`
- **Location**: [`frontend/src/routes/tokens.tsx:123-156`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/tokens.tsx#L123-L156)
- **Action**: User clicks `Propose Auto-Fix Patch` on finding $F$.
- **Call**: `POST /api/tokens/traces/{trace_id}/auto-fix` with body:
  ```json
  {
    "trace_id": "...",
    "finding_id": "...",
    "failing_component": "...",
    "anomaly_category": "..."
  }
  ```

### Step 2: Backend Bridge Synthesis in `tokens.py`
- **Location**: [`backend/app/api/v1/routes/tokens.py:158-305`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/tokens.py#L158-L305)
- **Processing**:
  1. Resolves deep-dive data for the trace.
  2. Synthesizes `prerequisites` dictionary:
     - `finding_id`, `finding_type`, `wasted_tokens`, `confidence`
     - `diagnosis` (root cause explanation)
     - `remediation_hint`
     - `patch_proposal` (target file, rationale, suggested snippet)
     - `patch_type` (`CODE_LOGIC_FIX` or `PROMPT_INSTRUCTION_FIX`)
     - `preventative_measures`
  3. Passes prerequisites to `gitops_service.propose_autofix(...)`.
  4. Returns `TokenAutoFixBridgeResponse`:
     ```json
     {
       "status": "SUCCESS",
       "trace_id": "...",
       "failing_component": "...",
       "proposal": { ... },
       "redirect_url": "/evaluations?trace_id=..."
     }
     ```

### Step 3: Client State Transfer via `sessionStorage`
- **Frontend Code** ([`tokens.tsx:139-149`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/tokens.tsx#L139-L149)):
  ```typescript
  sessionStorage.setItem(
    "token_autofix_bridge",
    JSON.stringify({
      trace_id: res.trace_id,
      proposal: res.proposal,
      failing_component: res.failing_component
    })
  );
  navigate({
    to: "/evaluations",
    search: { trace_id: res.trace_id, source: "token_efficiency" }
  });
  ```

---

## 7. Auto-Fix Studio: Lifecycle in `evaluations.tsx`

Located in [`frontend/src/routes/evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx):

```mermaid
sequenceDiagram
    autonumber
    participant User
    participant Studio as evaluations.tsx
    participant Session as sessionStorage
    participant Batch as /api/evaluations/batch
    participant GitOps as /api/gitops/*
    participant Engine as gitops_service / vibe

    Studio->>Session: Read "token_autofix_bridge"
    Session-->>Studio: { trace_id, proposal, failing_component }
    Studio->>Studio: Pre-seed card_0 with bridge proposal
    Studio->>Batch: mutate({ count: 10, target_trace_id })
    Batch-->>Studio: batch_trace_reports & judge remediation cards
    Studio->>User: Display Card 0 (Diff immediately visible)

    User->>Studio: Click "Verify Fix in Sandbox"
    Studio->>GitOps: POST /api/gitops/verify
    GitOps->>Engine: verify_patch_with_vibe (AST, syntax, synthetic tests)
    Engine-->>GitOps: { passed: true, checks: [...], duration_ms }
    GitOps-->>Studio: Verification result
    Studio->>User: Show checkmarks [PASS] on Card 0

    User->>Studio: Click "Apply Fix"
    Studio->>GitOps: POST /api/gitops/apply
    GitOps->>Engine: apply_autofix (commit to dev branch)
    Engine-->>GitOps: { status: "applied", branch: "dev" }
    GitOps-->>Studio: Success

    User->>Studio: Click "Generate GitOps PR"
    Studio->>GitOps: POST /api/gitops/pr
    GitOps->>Engine: create_pr_from_dev_to_main (GitHub REST API)
    Engine-->>GitOps: { pr_url: "https://github.com/...", pr_number: 42 }
    GitOps-->>Studio: PR created
    Studio->>User: Display live link to GitHub Pull Request
```

### Detail of the 3 Auto-Fix Phases:
1. **Phase 1: Propose Fix (`gitops_service.propose_autofix`)**:
   - **Route A (Instruction Recommendation)**: If `target_agent_id` is an `ag_` or `/v2/agents` UUID, fetches agent metadata (`AgentsClient` or legacy `beta.agents.get`), evaluates candidate instructions in-process via `mistralai-agents`, and outputs a verified recommendation without remote mutation.
   - **Route B (Local Code)**: Resolves target file path using AST resolver (`find_file`), reads source from `LOCAL_REPO_PATH`, and invokes Codestral (`codestral_propose_fix`) with local codebase tools (`get_local_codebase_context`, `search_local_codebase`, `read_codebase_file`) to formulate a surgical patch and 3 dynamic Pydantic test cases.
2. **Phase 2.5: Sandbox Verification (`vibe_verification_service.py`)**:
   - Spawns an isolated sandbox workspace.
   - Programmatically runs the **Mistral Vibe CLI agent** (`vibe -p ...`).
   - Validates Python bytecode AST, verifies syntax, executes synthetic test scenarios, and checks for regressions.
3. **Phase 2 / Phase 3: Apply Patch & Publish GitHub PR (`fix_agent_service.py`)**:
   - Authenticates to GitHub via `GITHUB_PAT`.
   - Fetches blob SHA of target file from `dev` branch.
   - Commits updated code directly to `dev` branch via GitHub REST API.
   - Opens Pull Request from `dev` into `main` with markdown summary of root cause diagnosis, verification test evidence, and token savings.

---

## 8. Data Schema Cross-Reference

| Component / Layer | Primary Schema / Type | Key Fields |
|:---|:---|:---|
| **Breakdown Telemetry** | `TokenBreakdownResponse` (BE)<br>`ApiTokenBreakdown` (FE) | `total_tokens_analyzed`, `total_wasted_tokens`, `efficiency_score_pct`, `cache_hit_rate_pct`, `cache_read_tokens`, `cache_creation_tokens`, `avg_tokens_per_turn`, `subagent_token_ratio_pct`, `orchestrator_tokens`, `subagent_tokens`, `tokens_by_model`, `top_workflows_by_waste` |
| **Token Anomaly Finding** | `TokenFinding` (BE)<br>`ApiTokenFinding` (FE) | `finding_id`, `finding_type` (D1–D8), `severity`, `confidence`, `title`, `affected_component`, `affected_spans`, `affected_traces`, `wasted_tokens`, `evidence`, `remediation_hint`, `auto_fixable` |
| **Deep Dive Tree** | `TraceTokenDeepDiveResponse` (BE)<br>`ApiTraceTokenDeepDive` (FE) | `trace_id`, `total_spans`, `total_tokens`, `wasted_tokens`, `efficiency_score_pct`, `findings` (list of `TokenFinding`), `tree` (recursive `TokenSpanTreeNode`), `llm_root_cause` |
| **Bulk Workflow Diagnosis** | `WorkflowHolisticDiagnosisResponse` (BE)<br>`ApiWorkflowHolisticDiagnosis` (FE) | `trace_id`, `workflow_name`, `status`, `total_spans`, `total_wasted_tokens`, `efficiency_score_pct`, `issue_count`, `executive_summary`, `path_narrative`, `pinpointed_issues` (list of `PinpointedIssueDetail`), `unified_verbal_fix`, `markdown_report` |
| **Auto-Fix Bridge** | `TokenAutoFixBridgeResponse` (BE)<br>`ApiTokenAutoFixBridgeResponse` (FE) | `status`, `trace_id`, `failing_component`, `proposal` (full Codestral proposal with `code_fix`, `diff`, `pr_title`), `redirect_url` |
| **Studio Remediation Card** | `ApiRemediationCard` (FE) | `trace_id`, `failing_component`, `anomaly_category`, `diagnosis` (`root_cause`, `summary`), `patch_proposal` (`proposed_snippet`, `original_snippet`), `patch_type`, `preventative_measures`, `target_agent_id` |
