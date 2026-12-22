# Token Efficiency & Auto-Fix Architecture

This document details the exact end-to-end architecture, data flows, telemetry pipelines, page relationships, and UI/UX paradigms for the **Token-Behavior Analyzer** and **Auto-Fix Studio**, verified directly against the active codebase.

---

## 1. Page Relationships & Bridge Architecture ([`tokens.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/tokens.tsx) ↔ [`evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx))

The **Token Efficiency Analyzer** (`/tokens`) and **Auto-Fix Studio / Evaluations** (`/evaluations`) are tightly connected components of the self-healing workflow.

### A. How Single Fixes Are Bridge-Connected (Current Live Implementation)
When a user investigates a token defect or performance anomaly on `/tokens`, they can trigger a resolution using the single-fix workflow:

1. **Trigger on Token Page (`tokens.tsx`)**:
   - User clicks **"Propose Auto-Fix Patch"** on an individual `TokenFinding`.
   - `handleTriggerAutoFix()` sends `POST /api/tokens/traces/{trace_id}/auto-fix` with `finding_id`, `failing_component`, and `anomaly_category`.
2. **Backend Synthesis (`tokens.py` → `gitops_service.py`)**:
   - Backend runs synthesis via `CodestralCodebaseAgent` or `MistralRemediationAgent` and returns a structured `proposal`.
3. **Seamless Handoff via `sessionStorage`**:
   - Upon API success, `tokens.tsx` writes the response payload into browser memory under the key `"token_autofix_bridge"`:
     ```json
     {
       "trace_id": "...",
       "proposal": { ... },
       "failing_component": "..."
     }
     ```
   - It immediately redirects to `/evaluations?trace_id={trace_id}&source=token_efficiency`.
4. **Auto-Fix Studio Pre-Seeding (`evaluations.tsx`)**:
   - `useEffect` on `/evaluations` intercepts `sessionStorage["token_autofix_bridge"]`.
   - If the `trace_id` matches, it pre-seeds `gitopsCardStates["card_0"]` with the Codestral proposal.
   - The user immediately sees the syntax-highlighted code diff, root-cause diagnosis, and Pydantic test input scenarios without re-running synthesis.

---

## 2. Envisioning & Applying Multiple Fixes at Once (Bulk Workflow Remediation)

While single-fix bridging resolves isolated anomalies, a single multi-agent workflow trace can contain **multiple token defects across different steps** (e.g., Cache Collapse on Step 1, Redundant Prompting on Step 3, Over-provisioned Tier on Step 5). 

We have implemented `GET /api/tokens/traces/{trace_id}/bulk-diagnosis` and are envisioning/applying bulk remediation through two structured paradigms:

### A. Paradigm 1: Multi-Card Studio Bridge (Sequential Batch Lifecycle)
- **Concept**: Scale the existing `sessionStorage` bridge from a single object to an array of findings/proposals.
- **Data Flow**:
  1. User clicks **"Diagnose & Fix All Issues"** on `/tokens`.
  2. Backend synthesizes patches for all detected issues on the trace simultaneously.
  3. `tokens.tsx` sets `"token_autofix_bridge"` with an array of proposals:
     ```json
     [
       { "finding_id": "F1", "failing_component": "fetch_claims", "proposal": { ... } },
       { "finding_id": "F2", "failing_component": "format_response", "proposal": { ... } }
     ]
     ```
  4. User is redirected to `/evaluations?trace_id={trace_id}&mode=bulk`.
  5. `evaluations.tsx` dynamically renders multi-card items (`card_0`, `card_1`, `card_2`), allowing the user to inspect, sandbox verify, and apply PRs for each component step by step.

### B. Paradigm 2: In-Place Holistic Workflow Blueprint (Inline Panel Execution)
- **Concept**: Keep the user entirely inside the Observability Analyzer without page redirects.
- **Data Flow**:
  1. User clicks **"Diagnose All"** directly inside the Token Inspector side panel.
  2. Instead of a detached full-screen modal, the panel replaces the single findings list with an **In-Place Holistic Remediation Roadmap**.
  3. Displays an executive path narrative, total estimated token/cost savings, and a unified action button to batch-apply all verified fixes directly.

---

## 3. Data Sources & Telemetry Pipeline

### A. Raw Telemetry Generation (Mistral SDK & OpenTelemetry)
Token observability begins with the Mistral SDK (`mistralai.extra.observability`) executing LLM workflows. The SDK emits OpenTelemetry spans containing token utilization and caching metrics in standard span attributes:
- `gen_ai.usage.input_tokens` / `output_tokens`
- Prompt caching metrics: `gen_ai.usage.cache_read_input_tokens`, `gen_ai.usage.cache_creation_input_tokens`
- Workflow & Agent metadata: `gen_ai.workflow.execution_id`, `gen_ai.workflow.name`, `agent_name`, `mistral.agent.id`, `gen_ai.agent.id`

### B. PySpark Aggregation Pipeline ([`spark/pipeline.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/pipeline.py))
Spans are ingested and mapped using PySpark:
- `map_spans()` parses the raw OTel attributes into structured dictionaries.
- Token data is aggregated at the trace level (`df.agg`), summing total input, output, and caching tokens across all execution units.
- **Cache Hit Rate Calculation**: The pipeline natively computes `cache_hit_rate_pct` as a percentage when cache creation/read tokens are present (`> 0`), and returns `None` when prompt lengths fall below Mistral caching prefix thresholds (1,024 tokens).

### C. In-Memory Store ([`spans_cache.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/spans_cache.py))
The aggregated traces and mapped waterfall spans are cached in-memory via `get_sampled_spans()`. The token engine queries this cache for all diagnostic windows.

---

## 4. Token Efficiency Detectors ([`token_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py))

The Token Efficiency Agent analyzes spans to detect deterministic token waste. It operates via 8 behavioral detectors.

### The Detectors & Functions
- **D1: Over-Provisioned Model Tier (`_detect_overprovisioned_tier`)**: Identifies classification/routing tasks using frontier models (`mistral-large-latest`) and flags optimization potential to lower-tier models (`mistral-small-latest`).
- **D2: Redundant / Duplicate Calls (`_detect_redundant_calls`)**: Hashes prompt payloads (`hashlib.sha256`) ignoring timestamps to catch duplicate prompt execution within the same workflow context.
- **D3: Runaway Retries (`_detect_runaway_retries`)**: Flags temporal activity retry loops (`workflow.activity.attempt > 1`) where a workflow recursively failed and retried, consuming identical tokens.
- **D4: Token-Heavy Prompts (`_detect_token_heavy_prompts`)**: Flags context inputs exceeding 8,000 input tokens.
- **D5: Failed Executions (`_detect_failed_execution_waste`)**: Calculates total tokens consumed on workflow executions that terminated with error status.
- **D6: Context Growth Leak (`_detect_context_growth_leak`)**: Scans sequential conversational steps for monotonic prompt accumulation (>75% step increases) violating bounded context paradigms.
- **D7: Tool Call Amplification (`_detect_tool_amplification`)**: Identifies tool payloads returning >1,500 uncompressed tokens that dominate >40% of subsequent LLM prompts.
- **D8: Cache Collapse (`_detect_cache_collapse`)**: Detects mid-execution drops where initial warm prompt caches collapse to 0 tokens in subsequent steps due to dynamic prefix mutation or non-deterministic context insertion.

### Endpoint: `GET /api/tokens/findings`
`run_all_token_detectors()` executes all 8 detectors across the span cache, calculates exact `wasted_tokens`, estimates cost savings, and returns ranked `TokenFinding` objects.

---

## 5. Workspace Evaluation Judges & System Models

The workspace uses **8 Workspace Judges** (registered in Mistral Observability / Multi-Provider Storage) to evaluate conversation quality, safety, and operational execution:

1. **System Prompt Compliance Judge** (`mistral-medium-latest` / `mistral-large-latest`): Validates adherence to system prompt guardrails.
2. **Context Loss / Handoff Judge**: Evaluates state preservation across multi-agent handoffs.
3. **Tool Arguments Schema Judge**: Verifies structural JSON parameter accuracy against registered tool definitions.
4. **Tool Selection Quality Judge**: Evaluates whether the chosen tool was appropriate for the user objective.
5. **Goal Completeness Judge**: Checks if the overall workflow goal was fully achieved.
6. **Hallucination & Grounding Judge**: Verifies factual alignment against tool output data.
7. **Latency & SLA Compliance Judge**: Evaluates execution timing against SLA limits.
8. **Safety & Moderation Judge**: Evaluates output content safety and PII protection.

---

## 6. The Auto-Fix Engine & Synthesis Routing ([`gitops_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/gitops_service.py) & [`codestral_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/codestral_service.py))

When an issue or token waste finding is identified, the user can trigger auto-fix synthesis. The system routes the request based on the component type:

### Dual-Track Proposal Routing (`gitops_service.propose_autofix`)

#### Track A: Platform Cloud Agent Fix (`_propose_agent_fix`)
Triggered when `target_agent_id` starts with `ag_`.
- **Engine**: **`MistralRemediationAgent`** running on `mistral-medium-latest` (registered via `client.agents.complete` using `REMEDIATION_AGENT_ID`).
- **System Instructions**:
  > *"You are the Mistral Observability Remediation Agent - an elite diagnostic AI specializing in multi-agent workflows, OpenTelemetry trace analysis, and autonomous remediation.*
  > *Your mission: Analyze telemetry traces, evaluation scorecards, tool call histories, and agent execution paths to pinpoint the exact failure mechanism and formulate an authoritative, high-confidence remediation strategy."*
- **Payload Returned**: Returns a JSON recommendation structure (containing `root_cause`, `patch_type`, `target_agent_id`, `target_agent_name`, `recommended_fix` with `summary`, `field_to_modify`, `original_snippet`, `proposed_snippet`, `rationale`, and `preventative_measures`).
- **Execution**: Applied directly via `client.beta.agents.update(agent_id, ...)` without local repository edits or PRs.

#### Track B: Local Codebase Python Fix (`propose_fix`)
Triggered when target is a local Python activity or workflow module.
- **Engine**: **`CodestralCodebaseAgent`** running on `mistral-medium-latest` / `codestral-latest`.
- **Tools Used**: `get_local_codebase_context`, `search_local_codebase`, `read_codebase_file`, `list_codebase_files`.
- **System Instructions**:
  > *"You are the Mistral Codestral Codebase Remediation Agent. You are equipped with tools to inspect the local codebase directly... Investigate target files, analyze return types, diagnose root cause, synthesize 3 dynamic test scenarios (Trace Failure, Normal Happy Path, Boundary Edge Case)."*
- **Payload Returned**: Returns a structured JSON proposal featuring:
  - `root_cause`: Detailed explanation of the failure.
  - `patch_type`: Fix classification (`CODE_LOGIC_FIX`, `PROMPT_INSTRUCTION_FIX`, etc.).
  - `remediation_recommendation`: Human-readable summary of the fix.
  - `code_fix`: `{ "before": "...", "after": "...", "description": "..." }`.
  - `synthetic_test_inputs`: 3 Pydantic-compliant input test sets mapped under the failing component key.
  - `pr_title` & `pr_summary`: Pre-formatted GitHub pull request details.

---

## 7. Auto-Fix Studio & GitOps Lifecycle ([`evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/pages/evaluations.tsx))

The Auto-Fix Studio manages the **3-Phase GitOps Lifecycle**:

1. **Phase 1 — Proposal Review**:
   - `evaluations.tsx` checks `sessionStorage("token_autofix_bridge")` or loads trace evaluation cards.
   - For Track A (Agent Fixes), it renders the `recommended_fix` summary and target field modification.
   - For Track B (Local Code Fixes), it presents the syntax-highlighted `code_fix` diff and Pydantic test input scenarios.
2. **Phase 2 — Sandbox Verification (`POST /api/gitops/verify_fix`)**:
   - For code fixes, the backend compiles the patch in a sandboxed process against AST metadata to verify syntactic correctness before committing.
3. **Phase 3 — Apply & PR Publishing (`POST /api/gitops/apply_fix` & `POST /api/gitops/pr`)**:
   - Track A executes direct cloud agent updates via `client.beta.agents.update`.
   - Track B creates a Git branch (`fix/...`), writes changes to the repo, and opens a GitHub Pull Request using the GitHub PAT / API integration.
