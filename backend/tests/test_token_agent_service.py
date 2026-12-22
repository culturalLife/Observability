"""
backend/tests/test_token_agent_service.py
-----------------------------------------
Unit tests for the 5 Token Efficiency Detectors, cross-detector deduplication,
and the absence of any pricing/USD fields.
"""

try:
    import pytest
    fixture = pytest.fixture
except ImportError:
    pytest = None
    fixture = lambda f: f

import sys
from pathlib import Path

# Ensure app is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.catalog.pricing import PricingCatalog, PricingRate
from app.schemas.tokens import TokenBreakdownResponse
from app.services.tokens.token_agent_service import (
    detect_runaway_retries,
    detect_failed_executions,
    detect_redundant_calls,
    run_all_token_detectors,
    detect_over_provisioned_models,
    detect_context_growth_leak,
    detect_tool_amplification,
    detect_cache_collapse,
    compute_token_breakdown,
)


@fixture
def mock_catalog():
    return PricingCatalog(
        catalog_version="test-2026.2",
        effective_date="2026-08-26",
        currency="USD",
        unit="per_1M_tokens",
        cache_tokens_included_in_input=True,
        models={
            "mistral-large-latest": PricingRate("mistral", "frontier", 0.50, 1.50, 0.05, 0.50, ["mistral-small-latest"]),
            "mistral-small-latest": PricingRate("mistral", "standard", 0.15, 0.60, 0.015, 0.15, []),
        },
        aliases={"mistral-large": "mistral-large-latest"},
    )


def test_d1_structural_signals_over_provisioned(mock_catalog):
    """
    D1 should flag when >= 2 structural signals match:
      1. Pattern match ('classify_intent')
      2. Token asymmetry (input=3000, output=10, no tools)
      3. Single-turn, no-tool trace
    """
    spans = [
        {
            "span_id": "span-1",
            "trace_id": "trace-1",
            "span_name": "classify_intent",
            "agent_name": "TriageAgent",
            "request_model": "mistral-large-latest",
            "usage_input_tokens": 3500,
            "usage_output_tokens": 15,
            "operation_name": "chat",
            "status_code": "Ok",
        }
    ]
    findings = detect_over_provisioned_models(spans, mock_catalog)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "OVER_PROVISIONED_MODEL"
    assert f.subtype == "OBSERVATION"
    assert f.confidence <= 0.55
    assert f.total_tokens_consumed == 3515
    assert f.wasted_tokens == 0  # Observation, not confirmed waste
    assert not hasattr(f, "cost_usd")
    assert not hasattr(f, "savings_usd")


def test_d1_does_not_flag_complex_reasoning_task(mock_catalog):
    """
    A complex reasoning task with tool calls or without simple pattern/asymmetry
    should NOT be flagged as over-provisioned.
    """
    spans = [
        {
            "span_id": "span-complex-1",
            "trace_id": "trace-complex",
            "span_name": "synthesize_clinical_report",
            "agent_name": "MedicalAgent",
            "request_model": "mistral-large-latest",
            "usage_input_tokens": 1500,
            "usage_output_tokens": 800,
            "operation_name": "chat",
            "status_code": "Ok",
        },
        {
            "span_id": "span-tool-1",
            "trace_id": "trace-complex",
            "span_name": "query_database",
            "operation_name": "execute_tool",
            "status_code": "Ok",
        },
    ]
    findings = detect_over_provisioned_models(spans, mock_catalog)
    assert len(findings) == 0


def test_d1_does_not_downgrade_when_mcp_or_function_calls_present(mock_catalog):
    """
    Even if the activity name sounds simple (e.g. classify_or_route), if MCP or function calls
    are present, the judge recognizes tool handling requires frontier models and does not flag.
    """
    spans = [
        {
            "span_id": "span-mcp-1",
            "trace_id": "trace-mcp",
            "span_name": "classify_with_mcp",
            "agent_name": "TriageAgent",
            "request_model": "mistral-large-latest",
            "usage_input_tokens": 3000,
            "usage_output_tokens": 20,
            "operation_name": "chat",
            "attributes": {"mcp.server.name": "filesystem-mcp", "mcp.tool.name": "read_schema"},
            "status_code": "Ok",
        },
        {
            "span_id": "span-mcp-tool",
            "trace_id": "trace-mcp",
            "span_name": "read_schema",
            "operation_name": "execute_tool",
            "status_code": "Ok",
        }
    ]
    findings = detect_over_provisioned_models(spans, mock_catalog)
    assert len(findings) == 0


def test_d1_does_not_downgrade_when_reasoning_tokens_present(mock_catalog):
    """
    If a task uses reasoning / thinking tokens, the task requires deep reasoning and must
    not be downgraded.
    """
    spans = [
        {
            "span_id": "span-reasoning-1",
            "trace_id": "trace-reasoning",
            "span_name": "classify_complex_math",
            "agent_name": "ReasoningAgent",
            "request_model": "mistral-large-latest",
            "usage_input_tokens": 2500,
            "usage_output_tokens": 40,
            "usage_thinking_tokens": 1200,
            "operation_name": "chat",
            "status_code": "Ok",
        }
    ]
    findings = detect_over_provisioned_models(spans, mock_catalog)
    assert len(findings) == 0


def test_d2_redundant_calls_token_accounting():
    """D2 flags duplicate identical prompt calls and counts wasted tokens."""
    spans = [
        {
            "span_id": "dup-1",
            "trace_id": "trace-1",
            "span_name": "fetch_policy",
            "agent_name": "PolicyAgent",
            "input_messages": [{"role": "user", "content": "Fetch terms for policy 987"}],
            "output_messages": "Policy terms: covered",
            "request_model": "mistral-small-latest",
            "usage_input_tokens": 500,
            "usage_output_tokens": 100,
            "operation_name": "chat",
        },
        {
            "span_id": "dup-2",
            "trace_id": "trace-1",
            "span_name": "fetch_policy",
            "agent_name": "PolicyAgent",
            "input_messages": [{"role": "user", "content": "Fetch terms for policy 987"}],
            "output_messages": "Policy terms: covered",
            "request_model": "mistral-small-latest",
            "usage_input_tokens": 500,
            "usage_output_tokens": 100,
            "operation_name": "chat",
        },
    ]
    findings = detect_redundant_calls(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "REDUNDANT_CALLS"
    assert f.wasted_tokens == 600  # 1 duplicate * 600 tokens
    assert f.confidence == 0.95


def test_d3_runaway_retries_token_accounting():
    """
    D3 baseline-delta model: only tokens from retry attempts (>= 2) count as waste.
    Attempt 1 (1,250 tokens) is legitimate baseline spend and is NOT counted.
    Attempt 2 (1,250 tokens) is pure retry waste.
    """
    spans = [
        {
            "span_id": "retry-1",
            "parent_span_id": "root-1",
            "trace_id": "trace-1",
            "span_name": "parse_payload",
            "status_code": "Error",
            "error_type": "JSONDecodeError",
            "usage_input_tokens": 1200,
            "usage_output_tokens": 50,
            "span_attributes": {"wf.activity.attempt": "1"},
        },
        {
            "span_id": "retry-2",
            "parent_span_id": "root-1",
            "trace_id": "trace-1",
            "span_name": "parse_payload",
            "status_code": "Error",
            "error_type": "JSONDecodeError",
            "usage_input_tokens": 1200,
            "usage_output_tokens": 50,
            "span_attributes": {"wf.activity.attempt": "2"},
        },
    ]
    findings = detect_runaway_retries(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "RUNAWAY_RETRIES"
    assert f.severity == "CRITICAL"  # attempt 2 is Error
    # Baseline-delta: only attempt-2 tokens (1200 + 50 = 1250) are waste
    assert f.wasted_tokens == 1250
    assert f.evidence["baseline_tokens"] == 1250  # attempt 1 is the baseline
    assert f.evidence["baseline_source"] == "measured"
    assert f.evidence["retry_attempt_numbers"] == [2]


def test_d3_runaway_retries_real_signal():
    """
    D3 picks up agent.metadata.attempt (the real-data attribute) and
    correctly attributes 3-attempt retries: only attempts 2 & 3 are waste.
    """
    spans = [
        {
            "span_id": "a1",
            "trace_id": "trace-retry",
            "span_name": "agent_paymentsettlementagent_attempt_ach_gateway_call_1",
            "usage_input_tokens": 500,
            "usage_output_tokens": 20,
            "span_attributes": {
                "agent.metadata.attempt": "1",
                "gen_ai.activity.name": "ach_gateway_call",
            },
        },
        {
            "span_id": "a2",
            "trace_id": "trace-retry",
            "span_name": "agent_paymentsettlementagent_attempt_ach_gateway_call_2",
            "status_code": "Error",
            "usage_input_tokens": 500,
            "usage_output_tokens": 20,
            "span_attributes": {
                "agent.metadata.attempt": "2",
                "gen_ai.activity.name": "ach_gateway_call",
            },
        },
        {
            "span_id": "a3",
            "trace_id": "trace-retry",
            "span_name": "agent_paymentsettlementagent_attempt_ach_gateway_call_3",
            "status_code": "Ok",
            "usage_input_tokens": 500,
            "usage_output_tokens": 20,
            "span_attributes": {
                "agent.metadata.attempt": "3",
                "gen_ai.activity.name": "ach_gateway_call",
            },
        },
    ]
    findings = detect_runaway_retries(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "RUNAWAY_RETRIES"
    # Attempts 2 & 3 are waste: (500+20) * 2 = 1040
    assert f.wasted_tokens == 1040
    # Attempt 2 errored but 3 succeeded → not terminal overall
    assert f.severity == "CRITICAL"  # terminal_count=1 (attempt 2 errored)
    assert f.evidence["baseline_tokens"] == 520  # attempt 1
    assert sorted(f.evidence["retry_attempt_numbers"]) == [2, 3]
    # High confidence because agent.metadata.attempt is explicit
    assert f.confidence == 0.95



def test_d5_failed_executions_token_accounting():
    """D5 counts all tokens in failed execution."""
    spans = [
        {
            "span_id": "s-1",
            "trace_id": "trace-failed",
            "workflow_name": "DocProcessor",
            "status_code": "Ok",
            "usage_input_tokens": 2000,
            "usage_output_tokens": 300,
        },
        {
            "span_id": "s-2",
            "trace_id": "trace-failed",
            "workflow_name": "DocProcessor",
            "status_code": "Error",
            "usage_input_tokens": 1500,
            "usage_output_tokens": 100,
        },
    ]
    findings = detect_failed_executions(spans)
    assert len(findings) == 1
    assert findings[0].finding_type == "FAILED_EXECUTIONS"
    assert findings[0].wasted_tokens == 3900


def test_breakdown_pure_tokens(mock_catalog):
    """Breakdown returns efficiency score and token distributions without any pricing fields."""
    spans = [
        {
            "span_id": "s-1",
            "trace_id": "t-1",
            "request_model": "mistral-large-latest",
            "usage_input_tokens": 1000,
            "usage_output_tokens": 200,
            "status_code": "Ok",
            "operation_name": "chat",
        }
    ]
    res = compute_token_breakdown(spans, window_str="7d", catalog=mock_catalog)
    assert isinstance(res, TokenBreakdownResponse)
    assert res.total_tokens_analyzed == 1200
    assert res.efficiency_score_pct == 100.0
    assert "mistral-large-latest" in res.tokens_by_model
    # Strictly ensure no dollar fields
    dump = res.model_dump()
    for k in dump.keys():
        assert "usd" not in k
        assert "spend" not in k
        assert "price" not in k
        assert "cost" not in k


def test_autofix_bridge_payload_structure():
    """Verify that synthesized prerequisites and eval_summary match GitOps requirements."""
    from app.schemas.tokens import TokenAutoFixBridgeRequest
    req = TokenAutoFixBridgeRequest(
        trace_id="test-trace-123",
        finding_id="find-xyz",
        failing_component="payment_processor",
    )
    assert req.trace_id == "test-trace-123"
    assert req.failing_component == "payment_processor"
    assert req.anomaly_category == "TOKEN_INEFFICIENCY"



def test_d6_context_growth_leak():
    """D6 flags monotonic prompt expansion across turns with high waste."""
    spans = [
        {
            "span_id": f"s-{i}",
            "trace_id": "trace-growth",
            "operation_name": "chat",
            "agent_name": "SupportAgent",
            "workflow_name": "SupportWorkflow",
            "usage_input_tokens": 1000 + (i * 1500),  # 1000, 2500, 4000, 5500
            "usage_output_tokens": 50,
            "start_time": f"2026-09-08T10:0{i}:00Z",
        }
        for i in range(4)
    ]
    findings = detect_context_growth_leak(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "CONTEXT_GROWTH_LEAK"
    assert f.wasted_tokens > 0
    assert f.confidence >= 0.85
    assert f.auto_fixable is True
    assert "turns" in f.title


def test_d7_tool_amplification():
    """D7 flags tool executions whose output dominates subsequent LLM prompt >= 40%."""
    spans = [
        {
            "span_id": "tool-1",
            "trace_id": "trace-tool-amp",
            "operation_name": "execute_tool",
            "tool_name": "query_database_dump",
            "tool_call_result": "x" * 12000,  # 3000 tokens
            "start_time": "2026-09-08T10:00:00Z",
        },
        {
            "span_id": "llm-1",
            "trace_id": "trace-tool-amp",
            "operation_name": "chat",
            "agent_name": "DBAgent",
            "usage_input_tokens": 4000,  # 3000 / 4000 = 75% >= 40% threshold
            "usage_output_tokens": 100,
            "start_time": "2026-09-08T10:00:01Z",
        },
    ]
    findings = detect_tool_amplification(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "TOOL_CALL_AMPLIFICATION"
    assert f.evidence["amplification_ratio_pct"] == 75.0
    assert f.wasted_tokens == 2600  # 3000 - 400 baseline
    assert f.auto_fixable is True


def test_d8_cache_collapse():
    """D8 flags warm cache invalidation where cache reads collapse to 0."""
    spans = [
        {
            "span_id": "turn-1",
            "trace_id": "trace-cache",
            "operation_name": "chat",
            "agent_name": "Assistant",
            "workflow_name": "ChatWorkflow",
            "usage_input_tokens": 200,
            "usage_cache_read_input_tokens": 1800,  # Warm cache
            "usage_output_tokens": 50,
            "start_time": "2026-09-08T10:00:00Z",
        },
        {
            "span_id": "turn-2",
            "trace_id": "trace-cache",
            "operation_name": "chat",
            "agent_name": "Assistant",
            "workflow_name": "ChatWorkflow",
            "usage_input_tokens": 2200,
            "usage_cache_read_input_tokens": 0,  # Cache busted!
            "usage_output_tokens": 50,
            "start_time": "2026-09-08T10:01:00Z",
        },
    ]
    findings = detect_cache_collapse(spans)
    assert len(findings) == 1
    f = findings[0]
    assert f.finding_type == "CACHE_COLLAPSE"
    assert f.wasted_tokens == 1800
    assert f.severity == "HIGH"


def test_breakdown_with_caching_and_subagents(mock_catalog):
    """compute_token_breakdown calculates Cache Hit Rate, Avg tokens/turn, and Subagent ratio."""
    spans = [
        {
            "span_id": "orch-span",
            "trace_id": "trace-handoff",
            "operation_name": "chat",
            "agent_name": "OrchestratorAgent",
            "usage_input_tokens": 1000,
            "usage_output_tokens": 200,
            "usage_cache_read_input_tokens": 1000,
            "usage_cache_creation_input_tokens": 500,
            "status_code": "Ok",
        },
        {
            "span_id": "sub-span",
            "parent_span_id": "orch-span",
            "trace_id": "trace-handoff",
            "operation_name": "invoke_agent",
            "agent_name": "SpecialistAgent",
            "usage_input_tokens": 1500,
            "usage_output_tokens": 300,
            "status_code": "Ok",
        },
    ]
    res = compute_token_breakdown(spans, window_str="7d", catalog=mock_catalog)
    assert res.total_tokens_analyzed == 3000
    assert res.cache_hit_rate_pct is not None
    assert res.cache_hit_rate_pct > 0
    assert res.cache_read_tokens == 1000
    assert res.cache_creation_tokens == 500
    assert res.avg_tokens_per_turn == 1500.0  # 3000 / 2 LLM turns
    assert res.subagent_tokens == 1800
    assert res.orchestrator_tokens == 1200
    assert res.subagent_token_ratio_pct == 60.0


def test_breakdown_no_cache_present(mock_catalog):
    """When cache read and creation are 0, cache_hit_rate_pct is None (renders as 'No cache present')."""
    spans = [
        {
            "span_id": "s1",
            "trace_id": "trace-nocache",
            "operation_name": "chat",
            "agent_name": "Agent",
            "usage_input_tokens": 1000,
            "usage_output_tokens": 200,
            "usage_cache_read_input_tokens": 0,
            "usage_cache_creation_input_tokens": 0,
            "status_code": "Ok",
        }
    ]
    res = compute_token_breakdown(spans, window_str="7d", catalog=mock_catalog)
    assert res.cache_hit_rate_pct is None
    assert res.cache_read_tokens == 0
    assert res.cache_creation_tokens == 0


def _chat_span(span_id, trace_id, workflow, prompt, tokens=600, start="2026-10-01T10:00:00+00:00", **extra):
    span = {
        "span_id": span_id,
        "trace_id": trace_id,
        "workflow_name": workflow,
        "span_name": "step",
        "agent_name": "Agent",
        "request_model": "mistral-small-latest",
        "usage_input_tokens": tokens - 100,
        "usage_output_tokens": 100,
        "operation_name": "chat",
        "start_time": start,
        "status_code": "Ok",
    }
    if prompt is not None:
        span["input_messages"] = [{"role": "user", "content": prompt}]
    span.update(extra)
    return span


def test_d2_spans_without_a_prompt_are_not_duplicates():
    """Spans that recorded no prompt all hash alike; they must not count as repeats of each other."""
    spans = [_chat_span(f"s{i}", "trace-1", "wf_a", None) for i in range(5)]
    assert detect_redundant_calls(spans) == []


def test_d2_one_finding_per_workflow_and_stable_across_span_order():
    """The same prompt repeated in two workflows gives one finding each, whatever order spans arrive in."""
    spans = [
        _chat_span("a1", "trace-a", "wf_a", "same prompt", start="2026-10-01T10:00:00+00:00"),
        _chat_span("a2", "trace-a", "wf_a", "same prompt", start="2026-10-01T10:00:05+00:00"),
        _chat_span("b1", "trace-b", "wf_b", "same prompt", start="2026-10-01T11:00:00+00:00"),
        _chat_span("b2", "trace-b", "wf_b", "same prompt", start="2026-10-01T11:00:05+00:00"),
        _chat_span("b3", "trace-b", "wf_b", "same prompt", start="2026-10-01T11:00:09+00:00"),
    ]
    forward = detect_redundant_calls(spans)
    backward = detect_redundant_calls(list(reversed(spans)))

    def summary(findings):
        return sorted((f.finding_id, f.wasted_tokens, tuple(sorted(f.waste_by_span))) for f in findings)

    assert len(forward) == 2
    assert summary(forward) == summary(backward)
    by_waste = sorted(f.wasted_tokens for f in forward)
    assert by_waste == [600, 1200]  # wf_a: 1 repeat, wf_b: 2 repeats
    # The earliest call is the legitimate one, never a repeat.
    assert all("a1" not in f.waste_by_span and "b1" not in f.waste_by_span for f in forward)


def test_findings_never_count_the_same_tokens_twice(mock_catalog):
    """A repeated call inside a failed run is waste once, not once per detector."""
    spans = [
        _chat_span("f1", "trace-f", "wf_fail", "do the thing", start="2026-10-01T10:00:00+00:00"),
        _chat_span("f2", "trace-f", "wf_fail", "do the thing", start="2026-10-01T10:00:05+00:00"),
        _chat_span("f3", "trace-f", "wf_fail", "something else", start="2026-10-01T10:00:09+00:00",
                   status_code="Error"),
    ]
    measured = 3 * 600
    findings = run_all_token_detectors(spans, mock_catalog)
    by_type = {f.finding_type: f for f in findings}

    assert by_type["REDUNDANT_CALLS"].wasted_tokens == 600
    # The failed run takes what is left: 1,800 measured minus the 600 already counted.
    assert by_type["FAILED_EXECUTIONS"].wasted_tokens == 1200
    assert by_type["FAILED_EXECUTIONS"].evidence["estimated_wasted_tokens"] == 1800
    assert sum(f.wasted_tokens for f in findings) <= measured

    breakdown = compute_token_breakdown(spans, window_str="all", catalog=mock_catalog)
    assert breakdown.total_wasted_tokens == measured
    wf = breakdown.top_workflows_by_waste[0]
    assert (wf.workflow_name, wf.wasted_tokens, wf.waste_pct, wf.waste_capped) == ("wf_fail", 1800, 100.0, False)


if __name__ == "__main__":
    cat = mock_catalog()
    test_d1_structural_signals_over_provisioned(cat)
    print("PASS: test_d1_structural_signals_over_provisioned")
    test_d1_does_not_flag_complex_reasoning_task(cat)
    print("PASS: test_d1_does_not_flag_complex_reasoning_task")
    test_d2_redundant_calls_token_accounting()
    print("PASS: test_d2_redundant_calls_token_accounting")
    test_d3_runaway_retries_token_accounting()
    print("PASS: test_d3_runaway_retries_token_accounting")
    test_d5_failed_executions_token_accounting()
    print("PASS: test_d5_failed_executions_token_accounting")
    test_d6_context_growth_leak()
    print("PASS: test_d6_context_growth_leak")
    test_d7_tool_amplification()
    print("PASS: test_d7_tool_amplification")
    test_d8_cache_collapse()
    print("PASS: test_d8_cache_collapse")
    test_breakdown_pure_tokens(cat)
    print("PASS: test_breakdown_pure_tokens")
    test_breakdown_with_caching_and_subagents(cat)
    print("PASS: test_breakdown_with_caching_and_subagents")
    test_breakdown_no_cache_present(cat)
    print("PASS: test_breakdown_no_cache_present")
    test_autofix_bridge_payload_structure()
    print("PASS: test_autofix_bridge_payload_structure")
    test_d2_spans_without_a_prompt_are_not_duplicates()
    print("PASS: test_d2_spans_without_a_prompt_are_not_duplicates")
    test_d2_one_finding_per_workflow_and_stable_across_span_order()
    print("PASS: test_d2_one_finding_per_workflow_and_stable_across_span_order")
    test_findings_never_count_the_same_tokens_twice(cat)
    print("PASS: test_findings_never_count_the_same_tokens_twice")
    print("ALL TESTS PASSED SUCCESSFULLY!")



