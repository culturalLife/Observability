"""
app/integrations/mistral/datasets.py
-------------------------------------
Mistral Observability Datasets API integration.

Public functions:
  list_datasets(page_size, page, q)                     → dict with count & normalised datasets list
  fetch_dataset(dataset_id)                             → normalised dataset dict
  create_dataset(name, description)                     → normalised newly created dataset dict
  update_dataset(dataset_id, name, description)         → normalised updated dataset dict
  delete_dataset(dataset_id)                            → confirmation dict
  list_dataset_records(dataset_id, page_size, page)     → dict with count & normalised records list
  create_dataset_record(dataset_id, payload, properties) → normalised newly created record dict
  export_dataset_to_jsonl(dataset_id)                  → export response dict with download link / file_id

All SDK calls wrap exceptions in typed DatasetNotFoundError or MistralAPIError.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.core.exceptions import APIKeyMissingError, DatasetNotFoundError, MistralAPIError
from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.utils import is_not_found_error, obj_to_dict

log = logging.getLogger("mistral_obs.mistral.datasets")


def list_datasets(
    page_size: int = 50,
    page: int = 1,
    q: Optional[str] = None,
) -> dict[str, Any]:
    """
    Lists all datasets in the workspace with optional search query q.
    """
    _origin = "app.integrations.mistral.datasets.list_datasets"
    try:
        client = get_mistral_client()
        kwargs: dict[str, Any] = {"page_size": page_size, "page": page}
        if q:
            kwargs["q"] = q

        res = client.beta.observability.datasets.list(**kwargs)
        res_dict = obj_to_dict(res)

        datasets_data = res_dict.get("datasets") or res_dict
        if isinstance(datasets_data, dict):
            raw_list = datasets_data.get("results") or []
            count = datasets_data.get("count") or len(raw_list)
        elif isinstance(datasets_data, list):
            raw_list = datasets_data
            count = len(raw_list)
        else:
            raw_list = []
            count = 0

    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral datasets.list() failed: {exc}", origin=_origin) from exc

    datasets: list[dict[str, Any]] = []
    for d in raw_list:
        try:
            datasets.append(obj_to_dict(d))
        except Exception as exc:
            log.warning("[%s] Failed to normalise dataset object: %s", _origin, exc)

    return {"count": count, "datasets": datasets}


def fetch_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Fetches a single dataset by dataset_id.
    """
    _origin = "app.integrations.mistral.datasets.fetch_dataset"
    try:
        client = get_mistral_client()
        d = client.beta.observability.datasets.fetch(dataset_id=dataset_id)
        if not d:
            raise DatasetNotFoundError(dataset_id, origin=_origin)
        return obj_to_dict(d)
    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.fetch({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc


def create_dataset(name: str, description: str) -> dict[str, Any]:
    """
    Creates a new dataset container.
    """
    _origin = "app.integrations.mistral.datasets.create_dataset"
    try:
        client = get_mistral_client()
        d = client.beta.observability.datasets.create(name=name, description=description)
        return obj_to_dict(d)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral datasets.create() failed: {exc}", origin=_origin) from exc


def update_dataset(
    dataset_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> dict[str, Any]:
    """
    Updates dataset metadata.
    """
    _origin = "app.integrations.mistral.datasets.update_dataset"
    try:
        client = get_mistral_client()
        kwargs: dict[str, Any] = {"dataset_id": dataset_id}
        if name:
            kwargs["name"] = name
        if description:
            kwargs["description"] = description

        d = client.beta.observability.datasets.update(**kwargs)
        return obj_to_dict(d)
    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.update({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc


def delete_dataset(dataset_id: str) -> dict[str, Any]:
    """
    Deletes a dataset by ID.
    """
    _origin = "app.integrations.mistral.datasets.delete_dataset"
    try:
        client = get_mistral_client()
        client.beta.observability.datasets.delete(dataset_id=dataset_id)
        return {
            "status": "success",
            "dataset_id": dataset_id,
            "message": f"Dataset '{dataset_id}' deleted.",
        }
    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.delete({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc


def list_dataset_records(
    dataset_id: str,
    page_size: int = 50,
    page: int = 1,
) -> dict[str, Any]:
    """
    Lists existing records inside a dataset.
    """
    _origin = "app.integrations.mistral.datasets.list_dataset_records"
    try:
        client = get_mistral_client()
        res = client.beta.observability.datasets.list_records(
            dataset_id=dataset_id,
            page_size=page_size,
            page=page,
        )
        res_dict = obj_to_dict(res)

        records_data = res_dict.get("records") or res_dict
        if isinstance(records_data, dict):
            raw_list = records_data.get("results") or []
            count = records_data.get("count") or len(raw_list)
        elif isinstance(records_data, list):
            raw_list = records_data
            count = len(raw_list)
        else:
            raw_list = []
            count = 0

    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.list_records({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc

    records: list[dict[str, Any]] = []
    for r in raw_list:
        try:
            records.append(obj_to_dict(r))
        except Exception as exc:
            log.warning("[%s] Failed to normalise record object: %s", _origin, exc)

    return {"dataset_id": dataset_id, "count": count, "records": records}


def create_dataset_record(
    dataset_id: str,
    payload: Dict[str, Any],
    properties: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Adds a single evaluation record to a dataset.
    """
    _origin = "app.integrations.mistral.datasets.create_dataset_record"
    try:
        client = get_mistral_client()
        kwargs: dict[str, Any] = {
            "dataset_id": dataset_id,
            "payload": payload,
        }
        if properties:
            kwargs["properties"] = properties

        r = client.beta.observability.datasets.create_record(**kwargs)
        return obj_to_dict(r)
    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.create_record({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc


def export_dataset_to_jsonl(dataset_id: str) -> dict[str, Any]:
    """
    Exports a dataset to JSONL format.
    """
    _origin = "app.integrations.mistral.datasets.export_dataset_to_jsonl"
    try:
        client = get_mistral_client()
        res = client.beta.observability.datasets.export_to_jsonl(dataset_id=dataset_id)
        return obj_to_dict(res)
    except (APIKeyMissingError, DatasetNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise DatasetNotFoundError(dataset_id, origin=_origin) from exc
        raise MistralAPIError(
            f"Mistral datasets.export_to_jsonl({dataset_id!r}) failed: {exc}", origin=_origin
        ) from exc
