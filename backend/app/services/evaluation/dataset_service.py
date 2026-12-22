"""
app/services/evaluation/dataset_service.py
------------------------------------------
Business logic layer for Mistral Datasets.

Responsibilities:
  - Format requests & parameters for the integration layer
  - Handle optional query parameters and search filtering
  - Provide domain-specific responses for frontend consumption
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.integrations.mistral import datasets as datasets_integration

log = logging.getLogger("mistral_obs.services.dataset")


def get_datasets_list(
    page_size: int = 50,
    page: int = 1,
    q: Optional[str] = None,
) -> dict[str, Any]:
    """
    Returns the list of datasets and total count.
    """
    _origin = "app.services.evaluation.dataset_service.get_datasets_list"
    res = datasets_integration.list_datasets(page_size=page_size, page=page, q=q)
    log.debug("[%s] Returned %d datasets.", _origin, len(res.get("datasets", [])))
    return {
        "status": "ok",
        "count": res.get("count", 0),
        "datasets": res.get("datasets", []),
    }


def get_dataset_detail(dataset_id: str) -> dict[str, Any]:
    """
    Returns full detail for a single dataset.
    """
    _origin = "app.services.evaluation.dataset_service.get_dataset_detail"
    dataset = datasets_integration.fetch_dataset(dataset_id)
    log.debug("[%s] Fetched detail for dataset %r.", _origin, dataset_id)
    return {"status": "ok", "dataset": dataset}


def create_new_dataset(name: str, description: str) -> dict[str, Any]:
    """
    Creates a new dataset definition.
    """
    _origin = "app.services.evaluation.dataset_service.create_new_dataset"
    dataset = datasets_integration.create_dataset(name=name, description=description)
    log.info(
        "[%s] Successfully created dataset %r (id=%s).",
        _origin,
        name,
        dataset.get("id"),
    )
    return {"status": "created", "dataset": dataset}


def update_existing_dataset(
    dataset_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> dict[str, Any]:
    """
    Updates existing dataset metadata.
    """
    _origin = "app.services.evaluation.dataset_service.update_existing_dataset"
    dataset = datasets_integration.update_dataset(
        dataset_id=dataset_id,
        name=name,
        description=description,
    )
    log.info("[%s] Updated dataset %r.", _origin, dataset_id)
    return {"status": "ok", "dataset": dataset}


def remove_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Deletes a dataset by ID.
    """
    _origin = "app.services.evaluation.dataset_service.remove_dataset"
    res = datasets_integration.delete_dataset(dataset_id)
    log.info("[%s] Deleted dataset %r.", _origin, dataset_id)
    return res


def get_dataset_records(
    dataset_id: str,
    page_size: int = 50,
    page: int = 1,
) -> dict[str, Any]:
    """
    Returns records inside a dataset.
    """
    _origin = "app.services.evaluation.dataset_service.get_dataset_records"
    res = datasets_integration.list_dataset_records(
        dataset_id=dataset_id,
        page_size=page_size,
        page=page,
    )
    log.debug(
        "[%s] Fetched %d records for dataset %r.",
        _origin,
        len(res.get("records", [])),
        dataset_id,
    )
    return {
        "status": "ok",
        "dataset_id": dataset_id,
        "count": res.get("count", 0),
        "records": res.get("records", []),
    }


def add_record_to_dataset(
    dataset_id: str,
    payload: Dict[str, Any],
    properties: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Adds a new record item to a dataset.
    """
    _origin = "app.services.evaluation.dataset_service.add_record_to_dataset"
    record = datasets_integration.create_dataset_record(
        dataset_id=dataset_id,
        payload=payload,
        properties=properties,
    )
    log.info("[%s] Added record to dataset %r.", _origin, dataset_id)
    return {"status": "created", "dataset_id": dataset_id, "record": record}


def export_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Exports a dataset to JSONL format.
    """
    _origin = "app.services.evaluation.dataset_service.export_dataset"
    result = datasets_integration.export_dataset_to_jsonl(dataset_id)
    log.info("[%s] Exported dataset %r to JSONL.", _origin, dataset_id)
    return {"status": "ok", "dataset_id": dataset_id, "export": result}
