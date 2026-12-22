# Token Efficiency Engine — Knowledge Reference

> **Location:** `backend/app/services/token_agent_service.py`  
> **Schema:** `backend/app/schemas/tokens.py`  
> **API Routes:** `backend/app/api/v1/routes/tokens.py`  
> **Pricing Catalog:** `backend/app/catalog/pricing.py` + `backend/data/pricing_catalog.json`  
> **Span Cache:** `backend/app/services/spans_cache.py`

---

## Overview

The Token Efficiency Engine is the **cost-agent** subsystem of the observability platform. It is a **pure-token, zero-USD** anomaly detection pipeline that analyses Mistral AI LLM traces and surfaces wasteful token usage patterns without exposing any monetary cost numbers in its API responses. All measurements are expressed exclusively in token counts; the pricing catalog is used internally only (for model tier classification / downgrade candidate resolution), never surfaced to the frontend.

The engine runs **5 deterministic detectors** over flat span lists fetched from the Mistral Observability API. Results are deduped to avoid double-counting across overlapping span sets, then returned as a ranked `TokenFinding[]` list.

---

## Architecture at a Glance

```
Mistral Observability API
        |
        v
spans_cache.get_sampled_spans()    <- TTL-60s shared in-memory cache
        |                             ThreadPoolExecutor(max_workers=10)
        v
filter_spans_by_window()           <- clips to 24h / 7d / 30d
        |
        v
run_all_token_detectors()
  +- detect_runaway_retries()       D3
  +- detect_failed_executions()     D5
  +- detect_expensive_prompts()     D4
  +- detect_redundant_calls()       D2
  +- detect_over_provisioned_models() D1
        |
        v
deduplicate_token_findings()       <- priority-ranked, span-level overlap dedup
        |
        v
TokenFinding[]  -->  API responses / Auto-Fix Bridge
```

---

## Data Inputs: Span Fields

Each span dict the engine reads from may contain:

| Field | Used By |
|---|---|
| `usage_input_tokens` / `input_tokens` | All detectors |
| `usage_output_tokens` / `output_tokens` | All detectors |
| `usage_cache_read_input_tokens` / `cache_read_tokens` | D4 (cache-miss detection) |
| `usage_cache_creation_input_tokens` / `cache_write_tokens` | D4 |
| `span_attributes.wf.activity.attempt` | D3 (retry detection) |
| `status_code` ("Error" or "Ok") | D3, D5 |
| `span_attributes.gen_ai.workflow.execution_id` | D2, D5 |
| `span_attributes.gen_ai.agent.name` | D1, D3, D4, D2 |
| `span_attributes.gen_ai.activity.name` | D1, D3, D4, D2 |
| `request_model` / `response_model` | D1, breakdown |
| `input_messages` / `span_attributes.gen_ai.input.messages` | D2 (hashing), D4 (role breakdown) |
| `operation_name` ("chat", "execute_tool", etc.) | D1, D2, D4 |
| `start_time` | time-window filtering, time-series |
| `trace_id`, `span_id`, `parent_span_id` | all detectors, tree builder |

Token extraction is centralised in `_extract_span_tokens(s)` -> `(input_tokens, output_tokens, cache_read, cache_write)`.

---

## The 5 Detectors

### D3 — Runaway Retries
**Function:** `detect_runaway_retries(flat_spans)`  
**Finding type:** `RUNAWAY_RETRIES`

#### What it detects
Repeated LLM calls after failures, identified by either:
- Temporal workflow attribute `wf.activity.attempt > 1`
- Any span with `status_code == "Error"` that has a `parent_span_id` (i.e., nested error in a parent span)

#### How it works
1. Groups spans into **cohorts** keyed by `(agent_name, activity_name, error_type)`.
2. For each cohort it sums `input_tokens + output_tokens` across all retry spans -> `wasted_tokens`.
3. Counts `terminal_count` (spans where `status_code == "Error"`).
4. Severity: **CRITICAL** if any terminal error, else **HIGH**.
5. Confidence: **0.95** if `wf.activity.attempt` attribute is present; **0.80** if only inferred from error subtree.

#### Error-type-aware remediation hints
| Error pattern | Hint |
|---|---|
| `validation` / `json` / `schema` | Add structured-output constraints |
| `rate` / `429` | Configure exponential backoff, cap retries |
| `timeout` | Increase schedule-to-close timeout or prune prompt |
| Default | Generic retry loop message with token count |

#### Significance
Retries waste 100% of the tokens in each failed attempt while delivering zero useful output. Even 2-3 retries on a large prompt can multiply token spend by 3x. This is always the highest-priority finding category.

---

### D5 — Wasted Tokens on Failed Executions
**Function:** `detect_failed_executions(flat_spans)`  
**Finding type:** `FAILED_EXECUTIONS`

#### What it detects
Entire workflow executions or traces where at least one span ended in `status_code == "Error"` or `gen_ai.activity.status == "FAILED"`. All tokens in that execution are counted as wasted.

#### How it works
1. Groups spans by `(workflow_name, execution_id)` — `execution_id` falls back to `trace_id`.
2. Marks an execution as **failed** if any span in it has an error status.
3. Sums all `input + output` tokens across the failed execution's spans.
4. Skips executions where the total wasted token count is zero.

#### Severity and confidence
- Severity: always **HIGH**
- Confidence: **0.90**

#### Significance
Unlike D3 (which focuses on individual retry loops), D5 catches macro-level failures: an entire multi-step workflow where context-building, tool calls, and orchestration all consumed tokens but the execution ultimately failed. This highlights infrastructure-level reliability issues (unhandled exceptions, missing validation guards) vs. model-level retry policies.

---

### D4 — Token-Heavy Prompts (Context Bloat & Cache-Miss)
**Function:** `detect_expensive_prompts(flat_spans)`  
**Finding type:** `EXPENSIVE_PROMPT`

#### What it detects
Two related pathologies on the same cohort (agent x activity):
1. **Unbounded prompt growth** — `p95 / p50 ratio >= 2.5` AND `p95 > 2,000` tokens: conversation history is accumulating without compaction.
2. **Context stuffing** — `p50 > 8,000` tokens: even the median call is already very large.
3. **Cache-miss waste** — >= 3 large spans (`input_tokens > 3,000`) with zero `cache_read_tokens`: the shared prefix is not being cached at all.

#### How it works
1. Groups LLM spans by `(agent_name, activity_name)` (minimum 3 spans required).
2. Computes `p50`, `p90`, `p95` of `input_tokens` across the cohort.
3. Checks the three trigger conditions above.
4. On the p95 representative span: parses `input_messages` JSON and computes a **role breakdown** (`system`, `user`, `assistant`) to identify which role is dominant.
5. Calculates **excess tokens** = sum of `(input_tokens - p50)` for all spans above median.
6. Calculates **cache-miss tokens** = `shared_prefix x (count - 1)`, where `shared_prefix` is the minimum input token count across uncached large spans.
7. `wasted_tokens` = `max(excess_tokens, cache_miss_tokens)`.

#### Severity
- **HIGH** if `ratio >= 4.0` OR `p50 > 8,000`
- **MEDIUM** otherwise

#### Role-based remediation
| Dominant role | Hint |
|---|---|
| `system` | Prune unused tool schemas and static instructions |
| `assistant` | Implement message turn compaction / sliding-window history |
| `user` | Implement semantic chunking for large document input |

#### Significance
Large prompts are the single biggest lever for token efficiency in multi-turn agents. The p95/p50 ratio surfaces unbounded context growth. The cache-miss analysis reveals cases where the same large system prompt is being re-sent on every call when Mistral's prompt caching could reduce the effective input cost by up to 90%.

---

### D2 — Redundant / Duplicate Calls
**Function:** `detect_redundant_calls(flat_spans)`  
**Finding type:** `REDUNDANT_CALLS`

#### What it detects
Identical LLM calls made multiple times within the same workflow execution — same normalized prompt payload, same model, same hyperparameters.

#### How it works
1. Filters to LLM spans only (`operation_name == "chat"` or `input_tokens > 0`).
2. Computes `canonical_prompt_hash(span)` per span:
   - Strips **volatile fields** by key name (`request_id`, `trace_id`, `session_id`, `timestamp`, ISO-8601 datetime values -> `"__TIMESTAMP__"`) from `input_messages`.
   - Serializes the normalized messages + `model|temp|top_p|max_tokens` as a stable SHA-256.
3. Groups by `(prompt_hash, execution_id)` — duplicates must occur within the same execution.
4. Calculates `wasted_tokens` = sum of `input + output` for all calls after the first (first call is valid; subsequent calls are 100% redundant).
5. Checks if outputs differ across duplicates (`outputs_differ`):
   - **Confidence: 0.95** if outputs are identical (truly redundant, deterministic model).
   - **Confidence: 0.65** if outputs differ (non-deterministic — caching is still valid but the model was queried unnecessarily).

#### Severity
- **HIGH** if `wasted_tokens > 5,000`
- **MEDIUM** otherwise

#### Key utility: `normalize_messages`
Volatile field stripping ensures that trivially different messages (different `request_id`, different timestamp) are correctly identified as semantically identical calls. This prevents false negatives caused by ephemeral envelope metadata.

#### Significance
In agentic loops, the same tool-result summarisation or context-grounding call often gets triggered redundantly inside inner loops. This detector surfaces those patterns for caching or memoization. The hash is stable across runs, making it suitable for a response-cache key.

---

### D1 — Over-Provisioned Model Tier
**Function:** `detect_over_provisioned_models(flat_spans, catalog)`  
**Finding type:** `OVER_PROVISIONED_MODEL`  
**Subtype:** `OBSERVATION` (not `FINDING`)

#### What it detects
Cases where a frontier or heavy standard model is used on tasks that structural signals suggest could be handled by a smaller, cheaper model.

> **Important design constraint:** D1 is classified as an `OBSERVATION`, not a `FINDING`. It never attributes `wasted_tokens > 0`. It is a qualitative signal requiring human evaluation, not a confirmed waste measurement.

#### 4 structural signals (>= 2 required to fire)

| Signal | ID | Trigger condition |
|---|---|---|
| **LLM Task Classifier** | `LLM_TASK_CLASSIFIER` | `mistral-small-latest` determines (via LLM API call) that the activity is a simple task (classification, routing, extraction, etc.) |
| **Token Asymmetry** | `TOKEN_ASYMMETRY` | >= 1/3 of spans have `input > 2,000` tokens AND `output < 50` tokens AND no tool spans in trace |
| **Single-turn No-Tools** | `SINGLE_TURN_NO_TOOLS` | >= 1/2 of spans executed as single-turn calls with exactly 1 LLM span and 0 tool spans in trace |
| **Cross-trace Inconsistency** | `CROSS_TRACE_INCONSISTENCY` | Same agent uses a smaller model (economy/standard tier) in other traces in the environment |

#### LLM classifier details
- **Model used:** `mistral-small-latest` (cheapest — just a YES/NO call)
- **Cache:** memoized per `(agent_name, activity_name)` in `_d1_llm_cache` — never re-queried for the same cohort within a process lifetime
- **Fallback:** regex `SIMPLE_TASK_PATTERNS` on `"agent_name activity_name"` string if the LLM call fails
- **Max tokens:** 5 (single word response: `YES` or `NO`)

#### Confidence formula
```
confidence = min(0.65, 0.40 + 0.05 x len(matched_signals))
```
Maximum confidence is capped at **0.65** regardless of how many signals match.

#### Downgrade resolution
The `PricingCatalog` provides `downgrade_candidates[]` per model (e.g., `mistral-large-latest` -> `["mistral-small-latest", "ministral-8b-latest"]`). The first candidate is shown in the finding's evidence and remediation.

#### Significance
Model tier is the highest-leverage architectural decision for token cost. The multi-signal requirement and capped confidence communicate that this is a hypothesis to validate with a benchmarking campaign — not an automated action.

---

## Cross-Detector Deduplication

**Function:** `deduplicate_token_findings(findings)`

After all 5 detectors run, deduplication prevents double-counting of wasted tokens across overlapping span sets.

**Priority order:**
```
RUNAWAY_RETRIES (100) > REDUNDANT_CALLS (90) > FAILED_EXECUTIONS (80) > EXPENSIVE_PROMPT (70) > OVER_PROVISIONED_MODEL (60)
```

**Algorithm:**
1. Sort findings by `(type_priority, confidence)` descending.
2. Maintain a `claimed_spans: Set[str]` of span IDs already attributed to a higher-priority finding.
3. For each subsequent finding: if >50% of its `evidence.span_ids` overlap with `claimed_spans` AND it has `wasted_tokens > 0`, zero out its `wasted_tokens` and append a note to its `remediation_hint`.
4. Add the finding's spans to `claimed_spans` regardless.

This ensures the total across all findings represents unique, non-overlapping token waste.

---

## Pricing Catalog

**File:** `backend/data/pricing_catalog.json`  
**Loader:** `app/catalog/pricing.py`  
**Version:** `2026-08-26.2`

### Model Tiers (as of catalog v2026-08-26.2)

| Model | Tier | Input $/M | Output $/M | Downgrade Candidates |
|---|---|---|---|---|
| `mistral-large-latest` | frontier | $0.50 | $1.50 | small, ministral-8b |
| `mistral-medium-latest` | frontier | $1.50 | $7.50 | large, small |
| `mistral-small-latest` | standard | $0.15 | $0.60 | ministral-8b, 3b |
| `ministral-14b-latest` | standard | $0.20 | $0.20 | ministral-8b, 3b |
| `ministral-8b-latest` | edge | $0.15 | $0.15 | ministral-3b |
| `ministral-3b-latest` | edge | $0.10 | $0.10 | -- |
| `codestral-latest` | specialized | $0.20 | $0.60 | -- |
| `open-mistral-nemo` | standard | $0.15 | $0.15 | -- |

> The catalog is loaded once at startup and cached as a singleton. It supports canonical alias resolution (e.g., `"mistral-large-2411"` -> `"mistral-large-latest"`). Override with `PRICING_CATALOG_PATH` env variable.

---

## Token Breakdown & KPI Computation

**Function:** `compute_token_breakdown(flat_spans, window_str, catalog)`

Computes the dashboard-level KPIs and time series returned by `GET /api/tokens/breakdown`:

| Output field | How computed |
|---|---|
| `total_tokens_analyzed` | Sum of `(input + output)` across all windowed LLM spans |
| `total_wasted_tokens` | `sum(f.wasted_tokens for f in findings)` |
| `efficiency_score_pct` | `(total - wasted) / total x 100` |
| `tokens_per_execution_p50` | Median of per-execution-id token sums |
| `tokens_by_model` | Dict of `resolved_model -> token_count` |
| `tokens_by_agent` | Dict of `agent_name -> token_count` |
| `tokens_by_workflow` | Dict of `workflow_name -> token_count` |
| `token_time_series` | Hourly buckets `(YYYY-MM-DD HH:00)` of input/output/total |
| `top_workflows_by_waste` | Top 10 workflows sorted by `wasted_tokens desc` |
| `findings_summary` | Dict of `finding_type -> count` |

---

## Span Tree Reconstruction

**Function:** `build_token_annotated_tree(flat_spans, catalog, findings)`

Builds a hierarchical `TokenSpanTreeNode` tree from the flat span list:
- Spans sorted by `start_ms` then `start_time` before insertion.
- Parent-child links via `parent_span_id`.
- Each node carries: `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `wasted_tokens` (non-zero only for error spans).
- Finding annotations: `finding_ids[]` and `finding_types[]` mapped from `evidence.span_ids` in each `TokenFinding`.
- `kind` resolved from `operation_name` via `OPERATION_TO_KIND_MAP` (`chat`->`llm`, `execute_tool`->`tool`, `invoke_agent`->`agent`, etc.).

---

## Deep-Dive Execution Analysis

**Function:** `resolve_and_evaluate_token_deep_dive(query_id, catalog)`

Accepts a `trace_id`, `span_id`, or `execution_id` and:
1. Resolves it to a canonical `trace_id` via `_fetch_raw_traces()`.
2. Fetches all spans for the primary trace.
3. If a `gen_ai.workflow.execution_id` is found in the spans, fetches **sibling traces** (other traces sharing the same execution ID) and merges them into a unified span set.
4. Runs all 5 detectors over the unified span set.
5. Builds the annotated span tree.
6. Returns `TraceTokenDeepDiveResponse` with per-execution totals, findings, and tree.

---

## Auto-Fix Bridge

**Endpoint:** `POST /api/tokens/traces/{trace_id}/auto-fix`  
**Schema:** `TokenAutoFixBridgeRequest` -> `TokenAutoFixBridgeResponse`

Bridges a token finding into the GitOps propose-fix pipeline:
1. Runs a deep-dive on the given `trace_id`.
2. Selects the matching `TokenFinding` (by `finding_id`) or picks the highest-waste finding.
3. Synthesises `prerequisites` dict with `finding_id`, `finding_type`, `wasted_tokens`, `diagnosis`, `remediation_hint`, and a code snippet scaffold.
4. Determines `patch_type`: `CODE_LOGIC_FIX` for retry/redundant findings, `PROMPT_INSTRUCTION_FIX` for prompt-related findings.
5. Calls `gitops_svc.propose_autofix()` with the synthesised prerequisites and a synthetic `TokenEfficiencyAgent` judge verdict (`"FAIL"`, score `0.0`).

---

## API Surface

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/tokens/breakdown` | Dashboard KPIs, distributions, time-series |
| `GET` | `/api/tokens/findings` | Ranked `TokenFinding[]` with filters |
| `GET` | `/api/tokens/findings/{finding_id}` | Single finding detail + evidence |
| `GET` | `/api/tokens/traces/{trace_id}/findings` | Deep-dive trace analysis |
| `GET` | `/api/tokens/deep-dive/{trace_id}` | Alias for above |
| `POST` | `/api/tokens/traces/{trace_id}/auto-fix` | Auto-fix bridge |
| `POST` | `/api/tokens/auto-fix` | Body-based auto-fix bridge |

**Query params** for `/findings`:
- `window` — `24h` / `7d` / `30d` (default `7d`)
- `type` — filter by `finding_type`
- `severity` — filter by `CRITICAL` / `HIGH` / `MEDIUM` / `LOW`
- `workflow` — filter by workflow name substring
- `agent` — filter by agent name substring

---

## Finding Schema Summary

| Field | Notes |
|---|---|
| `finding_id` | Deterministic SHA-256 prefix (16 hex chars) — stable across requests |
| `finding_type` | One of the 5 detector IDs |
| `subtype` | `FINDING` (D2/D3/D4/D5) or `OBSERVATION` (D1) |
| `severity` | `CRITICAL` / `HIGH` / `MEDIUM` / `LOW` |
| `confidence` | 0.0–1.0; D1 capped at 0.65 |
| `wasted_tokens` | Measured waste; always 0 for D1 OBSERVATIONs |
| `total_tokens_consumed` | Total tokens on flagged spans; D1 only |
| `token_p50/p90/p95` | D4 only |
| `p95_p50_ratio` | D4 only |
| `token_role_breakdown` | D4 only — per-role approximate token counts |
| `auto_fixable` | `False` for D1, `True` for D2/D3/D4/D5 |

---

## Spans Cache

**File:** `backend/app/services/spans_cache.py`

- **TTL:** 60 seconds (shared across all callers).
- **Concurrency:** `ThreadPoolExecutor(max_workers=10)` fetches spans from multiple traces in parallel.
- **Invalidation:** `invalidate_cache()` force-expires TTL; next call fetches fresh spans.
- All API routes call `get_sampled_spans(limit=N)` — never raw `fetch_spans_raw()` directly.

---

## Key Design Decisions

1. **Zero USD in API responses.** The pricing catalog is used only for model tier and downgrade-candidate resolution. Dollar amounts are never exposed. This avoids stale-price issues and keeps the token agent focused on structural analysis.

2. **Deterministic finding IDs.** `finding_id` is a SHA-256 hash of `"DETECTOR_TYPE|agent|activity|..."`. The same real pattern in the same traces always produces the same ID — enabling stable links, bookmarks, and auto-fix bridge references across requests.

3. **D1 is OBSERVATION, not FINDING.** Model tier decisions carry business, accuracy, and quality risk. The engine deliberately marks them as low-confidence observations requiring human benchmarking, preventing auto-triggering of model downgrades.

4. **Deduplication priority protects against double-counting.** Retry waste and redundant-call waste can overlap on the same spans. The priority-ranked dedup ensures total reported waste is always a conservative, non-inflated number.

5. **LLM-in-the-loop for D1.** Using `mistral-small-latest` as a task-complexity classifier gives semantic signal beyond keyword regex. The result is memoized per `(agent, activity)` so the extra LLM call is only made once per cohort per process lifetime.
