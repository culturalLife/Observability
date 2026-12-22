"""
app/services/telemetry/filters.py
---------------------------------
Shared trace filters for the telemetry services.

Mistral traces carry an `environment` field that is empty when the SDK caller
did not set one. Empty values are exposed as UNSET_ENVIRONMENT so the frontend
has a concrete value to list and filter on.
"""

from __future__ import annotations

from typing import Any

UNSET_ENVIRONMENT = "unset"


def environment_of(trace: dict[str, Any]) -> str:
    """Environment name of a raw trace, or UNSET_ENVIRONMENT when it has none."""
    return str(trace.get("environment") or "").strip() or UNSET_ENVIRONMENT


def filter_by_environment(traces: list[dict[str, Any]], environment: str | None) -> list[dict[str, Any]]:
    """Keeps the traces of one environment; no-op when `environment` is empty."""
    if not environment:
        return traces
    wanted = environment.strip().lower()
    return [t for t in traces if environment_of(t).lower() == wanted]


def filter_options(traces: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Distinct environments and models present in the given raw traces."""
    environments = sorted({environment_of(t) for t in traces})
    models = sorted({str(m) for t in traces for m in (t.get("models_used") or []) if m})
    return {"environments": environments, "models": models}
