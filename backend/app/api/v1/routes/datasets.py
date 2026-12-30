"""
app/api/v1/routes/datasets.py
-------------------------------
FastAPI route module for Mistral Observability Datasets.

GET    /api/datasets                      — List all datasets
POST   /api/datasets                      — Create a new dataset
GET    /api/datasets/{dataset_id}         — Get dataset detail
PATCH  /api/datasets/{dataset_id}         — Update dataset metadata
DELETE /api/datasets/{dataset_id}         — Delete a dataset
GET    /api/datasets/{dataset_id}/records — List records in a dataset
POST   /api/datasets/{dataset_id}/records — Add a record to a dataset
POST   /api/datasets/{dataset_id}/export  — Export dataset to JSONL
"""

from __future__ import annotations

from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException, Query

from app.core.exceptions import DatasetNotFoundError, MistralAPIError, MistralRateLimitError
from app.schemas.datasets import CreateDatasetRequest, CreateRecordRequest, UpdateDatasetRequest
from app.services.evaluation.dataset_service import (
    add_record_to_dataset,
    create_new_dataset,
    export_dataset,
    get_dataset_detail,
    get_dataset_records,
    get_datasets_list,
    remove_dataset,
    update_existing_dataset,
)

router = APIRouter()


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/datasets", tags=["Datasets"])
def list_datasets(
    q: Optional[str] = Query(None, description="Search query string"),
    page_size: int = Query(50, ge=1, le=200),
    page: int = Query(1, ge=1),
) -> dict[str, Any]:
    """
    Returns a paginated list of all evaluation datasets.
    """
    try:
        return get_datasets_list(page_size=page_size, page=page, q=q)
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error listing datasets: {exc}") from exc


@router.post("/datasets", tags=["Datasets"], status_code=201)
def create_dataset(payload: CreateDatasetRequest) -> dict[str, Any]:
    """
    Creates a new dataset container.
    """
    try:
        return create_new_dataset(name=payload.name, description=payload.description)
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error creating dataset: {exc}") from exc


@router.get("/datasets/{dataset_id}", tags=["Datasets"])
def get_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Returns full details for a single dataset.
    """
    try:
        return get_dataset_detail(dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error fetching dataset {dataset_id!r}: {exc}",
        ) from exc


@router.patch("/datasets/{dataset_id}", tags=["Datasets"])
def update_dataset(dataset_id: str, payload: UpdateDatasetRequest) -> dict[str, Any]:
    """
    Updates a dataset's name or description.
    """
    try:
        return update_existing_dataset(
            dataset_id=dataset_id,
            name=payload.name,
            description=payload.description,
        )
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error updating dataset {dataset_id!r}: {exc}",
        ) from exc


@router.delete("/datasets/{dataset_id}", tags=["Datasets"])
def delete_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Deletes a dataset by ID.
    """
    try:
        return remove_dataset(dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error deleting dataset {dataset_id!r}: {exc}",
        ) from exc


@router.get("/datasets/{dataset_id}/records", tags=["Datasets"])
def list_records(
    dataset_id: str,
    page_size: int = Query(50, ge=1, le=200),
    page: int = Query(1, ge=1),
) -> dict[str, Any]:
    """
    Lists the evaluation records in a dataset.
    """
    try:
        return get_dataset_records(dataset_id=dataset_id, page_size=page_size, page=page)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error listing records for dataset {dataset_id!r}: {exc}",
        ) from exc


@router.post("/datasets/{dataset_id}/records", tags=["Datasets"], status_code=201)
def create_record(dataset_id: str, payload: CreateRecordRequest) -> dict[str, Any]:
    """
    Creates a new evaluation record in a dataset.
    """
    try:
        record_payload: Dict[str, Any] = {"messages": payload.messages}
        properties: Dict[str, Any] = payload.properties or {}
        if payload.expected is not None:
            properties["expected"] = payload.expected
        if payload.difficulty is not None:
            properties["difficulty"] = payload.difficulty

        return add_record_to_dataset(
            dataset_id=dataset_id,
            payload=record_payload,
            properties=properties or None,
        )
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error adding record to dataset {dataset_id!r}: {exc}",
        ) from exc


@router.post("/datasets/{dataset_id}/export", tags=["Datasets"])
def export_to_jsonl(dataset_id: str) -> dict[str, Any]:
    """
    Exports dataset records into a JSONL file via Mistral Files API.
    """
    try:
        return export_dataset(dataset_id=dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MistralRateLimitError:
        raise
    except MistralAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected error exporting dataset {dataset_id!r}: {exc}",
        ) from exc
