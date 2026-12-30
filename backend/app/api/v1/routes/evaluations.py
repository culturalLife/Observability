"""
app/api/v1/routes/evaluations.py
--------------------------------
FastAPI route module for Batch Trace Evaluation & Codestral Remediation.

POST /api/evaluations/batch  — Run full batch scan, multi-judge evaluation & Codestral diagnosis
"""

from __future__ import annotations

import logging
from typing import Any
from fastapi import APIRouter, HTTPException

from app.core.exceptions import MistralAPIError, MistralRateLimitError
from app.schemas.evaluations import BatchEvaluationRequest
from app.services.evaluation.trace_eval_service import scan_and_remediate_trace_batch

log = logging.getLogger("mistral_obs.routes.evaluations")
router = APIRouter()


@router.post("/evaluations/batch", tags=["Evaluations & Remediation"])
def run_batch_evaluation(payload: BatchEvaluationRequest) -> dict[str, Any]:
    """
    Executes a complete batch evaluation across recent workflow traces:
      1. Groups spans into multi-agent execution units
      2. Runs selected workspace judges and token efficiency detectors
      3. Pinpoints anomalies (quality defects and token waste)
      4. Synthesizes automated Codestral remediation proposals
    """
    _origin = "app.api.v1.routes.evaluations.run_batch_evaluation"
    try:
        result = scan_and_remediate_trace_batch(
            count=payload.count,
            service_name=payload.service_name,
            status=payload.status,
            target_trace_id=payload.target_trace_id,
            selected_judge_ids=payload.selected_judge_ids,
            selected_detector_ids=payload.selected_detector_ids,
            evaluation_packages=payload.evaluation_packages,
        )
        return result
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        log.error("[%s] API error: %s", _origin, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        log.error("[%s] Unexpected error: %s", _origin, exc)
        raise HTTPException(status_code=500, detail=f"Batch evaluation failed: {exc}") from exc
