"""
app/services/clustering/cluster_worker.py
------------------------------------------
Trace-Level, LLM-First Observability Clustering Pipeline (v2).

Subprocess pipeline stages (reported via stage_queue):
    fetching → rolling_up → embedding → triaging → facet_extraction → clustering → done

Architectural design:
  1. Rollup: Group flat spans by trace_id into consolidated Traces.
  2. Embed: mistral-embed vectorizes trace summary texts.
  3. Triage: Two-phase high-recall triage:
       Phase 1: Deterministic Hard Rules (has_error, exceptions, HTTP >= 400, truncation, 0-tokens, P95 duration).
       Phase 2: Semi-supervised PyTorch Autoencoder on clean traces at P75 reconstruction threshold.
  4. Facet Extraction: mistral-large-latest extracts structured failure facets (issue_type, root_cause, affected_component, summary).
     Then mistral-embed embeds facet summaries.
  5. Clustering: Agglomerative Clustering on Cosine Distance (no UMAP, no HDBSCAN).
     Singletons are routed to the "Unique Errors" catalog.
     Multi-trace clusters are labeled with mistral-large-latest.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import numpy as np
from pydantic import BaseModel
from sklearn.cluster import AgglomerativeClustering
from sklearn.preprocessing import normalize as sk_normalize
import torch
import torch.nn as nn
from mistralai.client import Mistral

log = logging.getLogger("mistral_obs.clustering.worker")

# ── Pipeline Hyperparameters ──────────────────────────────────────────────────
TRIAGE_LATENCY_PERCENTILE = 95
TRIAGE_AE_EPOCHS = 200
TRIAGE_AE_LR = 1e-3
TRIAGE_AE_HIDDEN_DIM = 32
TRIAGE_AE_BOTTLENECK = 8
TRIAGE_AE_THRESHOLD_PCT = 75  # P75 threshold for high recall
CLUSTER_DISTANCE_THRESHOLD = 0.20  # cosine distance < 0.20 (similarity > 0.80)
EMBED_MODEL = "mistral-embed"
LLM_MODEL = "mistral-large-latest"


# ── Step 1: Span Normalization & Trace Rollup ─────────────────────────────────

def _safe_int(val: Any) -> int:
    if val is None:
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def _safe_float(val: Any) -> float:
    if val is None:
        return 0.0
    try:
        return float(val)
    except (ValueError, TypeError):
        return 0.0


def _parse_ms(raw: dict) -> float | None:
    s, e = raw.get("start_time"), raw.get("end_time")
    if not (s and e):
        return None
    try:
        from datetime import datetime as _dt
        s_dt = _dt.fromisoformat(str(s).replace("Z", "+00:00"))
        e_dt = _dt.fromisoformat(str(e).replace("Z", "+00:00"))
        return (e_dt - s_dt).total_seconds() * 1000.0
    except Exception:
        return None


def _normalize_span(raw: dict) -> dict:
    attrs: dict = raw.get("span_attributes") or {}
    span_id = raw.get("span_id") or ""

    input_text = (
        raw.get("input_messages")
        or attrs.get("gen_ai.input.messages")
        or ""
    )
    output_text = (
        raw.get("output_messages")
        or attrs.get("gen_ai.output.messages")
        or ""
    )

    model = (
        raw.get("response_model")
        or raw.get("request_model")
        or attrs.get("gen_ai.response.model")
        or attrs.get("gen_ai.request.model")
        or ""
    )

    status = (raw.get("status_code") or "Unset").lower()
    dur_ns = raw.get("duration_ns")
    try:
        dur_ns_val = float(dur_ns) if dur_ns is not None else None
    except (ValueError, TypeError):
        dur_ns_val = None
    duration_ms: float | None = (dur_ns_val / 1_000_000.0) if dur_ns_val is not None else _parse_ms(raw)

    http_code_str = str(
        attrs.get("http.response.status_code")
        or attrs.get("http.status_code")
        or ""
    )
    http_status = int(http_code_str) if http_code_str.isdigit() else None
    finish_reasons = raw.get("response_finish_reasons") or []

    in_tokens = _safe_int(raw.get("usage_input_tokens") or attrs.get("gen_ai.usage.input_tokens"))
    out_tokens = _safe_int(raw.get("usage_output_tokens") or attrs.get("gen_ai.usage.output_tokens"))

    return {
        "span_id": span_id,
        "trace_id": raw.get("trace_id", "") or span_id,
        "operation_name": (raw.get("operation_name") or raw.get("span_name") or ""),
        "model": model,
        "tool_called": (raw.get("tool_name") or attrs.get("gen_ai.tool.name") or ""),
        "duration_ms": duration_ms,
        "status": status,
        "error_message": (
            raw.get("status_message")
            or raw.get("error_type")
            or attrs.get("exception.message")
            or ""
        ),
        "exception_type": (raw.get("error_type") or attrs.get("exception.type") or ""),
        "input_summary": str(input_text)[:200],
        "output_summary": str(output_text)[:200],
        "input_tokens": in_tokens,
        "output_tokens": out_tokens,
        "timestamp": raw.get("start_time", ""),
        "http_status": http_status,
        "finish_reasons": finish_reasons,
    }


def _unique(lst: list) -> list:
    seen = set()
    out = []
    for x in lst:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _build_trace_text(spans: list[dict]) -> str:
    """Concatenate span key fields into a compact string for mistral-embed."""
    parts = []
    for s in spans:
        dur = f"{s['duration_ms']:.0f}ms" if s.get("duration_ms") else "?"
        err = (s.get("error_message") or "-")[:80]
        exc = (s.get("exception_type") or "-")
        tool = (s.get("tool_called") or "-")
        parts.append(
            f"[op={s.get('operation_name') or '?'} "
            f"model={s.get('model') or '?'} "
            f"status={s.get('status') or '?'} "
            f"dur={dur} "
            f"tool={tool} "
            f"err={err} "
            f"exc={exc}]"
        )
    return " ".join(parts)


def _wall_clock_ms(spans: list[dict]) -> float:
    """
    Wall-clock duration of a trace: from its earliest span start to its latest
    span end. Summing span durations would count a parent and its children twice
    (a 5s trace with nested spans came out as 14s).
    """
    from datetime import datetime as _dt

    starts: list[float] = []
    ends: list[float] = []
    for s in spans:
        dur = s.get("duration_ms") or 0.0
        ts = s.get("timestamp")
        try:
            start = (ts if isinstance(ts, _dt) else _dt.fromisoformat(str(ts).replace("Z", "+00:00"))).timestamp() * 1000.0
        except (TypeError, ValueError):
            continue
        starts.append(start)
        ends.append(start + dur)
    if starts:
        return max(ends) - min(starts)
    # No usable timestamps: the longest span is the best lower bound (usually the root).
    return max((s.get("duration_ms") or 0.0 for s in spans), default=0.0)


def _rollup_spans(spans: list[dict]) -> list[dict]:
    """Group normalized spans by trace_id and produce trace summaries."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in spans:
        tid = s.get("trace_id") or s["span_id"]
        groups[tid].append(s)

    traces = []
    for tid, slist in groups.items():
        slist.sort(key=lambda x: x.get("timestamp") or "")

        timestamps = [s.get("timestamp") for s in slist if s.get("timestamp")]
        start_time = timestamps[0] if timestamps else ""
        end_time = timestamps[-1] if timestamps else ""

        total_duration = _wall_clock_ms(slist)

        error_messages = _unique([s["error_message"] for s in slist if s.get("error_message")])
        exception_types = _unique([s["exception_type"] for s in slist if s.get("exception_type")])
        http_errors = _unique([
            s["http_status"] for s in slist
            if s.get("http_status") and s["http_status"] >= 400
        ])
        finish_reasons = []
        for s in slist:
            for fr in (s.get("finish_reasons") or []):
                if fr not in finish_reasons:
                    finish_reasons.append(fr)

        has_error = (
            any(s.get("status") == "error" for s in slist)
            or bool(error_messages)
            or bool(exception_types)
            or bool(http_errors)
        )

        in_tokens = sum(_safe_int(s.get("input_tokens")) for s in slist)
        out_tokens = sum(_safe_int(s.get("output_tokens")) for s in slist)

        trace_text = _build_trace_text(slist)

        traces.append({
            "trace_id": tid,
            "span_ids": [s["span_id"] for s in slist],
            "span_count": len(slist),
            "start_time": start_time,
            "end_time": end_time,
            "total_duration_ms": round(total_duration, 2),
            "models": _unique([s["model"] for s in slist if s.get("model")]),
            "operations": _unique([s["operation_name"] for s in slist if s.get("operation_name")]),
            "tools_called": _unique([s["tool_called"] for s in slist if s.get("tool_called")]),
            "has_error": has_error,
            "error_messages": error_messages,
            "exception_types": exception_types,
            "finish_reasons": finish_reasons,
            "http_errors": http_errors,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "trace_text": trace_text,
            "spans": slist,
        })

    traces.sort(key=lambda x: x.get("start_time") or "")
    return traces


# ── Step 2: Embedding ─────────────────────────────────────────────────────────

def _embed_texts(texts: list[str], client: Mistral) -> np.ndarray:
    """Batch embed texts using mistral-embed."""
    batch_size = 64
    vectors: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        chunk = texts[i : i + batch_size]
        try:
            resp = client.embeddings.create(model=EMBED_MODEL, inputs=chunk)
            vectors.extend([e.embedding for e in resp.data])
        except Exception as exc:
            log.warning("Embedding chunk failed (%s). Generating fallback zero vectors.", exc)
            vectors.extend([[0.0] * 1024 for _ in chunk])
    return np.array(vectors, dtype=np.float32)


# ── Step 3: Triage (Hard Rules + Semi-Supervised Autoencoder) ─────────────────

def _apply_hard_rules(trace: dict, p95_ms: float) -> tuple[bool, list[str]]:
    tags: list[str] = []

    if trace.get("has_error"):
        tags.append("explicit_error")

    if trace.get("exception_types"):
        tags.append("exception")

    if trace.get("error_messages") and "explicit_error" not in tags:
        tags.append("api_error")

    if trace.get("http_errors") and "api_error" not in tags and "explicit_error" not in tags:
        tags.append("http_error")

    if "length" in (trace.get("finish_reasons") or []):
        tags.append("truncated_output")

    ops = [o.lower() for o in (trace.get("operations") or [])]
    has_gen = any(o in ("chat", "completion", "fim") for o in ops)
    if has_gen and (trace.get("output_tokens") or 0) == 0:
        tags.append("empty_response")

    dur = trace.get("total_duration_ms") or 0.0
    if p95_ms > 0 and dur > p95_ms:
        tags.append("high_latency")

    return bool(tags), tags


def _build_ae_feature_matrix(
    traces: list[dict],
    embeddings: np.ndarray,
    mean_emb: np.ndarray,
) -> np.ndarray:
    rows = []
    for i, t in enumerate(traces):
        dur = float(t.get("total_duration_ms") or 0.0)
        n_spans = float(t.get("span_count") or 1)
        in_tok = float(t.get("input_tokens") or 0.0)
        out_tok = float(t.get("output_tokens") or 0.0)
        ops = [o.lower() for o in (t.get("operations") or [])]
        tools = t.get("tools_called") or []
        models = t.get("models") or []

        emb = embeddings[i]
        norm_emb = emb / (np.linalg.norm(emb) + 1e-8)
        norm_mean = mean_emb / (np.linalg.norm(mean_emb) + 1e-8)
        cos_sim = float(np.dot(norm_emb, norm_mean))
        cos_dist = float(1.0 - cos_sim)

        rows.append([
            dur,
            n_spans,
            in_tok,
            out_tok,
            out_tok / (in_tok + out_tok + 1.0),
            1.0 if any(o in ("chat", "completion", "fim") for o in ops) else 0.0,
            1.0 if tools else 0.0,
            len(tools) / n_spans,
            len(models) / n_spans,
            cos_dist,
        ])

    arr = np.array(rows, dtype=np.float32)

    # Min-max normalise continuous cols (0-4, 9)
    for col in list(range(5)) + [9]:
        col_min, col_max = float(arr[:, col].min()), float(arr[:, col].max())
        if col_max > col_min:
            arr[:, col] = (arr[:, col] - col_min) / (col_max - col_min)
        else:
            arr[:, col] = 0.0

    return arr


class _PyTorchAutoencoder(nn.Module):
    def __init__(self, in_dim: int, hidden: int, bottleneck: int):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Linear(in_dim, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden * 2),
            nn.ReLU(),
            nn.Linear(hidden * 2, bottleneck),
        )
        self.decoder = nn.Sequential(
            nn.Linear(bottleneck, hidden * 2),
            nn.ReLU(),
            nn.Linear(hidden * 2, hidden),
            nn.ReLU(),
            nn.Linear(hidden, in_dim),
            nn.Sigmoid(),
        )

    def forward(self, x):
        return self.decoder(self.encoder(x))


def _run_autoencoder(
    clean_traces: list[dict],
    clean_embeddings: np.ndarray,
    mean_emb: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Train PyTorch AE on clean traces; return (recon_errors, labels, threshold)."""
    if len(clean_traces) == 0:
        return np.array([]), np.array([]), 0.0

    feat = _build_ae_feature_matrix(clean_traces, clean_embeddings, mean_emb)
    n, n_features = feat.shape

    device = torch.device("cpu")
    model = _PyTorchAutoencoder(n_features, TRIAGE_AE_HIDDEN_DIM, TRIAGE_AE_BOTTLENECK).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=TRIAGE_AE_LR)
    loss_fn = nn.MSELoss(reduction="none")
    X = torch.tensor(feat, dtype=torch.float32, device=device)

    model.train()
    for _ in range(TRIAGE_AE_EPOCHS):
        opt.zero_grad()
        out = model(X)
        loss = loss_fn(out, X).mean()
        loss.backward()
        opt.step()

    model.eval()
    with torch.no_grad():
        recon = model(X)
        per_trace = loss_fn(recon, X).mean(dim=1).cpu().numpy()

    threshold = float(np.percentile(per_trace, TRIAGE_AE_THRESHOLD_PCT)) if len(per_trace) > 0 else 0.0
    ae_labels = np.where(per_trace > threshold, -1, 1).astype(int)
    return per_trace.astype(float), ae_labels, threshold


# ── Step 4: LLM-First Facet Extraction ────────────────────────────────────────

# ── Category inference: maps rule signals to umbrella category strings ────────
_HEURISTIC_CATEGORY_MAP = [
    # (condition_fn, category)
    (lambda rt, et, ht, em, tl: bool(et and tl),                    "Tool & Integration"),
    (lambda rt, et, ht, em, tl: bool(et),                            "Execution Failures"),
    (lambda rt, et, ht, em, tl: bool(ht),                            "Execution Failures"),
    (lambda rt, et, ht, em, tl: bool(em),                            "Execution Failures"),
    (lambda rt, et, ht, em, tl: "truncated_output" in rt,            "Output Quality"),
    (lambda rt, et, ht, em, tl: "empty_response" in rt,              "Output Quality"),
    (lambda rt, et, ht, em, tl: "high_latency" in rt,                "Latency & Performance"),
    (lambda rt, et, ht, em, tl: "autoencoder_anomaly" in rt,         "Execution Failures"),
]


def _infer_heuristic_category(rule_tags: list, exc_types: list, http_errors: list, err_msgs: list, tools: list) -> str:
    """Returns the umbrella category string for a trace using deterministic rules."""
    for condition_fn, category in _HEURISTIC_CATEGORY_MAP:
        try:
            if condition_fn(rule_tags, exc_types, http_errors, err_msgs, tools):
                return category
        except Exception:
            continue
    return "Execution Failures"


def _heuristic_facet(trace: dict) -> dict:
    err_msgs = trace.get("error_messages") or []
    exc_types = trace.get("exception_types") or []
    http_errors = trace.get("http_errors") or []
    tools = trace.get("tools_called") or []
    rule_tags = trace.get("rule_tags") or []
    ops = trace.get("operations") or ["operation"]
    top_op = ops[0] if ops else "operation"

    if exc_types and tools:
        issue_type = f"Tool Exception: {tools[0]}"
        component = "tool"
        root_cause = f"Exception {exc_types[0]} raised during {tools[0]} execution."
    elif exc_types:
        issue_type = f"Exception in {top_op.title()}"
        component = "model"
        root_cause = f"Exception {exc_types[0]} raised in {top_op} span."
    elif http_errors:
        issue_type = f"HTTP {http_errors[0]} Error"
        component = "api"
        root_cause = f"Received HTTP {http_errors[0]} from downstream service."
    elif err_msgs:
        short = err_msgs[0][:60]
        issue_type = f"API Error in {top_op.title()}"
        component = "api"
        root_cause = f"Error: {short}"
    elif "truncated_output" in rule_tags:
        issue_type = "Truncated Output"
        component = "model"
        root_cause = "Output was cut short due to token limit (finish_reason=length)."
    elif "high_latency" in rule_tags:
        issue_type = "High Latency"
        component = "model"
        root_cause = "Trace duration exceeded P95 latency threshold."
    elif "empty_response" in rule_tags:
        issue_type = "Empty Response"
        component = "model"
        root_cause = "Zero output tokens returned on generative span."
    else:
        issue_type = "Anomalous Trace"
        component = "unknown"
        root_cause = "Trace flagged as anomalous by the autoencoder detector."

    category = _infer_heuristic_category(rule_tags, exc_types, http_errors, err_msgs, tools)

    return {
        "trace_id": trace["trace_id"],
        "category": category,
        "issue_type": issue_type,
        "root_cause": root_cause,
        "affected_component": component,
        "summary": f"{issue_type}: {root_cause}",
        "heuristic_fallback": True,
    }


class _FailureFacet(BaseModel):
    """Structured failure facet of one error trace (the reply of _extract_facet_llm)."""

    category: str
    issue_type: str
    root_cause: str
    affected_component: Literal["model", "tool", "retrieval", "api", "unknown"]
    summary: str


class _ClusterLabel(BaseModel):
    """Name and description of a failure cluster (the reply of _label_cluster_llm)."""

    name: str
    description: str


def _extract_facet_llm(client: Mistral, trace: dict) -> dict:
    ops = ", ".join(trace.get("operations") or ["-"])
    models = ", ".join(trace.get("models") or ["-"])
    tools = ", ".join(trace.get("tools_called") or ["-"])
    errs = "; ".join((trace.get("error_messages") or [])[:3]) or "-"
    excs = "; ".join((trace.get("exception_types") or [])[:3]) or "-"
    http = ", ".join(str(x) for x in (trace.get("http_errors") or [])) or "-"
    in_t = _safe_int(trace.get("input_tokens"))
    out_t = _safe_int(trace.get("output_tokens"))
    dur = _safe_float(trace.get("total_duration_ms"))
    spans = _safe_int(trace.get("span_count") or 1)
    finish = ", ".join(trace.get("finish_reasons") or []) or "-"

    prompt = (
        "You are an expert LLM observability engineer.\n"
        "Analyze this error trace from a production AI pipeline and extract the failure facet.\n\n"
        "TRACE SUMMARY:\n"
        f"- Spans: {spans}, Total duration: {dur:.0f}ms\n"
        f"- Operations: {ops}\n"
        f"- Models: {models}\n"
        f"- Tools called: {tools}\n"
        f"- Error messages: {errs}\n"
        f"- Exception types: {excs}\n"
        f"- HTTP error codes: {http}\n"
        f"- Finish reasons: {finish}\n"
        f"- Input tokens: {in_t}, Output tokens: {out_t}\n\n"
        "Respond as JSON only — no markdown, no explanation:\n"
        "{\n"
        '  "category": "<umbrella category — pick the best fit from: Execution Failures | Latency & Performance | Output Quality | Safety & Compliance | Tool & Integration | Agent Orchestration — OR invent a new concise category if none fit>",\n'
        '  "issue_type": "<3-5 word specific failure sub-category, e.g. Tool Connection Timeout>",\n'
        '  "root_cause": "<one sentence root cause>",\n'
        '  "affected_component": "<one of: model | tool | retrieval | api | unknown>",\n'
        '  "summary": "<one concise sentence combining issue_type and root_cause>"\n'
        "}"
    )

    try:
        resp = client.chat.parse(
            response_format=_FailureFacet,
            model=LLM_MODEL,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        parsed = resp.choices[0].message.parsed if resp.choices and resp.choices[0].message else None
        if parsed is not None:
            data = parsed.model_dump()
            data["trace_id"] = trace["trace_id"]
            data["heuristic_fallback"] = False
            # Ensure category field exists; fall back to heuristic inference if LLM omitted it
            if not data.get("category"):
                rule_tags = trace.get("rule_tags") or []
                exc_types = trace.get("exception_types") or []
                http_errors = trace.get("http_errors") or []
                err_msgs = trace.get("error_messages") or []
                tools = trace.get("tools_called") or []
                data["category"] = _infer_heuristic_category(rule_tags, exc_types, http_errors, err_msgs, tools)
            return data
    except Exception as exc:
        log.warning("LLM facet extraction failed for trace %s: %s", trace["trace_id"], exc)

    return _heuristic_facet(trace)


# ── Step 5: Agglomerative Cosine Clustering ───────────────────────────────────

def _cluster_by_cosine(embeddings: np.ndarray, distance_threshold: float = 0.20) -> np.ndarray:
    if len(embeddings) <= 1:
        return np.zeros(len(embeddings), dtype=int)

    normed = sk_normalize(embeddings, norm="l2")
    try:
        clustering = AgglomerativeClustering(
            n_clusters=None,
            distance_threshold=distance_threshold,
            metric="cosine",
            linkage="average",
        )
        labels = clustering.fit_predict(normed)
        return labels.astype(int)
    except Exception as exc:
        log.warning("Agglomerative clustering failed (%s). Falling back to single cluster.", exc)
        return np.zeros(len(embeddings), dtype=int)


def _heuristic_label(facets: list[dict]) -> dict:
    issues = [f.get("issue_type", "") for f in facets if f.get("issue_type")]
    top_issue = Counter(issues).most_common(1)[0][0] if issues else "Anomalous Traces"
    return {
        "name": top_issue,
        "description": f"Cluster of {len(facets)} traces sharing the '{top_issue}' failure pattern.",
    }


def _label_cluster_llm(client: Mistral, facets: list[dict], cluster_size: int) -> dict:
    samples = facets[:5]
    example_block = "\n".join(
        f"- issue_type: {f.get('issue_type')} | component: {f.get('affected_component')} | summary: {f.get('summary')}"
        for f in samples
    )

    prompt = (
        f"You are an expert LLM observability engineer.\n"
        f"These {cluster_size} error traces share a similar failure pattern:\n\n"
        f"{example_block}\n\n"
        "Generate a cluster name (3-5 words) and one-sentence description of the shared failure.\n"
        "Respond as JSON only:\n"
        '{"name": "...", "description": "..."}'
    )

    try:
        resp = client.chat.parse(
            response_format=_ClusterLabel,
            model=LLM_MODEL,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        parsed = resp.choices[0].message.parsed if resp.choices and resp.choices[0].message else None
        if parsed is not None:
            return parsed.model_dump()
    except Exception as exc:
        log.warning("LLM cluster labeling failed: %s", exc)

    return _heuristic_label(facets)


# ── Pipeline Orchestrator ─────────────────────────────────────────────────────

def run_cluster_pipeline(
    raw_spans: list[dict],
    api_key: str,
    base_url: str = "",
    stage_queue: Optional[Any] = None,
) -> dict:
    """Executes the v2 trace-level, LLM-first clustering pipeline."""

    def _stage(name: str):
        if stage_queue:
            try:
                stage_queue.put(name)
            except Exception:
                pass

    run_at = datetime.now(timezone.utc).isoformat()
    client_kwargs = {"server_url": base_url} if base_url else {}
    client = Mistral(api_key=api_key, **client_kwargs) if api_key else None

    # ── 1. Rollup ─────────────────────────────────────────────────────────────
    _stage("rolling_up")
    spans = [_normalize_span(r) for r in raw_spans]
    traces = _rollup_spans(spans)
    log.info("[cluster_worker] Rolled up %d spans into %d traces.", len(spans), len(traces))

    if not traces:
        _stage("done")
        return {
            "clusters": {},
            "unique_errors": [],
            "traces": [],
            "error_traces": [],
            "trace_details": {},
            "stats": {},
            "total_traces": 0,
            "total_spans": len(spans),
            "run_at": run_at,
        }

    # ── 2. Embed Traces ───────────────────────────────────────────────────────
    _stage("embedding")
    trace_texts = [t["trace_text"] for t in traces]
    trace_embeddings = _embed_texts(trace_texts, client) if client else np.zeros((len(traces), 1024), dtype=np.float32)
    mean_emb = trace_embeddings.mean(axis=0) if len(trace_embeddings) > 0 else np.zeros(1024, dtype=np.float32)

    # ── 3. Triage (Hard Rules + Autoencoder) ───────────────────────────────────
    _stage("triaging")
    valid_durs = [t["total_duration_ms"] for t in traces if t.get("total_duration_ms", 0) > 0]
    p95_ms = float(np.percentile(valid_durs, TRIAGE_LATENCY_PERCENTILE)) if valid_durs else 0.0

    phase1_error_indices: set[int] = set()
    rule_tag_counts: Counter = Counter()

    for idx, t in enumerate(traces):
        fired, tags = _apply_hard_rules(t, p95_ms)
        t["rule_tags"] = tags
        if fired:
            phase1_error_indices.add(idx)
            t["is_error"] = True
            t["flagged_by"] = "rules"
            for tag in tags:
                rule_tag_counts[tag] += 1
        else:
            t["is_error"] = False
            t["flagged_by"] = None

    # Phase 2: AE on clean traces
    clean_indices = [i for i in range(len(traces)) if i not in phase1_error_indices]
    clean_traces = [traces[i] for i in clean_indices]
    clean_embeddings = trace_embeddings[clean_indices] if len(clean_indices) > 0 else np.zeros((0, 1024), dtype=np.float32)

    caught_by_ae_count = 0
    if len(clean_traces) >= 4:
        recon_errors, ae_labels, _ = _run_autoencoder(clean_traces, clean_embeddings, mean_emb)
        for local_idx, label in enumerate(ae_labels):
            orig_idx = clean_indices[local_idx]
            recon_err = float(recon_errors[local_idx])
            traces[orig_idx]["ae_recon_error"] = round(recon_err, 6)
            if label == -1:  # Anomaly caught by AE
                traces[orig_idx]["is_error"] = True
                traces[orig_idx]["flagged_by"] = "autoencoder"
                traces[orig_idx]["rule_tags"].append("autoencoder_anomaly")
                rule_tag_counts["autoencoder_anomaly"] += 1
                caught_by_ae_count += 1

    error_traces = [t for t in traces if t.get("is_error")]
    healthy_traces = [t for t in traces if not t.get("is_error")]
    log.info("[cluster_worker] Triage: %d error traces, %d healthy traces.", len(error_traces), len(healthy_traces))

    # ── 4. Facet Extraction ───────────────────────────────────────────────────
    _stage("facet_extraction")
    facets: list[dict] = []
    for et in error_traces:
        if client:
            f = _extract_facet_llm(client, et)
        else:
            f = _heuristic_facet(et)
        facets.append(f)
        et["facet"] = f

    facet_index = {f["trace_id"]: f for f in facets}

    # Embed facet summaries for clustering
    facet_summaries = [f["summary"] for f in facets]
    if client and facet_summaries:
        facet_embeddings = _embed_texts(facet_summaries, client)
    else:
        facet_embeddings = np.zeros((len(facets), 1024), dtype=np.float32)

    # ── 5. Clustering ─────────────────────────────────────────────────────────
    _stage("clustering")
    clusters_dict: dict[str, dict] = {}
    unique_errors: list[dict] = []

    if len(error_traces) > 0:
        cluster_labels = _cluster_by_cosine(facet_embeddings, CLUSTER_DISTANCE_THRESHOLD)
        label_to_traces: dict[int, list[dict]] = defaultdict(list)
        for i, cid in enumerate(cluster_labels):
            label_to_traces[cid].append(error_traces[i])

        cluster_counter = 0
        for member_traces in label_to_traces.values():
            if len(member_traces) == 1:
                # Singleton -> Unique Errors catalog
                single_trace = member_traces[0]
                facet = facet_index.get(single_trace["trace_id"], {})
                unique_errors.append({
                    "trace_id": single_trace["trace_id"],
                    "category": facet.get("category") or _infer_heuristic_category(
                        single_trace.get("rule_tags") or [],
                        single_trace.get("exception_types") or [],
                        single_trace.get("http_errors") or [],
                        single_trace.get("error_messages") or [],
                        single_trace.get("tools_called") or [],
                    ),
                    "issue_type": facet.get("issue_type", "Unique Error"),
                    "summary": facet.get("summary", ""),
                    "component": facet.get("affected_component", "unknown"),
                    "root_cause": facet.get("root_cause", ""),
                })
            else:
                # Multi-trace cluster
                c_facets = [facet_index.get(t["trace_id"], {}) for t in member_traces]
                if client:
                    meta = _label_cluster_llm(client, c_facets, len(member_traces))
                else:
                    meta = _heuristic_label(c_facets)

                # Determine dominant issue type, category, and components
                issue_counts = Counter(f.get("issue_type") for f in c_facets if f.get("issue_type"))
                dom_issue = issue_counts.most_common(1)[0][0] if issue_counts else "Unknown Error"
                cat_counts = Counter(f.get("category") for f in c_facets if f.get("category"))
                dom_category = cat_counts.most_common(1)[0][0] if cat_counts else "Execution Failures"
                comps = _unique([f.get("affected_component") for f in c_facets if f.get("affected_component")])

                c_id_str = str(cluster_counter)
                cluster_counter += 1
                clusters_dict[c_id_str] = {
                    "cluster_id": c_id_str,
                    "label": meta.get("name") or dom_issue,
                    "description": meta.get("description") or "",
                    "is_unique_error": False,
                    "size": len(member_traces),
                    "dominant_issue_type": dom_issue,
                    "dominant_category": dom_category,
                    "affected_components": comps,
                    "representative_trace_id": member_traces[0]["trace_id"],
                    "trace_ids": [t["trace_id"] for t in member_traces],
                }

    # Build TraceDetail index
    trace_details: dict[str, dict] = {}
    for t in traces:
        tid = t["trace_id"]
        trace_details[tid] = {
            "trace_id": tid,
            "span_count": t.get("span_count", 1),
            "total_duration_ms": t.get("total_duration_ms", 0.0),
            "operations": t.get("operations", []),
            "models": t.get("models", []),
            "tools_called": t.get("tools_called", []),
            "is_error": t.get("is_error", False),
            "flagged_by": t.get("flagged_by"),
            "rule_tags": t.get("rule_tags", []),
            "start_time": t.get("start_time", ""),
            "input_tokens": t.get("input_tokens", 0),
            "output_tokens": t.get("output_tokens", 0),
            "span_ids": t.get("span_ids", []),
            "error_messages": t.get("error_messages", []),
            "exception_types": t.get("exception_types", []),
            "http_errors": t.get("http_errors", []),
            "finish_reasons": t.get("finish_reasons", []),
            "ae_recon_error": t.get("ae_recon_error"),
            "facet": facet_index.get(tid),
        }

    # Compute Stats
    models_dist: dict[str, int] = {}
    ops_dist: dict[str, int] = {}
    for t in traces:
        for m in (t.get("models") or []):
            models_dist[m] = models_dist.get(m, 0) + 1
        for op in (t.get("operations") or []):
            ops_dist[op] = ops_dist.get(op, 0) + 1

    total_t = len(traces)
    err_t = len(error_traces)
    error_rate = round((err_t / total_t * 100.0), 1) if total_t > 0 else 0.0

    # Build dynamic category_tree: { category -> { count, subcategories: { issue_type -> count } } }
    _cat_tree: dict = defaultdict(lambda: {"count": 0, "subcategories": defaultdict(int)})
    for _et in error_traces:
        _facet = facet_index.get(_et["trace_id"], {})
        _cat = _facet.get("category") or "Execution Failures"
        _sub = _facet.get("issue_type") or "Unknown"
        _cat_tree[_cat]["count"] += 1
        _cat_tree[_cat]["subcategories"][_sub] += 1

    stats = {
        "total_traces": total_t,
        "error_traces": err_t,
        "healthy_traces": len(healthy_traces),
        "error_rate_pct": error_rate,
        "caught_by_rules": len(phase1_error_indices),
        "caught_by_autoencoder": caught_by_ae_count,
        "error_clusters": len(clusters_dict),
        "unique_errors": len(unique_errors),
        "rule_tag_breakdown": dict(rule_tag_counts),
        "model_distribution": dict(sorted(models_dist.items(), key=lambda x: -x[1])),
        "operation_distribution": dict(sorted(ops_dist.items(), key=lambda x: -x[1])),
        "category_tree": {
            cat: {"count": data["count"], "subcategories": dict(data["subcategories"])}
            for cat, data in _cat_tree.items()
        },
    }

    _stage("done")

    # Clean traces list (without internal full spans or big numpy arrays)
    clean_traces = [
        {
            "trace_id": t["trace_id"],
            "span_count": t.get("span_count", 1),
            "total_duration_ms": t.get("total_duration_ms", 0.0),
            "operations": t.get("operations", []),
            "models": t.get("models", []),
            "tools_called": t.get("tools_called", []),
            "is_error": t.get("is_error", False),
            "flagged_by": t.get("flagged_by"),
            "rule_tags": t.get("rule_tags", []),
            "start_time": t.get("start_time", ""),
            "input_tokens": t.get("input_tokens", 0),
            "output_tokens": t.get("output_tokens", 0),
        }
        for t in traces
    ]

    return {
        "clusters": clusters_dict,
        "unique_errors": unique_errors,
        "traces": clean_traces,
        "error_traces": [clean_traces[i] for i, t in enumerate(traces) if t.get("is_error")],
        "trace_details": trace_details,
        "stats": stats,
        "triage_report": stats,
        "total_traces": total_t,
        "total_spans": len(spans),
        "run_at": run_at,
        # Legacy compatibility keys
        "macro": {
            cid: {
                "label": c.get("label"),
                "description": c.get("description"),
                "span_ids": c.get("trace_ids"),
                "size": c.get("size"),
                "is_noise": False,
                "dominant_issue_type": c.get("dominant_issue_type"),
                "affected_components": c.get("affected_components"),
                "representative_trace_id": c.get("representative_trace_id"),
            }
            for cid, c in clusters_dict.items()
        },
        "micro": {},
        "span_details": trace_details,
    }
