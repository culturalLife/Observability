"""
app/api/v1/routes/judges.py
-----------------------------
FastAPI route module for Multi-Provider & Mistral Observability Judges.

GET    /api/judges/providers        — List supported LLM providers and their backend credential status
POST   /api/judges/credentials      — Save/update provider API key and Base URL to backend
GET    /api/judges                  — List all judges (native + external multi-provider)
POST   /api/judges                  — Create a new judge (native Mistral or multi-provider)
GET    /api/judges/{judge_id}       — Get judge detail
POST   /api/judges/{judge_id}/eval  — Run live evaluation on conversation payload
DELETE /api/judges/{judge_id}       — Delete a judge
"""

from __future__ import annotations

from typing import Any, List, Optional
from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import JudgeNotFoundError, MistralAPIError, MistralRateLimitError
from app.catalog.llm_providers import (
    get_provider_status_list,
    save_provider_credentials,
    test_and_fetch_provider_models,
)
from app.schemas.judges import (
    CreateJudgeRequest,
    EvalConversationRequest,
    SaveCredentialsRequest,
    TestProviderCredentialsRequest,
)
from app.services.evaluation.judge_service import (
    create_new_judge,
    evaluate_conversation,
    get_detectors_list,
    get_judge_detail,
    get_judges_list,
    remove_judge,
)

router = APIRouter()


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/judges/providers", tags=["Judges"])
def list_providers() -> dict[str, Any]:
    """
    Returns supported LLM providers, curated model lists, and backend credential status.
    """
    try:
        providers = get_provider_status_list()
        return {"status": "ok", "count": len(providers), "providers": providers}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed listing providers: {exc}") from exc


@router.post("/judges/providers/test", tags=["Judges"])
def test_provider_credentials(payload: TestProviderCredentialsRequest) -> dict[str, Any]:
    """
    Tests credentials against target provider and returns live verified models.
    """
    try:
        return test_and_fetch_provider_models(
            provider_id=payload.provider,
            api_key=payload.api_key,
            base_url=payload.base_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed testing provider credentials: {exc}") from exc


@router.post("/judges/credentials", tags=["Judges"])
def save_credentials(payload: SaveCredentialsRequest) -> dict[str, Any]:
    """
    Saves or updates API credentials for a specific provider in the backend .env file.
    """
    try:
        return save_provider_credentials(
            provider_id=payload.provider,
            api_key=payload.api_key,
            base_url=payload.base_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed saving credentials: {exc}") from exc


@router.get("/judges/detectors", tags=["Judges"])
def list_token_detectors() -> dict[str, Any]:
    """
    Returns the unified catalog of deterministic Token Efficiency detectors.
    """
    detectors = get_detectors_list()
    return {"status": "ok", "count": len(detectors), "detectors": detectors}


@router.get("/judges", tags=["Judges"])
def list_judges(
    type_filter: Optional[List[str]] = Query(None, description="Filter by type: REGRESSION, CLASSIFICATION"),
    model_filter: Optional[List[str]] = Query(None, description="Filter by model name"),
    provider_filter: Optional[List[str]] = Query(None, description="Filter by provider: mistral, openai, anthropic, nvidia, groq, google, custom"),
    q: Optional[str] = Query(None, description="Search query string"),
    page_size: int = Query(50, ge=1, le=200),
    page: int = Query(1, ge=1),
) -> dict[str, Any]:
    """
    Returns a list of all judge rubrics (both native Mistral and custom multi-provider).
    """
    try:
        return get_judges_list(
            type_filter=type_filter,
            model_filter=model_filter,
            provider_filter=provider_filter,
            q=q,
            page_size=page_size,
            page=page,
        )
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing judges: {exc}") from exc


@router.post("/judges", tags=["Judges"], status_code=201)
def create_judge(payload: CreateJudgeRequest) -> dict[str, Any]:
    """
    Creates a new classification or regression judge rubric across any supported LLM provider.
    """
    try:
        formatted_options = [opt.model_dump() for opt in payload.options] if payload.options else None
        return create_new_judge(
            name=payload.name,
            description=payload.description,
            model_name=payload.model_name,
            output_type=payload.output_type,
            instructions=payload.instructions,
            provider=payload.provider or "mistral",
            min_val=payload.min_val,
            max_val=payload.max_val,
            min_desc=payload.min_desc,
            max_desc=payload.max_desc,
            options=formatted_options,
            tools=payload.tools,
            api_key=payload.api_key,
            base_url=payload.base_url,
            params=payload.params.model_dump(exclude_none=True) if payload.params else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error creating judge: {exc}") from exc


@router.get("/judges/{judge_id}", tags=["Judges"])
def get_judge(judge_id: str) -> dict[str, Any]:
    """
    Returns full details for a single judge definition.
    """
    try:
        return get_judge_detail(judge_id)
    except JudgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error fetching judge {judge_id!r}: {exc}") from exc


@router.post("/judges/{judge_id}/eval", tags=["Judges"])
def eval_conversation(judge_id: str, payload: EvalConversationRequest) -> dict[str, Any]:
    """
    Runs live evaluation on a conversation payload using a specific judge.
    """
    try:
        return evaluate_conversation(
            judge_id=judge_id,
            messages=payload.messages,
            properties=payload.properties,
            api_key_override=payload.api_key_override,
            base_url_override=payload.base_url_override,
        )
    except JudgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error evaluating conversation with judge {judge_id!r}: {exc}") from exc


@router.delete("/judges/{judge_id}", tags=["Judges"])
def delete_judge(judge_id: str) -> dict[str, Any]:
    """
    Deletes a judge definition by ID.
    """
    try:
        return remove_judge(judge_id)
    except JudgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error deleting judge {judge_id!r}: {exc}") from exc
