"""
app/catalog/token_detectors.py
------------------------------
Catalog of the deterministic Token Efficiency detectors (D1–D8).

Describes what each detector looks for and how its findings are remediated.
Presentation (badge colours) is owned by the frontend, keyed by detector `id`.
"""

from __future__ import annotations

from typing import Any, Dict, List

TOKEN_DETECTORS_METADATA: List[Dict[str, Any]] = [
    {
        "id": "RUNAWAY_RETRIES",
        "code": "D3",
        "name": "Runaway Retries",
        "label": "Runaway Retries (D3)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Detects repeated LLM calls on failures across workflow attempts using a baseline-delta spend model.",
        "trigger_condition": "wf.activity.attempt > 1, status_code == 'Error' on nested spans, or RETRY_STORM_BACKOFF.",
        "waste_model": "All tokens burned on attempts >= 2 (attempt 1 considered legitimate baseline spend).",
        "remediation_style": "CODE_LOGIC_FIX (Exponential backoff, circuit breakers, structured schema constraints).",
        "auto_fixable": True,
    },
    {
        "id": "REDUNDANT_CALLS",
        "code": "D2",
        "name": "Duplicate / Redundant Calls",
        "label": "Duplicate Calls (D2)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Detects identical LLM calls within the same execution using canonical prompt hashing.",
        "trigger_condition": "Identical SHA-256 canonical hash across multiple calls after volatile timestamp/ID stripping.",
        "waste_model": "100% of tokens consumed on duplicate calls beyond the first.",
        "remediation_style": "CODE_LOGIC_FIX (In-memory memoization, hoisting call out of iteration loop).",
        "auto_fixable": True,
    },
    {
        "id": "FAILED_EXECUTIONS",
        "code": "D5",
        "name": "Failed Executions",
        "label": "Failed Executions (D5)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Identifies entire multi-step workflow executions that ended in terminal error with burned tokens.",
        "trigger_condition": "status_code == 'Error' or gen_ai.activity.status == 'FAILED' on terminal workflow spans.",
        "waste_model": "All tokens burned across aborted multi-step execution.",
        "remediation_style": "CODE_LOGIC_FIX (Pre-flight validation guards, defensive parameter assertions).",
        "auto_fixable": True,
    },
    {
        "id": "EXPENSIVE_PROMPT",
        "code": "D4",
        "name": "Context Bloat & Cache-Miss",
        "label": "Context Bloat (D4)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Statistical percentile analysis surfacing prompt growth skew, median bloat, and un-cached prefixes.",
        "trigger_condition": "p95/p50 ratio >= 2.5 and p95 > 2k, or p50 > 8k, or >= 3 large spans with 0 cache reads.",
        "waste_model": "Tokens exceeding cohort median or lost prefix caching opportunity.",
        "remediation_style": "PROMPT_INSTRUCTION_FIX (System prompt pruning, sliding conversation window, document chunking).",
        "auto_fixable": True,
    },
    {
        "id": "OVER_PROVISIONED_MODEL",
        "code": "D1",
        "name": "Model Tier Optimization",
        "label": "Model Tier Obs. (D1)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Evaluates tasks on frontier models against structural signals and LLM task judge for intra-family downgrades.",
        "trigger_condition": ">= 2 signals: LLM task complexity classifier, token asymmetry, single-turn no-tools, cross-trace inconsistency.",
        "waste_model": "Qualitative observation (wasted_tokens = 0). Proposes smaller intra-family model candidate.",
        "remediation_style": "MODEL_DOWNGRADE_OBSERVATION (Requires human benchmarking campaign).",
        "auto_fixable": False,
    },
    {
        "id": "CONTEXT_GROWTH_LEAK",
        "code": "D6",
        "name": "Context Growth Leak",
        "label": "Context Growth (D6)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Detects unbounded prompt size inflation in multi-turn executions from naive history concatenation.",
        "trigger_condition": ">= 75% of turn transitions increase in size AND terminal prompt >= 2x initial turn.",
        "waste_model": "Token accumulation exceeding a bounded linear baseline (t0 + 200/turn).",
        "remediation_style": "CODE_LOGIC_FIX (Sliding-window history retention or auto-summarization of prior turns).",
        "auto_fixable": True,
    },
    {
        "id": "TOOL_CALL_AMPLIFICATION",
        "code": "D7",
        "name": "Tool Call Amplification",
        "label": "Tool Amplification (D7)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Detects when uncompressed tool return payloads dominate the downstream LLM prompt.",
        "trigger_condition": "Tool return payload >= 1,500 tokens AND constitutes >= 40% of downstream LLM prompt.",
        "waste_model": "Tool payload bulk exceeding a standard 400-token summary baseline.",
        "remediation_style": "CODE_LOGIC_FIX (Return payload field projections, pagination, or extraction filters).",
        "auto_fixable": True,
    },
    {
        "id": "CACHE_COLLAPSE",
        "code": "D8",
        "name": "Prompt Cache Collapse",
        "label": "Cache Collapse (D8)",
        "category": "token_efficiency",
        "type": "DETERMINISTIC_DETECTOR",
        "description": "Detects when an initial warm prefix cache hit collapses to 0 on subsequent turns due to dynamic prefixing.",
        "trigger_condition": "Warm turn achieves >= 800 cache read tokens, but subsequent turns drop to < 100 cache reads.",
        "waste_model": "Lost cached tokens multiplied by collapsed turn count.",
        "remediation_style": "PROMPT_INSTRUCTION_FIX (Append dynamic variables at message tail rather than before static instructions).",
        "auto_fixable": True,
    },
]
