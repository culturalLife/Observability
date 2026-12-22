# Token-Behavior Analyzer: System Verification & Testing Guide

This document provides the definitive verification procedures, test commands, synthetic scenario injections, and calibration protocols to confirm that the **Token-Behavior Analyzer** and all 8 detectors are working as intended.

---

## 1. Quick Automated Test Commands

Run these automated verification commands in the backend and frontend directories:

### A. Backend Unit & Regression Suite (All 8 Detectors + Accounting)
```bash
# In: observability-auto-fix/backend
uv run pytest tests/test_token_agent_service.py -v
```
**Expected Outcome**:
```text
tests\test_token_agent_service.py ............. [100%]
13 passed in ~3.9s
```
**Coverage Verified**:
- `test_d1_structural_signals_over_provisioned` (Model tier evaluation)
- `test_d1_does_not_flag_complex_reasoning_task` (False positive prevention)
- `test_d2_redundant_calls_token_accounting` (Exact canonical hash deduplication)
- `test_d3_runaway_retries_token_accounting` (Retry waste vs attempt 1 baseline)
- `test_d5_failed_executions_token_accounting` (Terminal error token waste)
- `test_d6_context_growth_leak` (Monotonic multi-turn prompt accumulation)
- `test_d7_tool_amplification` (Tool return payloads dominating prompt $\ge 40\%$)
- `test_d8_cache_collapse` (Warm prefix cache invalidation mid-trace)
- `test_breakdown_pure_tokens` (Zero-cost pure token guarantees)
- `test_breakdown_with_caching_and_subagents` (Cache Hit Rate + Subagent attribution)
- `test_breakdown_no_cache_present` (Graceful "No cache present" when cache tokens = 0)
- `test_autofix_bridge_payload_structure` (Auto-Fix Studio bridge contract)

### B. Frontend TypeScript Typecheck
```bash
# In: observability-auto-fix/Frontend
npx tsc --noEmit
```
**Expected Outcome**: Exits with code `0` and zero errors.

---

## 2. Live API Endpoint Health & Contract Verification

Run this script to verify that the running backend serves all token behavior metrics and detector types:

```python
"""
scratch/verify_token_api.py (in observability-auto-fix/scratch)
Automated health check verifying the live running backend API for Token-Behavior Analyzer.
Run with: uv run python scratch/verify_token_api.py (from observability-auto-fix)
"""
import urllib.request
import json
import sys

# Ensure UTF-8 console output on Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

BASE_URL = "http://127.0.0.1:8000"

def test_breakdown_endpoint():
    print("\n[1] Testing GET /api/tokens/breakdown?window=all ...")
    url = f"{BASE_URL}/api/tokens/breakdown?window=all"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=60) as res:
        assert res.status == 200, f"Expected 200, got {res.status}"
        data = json.loads(res.read())
        
        # Verify required new fields
        expected_keys = [
            "cache_hit_rate_pct",
            "cache_read_tokens",
            "cache_creation_tokens",
            "avg_tokens_per_turn",
            "subagent_token_ratio_pct",
            "orchestrator_tokens",
            "subagent_tokens",
        ]
        for key in expected_keys:
            assert key in data, f"Missing key in breakdown: {key}"
        
        print(f"  [OK] Total Tokens: {data.get('total_tokens_analyzed'):,}")
        print(f"  [OK] Useful Tokens: {data.get('total_tokens_analyzed', 0) - data.get('total_wasted_tokens', 0):,}")
        print(f"  [OK] Avoidable Waste: {data.get('total_wasted_tokens'):,}")
        print(f"  [OK] Efficiency Score: {data.get('efficiency_score_pct')}%")
        print(f"  [OK] Cache Hit Rate: {data.get('cache_hit_rate_pct')}% (cached tokens: {data.get('cache_read_tokens')})")
        print(f"  [OK] Avg Tokens / Turn: {data.get('avg_tokens_per_turn')}")
        print(f"  [OK] Subagents: {data.get('subagent_tokens')} tokens ({data.get('subagent_token_ratio_pct')}%)")
        print("  [PASS] Breakdown API Contract VALID.")

def test_findings_endpoint():
    print("\n[2] Testing GET /api/tokens/findings ...")
    url = f"{BASE_URL}/api/tokens/findings?window=all"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=60) as res:
        assert res.status == 200, f"Expected 200, got {res.status}"
        data = json.loads(res.read())
        findings = data.get("findings", [])
        print(f"  [OK] Total Findings Returned: {len(findings)}")
        
        valid_types = {
            "RUNAWAY_RETRIES",
            "FAILED_EXECUTIONS",
            "EXPENSIVE_PROMPT",
            "REDUNDANT_CALLS",
            "OVER_PROVISIONED_MODEL",
            "CONTEXT_GROWTH_LEAK",
            "TOOL_CALL_AMPLIFICATION",
            "CACHE_COLLAPSE",
        }
        for f in findings:
            assert f["finding_type"] in valid_types, f"Unknown finding type: {f['finding_type']}"
            assert "wasted_tokens" in f
            assert "evidence" in f
        print("  [PASS] Findings API Contract VALID.")

if __name__ == "__main__":
    try:
        test_breakdown_endpoint()
        test_findings_endpoint()
        print("\n===> ALL LIVE API VERIFICATION TESTS PASSED SUCCESSFULLY! <===")
    except Exception as exc:
        print(f"\n[FAIL] Live API test failed: {exc}", file=sys.stderr)
        sys.exit(1)
```

**Live Execution Output from Active Telemetry Window**:
```text
[1] Testing GET /api/tokens/breakdown?window=all ...
  [OK] Total Tokens: 32,133
  [OK] Useful Tokens: 29,889
  [OK] Avoidable Waste: 2,244
  [OK] Efficiency Score: 93.0%
  [OK] Cache Hit Rate: None% (cached tokens: 0)
  [OK] Avg Tokens / Turn: 479.6
  [OK] Subagents: 18564 tokens (57.8%)
  [PASS] Breakdown API Contract VALID.

[2] Testing GET /api/tokens/findings ...
  [OK] Total Findings Returned: 2
  [PASS] Findings API Contract VALID.

===> ALL LIVE API VERIFICATION TESTS PASSED SUCCESSFULLY! <===
```

---

## 3. Synthetic Anomaly Injections (Detector Test Matrix)

Use these synthetic span payloads to trigger and test each individual detector in isolation:

| Detector | Trigger Scenario | Expected Finding |
|:---|:---|:---|
| **D1: Over-Provisioned Model** | Single-turn span, no tools, `mistral-large-latest`, input=3,500, output=15, name contains `"classify"` | `finding_type="OVER_PROVISIONED_MODEL"`, `subtype="OBSERVATION"`, suggests `mistral-small-latest` |
| **D2: Redundant Calls** | 2 spans in same execution with identical normalized messages & hyperparameters | `finding_type="REDUNDANT_CALLS"`, flags duplicate call waste |
| **D3: Runaway Retries** | Spans with `attempt=1` (2,000 tok) and `attempt=2,3` (4,000 tok) | `finding_type="RUNAWAY_RETRIES"`, waste = 4,000 tokens (only retries count as waste) |
| **D4: Token-Heavy Prompts** | Cohort of 10 spans with $p90 > 4,000$ or $p90 > 2.5\times p50$ | `finding_type="EXPENSIVE_PROMPT"`, tail bloat reported |
| **D5: Failed Executions** | Workflow spans terminating with status `"Error"` or `status="FAILED"` | `finding_type="FAILED_EXECUTIONS"`, all tokens in failed run counted as waste |
| **D6: Context Growth Leak** | 4 turns with inputs `[1000, 2500, 4000, 5500]` | `finding_type="CONTEXT_GROWTH_LEAK"`, waste calculated against sliding baseline |
| **D7: Tool Amplification** | Tool span returning 3,000 tokens followed by LLM chat with 4,000 input tokens ($75\% \ge 40\%$) | `finding_type="TOOL_CALL_AMPLIFICATION"`, waste = 2,600 tokens ($3000 - 400$) |
| **D8: Cache Collapse** | Turn 1 has `cache_read=1800`, Turn 2 drops to `cache_read=0` while `input=2200` | `finding_type="CACHE_COLLAPSE"`, waste = 1,800 tokens |

---

## 4. PySpark Distributed Pipeline Verification

To verify that PySpark correctly computes the cache aggregation on large batch trace data:

1. **Schema Check**: Confirm `cache_read_input_tokens` and `cache_creation_input_tokens` are included in `MISTRAL_TRACE_SCHEMA` ([`schema.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/schema.py)).
2. **Aggregation Logic**: In [`pipeline.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/integrations/spark/pipeline.py):
   ```python
   F.coalesce(F.sum("cache_read_input_tokens"), F.lit(0)).alias("total_cache_read_tokens"),
   F.coalesce(F.sum("cache_creation_input_tokens"), F.lit(0)).alias("total_cache_creation_tokens"),
   ```
3. **Execution Test**:
   Run `get_overview(hours=24, force_refresh=True)` in a scratch script. Confirm `kpi_row["cache_hit_rate_pct"]` returns a valid float when cache tokens exist, or `None` when cache tokens are absent.

---

## 5. Frontend UI Verification Checklist

Open the dashboard in the browser: `http://localhost:5173/tokens` (or active frontend port) and verify the following visual components:

- [ ] **KPI Card 1: Tokens Analyzed**:
  - Displays total tokens analyzed.
  - Subtext shows total spans count and `~X/turn` average tokens per turn.
- [ ] **KPI Card 2: Avoidable Waste**:
  - Displays wasted tokens in rose color and overall waste percentage across executions.
- [ ] **KPI Card 3: Efficiency Score**:
  - Displays useful work percentage with cyan progress bar.
- [ ] **KPI Card 4: Cache Hit Rate**:
  - If cache tokens exist: displays percentage in emerald with a progress bar and cached/written count.
  - If 0 cache tokens in window: cleanly displays `"No cache present"` with a subtle neutral badge.
- [ ] **KPI Card 5: Active Anomalies**:
  - Displays total findings with Critical, High, Medium breakdown dots.
- [ ] **Token Allocation Panel**:
  - Displays green (useful) vs. red (waste) allocation bar.
  - Displays **Orchestrator** vs. **Subagents** breakdown when subagent spans exist in the window.
- [ ] **Anomaly Filter Buttons**:
  - Confirm all 8 detector filters are present and clickable:
    - `All`
    - `Retries (D3)`
    - `Failures (D5)`
    - `Bloat (D4)`
    - `Duplicates (D2)`
    - `Model Tier (D1)`
    - `Growth (D6)`
    - `Tool Amp (D7)`
    - `Cache Collapse (D8)`
- [ ] **Auto-Fix Studio Bridge**:
  - Click **"Propose Auto-Fix"** on any finding card.
  - Verify that the application navigates to `/evaluations` with the trace pre-selected and the patch proposal ready for review.

---

## 6. Detector Threshold Calibration Protocol

### Calibrating D7: `TOOL_AMPLIFICATION_RATIO_THRESHOLD`
- **Location**: [`token_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py) (line ~1210).
- **Default Starting Value**: `0.40` (40%).
- **Calibration Trigger**:
  1. Inspect the `/tokens` findings list after the first production run.
  2. If benign tool calls (such as search snippets or small JSON responses) trigger findings: **increase threshold to `0.60` (60%)**.
  3. If uncompressed database table dumps or large payload tools are not being caught: **lower threshold to `0.25` (25%)**.
