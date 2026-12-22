# Token Behavior Analyzer & Detectors Journal (2026-09-08)

## 1. Executive Summary

This journal records the enhancement of the Token Efficiency Agent into a full **Token-Behavior Analyzer** (incorporating concepts from granular token accounting, multi-resource tracking, and behavioral anomaly detection).

Key accomplishments:
1. **PySpark Aggregation Enhancement**: Added Spark-level summing of `cache_read_input_tokens` and `cache_creation_input_tokens` with conditional `cache_hit_rate_pct` computation in `compute_overview()`.
2. **3 New Behavioral Detectors Added** (expanding from 5 to 8 detectors):
   - **D6: Context Growth Leak (`CONTEXT_GROWTH_LEAK`)**: Detects monotonic multi-turn conversation context inflation where history is naively concatenated without sliding windows or compaction.
   - **D7: Tool Call Amplification (`TOOL_CALL_AMPLIFICATION`)**: Identifies tool execution spans whose uncompressed return payload dominates the subsequent LLM prompt ($\ge 40\%$). Configured as a calibrated constant with baseline notes.
   - **D8: Cache Collapse (`CACHE_COLLAPSE`)**: Detects mid-execution prompt cache invalidation where a previously warm prefix cache drops to 0 read tokens due to dynamic values prepended before static system prompts.
3. **Advanced Token KPIs & Subagent Attribution**:
   - First-class **Cache Hit Rate KPI** card: Displays real hit % when caching exists, and gracefully renders `"No cache present"` when cache tokens are 0.
   - **Average Tokens / Turn**: Tracks token economy per conversational interaction.
   - **Orchestrator vs. Subagent Attribution**: Breaks down token consumption between orchestrator and delegated subagents.
4. **Verified via Tests**: 13/13 unit tests passing (100% test pass rate), TypeScript compilation 0 errors, OpenAPI schemas and live backend verified.

---

## 2. Technical Investigations & Findings

### A. Mistral Prompt Caching & Observability Telemetry
- **API Surface**: Mistral's OpenTelemetry schema explicitly includes:
  - Trace level: `cache_read_input_tokens`, `cache_creation_input_tokens`
  - Span level: `usage_cache_read_input_tokens`, `usage_cache_creation_input_tokens`
  - Semantic attributes: `gen_ai.usage.cache_read_input_tokens`, `gen_ai.usage.cache_creation_input_tokens`
- **Gotcha / Challenge**: On requests without prompt caching (or prompts below prefix length thresholds), these fields return `0`. Calculating `cache_read / (uncached + cache_read)` would produce `0%`, which misleads users into thinking caching "failed" or missed.
- **Solution**: Evaluated condition: if `total_cache_read + total_cache_creation > 0`, calculate exact percentage; otherwise return `None` (`null`), rendered cleanly in the UI as **`"No cache present"`** with `0 cache tokens in window` badge.

### B. Mistral Studio Agent Handoffs & OpenTelemetry Convention
- **Documentation Reference**: `https://docs.mistral.ai/studio/agents/handoffs`
- **Mistral Studio SDK Pattern**:
  - Handoffs are declared via:
    ```python
    client.beta.agents.update(agent_id=..., handoffs=[agent_id_1, agent_id_2])
    ```
  - Executed via `client.beta.conversations.start(...)` in `server` or `client` mode.
  - Generates stream/event entries with:
    `type: 'agent.handoff'`, `agent_id`, `agent_name`, `object: 'conversation.entry'`.
- **OpenTelemetry / OpenInference Representation**:
  - Main agent invocations generate spans with `operation_name = "invoke_agent"`.
  - Handoff operations and sub-conversations generate child spans with `span_name = "agent.handoff"` or child spans nested beneath `invoke_agent` parents.
- **Solution in Token Agent Engine**:
  Indexed all agent spans (`operation_name in ("invoke_agent", "agent.handoff")`, `span_name in ("invoke_agent", "agent.handoff")`, or `gen_ai.agent.parent_id`). Spans nested beneath an agent span or with `agent.type == "subagent"` are attributed to `subagent_tokens`; top-level spans are attributed to `orchestrator_tokens`.

### C. D7 Calibration Protocol
- **Starting Threshold**: `TOOL_AMPLIFICATION_RATIO_THRESHOLD = 0.40` (40% of downstream LLM prompt input tokens).
- **Calibration Guidance**:
  - If production traces generate excessive tool amplification findings on benign queries: increase threshold to `0.60` (60%).
  - If tools returning redundant SQL/HTML payloads fail to be caught: lower threshold to `0.25` (25%).

---

## 3. Implementation Verification

| Component | Status | Verification Evidence |
|-----------|--------|----------------------|
| PySpark Pipeline (`pipeline.py`) | Pass | Added cache read/creation sums & conditional `cache_hit_rate_pct` |
| Token Schemas (`tokens.py` & `api.ts`) | Pass | Added D6/D7/D8 literal enum & 7 new token KPI fields |
| Token Agent Service (`token_agent_service.py`) | Pass | Implemented D6, D7, D8, caching & subagent ratios |
| Pytest Suite (`test_token_agent_service.py`) | Pass | 13/13 tests passed in 3.87s |
| Frontend Typecheck (`tsc --noEmit`) | Pass | 0 errors |
| OpenAPI Schema | Pass | Verified `/api/tokens/breakdown` & `/api/tokens/findings` live reflection |

---

## 4. Live Server Execution Evidence & Runtime Telemetry

### A. Live Uvicorn & Telemetry Execution Logs
During live system testing, the FastAPI backend loaded real telemetry traces and served the updated token breakdown:
```text
2026-09-08 14:29:24 | INFO | mistral_obs.mistral.observability | [app.integrations.mistral.observability.fetch_traces_raw] Pagination complete: 58 traces fetched across 2 page(s).
2026-09-08 14:29:28 | INFO | mistral_obs.request | GET /api/tokens/breakdown -> 200 (6258.4ms)
INFO: 127.0.0.1:56101 - "GET /api/tokens/breakdown?window=all HTTP/1.1" 200 OK
2026-09-08 14:29:57 | INFO | mistral_obs.request | GET /openapi.json -> 200 (230.5ms)
INFO: 127.0.0.1:56145 - "GET /openapi.json HTTP/1.1" 200 OK
```

### B. Live Vite HMR & Frontend Hot Reload
The React frontend hot-reloaded the updated route without build errors:
```text
2:28:12 PM [vite] (ssr) page reload src/routes/tokens.tsx
```

### C. Live Endpoint Contract Validation
The live OpenAPI response at `http://127.0.0.1:8000/openapi.json` confirmed:
1. `TokenBreakdownResponse` fields:
   `['window', 'total_tokens_analyzed', 'total_wasted_tokens', 'efficiency_score_pct', 'tokens_per_execution_p50', 'total_spans_analyzed', 'llm_spans_count', 'tokens_by_model', 'tokens_by_agent', 'tokens_by_workflow', 'top_workflows_by_waste', 'token_time_series', 'findings_summary', 'sampling_notice', 'cache_hit_rate_pct', 'cache_read_tokens', 'cache_creation_tokens', 'avg_tokens_per_turn', 'subagent_token_ratio_pct', 'orchestrator_tokens', 'subagent_tokens']`
2. `TokenFinding` `finding_type` enum values:
   `['RUNAWAY_RETRIES', 'FAILED_EXECUTIONS', 'EXPENSIVE_PROMPT', 'REDUNDANT_CALLS', 'OVER_PROVISIONED_MODEL', 'CONTEXT_GROWTH_LEAK', 'TOOL_CALL_AMPLIFICATION', 'CACHE_COLLAPSE']`

### D. Companion Verification Guide
For step-by-step procedures to test each detector, synthetic scenario injections, and calibration instructions, see [`token_behavior_verification_test_guide.md`](docs/backend/cost-agent/token_behavior_verification_test_guide.md).

