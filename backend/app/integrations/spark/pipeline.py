"""
app/integrations/spark/pipeline.py
------------------------------------
PySpark aggregation pipeline for Mistral trace data.

Public functions:
  compute_overview(spark, raw_traces)  → KPIs + chart payloads
  map_trace_list(raw_traces)           → frontend Trace shape (pure Python)
  map_spans(trace_id, raw_spans)       → frontend Span shape (pure Python)

Design:
  - PySpark used only for compute_overview (multi-pass aggregations benefit from Catalyst)
  - Trace/span mapping is pure Python (small payloads, no serialisation overhead)
  - Raises SparkPipelineError on any Spark failure with the originating function name
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import LongType

from app.core.exceptions import SparkPipelineError
from app.integrations.spark.schema import MISTRAL_TRACE_SCHEMA

log = logging.getLogger("mistral_obs.spark.pipeline")

_BUCKET_WIDTH_MS = 250
_BUCKET_COUNT = 22
_VOLUME_WINDOW_MINUTES = 30


# ── Internal helpers ──────────────────────────────────────────────────────────

def _ns_to_ms(ns: int | None) -> int:
    return int((ns or 0) / 1_000_000)


def _ns_to_sec(ns: int | None) -> float:
    return float(ns or 0) / 1e9


def _status(raw: str | None) -> str:
    return "error" if (raw or "").lower() == "error" else "ok"


def _operation_to_kind(op: str | None) -> str:
    return {
        "chat": "llm",
        "text_completion": "llm",
        "embeddings": "llm",
        "invoke_agent": "agent",
        "create_agent": "agent",
        "execute_tool": "tool",
        "generate_content": "llm",
    }.get(op or "", "internal")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


# ── 1. Overview aggregations (PySpark) ────────────────────────────────────────

def compute_overview(
    spark: SparkSession,
    raw_traces: list[dict[str, Any]],
    hours: int = 24,
    model: str | None = None,
) -> dict[str, Any]:
    """
    Runs PySpark aggregations over raw trace dicts.

    Pre-filters:
      - Keeps only traces whose start_time >= now - hours (time window)
      - If model is given, keeps only traces that used that model

    Returns: { kpis, token_by_model, latency_buckets, volume_series, sparklines, latency_series }
    Raises SparkPipelineError on any Spark failure.
    """
    _origin = "app.integrations.spark.pipeline.compute_overview"
    try:
        df = spark.createDataFrame(raw_traces, schema=MISTRAL_TRACE_SCHEMA)
        df = df.withColumn(
            "duration_ms", (F.col("duration_ns").cast(LongType()) / 1_000_000).cast("long")
        ).withColumn(
            "duration_sec", F.col("duration_ns") / 1e9
        )

        # ── Time window filter ──────────────────────────────────────────────────
        # Compute epoch threshold for start_time (hours ago from now)
        cutoff_ts = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp())
        df = df.filter(
            F.col("start_time").isNull() |
            (F.unix_timestamp("start_time") >= cutoff_ts)
        )

        # ── Model filter ────────────────────────────────────────────────────────
        if model:
            df = df.filter(F.array_contains(F.col("models_used"), model))

        df.cache()
    except Exception as exc:
        raise SparkPipelineError(
            f"Failed to create Spark DataFrame from traces: {exc}", origin=_origin
        ) from exc

    try:
        kpi_row = df.agg(
            F.count("trace_id").alias("total_traces"),
            F.sum("span_count").alias("total_spans"),
            F.sum("llm_call_count").alias("total_llm_calls"),
            F.sum("tool_call_count").alias("total_tool_calls"),
            F.sum("input_tokens").alias("total_input_tokens"),
            F.sum("output_tokens").alias("total_output_tokens"),
            (F.sum("input_tokens") + F.sum("output_tokens")).alias("total_tokens"),
            F.coalesce(F.sum("cache_read_input_tokens"), F.lit(0)).alias("total_cache_read_tokens"),
            F.coalesce(F.sum("cache_creation_input_tokens"), F.lit(0)).alias("total_cache_creation_tokens"),
            F.sum("error_count").alias("total_errors"),
            F.round(F.avg("duration_sec"), 3).alias("avg_duration_sec"),
            F.round(F.percentile_approx("duration_sec", 0.50), 3).alias("p50_duration_sec"),
            F.round(F.percentile_approx("duration_sec", 0.95), 3).alias("p95_duration_sec"),
            F.round(F.percentile_approx("duration_sec", 0.99), 3).alias("p99_duration_sec"),
        ).withColumn(
            "error_rate_pct",
            F.round(
                (F.col("total_errors") / F.when(F.col("total_spans") == 0, 1).otherwise(F.col("total_spans"))) * 100,
                2,
            ),
        ).withColumn(
            "cache_hit_rate_pct",
            F.when(
                (F.col("total_cache_read_tokens") + F.col("total_cache_creation_tokens")) > 0,
                F.round(
                    (F.col("total_cache_read_tokens") / F.when(
                        (F.col("total_input_tokens") + F.col("total_cache_read_tokens")) == 0, 1
                    ).otherwise(F.col("total_input_tokens") + F.col("total_cache_read_tokens"))) * 100,
                    1
                )
            ).otherwise(F.lit(None).cast("double")),
        ).collect()[0].asDict()
    except Exception as exc:
        df.unpersist()
        raise SparkPipelineError(f"KPI aggregation failed: {exc}", origin=_origin) from exc

    try:
        token_by_model = [
            r.asDict()
            for r in df.select(F.explode("models_used").alias("model"), "input_tokens", "output_tokens")
            .groupBy("model")
            .agg(F.sum("input_tokens").alias("input"), F.sum("output_tokens").alias("output"))
            .collect()
        ]
    except Exception as exc:
        df.unpersist()
        raise SparkPipelineError(f"Token-by-model aggregation failed: {exc}", origin=_origin) from exc

    try:
        p50_ms = float((kpi_row.get("p50_duration_sec") or kpi_row.get("avg_duration_sec") or 0) * 1000)
        p95_ms = float((kpi_row.get("p95_duration_sec") or 0) * 1000)
        p99_ms = float((kpi_row.get("p99_duration_sec") or (kpi_row.get("p95_duration_sec") or 0) * 1.4) * 1000)
        latency_buckets = _build_latency_buckets(df, p50_ms, p95_ms, p99_ms)
        volume_series = _build_volume_series(df)
        sparklines = _build_sparklines(df)
        latency_series = _build_latency_series(df)
    except SparkPipelineError:
        raise
    except Exception as exc:
        raise SparkPipelineError(f"Chart aggregation failed: {exc}", origin=_origin) from exc
    finally:
        df.unpersist()

    return {
        "kpis": kpi_row,
        "token_by_model": token_by_model,
        "latency_buckets": latency_buckets,
        "volume_series": volume_series,
        "sparklines": sparklines,
        "latency_series": latency_series,
    }


def _build_latency_buckets(df: Any, p50_ms: float, p95_ms: float, p99_ms: float) -> list[dict]:
    width = _BUCKET_WIDTH_MS
    n = _BUCKET_COUNT
    buckets = [
        {"ms": i * width, "label": str(i * width), "count": 0,
         "band": "p50" if (i * width + width / 2) < p50_ms else ("p95" if (i * width + width / 2) < p95_ms else "p99")}
        for i in range(n)
    ]
    for row in df.withColumn("bucket", F.floor(F.col("duration_ms") / width).cast("long")).groupBy("bucket").agg(F.count("*").alias("cnt")).collect():
        idx = int(row["bucket"] or 0)
        if 0 <= idx < n:
            buckets[idx]["count"] = int(row["cnt"])
    return buckets


def _build_sparklines(df: Any) -> dict[str, list[float]]:
    """Builds 24-bucket time-series arrays for KPI card sparklines."""
    range_row = df.filter(F.col("start_time").isNotNull()).agg(
        F.min(F.unix_timestamp("start_time")).alias("min_ts"),
        F.max(F.unix_timestamp("start_time")).alias("max_ts"),
    ).collect()

    if not range_row or not range_row[0]["min_ts"]:
        return {
            "traces": [0.0] * 24,
            "latency": [0.0] * 24,
            "tokens": [0.0] * 24,
            "error_rate": [0.0] * 24,
        }

    min_ts = int(range_row[0]["min_ts"])
    max_ts = int(range_row[0]["max_ts"])
    total_range_s = max(1, max_ts - min_ts)
    bucket_width_s = max(1.0, total_range_s / 24.0)

    bucketed_df = df.filter(F.col("start_time").isNotNull()).withColumn(
        "bucket_idx",
        F.least(
            F.lit(23),
            F.floor((F.unix_timestamp("start_time") - min_ts) / bucket_width_s).cast("long")
        )
    )

    agg_rows = bucketed_df.groupBy("bucket_idx").agg(
        F.count("trace_id").alias("trace_cnt"),
        F.avg("duration_sec").alias("avg_dur"),
        F.sum(F.col("input_tokens") + F.col("output_tokens")).alias("tot_tok"),
        F.sum("error_count").alias("err_cnt"),
        F.sum("span_count").alias("span_cnt"),
    ).collect()

    traces = [0.0] * 24
    latency = [0.0] * 24
    tokens = [0.0] * 24
    error_rate = [0.0] * 24

    for r in agg_rows:
        idx = int(r["bucket_idx"] or 0)
        if 0 <= idx < 24:
            traces[idx] = float(r["trace_cnt"] or 0)
            latency[idx] = round(float((r["avg_dur"] or 0) * 1000), 1)
            tokens[idx] = float(r["tot_tok"] or 0)
            s_cnt = int(r["span_cnt"] or 0)
            e_cnt = int(r["err_cnt"] or 0)
            error_rate[idx] = round((e_cnt / max(1, s_cnt)) * 100, 2)

    return {
        "traces": traces,
        "latency": latency,
        "tokens": tokens,
        "error_rate": error_rate,
    }


def _build_latency_series(df: Any) -> list[dict]:
    """p50 / p95 trace duration over time, in 24 equal buckets across the traces in range.

    Buckets without traces are left out, so the chart draws a line between the ones that have data.
    """
    timed = df.filter(F.col("start_time").isNotNull())
    range_row = timed.agg(
        F.min(F.unix_timestamp("start_time")).alias("min_ts"),
        F.max(F.unix_timestamp("start_time")).alias("max_ts"),
    ).collect()
    if not range_row or not range_row[0]["min_ts"]:
        return []

    min_ts = int(range_row[0]["min_ts"])
    max_ts = int(range_row[0]["max_ts"])
    bucket_width_s = max(1.0, (max_ts - min_ts) / 24.0)

    rows = (
        timed.withColumn(
            "bucket_idx",
            F.least(F.lit(23), F.floor((F.unix_timestamp("start_time") - min_ts) / bucket_width_s).cast("long")),
        )
        .groupBy("bucket_idx")
        .agg(
            F.count("trace_id").alias("cnt"),
            F.percentile_approx("duration_ms", 0.50).alias("p50_ms"),
            F.percentile_approx("duration_ms", 0.95).alias("p95_ms"),
        )
        .orderBy("bucket_idx")
        .collect()
    )
    result = []
    for r in rows:
        ts = int(min_ts + int(r["bucket_idx"] or 0) * bucket_width_s)
        result.append({
            "bucket_ts": ts,
            "t": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
            "p50_ms": int(r["p50_ms"] or 0),
            "p95_ms": int(r["p95_ms"] or 0),
            "count": int(r["cnt"] or 0),
        })
    return result


def _build_volume_series(df: Any) -> list[dict]:
    window_s = _VOLUME_WINDOW_MINUTES * 60
    rows = (
        df.select(F.explode("models_used").alias("model"), F.col("start_time"))
        .filter(F.col("start_time").isNotNull())
        .withColumn("bucket_ts", (F.floor(F.unix_timestamp("start_time") / window_s) * window_s).cast("long"))
        .groupBy("bucket_ts", "model")
        .agg(F.count("*").alias("cnt"))
        .orderBy("bucket_ts")
        .collect()
    )
    pivot: dict[int, dict] = {}
    all_models: set[str] = set()
    for row in rows:
        ts, m, cnt = int(row["bucket_ts"]), row["model"], int(row["cnt"])
        all_models.add(m)
        pivot.setdefault(ts, {"bucket_ts": ts})[m] = cnt

    result = []
    for ts in sorted(pivot):
        entry = pivot[ts]
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        entry["t"] = dt.isoformat()
        entry["label"] = dt.strftime("%H:%M")
        for m in all_models:
            entry.setdefault(m, 0)
        result.append(entry)
    return result


# ── 2. Trace list mapping (pure Python) ──────────────────────────────────────

def map_trace_list(raw_traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Maps raw Mistral trace dicts → frontend Trace shape."""
    return [
        {
            "trace_id": t.get("trace_id") or "",
            "root": str(t.get("root_span_name") or t.get("service_name") or "unknown"),
            "duration_ms": _ns_to_ms(t.get("duration_ns")),
            "nb_spans": int(t.get("span_count") or 0),
            "status": _status(t.get("status_code")),
            "started_at": t.get("start_time") or "",
            "models_used": t.get("models_used") or [],
            "input_tokens": int(t.get("input_tokens") or 0),
            "output_tokens": int(t.get("output_tokens") or 0),
            "spans": [],
        }
        for t in raw_traces
    ]


# ── 3. Span mapping (pure Python) ─────────────────────────────────────────────

def map_spans(trace_id: str, raw_spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Maps raw Mistral span dicts → frontend Span shape for the waterfall view."""
    if not raw_spans:
        return []

    start_times = [_parse_iso(str(s.get("start_time") or "")) for s in raw_spans]
    valid = [t for t in start_times if t is not None]
    trace_origin = min(valid) if valid else None

    result = []
    for s in raw_spans:
        span_start = _parse_iso(str(s.get("start_time") or ""))
        start_ms = int((span_start - trace_origin).total_seconds() * 1000) if (trace_origin and span_start) else 0

        input_tok = int(s.get("usage_input_tokens") or 0)
        output_tok = int(s.get("usage_output_tokens") or 0)
        tokens = (input_tok + output_tok) or None

        raw_attrs: dict = s.get("span_attributes") or {}
        attributes: dict[str, Any] = dict(raw_attrs) if isinstance(raw_attrs, dict) else {}
        for key, field in [("request_model", "request_model"), ("response_model", "response_model"),
                            ("temperature", "request_temperature"), ("tool_name", "tool_name")]:
            if s.get(field) is not None:
                attributes[key] = s[field]

        parent_id = s.get("parent_span_id")
        if not parent_id or parent_id.strip("\x00") == "":
            parent_id = None

        result.append({
            "span_id": s.get("span_id") or "",
            "parent_span_id": parent_id,
            "trace_id": trace_id,
            "name": s.get("span_name") or s.get("operation_name") or "span",
            "kind": _operation_to_kind(s.get("operation_name")),
            "start_ms": max(0, start_ms),
            "duration_ms": _ns_to_ms(s.get("duration_ns")),
            "status": _status(s.get("status_code")),
            "agent_name": s.get("agent_name") or None,
            "tokens": tokens,
            "event_id": None,
            "attributes": attributes,
        })

    return result
