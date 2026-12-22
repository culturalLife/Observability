"""
common.py
---------
Shared engine behind the trace seeder run files (runs/NN_*.py).

A run file calls run_batch() with a workflow name, a trace count and the positions
that should fail. run_batch() then:
  1. Plans the traces: a span tree per trace, timestamped across the minutes
     leading up to "now" so a batch does not land on one instant.
  2. Uploads them to the Mistral Observability OTLP endpoint, one trace at a time.
  3. Reads them back through the same search API the backend uses.
  4. Records the trace ids in manifest.json, which also blocks an accidental re-run.

Spans are fully synthetic: no model or tool is called and no tokens are spent.

Endpoint resolution: --endpoint, else MISTRAL_OTLP_TRACES_ENDPOINT, else
{MISTRAL_BASE_URL}/telemetry/v1/traces. Credentials come from backend/.env.

Flags (every run file accepts them):
  --dry-run            print the planned traces, send nothing
  --endpoint URL       override the OTLP traces endpoint
  --spread-minutes N   spread the batch over the last N minutes (default 90)
  --no-verify          skip the read-back check
  --force              send even if this run id is already in manifest.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from workflows import WORKFLOWS, Failure, Slowdown, Step, Workflow

SEEDER_DIR = Path(__file__).resolve().parent
BACKEND_ENV = SEEDER_DIR.parent.parent / "backend" / ".env"
MANIFEST_PATH = SEEDER_DIR / "manifest.json"

# Matches the service name the Mistral SDK exporter stamps on the existing traces.
SERVICE_NAME = "mistralai_sdk"
SCOPE_NAME = "trace-seeder"
ENVIRONMENT = "production"

DEFAULT_SPREAD_MINUTES = 90
# A healthy trace occasionally has one slow step, so latency charts are not flat.
_SLOW_STEP_CHANCE = 0.08
_VERIFY_TIMEOUT_S = 90
_VERIFY_POLL_S = 10

ErrorInfo = Tuple[str, str, str]  # (exception type, message, stacktrace)


@dataclass
class PlannedSpan:
    """One span of a planned trace. Times are milliseconds from the trace start."""
    name: str
    start_ms: int
    end_ms: int
    attributes: Dict[str, Any]
    kind: str = "internal"  # "internal" | "client"
    error: Optional[ErrorInfo] = None
    children: List["PlannedSpan"] = field(default_factory=list)


@dataclass
class PlannedTrace:
    workflow: str
    execution_id: str
    root: PlannedSpan
    failure: Optional[str]
    input_tokens: int
    output_tokens: int
    slow: Optional[str] = None
    start_ns: int = 0

    @property
    def status(self) -> str:
        if self.failure:
            return f"ERROR ({self.failure})"
        return f"ok, slow ({self.slow})" if self.slow else "ok"

    @property
    def duration_ms(self) -> int:
        return self.root.end_ms

    @property
    def span_count(self) -> int:
        def count(span: PlannedSpan) -> int:
            return 1 + sum(count(c) for c in span.children)
        return count(self.root)


# ── Planning ──────────────────────────────────────────────────────────────────

def _fmt(template: str, case: Dict[str, str]) -> str:
    return template.format(**case)


def _fmt_dict(template: Dict[str, str], case: Dict[str, str]) -> str:
    return json.dumps({k: _fmt(v, case) for k, v in template.items()})


def _messages(*turns: Tuple[str, str]) -> str:
    """(role, text) turns → the JSON message format the Mistral SDK records on chat spans."""
    return json.dumps([{"role": role, "parts": [{"type": "text", "content": text}]} for role, text in turns])


def _error(wf: Workflow, step: Step, failure: Failure, case: Dict[str, str], rng: random.Random) -> ErrorInfo:
    message = _fmt(failure.message, case)
    stacktrace = (
        "Traceback (most recent call last):\n"
        f'  File "{wf.source_file}", line {failure.line or rng.randint(40, 260)}, in {step.activity}\n'
        f"    {failure.code_line}\n"
        f"{failure.exc_type}: {message}"
    )
    return failure.exc_type, message, stacktrace


def _error_attributes(error: ErrorInfo, http_status: Optional[int] = None) -> Dict[str, Any]:
    """Span attributes for a failure. `http_status` is set only on the span of the failing call."""
    exc_type, message, stacktrace = error
    attrs: Dict[str, Any] = {
        "exception.type": exc_type,
        "exception.message": message,
        "exception.stacktrace": stacktrace,
        "gen_ai.activity.status": "FAILED",
    }
    if http_status is not None:
        attrs["http.response.status_code"] = http_status
        attrs["error.type"] = str(http_status)
    return attrs


def _plan_step(
    wf: Workflow,
    step: Step,
    case: Dict[str, str],
    base: Dict[str, Any],
    rng: random.Random,
    start_ms: int,
    scale: float,
    failure: Optional[Failure],
    slowdown: Optional[Slowdown],
    handoff: Dict[str, Any],
) -> Tuple[PlannedSpan, int, int]:
    """Plans one agent step. Returns (agent span, input tokens, output tokens)."""
    t = start_ms + rng.randint(3, 15)
    children: List[PlannedSpan] = []
    error: Optional[ErrorInfo] = None
    in_tok = out_tok = 0

    def run_tools() -> None:
        nonlocal t, error
        for tool in step.tools:
            failing = failure is not None and failure.where == "tool" and failure.tool == tool.name
            stalled = slowdown is not None and slowdown.tool == tool.name
            attempts = failure.attempts if failing else 1
            for attempt in range(1, attempts + 1):
                if failing:
                    duration = rng.randint(*failure.ms)
                elif stalled:
                    duration = rng.randint(*slowdown.ms)
                else:
                    duration = int(rng.randint(*tool.ms) * scale)
                attrs = {
                    **base,
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": tool.name,
                    "gen_ai.tool.call.arguments": _fmt_dict(tool.args, case),
                    "gen_ai.agent.name": step.agent,
                }
                tool_error = None
                if failing:
                    tool_error = _error(wf, step, failure, case, rng)
                    attrs.update(_error_attributes(tool_error, failure.http_status))
                    if attempts > 1:
                        attrs["gen_ai.agent.retry_attempt"] = attempt
                else:
                    attrs["gen_ai.tool.result"] = _fmt_dict(tool.result, case)
                    attrs["gen_ai.activity.status"] = "SUCCESS"
                    if stalled:
                        attrs["gen_ai.latency.type"] = slowdown.latency_type
                children.append(PlannedSpan(f"tool_{tool.name}", t, t + duration, attrs, error=tool_error))
                t += duration
                if failing and attempt < attempts:
                    t += 500 * 2 ** (attempt - 1)  # exponential backoff before the retry
                else:
                    t += rng.randint(2, 12)
            if failing:
                error = tool_error
                return

    def run_chat() -> None:
        nonlocal t, error, in_tok, out_tok
        failing = failure is not None and failure.where == "chat"
        after = failure if (failure is not None and failure.where == "after_chat") else None
        dragging = slowdown is not None and slowdown.tool is None
        truncated = after is not None and after.finish_reason == "length"
        output = _fmt(step.output, case)
        chat_error = None

        for _ in range(after.chat_attempts if after else 1):
            call_in = (failure.input_tokens or rng.randint(*step.in_tok)) if failing else rng.randint(*step.in_tok)
            if failing:
                call_out, duration = 0, rng.randint(*failure.ms)
            elif dragging:
                call_out, duration = rng.randint(*(slowdown.output_tokens or step.out_tok)), rng.randint(*slowdown.ms)
            else:
                call_out, duration = rng.randint(*step.out_tok), int(rng.randint(*step.llm_ms) * scale)
            if truncated:
                call_out = after.output_tokens or call_out

            attrs = {
                **base,
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "mistral_ai",
                "gen_ai.system": "mistral_ai",
                "gen_ai.request.model": step.model,
                "gen_ai.request.temperature": 0.2,
                "gen_ai.agent.name": step.agent,
                "gen_ai.usage.input_tokens": call_in,
                "gen_ai.usage.output_tokens": call_out,
                "gen_ai.input.messages": _messages(("system", step.system), ("user", _fmt(step.prompt, case))),
            }
            if failing:
                chat_error = _error(wf, step, failure, case, rng)
                attrs.update(_error_attributes(chat_error, failure.http_status))
            else:
                finish_reason = after.finish_reason if (after and after.finish_reason) else "stop"
                attrs["gen_ai.response.model"] = step.model
                attrs["gen_ai.response.finish_reasons"] = [finish_reason]
                # A truncated answer stops half-way through the expected output.
                attrs["gen_ai.output.messages"] = _messages(
                    ("assistant", output[: len(output) // 2] if truncated else output)
                )
                if truncated:
                    attrs["gen_ai.request.max_tokens"] = call_out
                if dragging:
                    attrs["gen_ai.latency.type"] = slowdown.latency_type
            children.append(PlannedSpan(f"chat {step.model}", t, t + duration, attrs, kind="client", error=chat_error))
            t += duration + rng.randint(2, 12)
            in_tok += call_in
            out_tok += call_out

        if failing:
            error = chat_error
        elif after is not None:
            error = _error(wf, step, after, case, rng)

    if failure is not None and failure.where == "before_chat":
        error = _error(wf, step, failure, case, rng)
        t += rng.randint(*failure.ms)
    else:
        phases = (run_tools, run_chat) if step.tools_first else (run_chat, run_tools)
        for phase in (p for p in phases if step.llm or p is not run_chat):
            phase()
            if error is not None:
                break

    attrs = {
        **base,
        **handoff,
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": step.agent,
        "gen_ai.activity.name": step.activity,
    }
    if error is not None:
        attrs.update(_error_attributes(error))
    else:
        attrs["gen_ai.activity.status"] = "SUCCESS"
        attrs["gen_ai.activity.result"] = _fmt(step.output, case)
        if slowdown is not None:
            attrs["gen_ai.latency.type"] = slowdown.latency_type

    span = PlannedSpan(f"agent_{step.agent.lower()}_{step.activity}", start_ms, t, attrs, error=error, children=children)
    return span, in_tok, out_tok


def _cases_for(wf: Workflow, failure: Optional[Failure]) -> Tuple[Dict[str, str], ...]:
    """Cases a run may use: a failure with `case_where` picks its matching cases; other runs avoid them."""
    if failure is not None and failure.case_where:
        key, value = failure.case_where
        return tuple(c for c in wf.cases if c.get(key) == value)
    excluded = [f.case_where for f in wf.failures.values() if f.case_where]
    return tuple(c for c in wf.cases if not any(c.get(k) == v for k, v in excluded)) or wf.cases


def plan_trace(
    wf: Workflow,
    rng: random.Random,
    failure_key: Optional[str] = None,
    slow_key: Optional[str] = None,
) -> PlannedTrace:
    """
    Plans one run of `wf`. With `failure_key`, the run stops at the failing step.
    With `slow_key`, the run succeeds but one call takes far longer than normal.
    """
    failure = wf.failures[failure_key] if failure_key else None
    slowdown = wf.slowdowns[slow_key] if slow_key else None
    case = rng.choice(_cases_for(wf, failure))
    execution_id = f"{wf.id_prefix}-{rng.getrandbits(32):08x}"
    base = {
        "gen_ai.workflow.name": wf.name,
        "gen_ai.workflow.execution_id": execution_id,
        "gen_ai.conversation.id": execution_id,
    }

    steps = [s for s in wf.steps if s.chance >= 1.0 or rng.random() < s.chance]
    mildly_slow = failure is None and slowdown is None and rng.random() < _SLOW_STEP_CHANCE
    slow_step = rng.randrange(len(steps)) if mildly_slow else None

    cursor = 0
    children: List[PlannedSpan] = []
    error: Optional[ErrorInfo] = None
    total_in = total_out = 0

    for idx, step in enumerate(steps):
        cursor += rng.randint(5, 40)  # handoff gap
        handoff: Dict[str, Any] = {}
        if idx > 0:
            handoff["gen_ai.agent.handoff.from"] = steps[idx - 1].agent
        if idx < len(steps) - 1:
            handoff["gen_ai.agent.handoff.to"] = steps[idx + 1].agent

        step_failure = failure if (failure is not None and failure.activity == step.activity) else None
        step_slowdown = slowdown if (slowdown is not None and slowdown.activity == step.activity) else None
        scale = rng.uniform(3.0, 5.0) if idx == slow_step else 1.0
        span, in_tok, out_tok = _plan_step(
            wf, step, case, base, rng, cursor, scale, step_failure, step_slowdown, handoff,
        )

        children.append(span)
        cursor = span.end_ms
        total_in += in_tok
        total_out += out_tok
        if span.error is not None:
            error = span.error
            break

    root_attrs = {
        **base,
        "gen_ai.workflow.goal": wf.goal,
        "input": _fmt(wf.input, case),
    }
    if error is not None:
        root_attrs.update(_error_attributes(error))
    else:
        root_attrs["gen_ai.activity.status"] = "SUCCESS"
        root_attrs["gen_ai.activity.result"] = _fmt(steps[-1].output, case)
        if slowdown is not None:
            root_attrs["gen_ai.latency.type"] = slowdown.latency_type

    root = PlannedSpan(wf.root_span, 0, cursor + rng.randint(3, 15), root_attrs, error=error, children=children)
    return PlannedTrace(wf.name, execution_id, root, failure_key, total_in, total_out, slow=slow_key)


def plan_batch(
    run_id: str,
    workflow: str,
    traces: int,
    failures: Optional[Dict[int, str]] = None,
    spread_minutes: int = DEFAULT_SPREAD_MINUTES,
    slow: Optional[Dict[int, str]] = None,
) -> List[PlannedTrace]:
    """
    Plans `traces` runs of `workflow`, oldest first. `failures` maps a 1-based
    position in that order to a failure key of the workflow, and `slow` maps a
    position to a slowdown key (a healthy but very slow run).

    Content is seeded by `run_id`, so a dry run shows what the real run sends;
    only the timestamps depend on when it is run.
    """
    wf = WORKFLOWS[workflow]
    failures = failures or {}
    slow = slow or {}
    for label, positions, known in (("failure", failures, wf.failures), ("slowdown", slow, wf.slowdowns)):
        for position, key in positions.items():
            if not 1 <= position <= traces:
                raise ValueError(f"{label.title()} position {position} is outside 1..{traces}.")
            if key not in known:
                raise ValueError(f"Workflow {workflow!r} has no {label} {key!r}. Known: {sorted(known)}")
    if set(failures) & set(slow):
        raise ValueError(f"Positions {sorted(set(failures) & set(slow))} are both failed and slow.")

    rng = random.Random(run_id)
    planned = [
        plan_trace(wf, rng, failures.get(position), slow.get(position))
        for position in range(1, traces + 1)
    ]

    now_ns = time.time_ns()
    window_ms = spread_minutes * 60_000
    offsets = sorted(rng.randint(0, window_ms) for _ in planned)
    for trace, offset_ms in zip(planned, offsets):
        start_ns = now_ns - (window_ms - offset_ms) * 1_000_000
        # Every trace must already have finished when it is sent.
        latest_start_ns = now_ns - (trace.duration_ms + 5_000) * 1_000_000
        trace.start_ns = min(start_ns, latest_start_ns)
    planned.sort(key=lambda t: t.start_ns)
    return planned


# ── Emission ──────────────────────────────────────────────────────────────────

def _load_otel() -> Dict[str, Any]:
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExportResult
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
        from opentelemetry.trace import SpanKind, Status, StatusCode
    except ImportError as exc:
        raise SystemExit(
            f"Missing OpenTelemetry packages ({exc}).\n"
            "Install them into the backend venv first, from the repo root:\n"
            "  uv pip install --python backend/.venv/Scripts/python.exe -r tools/trace_seeder/requirements.txt"
        ) from exc
    return locals()


def make_tracer(otel: Dict[str, Any]) -> Tuple[Any, Any]:
    """Returns (tracer, in-memory exporter). Finished spans collect in memory until sent."""
    resource = otel["Resource"].create({
        "service.name": SERVICE_NAME,
        "deployment.environment": ENVIRONMENT,
        "deployment.environment.name": ENVIRONMENT,
    })
    provider = otel["TracerProvider"](resource=resource)
    memory = otel["InMemorySpanExporter"]()
    provider.add_span_processor(otel["SimpleSpanProcessor"](memory))
    return provider.get_tracer(SCOPE_NAME), memory


def emit_trace(otel: Dict[str, Any], tracer: Any, planned: PlannedTrace) -> str:
    """Creates the planned spans with their explicit timestamps. Returns the trace id."""
    trace_api = otel["trace"]
    kinds = {"internal": otel["SpanKind"].INTERNAL, "client": otel["SpanKind"].CLIENT}

    def emit(span: PlannedSpan, parent: Any = None) -> Any:
        start_ns = planned.start_ns + span.start_ms * 1_000_000
        end_ns = planned.start_ns + span.end_ms * 1_000_000
        # An explicit context keeps the span off whatever span is current in this process.
        context = trace_api.set_span_in_context(parent if parent is not None else trace_api.INVALID_SPAN)
        otel_span = tracer.start_span(
            span.name, context=context, kind=kinds[span.kind], attributes=span.attributes, start_time=start_ns,
        )
        for child in span.children:
            emit(child, otel_span)
        if span.error is not None:
            exc_type, message, stacktrace = span.error
            otel_span.add_event(
                "exception",
                {"exception.type": exc_type, "exception.message": message, "exception.stacktrace": stacktrace},
                timestamp=end_ns,
            )
            otel_span.set_status(otel["Status"](otel["StatusCode"].ERROR, f"{exc_type}: {message}"))
        otel_span.end(end_time=end_ns)
        return otel_span

    root = emit(planned.root)
    return format(root.get_span_context().trace_id, "032x")


# ── Configuration, manifest, verification ─────────────────────────────────────

def _env(name: str) -> str:
    return (os.getenv(name) or "").split("#")[0].strip().strip("'\"")


def _load_config(endpoint_override: Optional[str]) -> Tuple[str, str, str]:
    """Returns (api key, base url, OTLP traces endpoint)."""
    from dotenv import load_dotenv

    load_dotenv(BACKEND_ENV)
    api_key = _env("MISTRAL_API_KEY")
    base_url = _env("MISTRAL_BASE_URL").rstrip("/")
    if not api_key:
        raise SystemExit(f"MISTRAL_API_KEY is not set (looked in {BACKEND_ENV}).")
    endpoint = endpoint_override or _env("MISTRAL_OTLP_TRACES_ENDPOINT")
    if not endpoint:
        if not base_url:
            raise SystemExit("Set MISTRAL_BASE_URL in backend/.env or pass --endpoint.")
        endpoint = f"{base_url}/telemetry/v1/traces"
    return api_key, base_url, endpoint


def _read_manifest() -> List[Dict[str, Any]]:
    if not MANIFEST_PATH.exists():
        return []
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _append_manifest(entry: Dict[str, Any]) -> None:
    manifest = _read_manifest()
    manifest.append(entry)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _verify(api_key: str, base_url: str, trace_ids: List[str], since: datetime) -> int:
    """Polls the trace search API until the sent traces show up. Returns how many were found."""
    from mistralai.client import Mistral

    client = Mistral(api_key=api_key, server_url=base_url) if base_url else Mistral(api_key=api_key)
    wanted = set(trace_ids)
    found: set = set()
    deadline = time.time() + _VERIFY_TIMEOUT_S
    while True:
        cursor = None
        while True:
            kwargs: Dict[str, Any] = {"page_size": 100, "from_": since}
            if cursor:
                kwargs["cursor"] = cursor
            response = client.beta.observability.traces.search(**kwargs)
            results = response.traces.results if (response and response.traces) else []
            found |= {t.trace_id for t in results} & wanted
            cursor = response.traces.cursor if (response and response.traces) else None
            if not cursor or not results or found == wanted:
                break
        if found == wanted or time.time() >= deadline:
            return len(found)
        print(f"   {len(found)}/{len(wanted)} visible so far, checking again in {_VERIFY_POLL_S}s...")
        time.sleep(_VERIFY_POLL_S)


# ── Reporting ─────────────────────────────────────────────────────────────────

def _print_plan(planned: List[PlannedTrace]) -> None:
    print(f"{'#':>2}  {'start (local)':<19}  {'dur':>7}  {'spans':>5}  {'in tok':>7}  {'out tok':>7}  status")
    print("-" * 78)
    for position, trace in enumerate(planned, start=1):
        started = datetime.fromtimestamp(trace.start_ns / 1e9).strftime("%Y-%m-%d %H:%M:%S")
        print(
            f"{position:>2}  {started:<19}  {trace.duration_ms / 1000:>6.1f}s  {trace.span_count:>5}  "
            f"{trace.input_tokens:>7}  {trace.output_tokens:>7}  {trace.status}"
        )
    errors = sum(1 for t in planned if t.failure)
    slow = sum(1 for t in planned if t.slow)
    print("-" * 78)
    print(f"{len(planned)} traces: {len(planned) - errors} healthy ({slow} of them slow), {errors} error")


# ── Entry point for the run files ─────────────────────────────────────────────

def run_batch(
    run_id: str,
    workflow: str,
    traces: int,
    failures: Optional[Dict[int, str]] = None,
    scheduled: str = "",
    slow: Optional[Dict[int, str]] = None,
) -> None:
    """Plans and sends one batch. Called by each runs/NN_*.py file."""
    parser = argparse.ArgumentParser(description=f"Trace seeder run {run_id} ({workflow})")
    parser.add_argument("--dry-run", action="store_true", help="print the planned traces, send nothing")
    parser.add_argument("--endpoint", default=None, help="override the OTLP traces endpoint")
    parser.add_argument("--spread-minutes", type=int, default=DEFAULT_SPREAD_MINUTES,
                        help=f"spread the batch over the last N minutes (default {DEFAULT_SPREAD_MINUTES})")
    parser.add_argument("--no-verify", action="store_true", help="skip the read-back check")
    parser.add_argument("--force", action="store_true", help="send even if this run is already in manifest.json")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    print("=" * 78)
    print(f" Trace seeder run : {run_id}")
    print(f" Workflow         : {workflow}")
    if scheduled:
        print(f" Scheduled for    : {scheduled}")
    print("=" * 78)

    planned = plan_batch(run_id, workflow, traces, failures, args.spread_minutes, slow)
    _print_plan(planned)

    if args.dry_run:
        print("\nDry run: nothing was sent.")
        return

    if not args.force and any(entry.get("run_id") == run_id for entry in _read_manifest()):
        raise SystemExit(
            f"\nRun {run_id!r} is already recorded in {MANIFEST_PATH.name}; sending it again would "
            "duplicate its traces.\nPass --force to send it anyway."
        )

    api_key, base_url, endpoint = _load_config(args.endpoint)
    otel = _load_otel()
    tracer, memory = make_tracer(otel)
    exporter = otel["OTLPSpanExporter"](endpoint=endpoint, headers={"Authorization": f"Bearer {api_key}"}, timeout=30)

    print(f"\n>> Sending to {endpoint}")
    sent: List[Dict[str, Any]] = []
    failed = False
    for position, trace in enumerate(planned, start=1):
        trace_id = emit_trace(otel, tracer, trace)
        result = exporter.export(memory.get_finished_spans())
        memory.clear()
        if result is not otel["SpanExportResult"].SUCCESS:
            print(f"   [FAILED] trace {position}/{len(planned)} was rejected. See the exporter error above.")
            failed = True
            break
        print(f"   [sent] {position:>2}/{len(planned)}  {trace_id}  {trace.status}")
        sent.append({
            "trace_id": trace_id,
            "execution_id": trace.execution_id,
            "start_time": datetime.fromtimestamp(trace.start_ns / 1e9, tz=timezone.utc).isoformat(),
            "status": "error" if trace.failure else "ok",
            "failure": trace.failure,
            "slow": trace.slow,
        })
    exporter.shutdown()

    if sent:
        _append_manifest({
            "run_id": run_id,
            "workflow": workflow,
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "endpoint": endpoint,
            "complete": not failed,
            "traces": sent,
        })
        print(f"\n>> Recorded {len(sent)} trace ids in {MANIFEST_PATH.name}")

    if failed:
        raise SystemExit(
            f"\nStopped after {len(sent)} of {len(planned)} traces. Nothing after the failure was sent.\n"
            "If the endpoint is wrong, retry with --endpoint <url> (add --force if some traces were sent)."
        )

    if args.no_verify:
        print("\nDone (read-back check skipped).")
        return

    print("\n>> Reading the traces back from Mistral...")
    since = datetime.now(timezone.utc) - timedelta(minutes=args.spread_minutes + 15)
    try:
        found = _verify(api_key, base_url, [t["trace_id"] for t in sent], since)
    except Exception as exc:
        print(f"   Read-back check could not run: {exc}")
        print("   The upload itself was accepted; check the Traces page after restarting the backend.")
        return

    if found == len(sent):
        print(f"   [OK] all {found} traces are visible in Mistral Observability.")
    else:
        print(f"   [WARNING] only {found} of {len(sent)} traces are visible after {_VERIFY_TIMEOUT_S}s.")
        print("   Ingestion can lag; if they are still missing in a few minutes, the endpoint accepted")
        print("   the upload but stored it somewhere this workspace does not read.")
        sys.exit(2)
