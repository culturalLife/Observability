"""
app/api/v1/routes/annotations.py
--------------------------------
Reviewer annotations on judge verdicts and fix cards (see app/services/evaluation/annotation_service.py).

GET    /api/annotations                    — list (most recently updated first)
PUT    /api/annotations                    — create or update the current user's annotation of a target
POST   /api/annotations/{id}/recheck       — re-run the judge on the saved input plus the reviewer's note
DELETE /api/annotations/{id}               — delete one annotation
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.dependencies import authenticate
from app.auth.sessions import CurrentUser
from app.core.exceptions import JudgeNotFoundError, MistralAPIError, MistralRateLimitError
from app.repositories import annotations_repository as repo
from app.schemas.annotations import SaveAnnotationRequest
from app.services.evaluation import annotation_service
from app.services.evaluation.annotation_service import RecheckUnavailable

log = logging.getLogger("mistral_obs.routes.annotations")
router = APIRouter(prefix="/annotations", tags=["Annotations"])


def _require_own(annotation_id: str, user: CurrentUser) -> None:
    """A reviewer changes only their own annotations; the administrator can change all."""
    annotation = repo.get_annotation(annotation_id)
    if not annotation:
        raise HTTPException(status_code=404, detail=f"Annotation {annotation_id!r} not found")
    if annotation.get("author") != user.email and not user.is_admin:
        raise HTTPException(status_code=403, detail="Only the reviewer who wrote this can change it.")


@router.get("", response_model=List[Dict[str, Any]])
def list_annotations(
    target_type: Optional[str] = Query(default=None, description="'judge_verdict' or 'fix_card'"),
    target_id: Optional[str] = Query(default=None, description="Execution or trace id"),
    limit: int = Query(default=2000, ge=1, le=10_000),
):
    return repo.list_annotations(target_type=target_type, target_id=target_id, limit=limit)


@router.put("", response_model=Dict[str, Any])
def save_annotation(body: SaveAnnotationRequest):
    try:
        return annotation_service.save(
            target_type=body.target_type,
            target_id=body.target_id,
            sub_id=body.sub_id,
            rating=body.rating,
            comment=body.comment,
            corrected_verdict=body.corrected_verdict,
            verdict=body.verdict.model_dump() if body.verdict else None,
            card=body.card.model_dump() if body.card else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{annotation_id}/recheck", response_model=Dict[str, Any])
def recheck_annotation(annotation_id: str, user: CurrentUser = Depends(authenticate)):
    """Runs the judge again with the reviewer's note. The original verdict is kept."""
    _require_own(annotation_id, user)
    try:
        return annotation_service.recheck(annotation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Annotation {annotation_id!r} not found") from exc
    except JudgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"{exc} It may have been deleted.") from exc
    except RecheckUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        log.error("Re-running the judge of annotation %s failed: %s", annotation_id, exc)
        raise HTTPException(status_code=502, detail=f"Re-running the judge failed: {exc}") from exc


@router.delete("/{annotation_id}", response_model=Dict[str, Any])
def delete_annotation(annotation_id: str, user: CurrentUser = Depends(authenticate)):
    _require_own(annotation_id, user)
    if not repo.delete(annotation_id):
        raise HTTPException(status_code=404, detail=f"Annotation {annotation_id!r} not found")
    return {"deleted": annotation_id}
