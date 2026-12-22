# Token Efficiency, Anomaly Detectors & Mistral Prompt Caching Deep Dive

> **Scope:** `observability-auto-fix` Engine Architecture  
> **Source Service:** [`backend/app/services/token_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py)  
> **Telemetry Integration:** [`backend/app/integrations/mistral/observability.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/mistral/observability.py)  
> **Spark Pipeline:** [`backend/app/integrations/spark/pipeline.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/pipeline.py)  
> **Frontend Dashboard:** [`frontend/src/routes/tokens.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/tokens.tsx)  

---

## 1. Executive Summary & Zero-USD Philosophy

The **Token Efficiency Engine** is a deterministic anomaly detection subsystem designed specifically for agentic workflows powered by Mistral AI models. Unlike legacy APM tools that report token usage in fluctuating monetary costs (USD), this engine enforces a **strict Zero-USD philosophy**:

1. **Pure Token Accounting**: All telemetry, waste metrics, baseline budgets, and thresholds are computed exclusively in token counts.
2. **Deterministic & Invariant**: Eliminates inaccuracies caused by regional pricing differences, currency conversions, enterprise volume discounts, or catalog updates.
3. **Internal Catalog Role**: The [`pricing_catalog.json`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/data/pricing_catalog.json) is used strictly for model tier resolution, sibling downgrade resolution, and intra-family model candidate identification; it is never exposed to the frontend API.

---

## 2. Core Token Metrics & KPI Mathematical Models

All calculations operate on flat lists of OpenTelemetry spans ingested from the Mistral Observability API, filtered by time window (`24h`, `7d`, `30d`, or `all`).

```
                              ┌────────────────────────────────────────────────────────┐
                              │            Mistral Observability Telemetry             │
                              └───────────────────────────┬────────────────────────────┘
                                                          │
                                                          ▼
                                            _extract_span_tokens(span)
                                                          │
                                     ┌────────────────────┴───────────────────┐
                                     ▼                                        ▼
                         Input Uncached Tokens                      Output / Completion
                                     │                                        │
                                     └────────────────────┬───────────────────┘
                                                          ▼
                                                 Total Tokens Analyzed
                                                          │
                                                          ├──────────────────────────────────┐
                                                          ▼                                  ▼
                                                  Useful Tokens                      Wasted Tokens
                                            (Non-overlapping spend)             (Sum of D2-D8 findings)
                                                          │
                                                          ▼
                                                Efficiency Score (%)
```

### Mathematical Definitions

1. **Total Tokens Analyzed**:
   $$\text{Total Tokens} = \sum_{s \in \text{LLM Spans}} (\text{input\_tokens}_s + \text{output\_tokens}_s)$$

2. **Useful Tokens vs. Wasted Tokens**:
   $$\text{Wasted Tokens} = \sum_{f \in \text{Deduplicated Findings}} f.\text{wasted\_tokens}$$
   $$\text{Useful Tokens} = \max(0, \text{Total Tokens} - \text{Wasted Tokens})$$

3. **Efficiency Score Percentage**:
   $$\text{Efficiency Score (\%)} = \left( \frac{\text{Useful Tokens}}{\max(1, \text{Total Tokens})} \right) \times 100.0$$

4. **Tokens per Execution (p50)**:
   Per-workflow execution aggregation:
   $$\text{Tokens}_{\text{exec\_id}} = \sum_{s \in \text{exec\_id}} (\text{input\_tokens}_s + \text{output\_tokens}_s)$$
   $$\text{Tokens per Execution p50} = \text{median}(\{ \text{Tokens}_{\text{exec\_id}} \})$$

5. **Average Tokens per Turn**:
   $$\text{Avg Tokens / Turn} = \frac{\text{Total Tokens}}{\max(1, \text{LLM Spans Count})}$$

6. **Orchestrator vs. Subagent Attribution**:
   Identifies agent boundaries via `operation_name in ("invoke_agent", "agent.handoff")`, `span_name in ("invoke_agent", "agent.handoff")`, or `gen_ai.agent.parent_id`.
   $$\text{Subagent Token Ratio (\%)} = \left( \frac{\text{Subagent Tokens}}{\text{Orchestrator Tokens} + \text{Subagent Tokens}} \right) \times 100.0$$

---

## 3. The 8 Deterministic Detectors Catalog

The platform implements 8 deterministic detectors registered in [`TOKEN_DETECTORS_METADATA`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/judge_service.py#L319-L432) and executed via [`run_all_token_detectors()`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1543-L1584):

### D1: Model Tier Optimization (`OVER_PROVISIONED_MODEL`)
- **Code**: `D1` | **Subtype**: `OBSERVATION` | **Auto-Fixable**: `False`
- **Location**: [`token_agent_service.py:L951-L1150`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L951-L1150)
- **Goal**: Evaluates whether tasks running on frontier/heavy models can be downgraded to cheaper standard/economy models within the same provider family (e.g., `mistral-large` $\to$ `mistral-small` or `ministral-8b`).
- **Waste Model**: `0 wasted tokens`. Model tiering carries capability risk; it is reported strictly as a qualitative observation requiring human benchmarking.
- **Trigger Logic**: Requires $\ge 2$ structural signals to trigger:
  1. **LLM Task Complexity Judge**: Uses `mistral-small-latest` with a strict intra-family rubric. Suppressed if reasoning/thinking tokens are present or complex MCP tool orchestration is active. Memoized per cohort.
  2. **Token Asymmetry**: $\ge 33\%$ of spans have $\text{input} > 2,000$ tokens, $\text{output} < 50$ tokens, and 0 tool calls.
  3. **Single-Turn No-Tools**: $\ge 50\%$ of cohort spans execute as standalone single-turn calls with 0 tools.
  4. **Cross-Trace Inconsistency**: The agent already uses smaller models in other environment traces.
- **Confidence**: Capped at $\le 0.65$ ($\min(0.65, 0.40 + 0.05 \times |\text{signals}|)$).

### D2: Duplicate / Redundant Calls (`REDUNDANT_CALLS`)
- **Code**: `D2` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L853-L943`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L853-L943)
- **Goal**: Identifies semantically identical LLM calls issued within the same execution loop.
- **Hashing Algorithm**:
  1. Strips volatile keys (`request_id`, `trace_id`, `session_id`, `timestamp`) and regex-matches ISO-8601 strings to `"__TIMESTAMP__"`.
  2. Serializes sorted `normalized_payload + model + temp + top_p + max_tokens` into a SHA-256 hash.
- **Waste Model**:
  $$\text{Wasted Tokens} = \sum_{\text{span } \in \text{duplicates}[1:]} (\text{input\_tokens} + \text{output\_tokens})$$
  First call is legitimate baseline; subsequent identical calls are 100% waste.
- **Confidence**: `0.95` if outputs are identical; `0.65` if non-deterministic outputs differ.

### D3: Runaway Retries (`RUNAWAY_RETRIES`)
- **Code**: `D3` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L397-L540`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L397-L540)
- **Goal**: Catches repeated LLM calls triggered by activity failures or retry storms.
- **Signal Priority**:
  `agent.metadata.attempt` $\to$ `gen_ai.agent.retry_attempt` $\to$ `wf.activity.attempt` $\to$ Span name suffix (`_2`, `_3`) $\to$ `RETRY_STORM_BACKOFF`.
- **Baseline-Delta Spend Model**:
  - `baseline_tokens` = Tokens consumed on attempt 1 (clean single run).
  - `wasted_tokens` = Tokens consumed on attempts $\ge 2$.
- **Severity**: `CRITICAL` if any terminal failure occurs; `HIGH` otherwise.

### D4: Context Bloat & Cache Miss (`EXPENSIVE_PROMPT`)
- **Code**: `D4` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L668-L770`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L668-L770)
- **Goal**: Detects statistical percentile prompt bloat and missing prefix-cache opportunities.
- **Trigger Criteria**:
  - Context Stuffed: $p50 > 8,000$ tokens.
  - Heavy Tail: $p90 > 4,000$ tokens OR $p90 / p50 \ge 2.5$.
  - Extreme Outliers: $p99 > 8,000$ tokens (for cohort $n \ge 10$).
  - Cache Miss Waste: $\ge 3$ spans with $\text{input} > 3,000$ tokens and $0$ cache read tokens.
- **Waste Model**:
  $$\text{Wasted Tokens} = \sum_{\text{span} \in \{\text{input} > p90\}} (\text{input\_tokens}_{\text{span}} - p50)$$
- **Role Decomposition**: Automatically parses `input_messages` on the watermark span into `system`, `user`, and `assistant` character-to-token allocations to tailor remediation.

### D5: Wasted Tokens on Failed Executions (`FAILED_EXECUTIONS`)
- **Code**: `D5` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L595-L660`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L595-L660)
- **Goal**: Surfaces multi-step workflows that aborted in terminal errors (`status_code == "Error"` or `gen_ai.activity.status == "FAILED"`).
- **Waste Model**: 100% of input and output tokens consumed across all spans belonging to the failed execution ID.

### D6: Context Growth Leak (`CONTEXT_GROWTH_LEAK`)
- **Code**: `D6` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L1182-L1274`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1182-L1274)
- **Goal**: Detects monotonic prompt accumulation in multi-turn conversations where dialog history is naively concatenated without pruning or sliding windows.
- **Trigger Condition**:
  - $\ge 75\%$ of sequential turn transitions increase in input size, AND
  - Terminal prompt $t_{\text{last}} \ge 2.0 \cdot t_0$ (or $t_{\text{last}} - t_0 \ge 2,500$ tokens).
- **Waste Model**: Token accumulation exceeding a standard linear baseline ($t_0 + 200 \times \text{turn}$):
  $$\text{Wasted Tokens} = \sum_{i=0}^{N-1} \max(0, \text{input}_i - (t_0 + 200 \cdot i))$$

### D7: Tool Call Amplification (`TOOL_CALL_AMPLIFICATION`)
- **Code**: `D7` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L1284-L1388`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1284-L1388)
- **Goal**: Flags when uncompressed tool return payloads (SQL dumps, raw HTML, large JSON arrays) dominate the subsequent downstream LLM call.
- **Trigger Condition**:
  - Tool return payload $\ge 1,500$ tokens, AND
  - Constitutes $\ge 40\%$ (`TOOL_AMPLIFICATION_RATIO_THRESHOLD = 0.40`) of the downstream LLM prompt input tokens.
- **Waste Model**: Payload tokens exceeding a 400-token filtered summary baseline:
  $$\text{Wasted Tokens} = \max(0, \text{tool\_tokens} - 400)$$

### D8: Prompt Cache Collapse (`CACHE_COLLAPSE`)
- **Code**: `D8` | **Subtype**: `FINDING` | **Auto-Fixable**: `True`
- **Location**: [`token_agent_service.py:L1394-L1488`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1394-L1488)
- **Goal**: Detects mid-execution prompt cache invalidation where an agent initially achieves warm prefix hits, but subsequent turns drop to 0 cache read tokens.
- **Trigger Condition**:
  - Warm turn achieves $\ge 800$ cache read tokens, but
  - Subsequent turn drops to $< 100$ cache reads while total prompt input remains $\ge 800$ tokens.
- **Waste Model**:
  $$\text{Wasted Tokens} = \text{collapsed\_turns\_count} \times \text{warm\_cache\_tokens}$$

---

## 4. Cross-Detector Priority Deduplication Ladder

When multiple detectors flag overlapping spans within the same trace, reporting all of them would inflate total wasted tokens. The engine solves this via a priority ranking ladder in [`deduplicate_token_findings()`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1494-L1532):

```
RUNAWAY_RETRIES (100)
       ▼
REDUNDANT_CALLS (90)
       ▼
FAILED_EXECUTIONS (80)
       ▼
CACHE_COLLAPSE (75)
       ▼
CONTEXT_GROWTH_LEAK (72)
       ▼
TOOL_CALL_AMPLIFICATION (71)
       ▼
EXPENSIVE_PROMPT (70)
       ▼
OVER_PROVISIONED_MODEL (60)
```

### Dedup Algorithm
1. Findings are sorted by `(type_priority, confidence)` descending.
2. A shared set `claimed_spans` tracks span IDs attributed to higher-priority findings.
3. For each subsequent finding:
   - If $> 50\%$ of its `evidence.span_ids` overlap with `claimed_spans` and `wasted_tokens > 0`, its `wasted_tokens` is set to `0`.
   - Its `remediation_hint` is appended with: `"(Token waste attributed to higher-priority retry or duplicate finding)."`.
   - Its spans are added to `claimed_spans` to protect downstream detectors.

---

## 5. Mistral Cloud KV Caching: Mechanics & Management

Detailed in [`mistral_caching_and_cache_collapse.md`](mistral_caching_and_cache_collapse.md):

```
Request 1 (Cold):  [SYSTEM PROMPT (2,000 tok)] + [User Query 1]
                   └───────────┬──────────────┘
                               ▼
                   Full prefill computation -> KV state saved in Mistral GPU memory
                   (usage_cache_creation_input_tokens = 2000, usage_cache_read_input_tokens = 0)

Request 2 (Warm):  [SYSTEM PROMPT (2,000 tok)] + [User Query 1] + [Reply] + [User Query 2]
                   └───────────┬──────────────┘
                               ▼
                   Exact Prefix Match! Prefill skipped for System Prompt.
                   (usage_cache_read_input_tokens = 2000, usage_input_tokens = new_tokens_only)
```

### Key Principles of Mistral Cloud Caching
1. **Prefill Key-Value (KV) Caching**: During prompt processing, attention matrices (Keys and Values) are computed for all tokens. Mistral retains these states in GPU high-bandwidth memory (HBM) using page-based memory managers across requests.
2. **Strict Prefix Matching**: The cache matches **only** consecutive tokens starting from token 0. If token 0 or token 1 differs, the entire subsequent prompt misses the cache.
3. **Prefix Thresholds**: Prompts under $\approx 800\text{--}1,024$ tokens do not qualify for KV cache retention.
4. **Billing Advantage**: Cached tokens (`cache_read`) are charged at approximately **10% of standard input token rates** (a ~90% cost reduction).
5. **Multi-Agent Handoffs**: Subagents have separate conversation contexts. Orchestrator cache states do not transfer to subagent prompts; persistent subagents build their own independent prefix caches.

---

## 6. Cache Collapse: Pathology & Fix

### What Causes Cache Collapse?
The model produces correct answers with zero error codes, but latency increases and token consumption jumps because prompt caching failed silently:

```python
# ANTI-PATTERN: Injecting dynamic values before static prompts
{"role": "system", "content": f"Timestamp: {datetime.now()}\n\n{STATIC_INSTRUCTIONS}"}
# RESULT: Prefix diverts at token 0. KV cache hit = 0 every single turn!

# ANTI-PATTERN: Prepending Session / Request IDs
{"role": "system", "content": f"SessionID: {uuid.uuid4()}\n\n{STATIC_INSTRUCTIONS}"}

# ANTI-PATTERN: Dynamic Tool Dictionary Reordering
# Iterating Python dicts with non-deterministic serialization order changes the prefix token sequence.
```

### Remediation Protocol
Move all dynamic data to the **tail** of the prompt array, preserving the static system instructions and tool schemas as a byte-identical prefix:

```
[1] SYSTEM PROMPT        (Static, identical across all turns)   <- 100% CACHE HIT
[2] TOOL DEFINITIONS     (Static schemas, never reordered)      <- 100% CACHE HIT
[3] Conversation History (Monotonically appended)               <- PARTIAL CACHE HIT
[4] Dynamic Metadata     (Timestamps, Session IDs, Context)     <- UNCACHED (at the end)
[5] Latest User Message  (Always last)                          <- UNCACHED
```

---

## 7. Cache Hit / Miss Rate Computation & Nuances

### Mathematical Formulation
In [`token_agent_service.py:L1719-L1725`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1719-L1725) and PySpark [`pipeline.py:L141-L151`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/pipeline.py#L141-L151):

$$\text{Cache Hit Rate (\%)} = \left( \frac{\text{total\_cache\_read\_tokens}}{\text{total\_input\_uncached} + \text{total\_cache\_read\_tokens}} \right) \times 100.0$$

### The `None` / "No Cache Present" Rule
If caching is inactive or prompt lengths are below thresholds, `total_cache_read + total_cache_creation == 0`.
- **The Problem**: Returning `0%` is misleading because caching was never configured or supported for those calls.
- **The Solution**: When zero cache tokens exist, the backend returns **`null` (`None`)**.
- **Frontend Presentation**: In [`tokens.tsx:L315-L329`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/tokens.tsx#L315-L329):
  - If `cache_hit_rate_pct != null`: Displays green progress badge (e.g. `64.2%`) with `X cached / Y written`.
  - If `null`: Displays neutral muted text: **`"No cache present"`** with `0 cache tokens in window`.

---

## 8. Mistral Observability API Telemetry Integration

Mistral Observability delivers trace and span telemetry via the Mistral Python SDK ([`app.integrations.mistral.observability`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/mistral/observability.py)):

### SDK Calls
- `client.beta.observability.traces.search(page_size=..., from_=..., cursor=...)`
- `client.beta.observability.traces.get_trace_spans(trace_id=...)`

### Field Telemetry Mapping

| OpenTelemetry / Mistral Field | Level | Extracted Property | Purpose |
| :--- | :--- | :--- | :--- |
| `usage_cache_read_input_tokens` | Span | `cache_read_tokens` | KV cache hits on this individual LLM call. |
| `usage_cache_creation_input_tokens` | Span | `cache_write_tokens` | New KV cache blocks written during prefill. |
| `cache_read_input_tokens` | Trace | `total_cache_read_tokens` | Aggregate cache reads across the entire trace tree. |
| `cache_creation_input_tokens` | Trace | `total_cache_creation_tokens` | Aggregate cache writes across the entire trace tree. |
| `gen_ai.usage.cache_read_input_tokens` | Span Attr | Fallback | OpenTelemetry semantic convention attribute. |
| `usage_input_tokens` / `input_tokens` | Span | `input_tokens` | Uncached prompt tokens that required compute. |
| `usage_output_tokens` / `output_tokens` | Span | `output_tokens` | Generated completion tokens. |

### Central Extraction Helper
```python
def _extract_span_tokens(s: Dict[str, Any]) -> Tuple[int, int, int, int]:
    in_tok = s.get("usage_input_tokens") or s.get("input_tokens") or 0
    out_tok = s.get("usage_output_tokens") or s.get("output_tokens") or 0
    cache_r = (
        s.get("usage_cache_read_input_tokens")
        or s.get("cache_read_tokens")
        or s.get("cache_read_input_tokens")
        or 0
    )
    cache_w = (
        s.get("usage_cache_creation_input_tokens")
        or s.get("cache_write_tokens")
        or s.get("cache_creation_input_tokens")
        or 0
    )
    return int(in_tok), int(out_tok), int(cache_r), int(cache_w)
```
