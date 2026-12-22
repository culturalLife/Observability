# Goal

Integrate **Token Efficiency** detectors and **Judge Evaluations** into the Unsupervised Clustering pipeline. This will allow the clustering algorithm to group spans not just by latency or API errors, but by token waste (e.g., "Cache Collapse", "Runaway Retries") and LLM evaluation failures (e.g., "Poor Reasoning", "Hallucination").

## Open Questions

> [!CAUTION]
> **Performance Impact of Judges**
> Running LLM-as-a-Judge on 200 traces dynamically during the clustering pipeline will be extremely slow and could hit API rate limits. How would you like to handle this?
> 1. **Option A (Recommended)**: Only run specific, fast classification judges (e.g., structural validity) on spans that are already flagged as problematic by latency/errors/token-efficiency.
> 2. **Option B**: Fetch historical judge results if they are stored in your database (currently they appear to be evaluated on-demand). 
> 3. **Option C**: Run a lightweight heuristics-based "pseudo-judge" during clustering, and leave full LLM evaluations for the deep-dive page.

## Proposed Changes

### Backend - Injecting Token Efficiency

Token efficiency detectors are fast and deterministic. We can run them locally on the fetched traces before clustering.

#### [MODIFY] `backend/app/services/clustering/cluster_service.py`
- Import `run_all_token_detectors` and `get_pricing_catalog`.
- Inside `_fetch_raw_spans()` or `_run_subprocess()`, pass the collected 200 spans through the token detectors.
- Inject the token efficiency findings (e.g., `CACHE_COLLAPSE`, `TOOL_CALL_AMPLIFICATION`) directly into the `span_attributes` of the offending spans as `gen_ai.token_efficiency.waste_types`.

### Backend - Updating Triage Rules

#### [MODIFY] `backend/app/services/clustering/cluster_worker.py`
- Update `_apply_rules(span, p95_ms)` to inspect the newly injected `gen_ai.token_efficiency.waste_types`.
- Append these waste types (e.g., `token_efficiency:CACHE_COLLAPSE`) to the `problem_types` list so the clustering algorithm treats them as anomalies.
- Update `_build_macro_text` and `_build_micro_text` to include token inefficiency context so UMAP/HDBSCAN group similar inefficiencies together.
- Update `_heuristic_label` to assign human-readable names for token efficiency clusters (e.g., "Token Waste: Context Bloat").

### Backend - Integrating Judges (Pending User Decision)

#### [MODIFY] `backend/app/services/clustering/cluster_worker.py` (Conditional)
- If Option A is chosen, we will inject a lightweight evaluation step right after `_apply_rules` for a sampled subset of spans, appending `judge_failure:[Category]` to `problem_types`.

## Verification Plan

### Automated Tests
- Trigger the clustering pipeline via `GET /api/clusters/status`.
- Assert that token efficiency categories appear in the `triage_report.type_counts` payload.

### Manual Verification
- Go to the Clusters page in the frontend and observe if new macro-clusters labeled with "Token Waste: ..." or "Cache Collapse" appear in the Scatter Plot and Donut charts.
