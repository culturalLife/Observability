"""
app/api/v1/routes/overview.py
--------------------------------
GET /api/overview  —  Dashboard KPIs + chart payloads.

Route contract:
  - Calls overview_service.get_overview(hours, model)
  - Returns 503 if API key is missing or Mistral is unreachable
  - Returns 500 on Spark pipeline failure
  - Backend always fetches 30-day raw data on cache miss; Spark
    filters to the requested [hours] window + [model] at aggregation time.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import MistralAPIError, MistralRateLimitError, SparkPipelineError
from app.services.telemetry.overview_service import get_overview

router = APIRouter()


@router.get("/overview", tags=["Overview"])
def overview(
    refresh: bool = Query(False, description="Force bypass the cache and rerun the pipeline"),
    hours: int = Query(24, ge=1, le=720, description="Aggregate window in hours (1–720). Raw 30-day cache is reused."),
    model: str | None = Query(None, description="Filter to a specific model name, e.g. mistral-large-latest"),
    environment: str | None = Query(None, description="Filter to one environment (see GET /api/filters)"),
) -> dict[str, Any]:
    """
    Returns PySpark-aggregated KPIs and chart data for the dashboard.

    The backend always fetches up to 30 days of raw traces from Mistral on a
    cache miss. PySpark then filters the cached DataFrame to the requested
    [hours] window and optional [model] before aggregating — no additional
    Mistral API calls are made per-request.

    Response:
    {
      "status": "success",
      "cached": bool,
      "kpis": { total_traces, total_spans, ... },
      "volume_series": [ { label, t, <model>: N, ... } ],
      "latency_buckets": [ { ms, label, count, band } ],
      "latency_series": [ { bucket_ts, t, p50_ms, p95_ms, count } ],
      "token_by_model": [ { model, input, output } ]
    }
    """
    try:
        result = get_overview(hours=hours, model=model, force_refresh=refresh, environment=environment)
        return {"status": "success", **result}

    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        status_code = 503 if "zero traces" not in str(exc) else 204
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    except SparkPipelineError as exc:
        raise HTTPException(status_code=500, detail=f"PySpark pipeline error: {exc}") from exc

    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error in overview: {exc}") from exc

