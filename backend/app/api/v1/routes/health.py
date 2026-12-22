"""
app/api/v1/routes/health.py
-----------------------------
GET /api/health  —  Liveness probe.
Returns Spark status without triggering a pipeline run.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/health", tags=["Health"])
async def health() -> dict:
    """Quick liveness probe — returns Spark session status."""
    try:
        from app.integrations.spark.session import _spark_instance
        spark_ready = _spark_instance is not None
    except Exception:
        spark_ready = False

    return {"status": "ok", "spark_ready": spark_ready}
