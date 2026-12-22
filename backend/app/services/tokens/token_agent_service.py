"""
app/services/tokens/token_agent_service.py
------------------------------------------
Token Efficiency Agent Anomaly Detection Engine.

Implements the 8 core token efficiency detectors (pure tokens, zero USD):
1. D1: Over-Provisioned Model Tier (Structural signals: task-type matching, token asymmetry, no tools)
2. D2: Redundant / Duplicate Calls (Canonical prompt hashing within trace & execution)
3. D3: Runaway Retries (Temporal wf.activity.attempt > 1 / error subtrees)
4. D4: Token-Heavy Prompts (Context bloat, history accumulation & cache-miss waste)
5. D5: Wasted Tokens on Failed Executions (terminal errors / failed workflows)
6. D6: Context Growth Leak (Unbounded prompt size inflation in multi-turn executions)
7. D7: Tool Call Amplification (Uncompressed tool return payloads dominating prompts)
8. D8: Prompt Cache Collapse (Loss of warm prefix cache hits due to dynamic prefixing)

Token calculations are deterministic and based on token telemetry. The exception is
D1, which also asks a small LLM judge whether a task can run on a smaller model
(memoized per cohort, with a regex fallback).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import statistics
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from app.catalog.pricing import PricingCatalog, get_pricing_catalog
from app.integrations.mistral.observability import fetch_spans_raw
from app.schemas.tokens import (
    PinpointedIssueDetail,
    TokenBreakdownResponse,
    TokenFinding,
    TokenSpanTreeNode,
    TraceTokenDeepDiveResponse,
    WorkflowHolisticDiagnosisResponse,
    WorkflowSummary,
)

log = logging.getLogger("mistral_obs.services.token_agent")


# ── Span attribute normaliser ─────────────────────────────────────────────────
def _get_span_attrs(span: Dict[str, Any]) -> Dict[str, Any]:
    """
    Returns the OTel attribute dict for a span regardless of whether it comes
    from the raw Mistral SDK (key = 'span_attributes') or from the mapped
    waterfall shape produced by spark/pipeline.map_spans() (key = 'attributes').
    Both are valid depending on the call-site; always use this helper instead of
    bare s.get('span_attributes') or {}.
    """
    return span.get("attributes") or span.get("span_attributes") or {}

VOLATILE_KEYS = {
    "request_id",
    "trace_id",
    "span_id",
    "session_id",
    "timestamp",
    "created_at",
    "updated_at",
    "x-request-id",
    "x-amzn-trace-id",
}

ISO8601_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)

# Fallback regex for D1 (used when LLM classifier is unavailable)
SIMPLE_TASK_PATTERNS = re.compile(
    r"\b(classify|classification|route|router|routing|parse|parser|parsing|extract|extractor|extraction|filter|filtering|validate|validator|validation|triage|label|labeling|summarize_short|sentiment)\b",
    re.IGNORECASE,
)

# ── D1 LLM Task-Complexity Classifier ─────────────────────────────────────────
# Memoizes per cohort signature — these don't change run-to-run.
_d1_llm_cache: Dict[Tuple[Any, ...], bool] = {}
_D1_CLASSIFIER_MODEL = "mistral-small-latest"  # cheapest model — this is just classification

_D1_SYSTEM_PROMPT = """\
You are an expert model-tier optimization judge and task-complexity classifier for LLM observability.
Your job is to determine if an AI agent task running on a higher-tier or frontier model can be safely downgraded to a smaller, more cost-effective model STRICTLY WITHIN ITS OWN MODEL FAMILY (e.g. within Mistral family: mistral-large -> mistral-small / ministral-8b; within OpenAI: gpt-4o -> gpt-4o-mini; within Anthropic: claude-3.5-sonnet -> claude-3.5-haiku).

Evaluate the following rubric criteria:

1. INTRA-FAMILY MODEL DOWNGRADE CONSTRAINT:
   - Downgrade feasibility must ONLY be evaluated within the same model family lineage (same provider family). Do not suggest or assume cross-provider transitions. The question is strictly whether a smaller sibling model in the same family has sufficient capability for this exact task.

2. FUNCTION CALLS & MCP TOOL INTEGRATIONS:
   - Check if function calls, tool definitions, tool invocations, or Model Context Protocol (MCP) server tools are active for this task.
   - If the task involves multi-tool orchestration, complex MCP tool calling, dynamic schema generation, or nested parameter synthesis, frontier reasoning is required — DO NOT DOWNGRADE (Respond NO).
   - If there are NO tools or MCPs attached, or only a single trivial deterministic lookup with static schema, the task may be suitable for downgrade.

3. REASONING & THINKING TOKENS:
   - Check if the task requires deep analytical reasoning, multi-step problem solving, chain-of-thought, or generates reasoning/thinking tokens.
   - If active reasoning/thinking tokens, complex mathematical deduction, code generation, adversarial analysis, or multi-agent planning are present, smaller models will suffer capability degradation — DO NOT DOWNGRADE (Respond NO).
   - If the task is direct input-to-output processing (classification, routing, parsing, extraction, schema validation, sentiment, short summarization) with zero or negligible reasoning/thinking tokens — IT IS SAFE TO DOWNGRADE (Respond YES).

Respond with exactly one word:
YES - if the task is simple and safely downgradable to the candidate model within its model family.
NO  - if the task requires frontier capability due to complex reasoning/thinking tokens or function calling/MCP tools. No punctuation. No explanation."""


def _llm_classify_task_is_simple(
    agent: str,
    activity: str,
    prompt_snippet: str,
    current_model: str = "frontier-model",
    model_family: str = "mistral",
    candidate_model: str = "standard-model",
    has_tools_or_mcp: bool = False,
    tools_summary: Optional[str] = None,
    has_reasoning_tokens: bool = False,
    reasoning_tokens_count: int = 0,
) -> bool:
    """
    Asks a small LLM judge whether the described task can be safely downgraded
    to a smaller model strictly within its model family. Evaluates function calls/MCPs
    and reasoning/thinking tokens.
    Result is memoized per cohort signature. Falls back to regex on any error.

    Returns True if the LLM judge (or regex fallback) confirms the task can be safely downgraded.
    """
    cache_key = (
        agent,
        activity,
        current_model,
        candidate_model,
        has_tools_or_mcp,
        has_reasoning_tokens,
    )
    if cache_key in _d1_llm_cache:
        return _d1_llm_cache[cache_key]

    # Regex fallback decision (used as fallback when LLM is unreachable)
    # If tools or reasoning tokens are present, default regex fallback to False (conservative)
    if has_tools_or_mcp or has_reasoning_tokens:
        regex_says_simple = False
    else:
        regex_says_simple = bool(SIMPLE_TASK_PATTERNS.search(f"{agent} {activity}"))

    try:
        from app.integrations.mistral.client import get_mistral_client
        client = get_mistral_client()

        snippet_safe = (prompt_snippet or "")[:300].replace("\n", " ")
        tools_str = (
            f"YES ({tools_summary or 'Active tools/MCPs present'})"
            if has_tools_or_mcp
            else "NO (0 tools or MCPs detected)"
        )
        reasoning_str = (
            f"YES ({reasoning_tokens_count} reasoning/thinking tokens detected)"
            if has_reasoning_tokens
            else "NO (0 reasoning/thinking tokens detected)"
        )

        user_msg = (
            f"Agent Name: {agent}\n"
            f"Activity / Span Name: {activity}\n"
            f"Current Model: {current_model} (Family: {model_family})\n"
            f"Candidate Downgrade Model: {candidate_model} (Within {model_family} family)\n"
            f"Function Calls / MCP Tools: {tools_str}\n"
            f"Reasoning / Thinking Tokens: {reasoning_str}\n"
            f"Prompt Snippet (first 300 chars): {snippet_safe}\n\n"
            f"Can this task be safely downgraded from {current_model} to {candidate_model} within its model family?"
        )

        response = client.chat.complete(
            model=_D1_CLASSIFIER_MODEL,
            messages=[
                {"role": "system", "content": _D1_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            max_tokens=5,
            temperature=0.0,
        )
        answer = response.choices[0].message.content.strip().upper()
        result = answer.startswith("YES")
        log.debug(
            "D1 LLM classifier: agent=%r activity=%r model=%r -> candidate=%r result=%s",
            agent, activity, current_model, candidate_model, answer
        )
    except Exception as exc:
        log.warning("D1 LLM classifier failed (%s) — falling back to regex for agent=%r activity=%r", exc, agent, activity)
        result = regex_says_simple

    _d1_llm_cache[cache_key] = result
    return result



def normalize_messages(messages: Any) -> list:
    """Strips provably volatile envelope fields by key name only."""
    if isinstance(messages, str):
        try:
            messages = json.loads(messages)
        except Exception:
            return [{"role": "user", "content": messages}]

    if not isinstance(messages, list):
        return []

    result = []
    for msg in messages:
        if not isinstance(msg, dict):
            result.append(msg)
            continue
        normalized = {}
        for k, v in msg.items():
            if k.lower() in VOLATILE_KEYS:
                normalized[k] = "__REDACTED__"
            elif isinstance(v, str) and ISO8601_PATTERN.fullmatch(v.strip()):
                normalized[k] = "__TIMESTAMP__"
            else:
                normalized[k] = v
        result.append(normalized)
    return result


def canonical_prompt_hash(span: Dict[str, Any]) -> str:
    """Builds a deterministic SHA-256 hash for input prompt and hyperparameters."""
    raw_msgs = span.get("input_messages") or (span.get("span_attributes") or {}).get("gen_ai.input.messages") or "[]"
    normalized = normalize_messages(raw_msgs)
    model = span.get("request_model") or ""
    temp = span.get("request_temperature") or (span.get("span_attributes") or {}).get("request_temperature", "")
    top_p = span.get("request_top_p") or (span.get("span_attributes") or {}).get("request_top_p", "")
    max_tokens = span.get("request_max_tokens") or (span.get("span_attributes") or {}).get("request_max_tokens", "")

    payload = (
        json.dumps(normalized, sort_keys=True, separators=(",", ":"))
        + "|"
        + str(model)
        + "|"
        + str(temp)
        + "|"
        + str(top_p)
        + "|"
        + str(max_tokens)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _get_prompt_snippet(span: Dict[str, Any], max_chars: int = 200) -> str:
    """Extracts first max_chars from input_messages for safe debug display."""
    raw_msgs = span.get("input_messages") or (span.get("span_attributes") or {}).get("gen_ai.input.messages") or ""
    if isinstance(raw_msgs, str):
        try:
            parsed = json.loads(raw_msgs)
            if isinstance(parsed, list) and parsed:
                last_user = next(
                    (m.get("content", "") for m in reversed(parsed) if m.get("role") == "user"),
                    parsed[-1].get("content", ""),
                )
                return str(last_user)[:max_chars]
            return raw_msgs[:max_chars]
        except Exception:
            return raw_msgs[:max_chars]
    return ""


def _extract_span_tokens(s: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Returns (input_tokens, output_tokens, cache_read, cache_write)."""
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


# ── Time Window Filtering ─────────────────────────────────────────────────────

_WINDOW_MAP: Dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _parse_timestamp(val: Any) -> Optional[datetime]:
    """Robustly parses datetime, ISO string, or numeric epoch timestamp."""
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if not val:
        return None
    try:
        if isinstance(val, (int, float)):
            if val > 1e11:  # Milliseconds epoch
                return datetime.fromtimestamp(val / 1000.0, tz=timezone.utc)
            return datetime.fromtimestamp(val, tz=timezone.utc)
        s = str(val).replace("Z", "+00:00")
        return datetime.fromisoformat(s)
    except Exception:
        return None


def filter_spans_by_window(
    flat_spans: List[Dict[str, Any]], window_str: str
) -> List[Dict[str, Any]]:
    """
    Returns only spans whose start_time falls within the requested time window.
    Supports '24h', '7d', '30d', any '<n>h' / '<n>d', and 'all' / 'all-time'.
    """
    normalized_window = (window_str or "").strip().lower()
    if normalized_window in ("all", "all_time", "all-time", "*", ""):
        return flat_spans

    delta = _WINDOW_MAP.get(normalized_window)
    if delta is None:
        # Arbitrary "<n>h" / "<n>d" windows, e.g. "1h" or "72h" from the global time range.
        match = re.fullmatch(r"(\d+)([hd])", normalized_window)
        if match is None:
            return flat_spans
        amount = int(match.group(1))
        delta = timedelta(hours=amount) if match.group(2) == "h" else timedelta(days=amount)

    cutoff = datetime.now(timezone.utc) - delta
    filtered: List[Dict[str, Any]] = []
    for s in flat_spans:
        st = s.get("start_time")
        if not st:
            # Spans lacking timestamps (e.g. unit test mocks) are preserved
            filtered.append(s)
            continue
        dt = _parse_timestamp(st)
        if dt and dt >= cutoff:
            filtered.append(s)

    return filtered


# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 3: Runaway Retries
# ─────────────────────────────────────────────────────────────────────────────

# Pattern: _attempt_N, _call_N, _retry_N at the end of a span name or activity name.
# Used both to extract attempt number AND to normalize activity names before grouping.
_ATTEMPT_SUFFIX_RE = re.compile(
    r"(?:_attempt|_call|_retry|_try)[_\s]*(\d+)$",
    re.IGNORECASE,
)

# Normalization: strip trailing attempt suffix from activity name so that
# "attempt_ach_gateway_call_1", "_2", "_3" all map to the same cohort key.
def _normalize_activity_name(name: str) -> str:
    """Strips trailing attempt-ordinal suffix from an activity name.

    Examples:
      attempt_ach_gateway_call_1  -> attempt_ach_gateway_call
      process_step_retry_3        -> process_step
      fetch_data_call_2           -> fetch_data
      summarize_document          -> summarize_document  (unchanged)
    """
    return _ATTEMPT_SUFFIX_RE.sub("", name).rstrip("_") or name


def _resolve_attempt_number(s: Dict[str, Any]) -> int:
    """
    Returns the attempt/retry ordinal for a span (1 = first attempt, >=2 = retry).

    Priority order (reflects the actual attributes observed in real data):
      1. agent.metadata.attempt        – custom retry tracking attribute
      2. gen_ai.agent.retry_attempt    – OTel semantic convention for agent retries
      3. wf.activity.attempt           – Temporal-specific (kept as fallback)
      4. Span name suffix parsing      – e.g. "attempt_ach_gateway_call_2"
    """
    attrs = _get_span_attrs(s)

    for key in ("agent.metadata.attempt", "gen_ai.agent.retry_attempt", "wf.activity.attempt"):
        raw = attrs.get(key)
        if raw is not None:
            try:
                return int(str(raw))
            except (ValueError, TypeError):
                pass

    # Fallback: parse attempt number from span name suffix
    span_name = s.get("span_name") or ""
    m = _ATTEMPT_SUFFIX_RE.search(span_name)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass

    return 1



def detect_runaway_retries(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects retry-induced token waste using a baseline-delta model.

    Model:
      - baseline_tokens = tokens consumed on attempt 1 (a single clean run)
      - wasted_tokens   = tokens consumed on attempts >= 2 only

    The first attempt is legitimate spend regardless of whether it succeeded.
    Only the tokens burned on retries above that baseline count as waste.

    Signal priority (real data coverage in descending order):
      agent.metadata.attempt > gen_ai.agent.retry_attempt > wf.activity.attempt > span name suffix
    """
    findings: List[TokenFinding] = []

    # ── Pass 1: assign each span its attempt number ──────────────────────────
    # Group by (agent, activity, exec_id) so attempts within the same execution
    # are kept together. exec_id is workflow execution or trace_id fallback.
    ExecKey = Tuple[str, str, str]  # (agent, activity, exec_id)
    cohorts: Dict[ExecKey, Dict[int, List[Dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for s in flat_spans:
        attrs = _get_span_attrs(s)
        agent    = s.get("agent_name") or attrs.get("gen_ai.agent.name") or "Agent"
        raw_activity = attrs.get("gen_ai.activity.name") or s.get("span_name") or "LLMCall"
        # Normalize: strip trailing _N so "attempt_ach_gateway_call_1/2/3" → same cohort.
        # The attempt number itself is read separately by _resolve_attempt_number().
        activity = _normalize_activity_name(raw_activity)
        exec_id  = (
            attrs.get("gen_ai.workflow.execution_id")
            or s.get("trace_id")
            or "standalone"
        )
        attempt = _resolve_attempt_number(s)

        # Direct signal: gen_ai.latency.type == RETRY_STORM_BACKOFF marks a retry span
        # even when attempt attributes are absent.
        if attrs.get("gen_ai.latency.type") in ("RETRY_STORM_BACKOFF", "RETRY_BACKOFF"):
            if attempt == 1:
                # Treat as retry attempt 2 at minimum — we know it's not first-run
                attempt = max(2, attempt)

        cohorts[(agent, activity, exec_id)][attempt].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for (agent, activity, exec_id), attempt_map in cohorts.items():
        # Only produce a finding if there is at least one retry attempt (>= 2)
        retry_attempts = {k: v for k, v in attempt_map.items() if k >= 2}
        if not retry_attempts:
            continue

        first_attempt_spans = attempt_map.get(1, [])

        # ── Baseline: tokens for one clean first-attempt run ─────────────────
        # If attempt-1 spans are missing (e.g., not ingested), use the minimum
        # token count across observed retry spans as a conservative proxy.
        if first_attempt_spans:
            baseline_tokens = sum(
                _extract_span_tokens(s)[0] + _extract_span_tokens(s)[1]
                for s in first_attempt_spans
            )
            # Treat as one representative baseline even if multiple spans exist
            baseline_source = "measured"
        else:
            all_retry_spans = [s for slist in retry_attempts.values() for s in slist]
            if all_retry_spans:
                baseline_tokens = min(
                    _extract_span_tokens(s)[0] + _extract_span_tokens(s)[1]
                    for s in all_retry_spans
                )
            else:
                baseline_tokens = 0
            baseline_source = "proxy"

        # ── Wasted: tokens on attempts >= 2 only ─────────────────────────────
        wasted_tokens  = 0
        waste_map: Dict[str, int] = {}
        terminal_count = 0
        retry_span_ids: List[str] = []
        trace_ids: Set[str] = set()
        error_types: Set[str] = set()
        total_retry_count = 0

        for _attempt_num, spans in sorted(retry_attempts.items()):
            for s in spans:
                in_tok, out_tok, _, _ = _extract_span_tokens(s)
                wasted_tokens += in_tok + out_tok
                total_retry_count += 1
                if s.get("span_id"):
                    retry_span_ids.append(s["span_id"])
                    waste_map[s["span_id"]] = in_tok + out_tok
                if s.get("trace_id"):
                    trace_ids.add(s["trace_id"])
                if s.get("status_code") == "Error":
                    terminal_count += 1
                    attrs = _get_span_attrs(s)
                    et = (
                        s.get("error_type")
                        or attrs.get("exception.type")
                        or attrs.get("error.type")
                        or "TransientError"
                    )
                    error_types.add(str(et))

        if wasted_tokens <= 0:
            continue

        # ── Severity ─────────────────────────────────────────────────────────
        is_terminal = terminal_count > 0
        severity = "CRITICAL" if is_terminal else "HIGH"

        # ── Remediation hint based on error type ──────────────────────────────
        err_lower = " ".join(error_types).lower()
        if "validation" in err_lower or "json" in err_lower or "schema" in err_lower:
            hint = (
                f"Schema/validation error triggered {total_retry_count} retries in {activity}. "
                "Add structured-output constraints or validate the agent prompt format before retrying."
            )
        elif "rate" in err_lower or "429" in err_lower or "throttl" in err_lower:
            hint = (
                f"Rate limit caused {total_retry_count} retries in {activity}. "
                "Implement exponential back-off and cap max retry attempts."
            )
        elif "timeout" in err_lower:
            hint = (
                f"Timeout caused {total_retry_count} retries in {activity}. "
                "Increase schedule-to-close timeout or reduce input prompt length."
            )
        else:
            hint = (
                f"{total_retry_count} retry attempts in {activity} consumed {wasted_tokens:,} tokens above baseline "
                f"({baseline_tokens:,} tokens for one clean run). Investigate the root failure."
            )

        # ── Confidence: higher when attempt number is explicitly in attributes ─
        has_explicit_signal = any(
            _get_span_attrs(s).get("agent.metadata.attempt")
            or _get_span_attrs(s).get("gen_ai.agent.retry_attempt")
            or _get_span_attrs(s).get("wf.activity.attempt")
            for slist in retry_attempts.values() for s in slist
        )
        confidence = 0.95 if has_explicit_signal else 0.75

        finding_id = hashlib.sha256(
            f"RUNAWAY_RETRIES|{agent}|{activity}|{exec_id}".encode()
        ).hexdigest()[:16]

        all_spans_for_snippet = attempt_map.get(1, []) or next(
            iter(retry_attempts.values()), []
        )
        snippet = _get_prompt_snippet(all_spans_for_snippet[0]) if all_spans_for_snippet else ""

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="RUNAWAY_RETRIES",
                subtype="FINDING",
                severity=severity,
                confidence=confidence,
                title=(
                    f"Runaway Retries in {activity} "
                    f"({total_retry_count} retries, {wasted_tokens:,} tokens wasted above baseline)"
                ),
                affected_component=f"{agent}::{activity}",
                affected_spans=total_retry_count,
                affected_traces=len(trace_ids),
                wasted_tokens=wasted_tokens,
                waste_by_span=waste_map,
                projection_basis=(
                    f"Baseline (1 clean run): {baseline_tokens:,} tokens ({baseline_source}). "
                    f"Actual with retries: {baseline_tokens + wasted_tokens:,} tokens. "
                    f"Waste = {wasted_tokens:,} tokens across {total_retry_count} retry attempt(s)."
                ),
                evidence={
                    "span_ids": retry_span_ids[:20],
                    "trace_ids": list(trace_ids)[:10],
                    "error_types": list(error_types),
                    "terminal_attempts": terminal_count,
                    "baseline_tokens": baseline_tokens,
                    "baseline_source": baseline_source,
                    "retry_attempt_numbers": sorted(retry_attempts.keys()),
                    "prompt_snippet": snippet,
                },
                remediation_hint=hint,
                auto_fixable=True,
                created_at=now_iso,
            )
        )

    return findings



# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 5: Wasted Tokens on Failed Executions
# ─────────────────────────────────────────────────────────────────────────────

def detect_failed_executions(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Computes total tokens consumed on workflow executions or traces that terminated in Error or FAILED status.
    """
    findings: List[TokenFinding] = []
    workflows_execs: Dict[str, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))

    for s in flat_spans:
        attrs = _get_span_attrs(s)
        wf_name = s.get("workflow_name") or attrs.get("gen_ai.workflow.name") or "default-workflow"
        exec_id = attrs.get("gen_ai.workflow.execution_id") or s.get("trace_id") or "unknown-exec"
        workflows_execs[wf_name][exec_id].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for wf_name, exec_map in workflows_execs.items():
        failed_exec_ids: Set[str] = set()
        failed_spans: List[Dict[str, Any]] = []

        for exec_id, spans in exec_map.items():
            has_failure = any(
                s.get("status_code") == "Error"
                or _get_span_attrs(s).get("gen_ai.activity.status") == "FAILED"
                for s in spans
            )
            if has_failure:
                failed_exec_ids.add(exec_id)
                failed_spans.extend(spans)

        if not failed_exec_ids:
            continue

        total_wasted_tokens = 0
        waste_map: Dict[str, int] = {}
        for s in failed_spans:
            in_tok, out_tok, _, _ = _extract_span_tokens(s)
            total_wasted_tokens += (in_tok + out_tok)
            if s.get("span_id") and (in_tok + out_tok) > 0:
                waste_map[s["span_id"]] = in_tok + out_tok

        if total_wasted_tokens <= 0:
            continue

        trace_ids = list({s.get("trace_id") for s in failed_spans if s.get("trace_id")})
        finding_id = hashlib.sha256(f"FAILED_EXECUTIONS|{wf_name}".encode()).hexdigest()[:16]

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="FAILED_EXECUTIONS",
                subtype="FINDING",
                severity="HIGH",
                confidence=0.90,
                title=f"Wasted Tokens on Failed Executions in {wf_name} ({total_wasted_tokens:,} tokens)",
                affected_component=wf_name,
                affected_spans=len(failed_spans),
                affected_traces=len(trace_ids),
                wasted_tokens=total_wasted_tokens,
                waste_by_span=waste_map,
                projection_basis=f"Measured across {len(failed_exec_ids)} failed execution runs consuming {total_wasted_tokens:,} total tokens",
                evidence={
                    "failed_execution_ids": list(failed_exec_ids)[:10],
                    "trace_ids": trace_ids[:10],
                },
                remediation_hint=f"Review unhandled exceptions and validation errors in {wf_name}. These runs incurred token overhead but delivered no useful output.",
                auto_fixable=True,
                created_at=now_iso,
            )
        )

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 4: Token-Heavy Prompts (Context Bloat)
# ─────────────────────────────────────────────────────────────────────────────

def detect_expensive_prompts(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects unbounded prompt growth using a p50 / p90 / p99 percentile model.

    Trigger thresholds (absolute — robust against low-p50 ratio inflation):
      - MEDIUM: p90 > 4,000 tokens  OR  p90 > 2.5× p50 (tail starting to form)
      - HIGH:   p99 > 8,000 tokens  (1% of calls are pathological)
      - HIGH:   p50 > 8,000 tokens  (every call is context-stuffed)

    Minimum cohort sizes:
      - p99 reported only when n >= 10 (statistically stable)
      - p90 reported when n >= 5
      - p50-only cohorts (<5 spans) are silently skipped

    Wasted tokens = sum of tokens above the p50 baseline across all spans
    that exceed p90, representing the measurable excess above the "normal" cost.
    """
    findings: List[TokenFinding] = []
    cohorts: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

    for s in flat_spans:
        if s.get("operation_name") == "chat" or s.get("usage_input_tokens") or s.get("input_tokens"):
            attrs = _get_span_attrs(s)
            wf       = s.get("workflow_name") or attrs.get("gen_ai.workflow.name") or "GeneralWorkflow"
            agent    = s.get("agent_name") or attrs.get("gen_ai.agent.name") or "Agent"
            activity = attrs.get("gen_ai.activity.name") or s.get("span_name") or "LLMCall"
            cohorts[(wf, agent, activity)].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for (wf, agent, activity), spans in cohorts.items():
        # Need at least 5 spans to compute a meaningful tail
        if len(spans) < 5:
            continue

        input_tokens_list = sorted(
            tok for tok in (_extract_span_tokens(s)[0] for s in spans) if tok > 0
        )
        if not input_tokens_list:
            continue

        n = len(input_tokens_list)

        def _percentile(pct: float, values: List[int] = input_tokens_list) -> int:
            """Returns the value at the given percentile (0-100) from the sorted list."""
            idx = max(0, min(len(values) - 1, int(pct / 100.0 * (len(values) - 1))))
            return values[idx]

        p50 = _percentile(50)
        p90 = _percentile(90)
        # p99 only computed/used when cohort is large enough to be statistically meaningful
        p99 = _percentile(99) if n >= 10 else None
        p95 = _percentile(95)  # kept for schema backward compat

        # ── Trigger logic: absolute thresholds, not ratios ────────────────────
        context_stuffed    = p50 > 8_000                           # every call is bloated
        heavy_tail_abs     = p90 > 4_000                           # 10% of calls are heavy
        heavy_tail_ratio   = p90 > 0 and p50 > 0 and (p90 / p50) >= 2.5  # distribution is skewed
        outlier_pathologic = p99 is not None and p99 > 8_000       # 1% are extreme outliers

        if not (context_stuffed or heavy_tail_abs or heavy_tail_ratio or outlier_pathologic):
            continue

        # ── Severity ──────────────────────────────────────────────────────────
        if outlier_pathologic or context_stuffed:
            severity = "HIGH"
        else:
            severity = "MEDIUM"

        # ── Wasted tokens: excess above p50 for every span that clears p90 ───
        # This measures measurable excess above the "normal" cost baseline.
        wasted_tokens = sum(
            _extract_span_tokens(s)[0] - p50
            for s in spans
            if _extract_span_tokens(s)[0] > p90
        )
        waste_map: Dict[str, int] = {
            s["span_id"]: int(_extract_span_tokens(s)[0] - p50)
            for s in spans
            if s.get("span_id") and _extract_span_tokens(s)[0] > p90
        }

        # ── Role breakdown on the highest-token span (true p99/p95 span) ─────
        # Use the sorted list to find the actual representative span
        high_watermark = p99 if p99 is not None else p95
        p_high_span = next(
            (s for s in spans if _extract_span_tokens(s)[0] >= high_watermark),
            spans[-1],  # fallback to last span
        )
        role_breakdown: Dict[str, int] = defaultdict(int)
        raw_msgs = (
            p_high_span.get("input_messages")
            or _get_span_attrs(p_high_span).get("gen_ai.input.messages")
            or "[]"
        )
        try:
            parsed_msgs = json.loads(raw_msgs) if isinstance(raw_msgs, str) else raw_msgs
            for msg in (parsed_msgs or []):
                role = msg.get("role", "user")
                cnt  = len(str(msg.get("content", ""))) // 4  # chars → approx tokens
                role_breakdown[role] += cnt
        except Exception:
            role_breakdown["prompt"] = high_watermark

        # ── Remediation hint driven by dominant message role ──────────────────
        dominant_role = max(role_breakdown.items(), key=lambda x: x[1])[0] if role_breakdown else "user"
        if dominant_role == "system":
            hint = (
                f"System prompt in {activity} dominates token usage. "
                "Prune unused tool schemas, static examples, and verbose instructions."
            )
        elif dominant_role == "assistant":
            hint = (
                f"Conversation history in {activity} accumulates unboundedly (p90 = {p90:,} tokens). "
                "Implement message turn compaction or a sliding-window history policy."
            )
        else:
            hint = (
                f"User/document input in {activity} has a heavy tail "
                f"(p90 = {p90:,}, p99 = {p99:,} tokens). "
                "Implement semantic chunking or input length enforcement."
            ) if p99 else (
                f"User/document input in {activity} has growing prompts (p90 = {p90:,} tokens, "
                f"{round(p90/p50, 1)}× median). Implement semantic chunking."
            )

        # ── Build projection description ──────────────────────────────────────
        p99_str = f", p99 = {p99:,}" if p99 is not None else ""
        projection = (
            f"Distribution across {n} spans — p50 = {p50:,} | p90 = {p90:,}{p99_str} tokens. "
            f"{wasted_tokens:,} excess tokens measured above p50 baseline on high-tail spans."
        )

        finding_id = hashlib.sha256(f"EXPENSIVE_PROMPT|{wf}|{agent}|{activity}".encode()).hexdigest()[:16]
        trace_ids  = list({s.get("trace_id") for s in spans if s.get("trace_id")})

        component_name = f"{agent}::{activity}" if wf == "GeneralWorkflow" else f"{wf}::{agent}::{activity}"

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="EXPENSIVE_PROMPT",
                subtype="FINDING",
                severity=severity,
                confidence=0.90,
                title=(
                    f"Context Bloat in {activity} "
                    f"(p50 = {p50:,} | p90 = {p90:,}"
                    + (f" | p99 = {p99:,}" if p99 is not None else "")
                    + " tokens)"
                ),
                affected_component=component_name,
                affected_spans=len(spans),
                affected_traces=len(trace_ids),
                wasted_tokens=wasted_tokens,
                waste_by_span=waste_map,
                token_p50=p50,
                token_p90=p90,
                token_p95=p95,
                token_p99=p99,
                p95_p50_ratio=round(p95 / p50, 2) if p50 > 0 else None,
                token_role_breakdown=dict(role_breakdown),
                projection_basis=projection,
                evidence={
                    "workflow_name": wf,
                    "span_ids": [s["span_id"] for s in spans if s.get("span_id")][:10],
                    "trace_ids": trace_ids[:10],
                    "triggers": [
                        t for t, active in [
                            ("context_stuffed_p50>8k",   context_stuffed),
                            ("heavy_tail_p90>4k",         heavy_tail_abs),
                            ("heavy_tail_p90>2.5x_p50",  heavy_tail_ratio),
                            ("outlier_p99>8k",            outlier_pathologic),
                        ] if active
                    ],
                    "prompt_snippet": _get_prompt_snippet(p_high_span),
                },
                remediation_hint=hint,
                auto_fixable=True,
                created_at=now_iso,
            )
        )

    return findings



# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 2: Redundant / Duplicate Calls
# ─────────────────────────────────────────────────────────────────────────────

def _has_prompt(span: Dict[str, Any]) -> bool:
    """True when the span recorded a prompt to compare against."""
    raw = span.get("input_messages") or _get_span_attrs(span).get("gen_ai.input.messages")
    return bool(normalize_messages(raw)) if raw else False


def _span_order(span: Dict[str, Any]) -> Tuple[datetime, str]:
    """Chronological sort key with a stable tie-break, so results do not depend on fetch order."""
    started = _parse_timestamp(span.get("start_time")) or datetime.min.replace(tzinfo=timezone.utc)
    return (started, str(span.get("span_id") or ""))


def detect_redundant_calls(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects identical LLM calls within a single trace or workflow execution.
    Wasted tokens are the tokens of every repeat after the first call.

    Spans that recorded no prompt are skipped: they would all hash to the same
    empty payload and be reported as duplicates of one another. One finding is
    raised per prompt per workflow, so its waste belongs to exactly one workflow.
    """
    findings: List[TokenFinding] = []
    hash_groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

    llm_spans = [
        s for s in flat_spans
        if (s.get("operation_name") == "chat" or _extract_span_tokens(s)[0] > 0) and _has_prompt(s)
    ]
    for s in llm_spans:
        p_hash = canonical_prompt_hash(s)
        attrs = _get_span_attrs(s)
        exec_id = attrs.get("gen_ai.workflow.execution_id") or s.get("trace_id") or "standalone"
        wf = s.get("workflow_name") or attrs.get("gen_ai.workflow.name") or ""
        hash_groups[(p_hash, wf, exec_id)].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    prompt_to_groups: Dict[Tuple[str, str], List[List[Dict[str, Any]]]] = defaultdict(list)
    for (p_hash, wf, _exec_id), spans in hash_groups.items():
        if len(spans) >= 2:
            # Earliest call first: it is the legitimate one, the rest are repeats.
            prompt_to_groups[(p_hash, wf)].append(sorted(spans, key=_span_order))

    for (p_hash, wf), group_list in sorted(prompt_to_groups.items()):
        group_list.sort(key=lambda g: _span_order(g[0]))
        total_dup_spans = sum(len(g) for g in group_list)
        total_wasted_calls = sum(len(g) - 1 for g in group_list)
        sample_span = group_list[0][0]
        agent = (
            sample_span.get("agent_name")
            or (sample_span.get("span_attributes") or {}).get("gen_ai.agent.name")
            or "Agent"
        )
        activity = (
            (sample_span.get("span_attributes") or {}).get("gen_ai.activity.name")
            or sample_span.get("span_name")
            or "Activity"
        )

        # Compute wasted tokens across duplicates
        wasted_tokens = 0
        waste_map: Dict[str, int] = {}
        for g in group_list:
            # First call is valid; subsequent calls are duplicate waste
            for s in g[1:]:
                in_tok, out_tok, _, _ = _extract_span_tokens(s)
                wasted_tokens += (in_tok + out_tok)
                if s.get("span_id"):
                    waste_map[s["span_id"]] = in_tok + out_tok

        # Bug 3 fix: extract output_messages robustly from both raw-span top-level
        # field AND span_attributes["gen_ai.output.messages"] (mapped spans).
        # Stringify before adding to the set to avoid TypeError on unhashable list.
        def _extract_output_str(s: Dict[str, Any]) -> str:
            raw = s.get("output_messages") or _get_span_attrs(s).get("gen_ai.output.messages") or ""
            return json.dumps(raw, sort_keys=True) if not isinstance(raw, str) else raw

        outputs_differ = len({_extract_output_str(s) for g in group_list for s in g}) > 1
        confidence = 0.65 if outputs_differ else 0.95

        finding_id = hashlib.sha256(f"REDUNDANT_CALLS|{wf}|{agent}|{activity}|{p_hash[:16]}".encode()).hexdigest()[:16]
        all_trace_ids = list({s.get("trace_id") for g in group_list for s in g if s.get("trace_id")})
        all_span_ids = [s.get("span_id") for g in group_list for s in g if s.get("span_id")]

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="REDUNDANT_CALLS",
                subtype="FINDING",
                severity="HIGH" if wasted_tokens > 5000 else "MEDIUM",
                confidence=confidence,
                title=f"Redundant / Duplicate Calls in {activity} ({total_wasted_calls} duplicates, {wasted_tokens:,} tokens wasted)",
                affected_component=f"{agent}::{activity}",
                affected_spans=total_dup_spans,
                affected_traces=len(all_trace_ids),
                wasted_tokens=wasted_tokens,
                waste_by_span=waste_map,
                projection_basis=f"Measured {total_wasted_calls} duplicated calls with identical normalized prompt payload consuming {wasted_tokens:,} redundant tokens",
                evidence={
                    "prompt_hash": p_hash,
                    "span_ids": all_span_ids[:20],
                    "trace_ids": all_trace_ids[:10],
                    "outputs_differ": outputs_differ,
                    "prompt_snippet": _get_prompt_snippet(sample_span),
                },
                remediation_hint=f"Apply response caching or memoization to hoist the {activity} call outside repeated loops.",
                auto_fixable=True,
                created_at=now_iso,
            )
        )

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 1: Over-Provisioned Model Tier (Rethought with Structural Signals)
# ─────────────────────────────────────────────────────────────────────────────

def detect_over_provisioned_models(
    flat_spans: List[Dict[str, Any]],
    catalog: Optional[PricingCatalog] = None,
) -> List[TokenFinding]:
    """
    Rethought D1: Uses structural signals to identify frontier-class model usage on tasks
    likely manageable by standard/economy models.
    
    Signals (requires >= 2 to trigger):
      1. Task type pattern matching (span/activity name indicates classification, routing, parsing)
      2. Input/output token asymmetry (large input > 2000 tokens, tiny output < 50 tokens, no tool calls)
      3. Single-turn, no-tool traces (trace has only 1 LLM span and 0 tools)
      4. Cross-agent model inconsistency (agent runs on smaller models in other traces)
      
    Confidence capped at 0.55; labeled explicitly as subtype 'OBSERVATION'.
    """
    cat = catalog or get_pricing_catalog()
    findings: List[TokenFinding] = []

    # Map trace_id -> all spans in trace for context
    spans_by_trace: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for s in flat_spans:
        t_id = s.get("trace_id") or "unknown"
        spans_by_trace[t_id].append(s)

    # Track which models are used across agents
    models_by_agent: Dict[str, Set[str]] = defaultdict(set)
    for s in flat_spans:
        agent = s.get("agent_name") or _get_span_attrs(s).get("gen_ai.agent.name")
        raw_m = s.get("request_model") or s.get("response_model")
        resolved = cat.resolve_model(raw_m)
        if agent and resolved:
            models_by_agent[agent].add(resolved)

    # Group frontier spans by (agent, activity, model)
    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

    for s in flat_spans:
        raw_m = s.get("request_model") or s.get("response_model")
        resolved = cat.resolve_model(raw_m)
        if not resolved:
            continue

        rate = cat.lookup(resolved)
        # Only evaluate frontier or heavy standard models that have downgrade options
        if not rate or rate.tier not in ("frontier", "standard") or not rate.downgrade_candidates:
            continue

        attrs = _get_span_attrs(s)
        agent = s.get("agent_name") or attrs.get("gen_ai.agent.name") or "Agent"
        activity = attrs.get("gen_ai.activity.name") or s.get("span_name") or "Activity"
        groups[(agent, activity, resolved)].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for (agent, activity, model_name), spans in groups.items():
        rate = cat.lookup(model_name)
        model_family = rate.provider if rate else "mistral"
        candidate = rate.downgrade_candidates[0] if rate and rate.downgrade_candidates else "mistral-small-latest"

        # Check tools, MCPs, and reasoning tokens across the cohort spans
        cohort_tool_names: Set[str] = set()
        cohort_has_tools_or_mcp = False
        cohort_has_reasoning = False
        max_reasoning_tokens = 0

        for s in spans:
            attrs = _get_span_attrs(s)
            t_id = s.get("trace_id") or "unknown"
            trace_spans = spans_by_trace.get(t_id, [])

            # Check for function calls, tools, and MCP indicators across trace and span
            for ts in trace_spans:
                ts_attrs = _get_span_attrs(ts)
                tool_nm = (
                    ts.get("tool_name")
                    or ts_attrs.get("gen_ai.tool.name")
                    or ts_attrs.get("tool.name")
                    or ts_attrs.get("mcp.tool.name")
                    or ts_attrs.get("mcp.server.name")
                )
                op = str(ts.get("operation_name", "")).lower()
                sn = str(ts.get("span_name", "")).lower()
                if tool_nm:
                    cohort_tool_names.add(str(tool_nm))
                    cohort_has_tools_or_mcp = True
                elif "tool" in op or "tool" in sn or "mcp" in op or "mcp" in sn or op in ("execute_tool", "tool.execution"):
                    cohort_has_tools_or_mcp = True

            # Check for reasoning and thinking tokens
            r_tokens = (
                attrs.get("gen_ai.usage.thinking_tokens")
                or attrs.get("gen_ai.reasoning_tokens")
                or attrs.get("llm.reasoning_tokens")
                or s.get("usage_thinking_tokens")
                or s.get("reasoning_tokens")
                or 0
            )
            try:
                r_tokens_int = int(r_tokens)
            except (ValueError, TypeError):
                r_tokens_int = 0
            if r_tokens_int > 0:
                cohort_has_reasoning = True
                max_reasoning_tokens = max(max_reasoning_tokens, r_tokens_int)

        tools_summary = f"{len(cohort_tool_names)} tool(s): {', '.join(list(cohort_tool_names)[:3])}" if cohort_tool_names else None

        # Tasks generating reasoning/thinking tokens require frontier reasoning capability and must not be downgraded
        if cohort_has_reasoning:
            continue

        # Check structural signals across the spans in this cohort
        matched_signals: List[str] = []

        # Signal 1: LLM-based task complexity & intra-family downgrade judge
        # Asks mistral-small-latest if this activity can be safely downgraded within its model family,
        # evaluating function calling, MCPs, and reasoning tokens.
        prompt_snippet_for_signal = _get_prompt_snippet(spans[0]) if spans else ""
        if _llm_classify_task_is_simple(
            agent=agent,
            activity=activity,
            prompt_snippet=prompt_snippet_for_signal,
            current_model=model_name,
            model_family=model_family,
            candidate_model=candidate,
            has_tools_or_mcp=cohort_has_tools_or_mcp,
            tools_summary=tools_summary,
            has_reasoning_tokens=cohort_has_reasoning,
            reasoning_tokens_count=max_reasoning_tokens,
        ):
            matched_signals.append(
                f"LLM_TASK_CLASSIFIER (intra-family model judge confirmed task can be safely downgraded from {model_name} to {candidate} within {model_family} family)"
            )

        # Signal 2: Input/Output Token Asymmetry
        asymmetric_spans = 0
        single_turn_spans = 0

        for s in spans:
            in_tok, out_tok, _, _ = _extract_span_tokens(s)
            t_id = s.get("trace_id") or "unknown"
            trace_spans = spans_by_trace.get(t_id, [])
            tool_spans_in_trace = any(
                ts.get("operation_name") == "execute_tool" or ts.get("tool_name")
                for ts in trace_spans
            )

            if in_tok > 2000 and out_tok < 50 and not tool_spans_in_trace:
                asymmetric_spans += 1

            # Signal 3: Single-turn, no-tool trace
            llm_count = sum(
                1 for ts in trace_spans
                if ts.get("operation_name") == "chat" or _extract_span_tokens(ts)[0] > 0
            )
            if llm_count == 1 and not tool_spans_in_trace:
                single_turn_spans += 1

        if asymmetric_spans >= max(1, len(spans) // 3):
            matched_signals.append(
                f"TOKEN_ASYMMETRY ({asymmetric_spans}/{len(spans)} spans had high input >2k with <50 output tokens and 0 tools)"
            )

        if single_turn_spans >= max(1, len(spans) // 2):
            matched_signals.append(
                f"SINGLE_TURN_NO_TOOLS ({single_turn_spans}/{len(spans)} spans executed as standalone single-turn calls with 0 tools)"
            )

        # Signal 4: Cross-agent model inconsistency
        agent_models = models_by_agent.get(agent, set())
        has_smaller_model = any(
            (cat.lookup(m) and cat.lookup(m).tier in ("economy", "standard") and m != model_name)
            for m in agent_models
        )
        if has_smaller_model:
            matched_signals.append(
                f"CROSS_TRACE_INCONSISTENCY (agent '{agent}' uses smaller models elsewhere in the environment)"
            )

        # Requirement: At least 2 structural signals must be present!
        if len(matched_signals) < 2:
            continue

        total_tokens = sum(_extract_span_tokens(s)[0] + _extract_span_tokens(s)[1] for s in spans)
        trace_ids = list({s.get("trace_id") for s in spans if s.get("trace_id")})
        finding_id = hashlib.sha256(f"OVER_PROVISIONED_MODEL|{agent}|{activity}|{model_name}".encode()).hexdigest()[:16]

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="OVER_PROVISIONED_MODEL",
                subtype="OBSERVATION",
                severity="LOW",
                # LLM classifier adds more signal confidence than regex alone
                confidence=min(0.65, 0.40 + 0.05 * len(matched_signals)),
                title=f"Model Tier Optimization Candidate: {activity} on {model_name} ({total_tokens:,} tokens)",
                affected_component=f"{agent}::{activity}",
                affected_spans=len(spans),
                affected_traces=len(trace_ids),
                wasted_tokens=0,  # Model tier change is an architectural observation, not confirmed waste
                total_tokens_consumed=total_tokens,
                projection_basis=(
                    f"Structural signals indicate candidate for tier evaluation: {'; '.join(matched_signals)}. "
                    f"Candidate model: {candidate}."
                ),
                evidence={
                    "span_ids": [s["span_id"] for s in spans if s.get("span_id")][:10],
                    "trace_ids": trace_ids[:10],
                    "current_model": model_name,
                    "candidate_model": candidate,
                    "matched_signals": matched_signals,
                    "prompt_snippet": _get_prompt_snippet(spans[0]),
                },
                remediation_hint=(
                    f"{activity} runs on {model_name}. Two or more structural signals suggest a standard or economy "
                    f"model like {candidate} could handle this task at equal accuracy. Benchmark quality with an evaluation campaign before modifying."
                ),
                auto_fixable=False,
                created_at=now_iso,
            )
        )

    return findings



# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 6: Context Growth Leak (Unbounded History Accumulation)
# ─────────────────────────────────────────────────────────────────────────────

def detect_context_growth_leak(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects unbounded context/history growth within multi-turn executions.
    Identifies agent runs where prompt size inflates continuously because previous turns
    are naively concatenated without sliding windows, summarization, or compaction.
    """
    findings: List[TokenFinding] = []
    exec_cohorts: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for s in flat_spans:
        if s.get("operation_name") == "chat" or _extract_span_tokens(s)[0] > 0:
            attrs = _get_span_attrs(s)
            exec_id = attrs.get("gen_ai.workflow.execution_id") or s.get("trace_id") or "unknown-exec"
            exec_cohorts[exec_id].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for exec_id, spans in exec_cohorts.items():
        if len(spans) < 3:
            continue

        # Sort spans chronologically
        sorted_spans = sorted(
            spans,
            key=lambda s: _parse_timestamp(s.get("start_time")) or datetime.min.replace(tzinfo=timezone.utc),
        )

        input_seq = [_extract_span_tokens(s)[0] for s in sorted_spans]
        if not input_seq or input_seq[0] <= 0:
            continue

        t0 = input_seq[0]
        t_last = input_seq[-1]
        step_increases = sum(1 for i in range(1, len(input_seq)) if input_seq[i] > input_seq[i - 1])
        growth_ratio = step_increases / (len(input_seq) - 1)

        # Trigger condition: >= 75% of turn transitions increase in size AND terminal prompt is >= 2x initial
        if growth_ratio >= 0.75 and (t_last >= 2.0 * t0 or (t_last - t0) >= 2500):
            # Baseline: bounded growth (t0 + 200 tokens per turn for normal incremental user instructions)
            baseline = [t0 + (i * 200) for i in range(len(input_seq))]
            wasted_tokens = sum(max(0, input_seq[i] - baseline[i]) for i in range(len(input_seq)))

            if wasted_tokens < 1000:
                continue
            waste_map: Dict[str, int] = {
                sorted_spans[i]["span_id"]: input_seq[i] - baseline[i]
                for i in range(len(input_seq))
                if sorted_spans[i].get("span_id") and input_seq[i] > baseline[i]
            }

            first_span = sorted_spans[0]
            attrs = _get_span_attrs(first_span)
            agent = first_span.get("agent_name") or attrs.get("gen_ai.agent.name") or "Agent"
            wf = first_span.get("workflow_name") or attrs.get("gen_ai.workflow.name") or "Workflow"
            trace_ids = list({s.get("trace_id") for s in sorted_spans if s.get("trace_id")})
            span_ids = [s["span_id"] for s in sorted_spans if s.get("span_id")]

            severity = "CRITICAL" if wasted_tokens > 15_000 else ("HIGH" if wasted_tokens > 5_000 else "MEDIUM")
            growth_pct = round(((t_last - t0) / max(1, t0)) * 100, 1)

            finding_id = hashlib.sha256(f"CONTEXT_GROWTH_LEAK|{exec_id}|{agent}".encode()).hexdigest()[:16]

            findings.append(
                TokenFinding(
                    finding_id=finding_id,
                    finding_type="CONTEXT_GROWTH_LEAK",
                    subtype="FINDING",
                    severity=severity,
                    confidence=0.88,
                    title=f"Context Growth Leak in {agent} ({len(input_seq)} turns, +{growth_pct}% growth, {wasted_tokens:,} excess tokens)",
                    affected_component=f"{agent}::{wf}",
                    affected_spans=len(sorted_spans),
                    affected_traces=len(trace_ids),
                    wasted_tokens=wasted_tokens,
                    waste_by_span=waste_map,
                    projection_basis=(
                        f"Input grew from {t0:,} to {t_last:,} tokens (+{growth_pct}%) across {len(input_seq)} sequential turns. "
                        f"Bounded baseline ({t0:,} + 200/turn) projected waste at {wasted_tokens:,} tokens."
                    ),
                    evidence={
                        "execution_id": exec_id,
                        "turn_input_tokens": input_seq,
                        "growth_pct": growth_pct,
                        "step_increase_ratio": round(growth_ratio, 2),
                        "span_ids": span_ids[:20],
                        "trace_ids": trace_ids[:10],
                        "prompt_snippet": _get_prompt_snippet(sorted_spans[-1]),
                    },
                    remediation_hint=(
                        f"{agent} accumulates conversation history monotonically across turns without pruning. "
                        "Implement sliding-window history retention or auto-summarize prior dialog steps before appending new user turns."
                    ),
                    auto_fixable=True,
                    created_at=now_iso,
                )
            )

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 7: Tool Call Amplification (Uncompressed Tool Return Payloads)
# ─────────────────────────────────────────────────────────────────────────────

# Calibration note: 40% starting point. Calibrate after first deploy (lower to 25% if under-reporting, raise to 60% if too noisy).
TOOL_AMPLIFICATION_RATIO_THRESHOLD: float = 0.40


def detect_tool_amplification(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects when tool return values dump massive uncompressed payloads directly into
    subsequent LLM prompts, causing severe prompt amplification.
    """
    findings: List[TokenFinding] = []
    spans_by_trace: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for s in flat_spans:
        t_id = s.get("trace_id") or "unknown-trace"
        spans_by_trace[t_id].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for trace_id, spans in spans_by_trace.items():
        sorted_spans = sorted(
            spans,
            key=lambda s: _parse_timestamp(s.get("start_time")) or datetime.min.replace(tzinfo=timezone.utc),
        )

        for i, s in enumerate(sorted_spans):
            op = str(s.get("operation_name", "")).lower()
            sn = str(s.get("span_name", "")).lower()
            attrs = _get_span_attrs(s)

            is_tool = (
                op in ("execute_tool", "tool.execution")
                or "tool" in sn
                or bool(s.get("tool_name"))
                or bool(attrs.get("gen_ai.tool.name"))
            )
            if not is_tool:
                continue

            tool_name = s.get("tool_name") or attrs.get("gen_ai.tool.name") or s.get("span_name") or "tool"
            res_raw = str(s.get("tool_call_result") or attrs.get("gen_ai.tool.call.result") or "")
            tool_tokens = max(len(res_raw) // 4, s.get("output_tokens") or 0)

            if tool_tokens < 1500:
                continue

            # Look for the immediately subsequent LLM call in the same trace
            downstream_llm = None
            for j in range(i + 1, len(sorted_spans)):
                nxt = sorted_spans[j]
                if nxt.get("operation_name") == "chat" or _extract_span_tokens(nxt)[0] > 0:
                    downstream_llm = nxt
                    break

            if not downstream_llm:
                continue

            llm_in_tok = _extract_span_tokens(downstream_llm)[0]
            if llm_in_tok <= 0:
                continue

            ratio = tool_tokens / llm_in_tok
            if ratio >= TOOL_AMPLIFICATION_RATIO_THRESHOLD:
                # Waste is the payload bulk above a standard 400-token projected/filtered summary
                wasted_tokens = max(0, tool_tokens - 400)
                waste_map: Dict[str, int] = (
                    {downstream_llm["span_id"]: wasted_tokens} if downstream_llm.get("span_id") else {}
                )
                severity = "HIGH" if wasted_tokens > 4_000 else "MEDIUM"
                ratio_pct = round(ratio * 100, 1)

                finding_id = hashlib.sha256(
                    f"TOOL_CALL_AMPLIFICATION|{trace_id}|{tool_name}|{s.get('span_id')}".encode()
                ).hexdigest()[:16]

                findings.append(
                    TokenFinding(
                        finding_id=finding_id,
                        finding_type="TOOL_CALL_AMPLIFICATION",
                        subtype="FINDING",
                        severity=severity,
                        confidence=0.85,
                        title=f"Tool Call Amplification in {tool_name} ({ratio_pct}% of prompt, {wasted_tokens:,} tokens)",
                        affected_component=f"tool::{tool_name}",
                        affected_spans=2,
                        affected_traces=1,
                        wasted_tokens=wasted_tokens,
                        waste_by_span=waste_map,
                        projection_basis=(
                            f"Tool '{tool_name}' returned an estimated {tool_tokens:,} tokens, constituting "
                            f"{ratio_pct}% of downstream LLM prompt ({llm_in_tok:,} tokens). "
                            f"Filtered/projected return would save {wasted_tokens:,} tokens."
                        ),
                        evidence={
                            "tool_name": tool_name,
                            "tool_span_id": s.get("span_id"),
                            "downstream_llm_span_id": downstream_llm.get("span_id"),
                            "tool_estimated_tokens": tool_tokens,
                            "downstream_input_tokens": llm_in_tok,
                            "amplification_ratio_pct": ratio_pct,
                            "trace_ids": [trace_id],
                            "span_ids": [s.get("span_id", ""), downstream_llm.get("span_id", "")],
                        },
                        remediation_hint=(
                            f"The output of '{tool_name}' dominates the subsequent LLM prompt ({ratio_pct}%). "
                            "Add field projections (e.g. SELECT only relevant keys), pagination limits, or a compression transform before returning to the agent."
                        ),
                        auto_fixable=True,
                        created_at=now_iso,
                    )
                )

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# DETECTOR 8: Cache Collapse (Static Prefix Invalidation)
# ─────────────────────────────────────────────────────────────────────────────

def detect_cache_collapse(flat_spans: List[Dict[str, Any]]) -> List[TokenFinding]:
    """
    Detects when an agent workflow previously enjoyed warm prefix cache hits,
    but subsequent turns suddenly drop to 0 cache read tokens because dynamic variables
    (timestamps, session IDs, user IDs) were prepended ahead of static system instructions.
    """
    findings: List[TokenFinding] = []
    exec_cohorts: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for s in flat_spans:
        if s.get("operation_name") == "chat" or _extract_span_tokens(s)[0] > 0:
            attrs = _get_span_attrs(s)
            exec_id = attrs.get("gen_ai.workflow.execution_id") or s.get("trace_id") or "unknown-exec"
            exec_cohorts[exec_id].append(s)

    now_iso = datetime.now(timezone.utc).isoformat()

    for exec_id, spans in exec_cohorts.items():
        if len(spans) < 2:
            continue

        sorted_spans = sorted(
            spans,
            key=lambda s: _parse_timestamp(s.get("start_time")) or datetime.min.replace(tzinfo=timezone.utc),
        )

        warm_turn_idx = -1
        warm_cache_tokens = 0

        for i, s in enumerate(sorted_spans):
            _, _, cache_r, _ = _extract_span_tokens(s)
            if cache_r >= 800:
                warm_turn_idx = i
                warm_cache_tokens = cache_r
                break

        if warm_turn_idx == -1:
            continue

        # Look for subsequent turns where cache read collapsed to zero while input remained high
        collapsed_spans: List[Dict[str, Any]] = []
        for j in range(warm_turn_idx + 1, len(sorted_spans)):
            cand = sorted_spans[j]
            in_tok, _, c_read, _ = _extract_span_tokens(cand)
            if c_read < 100 and in_tok >= 800:
                collapsed_spans.append(cand)

        if not collapsed_spans:
            continue

        wasted_tokens = len(collapsed_spans) * warm_cache_tokens
        waste_map: Dict[str, int] = {
            c["span_id"]: warm_cache_tokens for c in collapsed_spans if c.get("span_id")
        }
        trace_ids = list({s.get("trace_id") for s in collapsed_spans if s.get("trace_id")})
        first_span = sorted_spans[warm_turn_idx]
        attrs = _get_span_attrs(first_span)
        agent = first_span.get("agent_name") or attrs.get("gen_ai.agent.name") or "Agent"
        wf = first_span.get("workflow_name") or attrs.get("gen_ai.workflow.name") or "Workflow"

        finding_id = hashlib.sha256(f"CACHE_COLLAPSE|{exec_id}|{agent}".encode()).hexdigest()[:16]

        findings.append(
            TokenFinding(
                finding_id=finding_id,
                finding_type="CACHE_COLLAPSE",
                subtype="FINDING",
                severity="HIGH",
                confidence=0.92,
                title=f"Prompt Cache Collapse in {agent} (Lost {warm_cache_tokens:,} cached tokens across {len(collapsed_spans)} turns)",
                affected_component=f"{agent}::{wf}",
                affected_spans=len(collapsed_spans) + 1,
                affected_traces=len(trace_ids),
                wasted_tokens=wasted_tokens,
                waste_by_span=waste_map,
                projection_basis=(
                    f"Turn {warm_turn_idx + 1} cached {warm_cache_tokens:,} prompt tokens successfully, but subsequent "
                    f"{len(collapsed_spans)} turn(s) experienced complete cache invalidation (0 cached tokens read). "
                    f"Wasted {wasted_tokens:,} tokens that could have been served from cache."
                ),
                evidence={
                    "warm_turn_index": warm_turn_idx + 1,
                    "warm_cache_read_tokens": warm_cache_tokens,
                    "collapsed_turns_count": len(collapsed_spans),
                    "collapsed_span_ids": [s["span_id"] for s in collapsed_spans if s.get("span_id")],
                    "trace_ids": trace_ids[:10],
                    "prompt_snippet": _get_prompt_snippet(collapsed_spans[0]),
                },
                remediation_hint=(
                    f"Static prompt prefix was invalidated mid-execution in {agent}. "
                    "Ensure dynamic values (timestamps, conversation identifiers, user details) are appended at the end of prompt messages rather than prepended to static system instructions."
                ),
                auto_fixable=True,
                created_at=now_iso,
            )
        )

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# CROSS-DETECTOR DEDUPLICATION & AGGREGATION
# ─────────────────────────────────────────────────────────────────────────────

def deduplicate_token_findings(
    findings: List[TokenFinding],
    flat_spans: Optional[List[Dict[str, Any]]] = None,
) -> List[TokenFinding]:
    """
    Makes sure the tokens of a span are counted as waste at most once.

    Findings are processed from the most specific cause to the most general, and
    each one may only claim what is left of a span's tokens. Its `wasted_tokens`
    becomes that net figure, so the findings add up to no more than was measured;
    the detector's own estimate is kept in `evidence["estimated_wasted_tokens"]`
    when it was reduced.

    Order: retries and duplicate calls are whole wasted calls; cache collapse,
    context growth, tool amplification and oversized prompts are part of a call;
    failed executions come last and take whatever else was spent on a failed run.
    """
    type_priority = {
        "RUNAWAY_RETRIES": 100,
        "REDUNDANT_CALLS": 90,
        "CACHE_COLLAPSE": 80,
        "CONTEXT_GROWTH_LEAK": 75,
        "TOOL_CALL_AMPLIFICATION": 72,
        "EXPENSIVE_PROMPT": 70,
        "FAILED_EXECUTIONS": 65,
        "OVER_PROVISIONED_MODEL": 60,
    }

    # finding_id as the final key keeps the order stable between runs.
    sorted_findings = sorted(
        findings,
        key=lambda f: (-type_priority.get(f.finding_type, 0), -f.confidence, -f.wasted_tokens, f.finding_id),
    )

    span_tokens: Dict[str, int] = {}
    for s in flat_spans or []:
        sid = s.get("span_id")
        if sid:
            in_tok, out_tok, _, _ = _extract_span_tokens(s)
            span_tokens[sid] = in_tok + out_tok

    remaining: Dict[str, int] = {}
    result: List[TokenFinding] = []

    for f in sorted_findings:
        if f.wasted_tokens > 0 and f.waste_by_span:
            net: Dict[str, int] = {}
            for sid, estimate in f.waste_by_span.items():
                # A span not in the list keeps the detector's own estimate as its budget.
                left = remaining.get(sid, span_tokens.get(sid, estimate))
                take = max(0, min(int(estimate), left))
                remaining[sid] = left - take
                if take > 0:
                    net[sid] = take
            net_total = sum(net.values())
            if net_total < f.wasted_tokens:
                f.evidence["estimated_wasted_tokens"] = f.wasted_tokens
                if net_total == 0:
                    f.remediation_hint += " (These tokens are already counted under a more specific finding.)"
            f.wasted_tokens = net_total
            f.waste_by_span = net
        result.append(f)

    return result


# ── Detector result cache (shared across /breakdown and /findings) ────────────
# Keyed by (id(flat_spans), catalog_id) to avoid stale results when spans rotate.
# TTL mirrors spans_cache.py (60 s). Reads and writes are guarded by _detector_cache_lock.
_detector_cache: Dict[int, Dict[str, Any]] = {}
_detector_cache_lock = threading.Lock()
_DETECTOR_CACHE_TTL_S: int = 60


def run_all_token_detectors(
    flat_spans: List[Dict[str, Any]],
    catalog: Optional[PricingCatalog] = None,
) -> List[TokenFinding]:
    """
    Runs all 8 token detectors and deduplicates overlapping findings.

    Results are cached for _DETECTOR_CACHE_TTL_S seconds keyed by the identity
    of the spans list (id()) plus catalog id. This prevents the double detector
    run that occurs when both /breakdown and /findings are called on the same
    page load with the same cached span list from spans_cache.get_sampled_spans().
    """
    cat = catalog or get_pricing_catalog()
    cache_key = id(flat_spans)
    now = time.time()

    with _detector_cache_lock:
        entry = _detector_cache.get(cache_key)
        if entry and (now - entry["ts"]) < _DETECTOR_CACHE_TTL_S:
            return list(entry["findings"])  # return a copy so callers can't mutate cache

    all_findings: List[TokenFinding] = []
    all_findings.extend(detect_runaway_retries(flat_spans))
    all_findings.extend(detect_failed_executions(flat_spans))
    all_findings.extend(detect_expensive_prompts(flat_spans))
    all_findings.extend(detect_redundant_calls(flat_spans))
    all_findings.extend(detect_over_provisioned_models(flat_spans, cat))
    all_findings.extend(detect_context_growth_leak(flat_spans))
    all_findings.extend(detect_tool_amplification(flat_spans))
    all_findings.extend(detect_cache_collapse(flat_spans))

    result = deduplicate_token_findings(all_findings, flat_spans)

    with _detector_cache_lock:
        # Evict stale entries to prevent unbounded growth
        stale = [k for k, v in _detector_cache.items() if (now - v["ts"]) >= _DETECTOR_CACHE_TTL_S]
        for k in stale:
            _detector_cache.pop(k, None)
        _detector_cache[cache_key] = {"findings": result, "ts": now}

    return list(result)


def compute_token_breakdown(
    flat_spans: List[Dict[str, Any]],
    window_str: str = "7d",
    catalog: Optional[PricingCatalog] = None,
) -> TokenBreakdownResponse:
    """Computes high-level token KPIs, distributions, and time series."""
    cat = catalog or get_pricing_catalog()

    # Apply real time-window filter
    spans = filter_spans_by_window(flat_spans, window_str)

    total_tokens = 0
    llm_spans_count = 0
    total_cache_read = 0
    total_cache_creation = 0
    total_input_uncached = 0

    tokens_by_model: Dict[str, int] = defaultdict(int)
    tokens_by_agent: Dict[str, int] = defaultdict(int)
    tokens_by_workflow: Dict[str, int] = defaultdict(int)
    time_series_map: Dict[str, Dict[str, int]] = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
    exec_tokens: Dict[str, int] = defaultdict(int)

    # Track agent handoff / subagent spans (invoke_agent, agent.handoff, parent-child agent nesting)
    agent_spans_set: Set[str] = set()
    for s in spans:
        op = str(s.get("operation_name", "")).lower()
        sn = str(s.get("span_name", "")).lower()
        attrs = _get_span_attrs(s)
        if (
            op in ("invoke_agent", "agent.handoff")
            or sn in ("invoke_agent", "agent.handoff")
            or bool(attrs.get("gen_ai.agent.parent_id"))
        ):
            sid = s.get("span_id")
            if sid:
                agent_spans_set.add(sid)

    orchestrator_tokens = 0
    subagent_tokens = 0

    # Per-workflow: track execution IDs and sample trace per workflow
    wf_exec_ids: Dict[str, Set[str]] = defaultdict(set)
    wf_sample_trace: Dict[str, str] = {}
    wf_error_trace: Dict[str, str] = {}

    # Bug 2 fix: build a span_id → workflow_name index in a single pass so that
    # finding waste can be attributed to workflows via evidence["span_ids"] lookups
    # rather than the broken substr-match on affected_component.
    span_id_to_workflow: Dict[str, str] = {}

    for s in spans:
        in_tok, out_tok, c_read, c_write = _extract_span_tokens(s)
        total_cache_read += c_read
        total_cache_creation += c_write
        total_input_uncached += in_tok
        span_tok = in_tok + out_tok

        attrs = _get_span_attrs(s)
        # Agent spans report tokens without the standard model fields; some carry it as metadata.
        raw_m = (
            s.get("request_model")
            or s.get("response_model")
            or attrs.get("gen_ai.request.model")
            or attrs.get("gen_ai.response.model")
            or attrs.get("agent.metadata.model")
            or attrs.get("model")
        )
        resolved_model = cat.resolve_model(raw_m) or raw_m or "unknown-model"

        if s.get("operation_name") == "chat" or in_tok > 0:
            llm_spans_count += 1

        wf = s.get("workflow_name") or attrs.get("gen_ai.workflow.name") or "GeneralWorkflow"
        exec_id = attrs.get("gen_ai.workflow.execution_id") or s.get("trace_id") or "unknown"
        trace_id = s.get("trace_id") or ""

        if trace_id:
            if wf not in wf_sample_trace:
                wf_sample_trace[wf] = trace_id
            is_err = (
                str(s.get("status_code", "")).lower() == "error"
                or str(s.get("status", "")).lower() == "error"
                or attrs.get("gen_ai.activity.status") == "FAILED"
            )
            if is_err and wf not in wf_error_trace:
                wf_error_trace[wf] = trace_id

        if span_tok > 0:
            total_tokens += span_tok
            tokens_by_model[resolved_model] += span_tok

            agent = s.get("agent_name") or attrs.get("gen_ai.agent.name") or "GeneralActivity"

            tokens_by_agent[agent] += span_tok
            tokens_by_workflow[wf] += span_tok
            exec_tokens[exec_id] += span_tok
            wf_exec_ids[wf].add(exec_id)

            # Subagent vs orchestrator accounting
            pid = s.get("parent_span_id")
            op = str(s.get("operation_name", "")).lower()
            sn = str(s.get("span_name", "")).lower()
            is_subagent = (
                pid in agent_spans_set
                or op in ("invoke_agent", "agent.handoff")
                or sn in ("invoke_agent", "agent.handoff")
                or bool(attrs.get("gen_ai.agent.parent_id"))
                or attrs.get("agent.type") in ("subagent", "worker")
            )
            if is_subagent:
                subagent_tokens += span_tok
            else:
                orchestrator_tokens += span_tok

            # Populate span_id → workflow index for finding attribution below
            sid = s.get("span_id")
            if sid:
                span_id_to_workflow[sid] = wf

            st = s.get("start_time")
            if st:
                try:
                    dt = datetime.fromisoformat(str(st).replace("Z", "+00:00"))
                    bucket_key = dt.strftime("%Y-%m-%d %H:00")
                    time_series_map[bucket_key]["input_tokens"] += in_tok
                    time_series_map[bucket_key]["output_tokens"] += out_tok
                    time_series_map[bucket_key]["total_tokens"] += span_tok
                except Exception:
                    pass

    findings = run_all_token_detectors(spans, cat)
    # Findings are already de-duplicated per span, so this is the net waste. The
    # detectors' own (overlapping) estimates are summed separately for reference.
    estimated_wasted = sum(
        int(f.evidence.get("estimated_wasted_tokens", f.wasted_tokens)) for f in findings
    )
    net_wasted = sum(f.wasted_tokens for f in findings)

    exec_vals = list(exec_tokens.values())
    p50_tokens = int(statistics.median(exec_vals)) if exec_vals else 0

    # Advanced Token Behavior KPI derivations
    if (total_cache_read + total_cache_creation) > 0:
        cache_hit_rate_pct = round(
            (total_cache_read / max(1, total_input_uncached + total_cache_read)) * 100.0,
            1,
        )
    else:
        cache_hit_rate_pct = None

    avg_tokens_per_turn = round(total_tokens / max(1, llm_spans_count), 1) if llm_spans_count > 0 else None

    tot_agent_toks = orchestrator_tokens + subagent_tokens
    subagent_token_ratio_pct = (
        round((subagent_tokens / tot_agent_toks) * 100.0, 1)
        if tot_agent_toks > 0 and subagent_tokens > 0
        else None
    )

    findings_summary: Dict[str, int] = defaultdict(int)
    wf_wasted_tokens: Dict[str, int] = defaultdict(int)
    wf_finding_count: Dict[str, int] = defaultdict(int)
    wf_anomaly_trace: Dict[str, str] = {}
    for f in findings:
        findings_summary[f.finding_type] += 1
        ev_tids = f.evidence.get("trace_ids", [])

        # Preferred: the per-span ledger says exactly which workflow each wasted token belongs to.
        touched: Set[str] = set()
        for sid, wasted in f.waste_by_span.items():
            wf_name = span_id_to_workflow.get(sid)
            if wf_name:
                wf_wasted_tokens[wf_name] += wasted
                touched.add(wf_name)
        if touched:
            for wf_name in touched:
                wf_finding_count[wf_name] += 1
                if ev_tids and wf_name not in wf_anomaly_trace:
                    wf_anomaly_trace[wf_name] = ev_tids[0]
            continue

        # Findings without a ledger (observations, or waste already counted elsewhere):
        # count them against the workflow of their first known evidence span.
        attributed = False
        for sid in f.evidence.get("span_ids", []):
            wf_name = span_id_to_workflow.get(sid)
            if wf_name:
                wf_wasted_tokens[wf_name] += f.wasted_tokens
                wf_finding_count[wf_name] += 1
                attributed = True
                if ev_tids and wf_name not in wf_anomaly_trace:
                    wf_anomaly_trace[wf_name] = ev_tids[0]
                break
        # Last resort: failed-execution findings name their workflow as the component.
        if not attributed:
            comp = f.affected_component or ""
            if comp in tokens_by_workflow:
                wf_wasted_tokens[comp] += f.wasted_tokens
                wf_finding_count[comp] += 1
                if ev_tids and comp not in wf_anomaly_trace:
                    wf_anomaly_trace[comp] = ev_tids[0]

    # Build top workflows sorted by wasted tokens desc
    top_workflows: List[WorkflowSummary] = []
    for wf_name, wf_total in tokens_by_workflow.items():
        wf_estimated = wf_wasted_tokens.get(wf_name, 0)
        # A workflow cannot waste more tokens than it consumed.
        wf_wasted = min(wf_estimated, wf_total)
        waste_pct = round((wf_wasted / max(1, wf_total)) * 100.0, 1) if wf_total > 0 else 0.0
        chosen_sample = (
            wf_anomaly_trace.get(wf_name)
            or wf_error_trace.get(wf_name)
            or wf_sample_trace.get(wf_name)
        )
        top_workflows.append(
            WorkflowSummary(
                workflow_name=wf_name,
                total_tokens=wf_total,
                wasted_tokens=wf_wasted,
                waste_pct=waste_pct,
                execution_count=len(wf_exec_ids.get(wf_name, set())),
                finding_count=wf_finding_count.get(wf_name, 0),
                sample_trace_id=chosen_sample,
                estimated_wasted_tokens=wf_estimated,
                waste_capped=wf_estimated > wf_total,
            )
        )
    top_workflows.sort(key=lambda w: w.wasted_tokens, reverse=True)

    # Headline waste: per workflow (capped as a safeguard), plus waste no workflow could be found for.
    unattributed = max(0, net_wasted - sum(wf_wasted_tokens.values()))
    total_wasted = min(total_tokens, sum(w.wasted_tokens for w in top_workflows) + unattributed)
    useful_tokens = max(0, total_tokens - total_wasted)
    eff_score = round((useful_tokens / max(1, total_tokens)) * 100.0, 1) if total_tokens > 0 else 100.0

    time_series = [
        {
            "timestamp": ts,
            "input_tokens": data["input_tokens"],
            "output_tokens": data["output_tokens"],
            "total_tokens": data["total_tokens"],
        }
        for ts, data in sorted(time_series_map.items())
    ]

    return TokenBreakdownResponse(
        window=window_str,
        total_tokens_analyzed=total_tokens,
        total_wasted_tokens=total_wasted,
        efficiency_score_pct=eff_score,
        tokens_per_execution_p50=p50_tokens,
        total_spans_analyzed=len(spans),
        llm_spans_count=llm_spans_count,
        tokens_by_model=dict(tokens_by_model),
        tokens_by_agent=dict(tokens_by_agent),
        tokens_by_workflow=dict(tokens_by_workflow),
        top_workflows_by_waste=top_workflows[:10],
        token_time_series=time_series,
        findings_summary=dict(findings_summary),
        sampling_notice=f"Analyzed {total_tokens:,} tokens across {len(spans)} spans in the {window_str} window.",
        cache_hit_rate_pct=cache_hit_rate_pct,
        cache_read_tokens=total_cache_read,
        cache_creation_tokens=total_cache_creation,
        avg_tokens_per_turn=avg_tokens_per_turn,
        subagent_token_ratio_pct=subagent_token_ratio_pct,
        orchestrator_tokens=orchestrator_tokens,
        subagent_tokens=subagent_tokens,
        estimated_wasted_tokens=estimated_wasted,
    )



# ─────────────────────────────────────────────────────────────────────────────
# HIERARCHICAL TREE RECONSTRUCTION & DEEP-DIVE
# ─────────────────────────────────────────────────────────────────────────────

OPERATION_TO_KIND_MAP = {
    "chat": "llm",
    "text_completion": "llm",
    "embeddings": "llm",
    "invoke_agent": "agent",
    "create_agent": "agent",
    "execute_tool": "tool",
    "generate_content": "llm",
}


def _resolve_span_kind(op: Optional[str]) -> str:
    if not op:
        return "internal"
    return OPERATION_TO_KIND_MAP.get(str(op).lower(), "internal")


def build_token_annotated_tree(
    flat_spans: List[Dict[str, Any]],
    catalog: Optional[PricingCatalog] = None,
    findings: Optional[List[TokenFinding]] = None,
) -> List[TokenSpanTreeNode]:
    """
    Constructs a nested hierarchical TokenSpanTreeNode tree from flat spans,
    attaching exact token counts and matching finding tags. Strictly no USD.
    """
    cat = catalog or get_pricing_catalog()
    finding_list = findings or []

    span_finding_ids: Dict[str, List[str]] = defaultdict(list)
    span_finding_types: Dict[str, List[str]] = defaultdict(list)
    for f in finding_list:
        evidence_spans = f.evidence.get("span_ids", []) if isinstance(f.evidence, dict) else []
        for sid in evidence_spans:
            if f.finding_id not in span_finding_ids[sid]:
                span_finding_ids[sid].append(f.finding_id)
            if f.finding_type not in span_finding_types[sid]:
                span_finding_types[sid].append(f.finding_type)

    nodes: Dict[str, TokenSpanTreeNode] = {}

    sorted_spans = sorted(
        flat_spans,
        key=lambda s: (s.get("start_ms") or 0, s.get("start_time") or ""),
    )

    for s in sorted_spans:
        sid = s.get("span_id") or ""
        if not sid:
            continue

        attrs = s.get("attributes") or s.get("span_attributes") or {}
        op_name = s.get("operation_name") or attrs.get("gen_ai.operation.name") or s.get("name") or s.get("span_name")
        kind = str(s.get("kind") or _resolve_span_kind(op_name))

        agent_name = s.get("agent_name") or attrs.get("gen_ai.agent.name")
        tool_name = s.get("tool_name") or attrs.get("gen_ai.tool.name")

        raw_st = str(s.get("status") or s.get("status_code") or "ok").lower()
        status = "error" if "err" in raw_st else "ok"

        dur_ms = s.get("duration_ms")
        if dur_ms is None:
            dur_ns = s.get("duration_ns")
            dur_ms = int(dur_ns / 1_000_000) if dur_ns else 0

        raw_m = s.get("request_model") or s.get("response_model") or attrs.get("gen_ai.request.model")
        model = cat.resolve_model(raw_m) or raw_m

        in_tok, out_tok, cache_r, cache_w = _extract_span_tokens(s)
        err_msg = attrs.get("exception.message") or (s.get("error_type") if status == "error" else None)

        node = TokenSpanTreeNode(
            span_id=sid,
            parent_span_id=s.get("parent_span_id") or None,
            trace_id=s.get("trace_id") or "",
            name=s.get("name") or s.get("span_name") or op_name or "span",
            kind=kind,
            status=status,
            start_ms=s.get("start_ms") or 0,
            duration_ms=dur_ms,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_r,
            cache_write_tokens=cache_w,
            wasted_tokens=(in_tok + out_tok) if status == "error" else 0,
            agent_name=agent_name,
            tool_name=tool_name,
            error_message=err_msg,
            prompt_snippet=_get_prompt_snippet(s),
            finding_ids=span_finding_ids.get(sid, []),
            finding_types=span_finding_types.get(sid, []),
            attributes=attrs if isinstance(attrs, dict) else {},
            children=[],
        )
        nodes[sid] = node

    roots: List[TokenSpanTreeNode] = []
    for node in nodes.values():
        parent_id = node.parent_span_id
        if parent_id and parent_id in nodes:
            nodes[parent_id].children.append(node)
        else:
                    roots.append(node)

    return roots


_LLM_ROOT_CAUSE_SYSTEM = """\
You are an AI observability expert analyzing a failed multi-agent workflow execution.
You will receive a structured summary of the error spans from the trace.
Your job is to explain, in 3-5 concise sentences:
  1. What failed and why (based on the exception messages and error types)
  2. Which agent or activity was the root cause
  3. What the likely fix is (retry policy, timeout, prompt fix, downstream dependency, etc.)

Be specific and actionable. Do not repeat the raw data back verbatim. Do not speculate beyond what the data shows.
Respond in plain English, no markdown, no bullet points."""


def _llm_root_cause_analysis(
    spans: List[Dict[str, Any]],
    workflow_name: str,
) -> Optional[str]:
    """
    Routes through `run_remediation_prompt` (in-process `mistralai-agents`) to generate
    a natural-language root-cause explanation for failed traces.

    Invoked only when status=error AND no structural findings were detected.
    Returns None on any failure so callers never need to handle exceptions.
    """
    try:
        from app.services.autofix.codestral_service import run_remediation_prompt

        error_entries = []
        for s in spans:
            attrs = _get_span_attrs(s)
            status = s.get("status_code", "")
            activity_status = attrs.get("gen_ai.activity.status", "")
            is_error = status == "Error" or activity_status == "FAILED"

            exc_msg    = attrs.get("exception.message") or s.get("error_message") or ""
            exc_type   = attrs.get("exception.type")   or s.get("error_type")    or ""
            latency_t  = attrs.get("gen_ai.latency.type", "")
            handoff_r  = attrs.get("gen_ai.agent.handoff.reason", "")
            agent_name = s.get("agent_name") or attrs.get("gen_ai.agent.name") or ""
            activity   = attrs.get("gen_ai.activity.name") or s.get("span_name") or ""
            attempt_n  = attrs.get("agent.metadata.attempt") or attrs.get("gen_ai.agent.retry_attempt") or ""

            if not is_error and not latency_t and not exc_msg:
                continue

            entry_parts = [f"span={s.get('span_id', '')[:8]}"]
            if agent_name:
                entry_parts.append(f"agent={agent_name}")
            if activity:
                entry_parts.append(f"activity={activity}")
            if attempt_n:
                entry_parts.append(f"attempt={attempt_n}")
            if activity_status:
                entry_parts.append(f"status={activity_status}")
            if exc_type:
                entry_parts.append(f"error_type={exc_type}")
            if exc_msg:
                entry_parts.append(f"message={exc_msg[:200]}")
            if latency_t:
                entry_parts.append(f"latency_pattern={latency_t}")
            if handoff_r:
                entry_parts.append(f"handoff_reason={handoff_r[:120]}")

            error_entries.append(" | ".join(entry_parts))

        if not error_entries:
            return None

        payload = (
            f"Workflow: {workflow_name}\n"
            f"Total spans: {len(spans)}, Error spans: {len(error_entries)}\n\n"
            + "\n".join(error_entries[:20])
        )
        return run_remediation_prompt(
            f"Analyze this failed trace:\n\n{payload}",
            instructions=_LLM_ROOT_CAUSE_SYSTEM,
            model_name="mistral-small-latest",
            max_tokens=300,
            temperature=0.2,
        )

    except Exception as exc:
        log.warning("LLM root-cause analysis failed: %s", exc)
        return None



def resolve_and_evaluate_token_deep_dive(
    query_id: str,
    catalog: Optional[PricingCatalog] = None,
) -> TraceTokenDeepDiveResponse:
    """
    Deep-dive execution analysis for any trace_id, span_id, or execution_id:
    1. Resolves query_id to target trace and gathers sibling spans under the same workflow execution.
    2. Runs all 5 token detectors on the unified run payload.
    3. Reconstructs hierarchical TokenSpanTreeNode tree with exact per-span token counts and finding tags.
    """
    from app.services.telemetry.trace_service import _fetch_raw_traces

    cat = catalog or get_pricing_catalog()
    clean_id = query_id.strip()

    raw_traces = _fetch_raw_traces()
    target_trace_id: Optional[str] = None
    target_exec_id: Optional[str] = None
    target_wf_name: Optional[str] = None

    # 1. Direct match on trace_id
    for t in raw_traces:
        if t.get("trace_id") == clean_id:
            target_trace_id = clean_id
            target_wf_name = t.get("workflow_name")
            break

    # 2. Check if clean_id is an execution_id
    if not target_trace_id:
        for t in raw_traces:
            if t.get("execution_id") == clean_id or t.get("workflow_execution_id") == clean_id:
                target_trace_id = t.get("trace_id")
                target_exec_id = clean_id
                target_wf_name = t.get("workflow_name")
                break

    # 3. Fallback to assuming clean_id is trace_id
    if not target_trace_id:
        target_trace_id = clean_id

    try:
        primary_spans = fetch_spans_raw(target_trace_id)
    except Exception as exc:
        log.warning("Could not fetch spans for %s: %s", target_trace_id, exc)
        primary_spans = []

    if not primary_spans and clean_id != target_trace_id:
        try:
            primary_spans = fetch_spans_raw(clean_id)
            target_trace_id = clean_id
        except Exception:
            pass

    if not primary_spans:
        raise ValueError(f"Trace or execution ID '{query_id}' not found or contains no spans.")

    all_spans_map: Dict[str, Dict[str, Any]] = {}
    for s in primary_spans:
        sid = s.get("span_id")
        if sid:
            s["trace_id"] = target_trace_id
            all_spans_map[sid] = s
            if not target_exec_id:
                attrs = _get_span_attrs(s)
                target_exec_id = (
                    attrs.get("gen_ai.workflow.execution_id")
                    or attrs.get("document.id")
                    or attrs.get("claim.id")
                )

    # If execution_id is known, fetch sibling spans
    if target_exec_id:
        for t in raw_traces:
            t_id = t.get("trace_id")
            if not t_id or t_id == target_trace_id:
                continue
            t_exec = t.get("execution_id") or t.get("workflow_execution_id")
            if t_exec == target_exec_id:
                try:
                    s_spans = fetch_spans_raw(t_id)
                    for s in s_spans:
                        sid = s.get("span_id")
                        if sid and sid not in all_spans_map:
                            s["trace_id"] = t_id
                            all_spans_map[sid] = s
                except Exception:
                    pass

    unified_spans = list(all_spans_map.values())

    # Propagate workflow_name to all spans in the execution
    if target_wf_name:
        for s in unified_spans:
            if not s.get("workflow_name"):
                s["workflow_name"] = target_wf_name

    findings = run_all_token_detectors(unified_spans, cat)
    tree = build_token_annotated_tree(unified_spans, cat, findings)

    total_in = sum(_extract_span_tokens(s)[0] for s in unified_spans)
    total_out = sum(_extract_span_tokens(s)[1] for s in unified_spans)
    total_tok = total_in + total_out
    wasted_tok = sum(f.wasted_tokens for f in findings)
    useful_tok = max(0, total_tok - wasted_tok)
    eff_score = round((useful_tok / max(1, total_tok)) * 100.0, 1) if total_tok > 0 else 100.0

    durations = [s.get("duration_ms") or int((s.get("duration_ns") or 0) / 1_000_000) for s in unified_spans]
    total_dur = sum(durations)

    # Workflow name and status
    first_span = unified_spans[0] if unified_spans else {}
    wf_name = (
        target_wf_name
        or first_span.get("workflow_name")
        or _get_span_attrs(first_span).get("gen_ai.workflow.name")
        or "workflow-execution"
    )
    status = "error" if any(s.get("status_code") == "Error" for s in unified_spans) else "ok"

    return TraceTokenDeepDiveResponse(
        query_id=query_id,
        resolved_trace_id=target_trace_id,
        execution_id=target_exec_id,
        workflow_name=wf_name,
        status=status,
        total_spans=len(unified_spans),
        total_duration_ms=total_dur,
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_tokens=total_tok,
        wasted_tokens=wasted_tok,
        efficiency_score_pct=eff_score,
        findings=findings,
        tree=tree,
        sampling_notice=f"Analyzed {len(unified_spans)} spans in trace/execution {target_trace_id}.",
    )

# ── Verbal diagnosis helpers per finding type ─────────────────────────────────

_VERBAL_DIAGNOSIS_TEMPLATES: Dict[str, str] = {
    "RUNAWAY_RETRIES": (
        "The activity '{component}' entered a retry loop after its first attempt failed. "
        "The agent attempted the same operation {retry_count} time(s) without changing the underlying parameters, "
        "exhausting {wasted_tokens:,} tokens on redundant work. "
        "Each retry re-sent the full prompt context without any corrective change, making the loop unproductive."
    ),
    "FAILED_EXECUTIONS": (
        "The activity '{component}' failed terminally — the execution did not recover. "
        "All tokens consumed in the failed path ({wasted_tokens:,}) were wasted because no useful output was produced. "
        "The error occurred at span '{span_name}' with status 'Error'."
    ),
    "EXPENSIVE_PROMPT": (
        "The activity '{component}' is using a disproportionately large prompt context. "
        "At the 95th percentile the prompt consumed {token_p95:,} tokens — {p95_p50_ratio:.1f}x the median ({token_p50:,} tokens). "
        "This indicates unbounded context accumulation: the system prompt or conversation history is growing "
        "without pruning between calls."
    ),
    "REDUNDANT_CALLS": (
        "The activity '{component}' made duplicate LLM calls with identical or near-identical prompt content. "
        "{wasted_tokens:,} tokens were burned re-computing outputs that were already available from a prior call "
        "in the same execution. The duplicate calls share the same canonical prompt hash."
    ),
    "OVER_PROVISIONED_MODEL": (
        "The activity '{component}' is using a high-capacity model for a task that does not require it. "
        "The token ratio (input >> output) and the absence of tool calls suggest a simple extraction or classification task. "
        "A smaller, faster model would produce equivalent results at significantly lower token cost."
    ),
    "CONTEXT_GROWTH_LEAK": (
        "The context window for '{component}' is monotonically growing across consecutive turns. "
        "Input tokens grew from {min_tokens:,} to {max_tokens:,} tokens over {turns} turns "
        "without any pruning or summarisation — a classic unbounded history accumulation pattern."
    ),
    "TOOL_CALL_AMPLIFICATION": (
        "The tool return payload in '{component}' is dominating the LLM prompt. "
        "Tool output accounts for an estimated {tool_ratio_pct:.0f}% of the total input context, "
        "which exceeds the safe amplification threshold. The tool is returning far more data than the LLM "
        "actually needs to answer the user's request."
    ),
    "CACHE_COLLAPSE": (
        "The KV cache for '{component}' collapsed between turns. "
        "The cache was warm ({warm_tokens:,} cache-read tokens on turn {warm_turn}), "
        "then dropped to {cold_tokens:,} on turn {cold_turn}. "
        "This happens when the prefix of the prompt changes (e.g., the system prompt was modified, "
        "conversation history was reordered, or a new session was opened without restoring the cache prefix)."
    ),
}

_VERBAL_FIX_TEMPLATES: Dict[str, str] = {
    "RUNAWAY_RETRIES": (
        "1. Add a max-retry cap: set `max_attempts = 3` (or 2) in the activity's retry policy and immediately raise a non-retriable error on schema/validation failures. "
        "2. Before each retry, apply a corrective prompt prefix that tells the agent what the previous attempt returned and what it should change. "
        "3. On the final attempt failure, route to a human-review queue rather than retrying indefinitely."
    ),
    "FAILED_EXECUTIONS": (
        "1. Add a try/except around the activity call and emit a structured error span with `gen_ai.activity.status = FAILED` and the exception type + message. "
        "2. If the failure is recoverable (network timeout, temporary unavailability), wrap in a bounded retry with exponential backoff (max 2 retries, 1 s / 2 s delays). "
        "3. If the failure is deterministic (schema mismatch, authorisation error), fail fast and do not retry — return a terminal error response to the orchestrator."
    ),
    "EXPENSIVE_PROMPT": (
        "1. Implement a sliding-window conversation history: keep only the last N=5 turns in the messages array instead of the full history. "
        "2. For long system prompts (> 2,000 tokens), split the static instructions from the dynamic context and pass the static part once at session start. "
        "3. Enable Mistral's prefix caching by ensuring your system prompt is always the first message and is byte-identical across calls within a session."
    ),
    "REDUNDANT_CALLS": (
        "1. Add a per-execution cache keyed on the canonical prompt hash (SHA-256 of system + user content, ignoring timestamps). "
        "2. Before calling the LLM, check if the same request was already answered in this execution and return the cached result. "
        "3. If multiple agents need the same information, compute it once at the orchestrator level and pass the result as a shared context variable."
    ),
    "OVER_PROVISIONED_MODEL": (
        "1. Switch this activity from `mistral-large-latest` (or equivalent) to `mistral-small-latest` or `open-mistral-nemo` for extraction and classification tasks. "
        "2. Reserve large models only for activities that require complex multi-step reasoning, code generation, or synthesis across many sources. "
        "3. Add a model-routing check: if `input_tokens > 2 × output_tokens` and no tools are used, downgrade the model tier automatically."
    ),
    "CONTEXT_GROWTH_LEAK": (
        "1. After each LLM turn, apply context pruning: summarise turns older than N=5 into a single 'conversation summary' token block and discard the raw turn messages. "
        "2. Set a hard context ceiling (e.g., 8,000 tokens). When the assembled prompt exceeds the ceiling, trigger the summarisation step before proceeding. "
        "3. Monitor `input_tokens` per turn in your OTel spans — add an alert if the value grows monotonically for 3+ consecutive turns."
    ),
    "TOOL_CALL_AMPLIFICATION": (
        "1. Trim tool return payloads before they are injected into the LLM context: extract only the fields the agent's system prompt says it needs, discard the rest. "
        "2. Add a `max_tool_response_tokens` guard: if the serialised tool result exceeds N tokens, truncate with a `[...truncated]` marker and a pointer to the full data. "
        "3. For structured data (JSON arrays, database rows), return a count + sample rather than the full dataset unless the agent explicitly requests more."
    ),
    "CACHE_COLLAPSE": (
        "1. Ensure the system prompt is byte-identical across all turns in a session — even a single character change will bust the KV cache. "
        "2. Never reorder messages in the conversation history array; Mistral's prefix cache is prefix-sensitive. "
        "3. If you need to inject dynamic data into the system prompt (user name, current date), move it to the first `user` message instead, so the static system prompt stays cacheable. "
        "4. When opening a new session for an ongoing task, pass `session_id` or a stable `document_id` header so the model can restore the cache prefix."
    ),
}


def _build_verbal_diagnosis(finding: TokenFinding, matching_span: Optional[Dict[str, Any]] = None) -> str:
    """Generate a contextualised verbal diagnosis using the finding type template."""
    tpl = _VERBAL_DIAGNOSIS_TEMPLATES.get(finding.finding_type, "")
    evidence = finding.evidence or {}
    span_name = (matching_span or {}).get("span_name", finding.affected_component) if matching_span else finding.affected_component

    subs: Dict[str, Any] = {
        "component": finding.affected_component,
        "span_name": span_name,
        "wasted_tokens": finding.wasted_tokens,
        "retry_count": len(evidence.get("retry_attempt_numbers", [])),
        "token_p50": finding.token_p50 or 0,
        "token_p95": finding.token_p95 or 0,
        "p95_p50_ratio": finding.p95_p50_ratio or 1.0,
        "min_tokens": evidence.get("min_tokens", 0),
        "max_tokens": evidence.get("max_tokens", 0),
        "turns": evidence.get("turns", 0),
        "tool_ratio_pct": evidence.get("tool_ratio_pct", 0) * 100 if evidence.get("tool_ratio_pct") else 0,
        "warm_tokens": evidence.get("warm_cache_tokens", 0),
        "cold_tokens": evidence.get("cold_cache_tokens", 0),
        "warm_turn": evidence.get("warm_turn_index", "?"),
        "cold_turn": evidence.get("cold_turn_index", "?"),
    }
    try:
        return tpl.format(**subs) if tpl else f"Token inefficiency detected in {finding.affected_component}."
    except (KeyError, ValueError):
        return f"Token inefficiency detected in {finding.affected_component}: {finding.projection_basis}"


def _build_verbal_fix(finding: TokenFinding) -> str:
    """Generate a contextualised verbal fix using the finding type template."""
    tpl = _VERBAL_FIX_TEMPLATES.get(finding.finding_type, "")
    if tpl:
        return tpl
    return finding.remediation_hint


def _correlate_finding_to_span(
    finding: TokenFinding,
    all_spans: List[Dict[str, Any]],
    workflow_start_ms: int,
) -> Optional[Dict[str, Any]]:
    """
    Find the best matching span for a given finding.
    Tries to match on span_ids from evidence, then falls back to component name matching.
    Returns span dict enriched with 'offset_ms'.
    """
    evidence = finding.evidence or {}
    span_ids = evidence.get("span_ids", [])

    if span_ids:
        for span in all_spans:
            if span.get("span_id") in span_ids:
                start_ms = span.get("start_ms") or int((span.get("start_time_ns") or 0) / 1_000_000)
                span["offset_ms"] = max(0, start_ms - workflow_start_ms) if workflow_start_ms else 0
                return span

    # Fallback: component name match
    component = finding.affected_component
    for span in all_spans:
        span_name = span.get("span_name", "") or span.get("name", "")
        agent_name = span.get("agent_name", "") or ""
        if component.lower() in span_name.lower() or component.lower() in agent_name.lower():
            start_ms = span.get("start_ms") or int((span.get("start_time_ns") or 0) / 1_000_000)
            span["offset_ms"] = max(0, start_ms - workflow_start_ms) if workflow_start_ms else 0
            return span

    return None


def _llm_executive_summary(
    workflow_name: str,
    issues: List[PinpointedIssueDetail],
    total_wasted_tokens: int,
    efficiency_pct: float,
) -> Optional[str]:
    """
    Routes through `run_remediation_prompt` (in-process `mistralai-agents`) to generate
    a conversational 3-4 sentence executive summary for a token bulk diagnosis.
    Returns None on any failure so the caller can fall back to a deterministic summary.
    """
    try:
        from app.services.autofix.codestral_service import run_remediation_prompt

        issue_lines = "\n".join(
            f"  {i.step_index}. [{i.severity}] {i.finding_type} in {i.affected_component} — {i.wasted_tokens:,} tokens wasted"
            for i in issues
        )
        prompt = (
            f"You are a technical observability analyst. "
            f"A workflow named '{workflow_name}' has just been analyzed and {len(issues)} issues were found. "
            f"Overall token efficiency: {efficiency_pct:.1f}% ({total_wasted_tokens:,} tokens wasted).\n\n"
            f"Issues detected (in execution order):\n{issue_lines}\n\n"
            f"Write a clear 3-4 sentence executive summary in plain English (no markdown, no bullet points, no code). "
            f"Explain: (1) what the workflow does, (2) what the main chain of failures looks like, "
            f"(3) the most urgent fix. Be direct and specific."
        )

        return run_remediation_prompt(
            prompt,
            instructions="You are a technical observability analyst writing concise plain-English summaries.",
            model_name="mistral-small-latest",
            max_tokens=250,
            temperature=0.3,
        )
    except Exception as exc:
        log.debug("LLM executive summary generation failed: %s", exc)
        return None



def _deterministic_executive_summary(
    workflow_name: str,
    issues: List[PinpointedIssueDetail],
    total_wasted_tokens: int,
    efficiency_pct: float,
) -> str:
    """Fallback deterministic executive summary when LLM is unavailable."""
    critical = [i for i in issues if i.severity == "CRITICAL"]
    high = [i for i in issues if i.severity == "HIGH"]
    types = list(dict.fromkeys(i.finding_type for i in issues))  # ordered unique

    main_issue = critical[0] if critical else (high[0] if high else issues[0])
    type_summary = " + ".join(types[:3]) + (" + more" if len(types) > 3 else "")

    return (
        f"The workflow '{workflow_name}' has {len(issues)} token efficiency issue(s) detected: {type_summary}. "
        f"The most urgent issue is '{main_issue.title}' in {main_issue.affected_component} "
        f"(severity: {main_issue.severity}, {main_issue.wasted_tokens:,} tokens wasted). "
        f"Overall token efficiency is {efficiency_pct:.1f}% — "
        f"{total_wasted_tokens:,} tokens were consumed without producing useful output. "
        f"All {len(issues)} issues are listed below with exact locations and verbal fixes."
    )


def _build_path_narrative(
    workflow_name: str,
    issues: List[PinpointedIssueDetail],
    total_spans: int,
) -> str:
    """
    Build a chronological step-by-step workflow path narrative annotating where issues occur.
    """
    lines = [
        f"Workflow '{workflow_name}' executed across {total_spans} spans. "
        f"The following steps in the execution path produced token inefficiencies:"
    ]
    for issue in sorted(issues, key=lambda x: x.step_index):
        offset_str = f" [+{issue.offset_ms}ms]" if issue.offset_ms is not None else ""
        agent_str = f" (agent: {issue.agent_name})" if issue.agent_name else ""
        lines.append(
            f"  Step {issue.step_index}{offset_str}: [{issue.severity}] {issue.finding_type} "
            f"at '{issue.affected_component}'{agent_str} — {issue.wasted_tokens:,} tokens wasted."
        )
    return "\n".join(lines)


def _build_unified_verbal_fix(issues: List[PinpointedIssueDetail]) -> str:
    """
    Consolidate all verbal fixes into a single ordered action plan for the next run.
    """
    lines = [
        "To achieve a clean run with no detected inefficiencies, apply the following changes in order:"
    ]
    step = 1
    seen_types: Set[str] = set()
    for issue in sorted(issues, key=lambda x: (["CRITICAL", "HIGH", "MEDIUM", "LOW"].index(x.severity), x.step_index)):
        if issue.finding_type not in seen_types:
            seen_types.add(issue.finding_type)
            lines.append(f"\n--- Fix {step}: {issue.finding_type} in '{issue.affected_component}' ---")
            lines.append(issue.verbal_fix)
            step += 1
        else:
            lines.append(f"\n[Same fix applies to duplicate {issue.finding_type} at '{issue.affected_component}'.]")
    return "\n".join(lines)


def _build_markdown_report(
    workflow_name: str,
    trace_id: str,
    status: str,
    total_spans: int,
    total_wasted_tokens: int,
    efficiency_pct: float,
    executive_summary: str,
    path_narrative: str,
    issues: List[PinpointedIssueDetail],
    unified_fix: str,
) -> str:
    """Build a complete pre-formatted Markdown report for clipboard copy."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        f"# Workflow Diagnosis Report — {workflow_name}",
        "",
        f"**Generated:** {now}  ",
        f"**Trace ID:** `{trace_id}`  ",
        f"**Status:** `{status}` | **Spans:** {total_spans} | **Efficiency:** {efficiency_pct:.1f}%  ",
        f"**Token Waste:** {total_wasted_tokens:,} tokens across {len(issues)} detected issue(s)",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        executive_summary,
        "",
        "---",
        "",
        "## Execution Path Narrative",
        "",
        path_narrative,
        "",
        "---",
        "",
        "## Pinpointed Issues & Verbal Fixes",
        "",
    ]
    for issue in sorted(issues, key=lambda x: x.step_index):
        lines += [
            f"### Step {issue.step_index} — [{issue.severity}] {issue.title}",
            "",
            "| Field | Value |",
            "|-------|-------|",
            f"| Finding Type | `{issue.finding_type}` |",
            f"| Component | `{issue.affected_component}` |",
        ]
        if issue.span_id:
            lines.append(f"| Span ID | `{issue.span_id}` |")
        if issue.span_name:
            lines.append(f"| Span Name | `{issue.span_name}` |")
        if issue.agent_name:
            lines.append(f"| Agent | `{issue.agent_name}` |")
        if issue.offset_ms is not None:
            lines.append(f"| Offset in Execution | `+{issue.offset_ms}ms` |")
        if issue.duration_ms is not None:
            lines.append(f"| Duration | `{issue.duration_ms}ms` |")
        lines += [
            f"| Wasted Tokens | `{issue.wasted_tokens:,}` |",
            "",
            "**Verbal Diagnosis:**  ",
            issue.verbal_diagnosis,
            "",
            "**Verbal Fix:**  ",
            issue.verbal_fix,
            "",
        ]
        if issue.evidence_summary:
            ev_items = [f"  - `{k}`: `{v}`" for k, v in list(issue.evidence_summary.items())[:8]]
            lines += ["**Evidence:**", ""] + ev_items + [""]
        lines.append("---")
        lines.append("")

    lines += [
        "## Unified Remediation Blueprint",
        "",
        unified_fix,
        "",
        "---",
        "*Report generated by the Token Efficiency Agent — Mistral Observability Suite*",
    ]
    return "\n".join(lines)


def generate_workflow_bulk_diagnosis(query_id: str) -> WorkflowHolisticDiagnosisResponse:
    """
    Generate a holistic bulk diagnosis for all findings in a single workflow execution.

    Reuses resolve_and_evaluate_token_deep_dive() to get findings + span tree,
    then correlates each finding to its exact span, generates contextualised verbal
    diagnoses and verbal fixes, and compiles a complete Markdown developer report.

    The executive summary uses Mistral-small if available, with a deterministic fallback.
    """
    dive = resolve_and_evaluate_token_deep_dive(query_id=query_id)
    findings = dive.findings
    all_spans = [
        {
            "span_id": node.span_id,
            "span_name": node.name,
            "agent_name": node.agent_name,
            "start_ms": node.start_ms,
            "duration_ms": node.duration_ms,
        }
        for node in _flatten_tree_nodes(dive.tree)
    ]

    # Determine workflow start time from the earliest span
    start_times = [s["start_ms"] for s in all_spans if s.get("start_ms")]
    workflow_start_ms = min(start_times) if start_times else 0

    # Sort findings chronologically by their first matching span's start time
    def _finding_offset(f: TokenFinding) -> int:
        span = _correlate_finding_to_span(f, all_spans, workflow_start_ms)
        return span.get("offset_ms", 999_999) if span else 999_999

    sorted_findings = sorted(findings, key=_finding_offset)

    # Build pinpointed issue details
    pinpointed: List[PinpointedIssueDetail] = []
    for idx, finding in enumerate(sorted_findings, start=1):
        matching_span = _correlate_finding_to_span(finding, all_spans, workflow_start_ms)
        verbal_diag = _build_verbal_diagnosis(finding, matching_span)
        verbal_fix = _build_verbal_fix(finding)

        # Build condensed evidence summary
        evidence = finding.evidence or {}
        evidence_summary: Dict[str, Any] = {}
        for key in ("span_ids", "trace_ids", "error_types", "terminal_attempts",
                    "baseline_tokens", "retry_attempt_numbers", "prompt_snippet",
                    "min_tokens", "max_tokens", "turns", "tool_ratio_pct",
                    "warm_cache_tokens", "cold_cache_tokens"):
            if key in evidence and evidence[key] is not None:
                val = evidence[key]
                # Trim lists to first 5 for readability
                if isinstance(val, list):
                    val = val[:5]
                elif isinstance(val, str) and len(val) > 200:
                    val = val[:200] + "..."
                evidence_summary[key] = val

        pinpointed.append(PinpointedIssueDetail(
            step_index=idx,
            finding_id=finding.finding_id,
            finding_type=finding.finding_type,
            severity=finding.severity,
            title=finding.title,
            affected_component=finding.affected_component,
            span_id=matching_span["span_id"] if matching_span else None,
            span_name=matching_span["span_name"] if matching_span else None,
            agent_name=matching_span["agent_name"] if matching_span else None,
            offset_ms=matching_span.get("offset_ms") if matching_span else None,
            duration_ms=matching_span.get("duration_ms") if matching_span else None,
            wasted_tokens=finding.wasted_tokens,
            verbal_diagnosis=verbal_diag,
            verbal_fix=verbal_fix,
            evidence_summary=evidence_summary,
        ))

    # Generate executive summary (LLM with deterministic fallback)
    llm_summary = _llm_executive_summary(
        dive.workflow_name, pinpointed, dive.wasted_tokens, dive.efficiency_score_pct
    ) if findings else None
    executive_summary = llm_summary or _deterministic_executive_summary(
        dive.workflow_name, pinpointed, dive.wasted_tokens, dive.efficiency_score_pct
    )

    path_narrative = _build_path_narrative(dive.workflow_name, pinpointed, dive.total_spans)
    unified_fix = _build_unified_verbal_fix(pinpointed) if pinpointed else "No issues detected. This workflow execution is token-efficient."
    md_report = _build_markdown_report(
        workflow_name=dive.workflow_name,
        trace_id=dive.resolved_trace_id,
        status=dive.status,
        total_spans=dive.total_spans,
        total_wasted_tokens=dive.wasted_tokens,
        efficiency_pct=dive.efficiency_score_pct,
        executive_summary=executive_summary,
        path_narrative=path_narrative,
        issues=pinpointed,
        unified_fix=unified_fix,
    )

    return WorkflowHolisticDiagnosisResponse(
        trace_id=dive.resolved_trace_id,
        workflow_name=dive.workflow_name,
        status=dive.status,
        total_spans=dive.total_spans,
        total_wasted_tokens=dive.wasted_tokens,
        efficiency_score_pct=dive.efficiency_score_pct,
        issue_count=len(pinpointed),
        executive_summary=executive_summary,
        path_narrative=path_narrative,
        pinpointed_issues=pinpointed,
        unified_verbal_fix=unified_fix,
        markdown_report=md_report,
    )


def _flatten_tree_nodes(tree: List[TokenSpanTreeNode]) -> List[TokenSpanTreeNode]:
    """Flatten a tree of TokenSpanTreeNode into a flat list for span lookups."""
    result: List[TokenSpanTreeNode] = []
    stack = list(tree)
    while stack:
        node = stack.pop(0)
        result.append(node)
        stack = list(node.children) + stack
    return result
