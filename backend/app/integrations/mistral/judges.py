"""
app/integrations/mistral/judges.py
----------------------------------
Mistral Observability Scorers (LLM-as-Judge) API integration via `client.beta.observability.evaluations.scorers`.

Public functions:
  list_judges(type_filter, model_filter, q, page_size, page) -> dict with counts & normalized judges list
  fetch_judge(judge_id)                                      -> normalized judge dict (by scorer slug)
  create_judge(...)                                          -> normalized newly created scorer dict
  eval_conversation(judge_id, messages, properties)          -> chat-completion evaluation result
  update_judge(...)                                          -> normalized updated scorer dict
  delete_judge(judge_id)                                     -> dict confirmation

All SDK calls wrap exceptions in typed JudgeNotFoundError or MistralAPIError.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
from typing import Any, Dict, List, Optional

from app.core.exceptions import APIKeyMissingError, JudgeNotFoundError, MistralAPIError
from app.integrations.mistral.client import get_mistral_client
from app.integrations.mistral.utils import is_not_found_error, obj_to_dict

log = logging.getLogger("mistral_obs.mistral.judges")

JUDGE_PARAM_KEYS = ("temperature", "top_p", "max_tokens", "random_seed")

# Hydrated scorers by slug, kept with the scorer's `updated_at`: a listing only re-fetches a scorer
# whose `updated_at` changed, instead of one `scorers.get` per scorer on every listing.
_hydrated: Dict[str, tuple[Any, Dict[str, Any]]] = {}
_hydrated_lock = threading.Lock()


def _forget(slug: str) -> None:
    with _hydrated_lock:
        _hydrated.pop(slug, None)


def _clean_params(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The scorer sampling params that are set, limited to the keys LlmJudgeParams accepts."""
    return {k: v for k, v in (params or {}).items() if k in JUDGE_PARAM_KEYS and v is not None}


def _with_scoring_guide(
    instructions: str,
    output_type: str,
    min_val: Optional[float],
    max_val: Optional[float],
    min_desc: Optional[str],
    max_desc: Optional[str],
    options: Optional[List[Dict[str, str]]],
) -> str:
    """
    The prompt with the score and label descriptions appended as a scoring guide. A scorer's
    output_spec holds only labels or a numeric range, so descriptions must live in the prompt.
    Lines already present in the prompt are not repeated.
    """
    lines: List[str] = []
    if output_type.upper() == "REGRESSION":
        if min_desc:
            lines.append(f"- {float(min_val if min_val is not None else 1.0)}: {min_desc}")
        if max_desc:
            lines.append(f"- {float(max_val if max_val is not None else 5.0)}: {max_desc}")
    else:
        lines.extend(
            f"- {o['value']}: {o['description']}"
            for o in options or []
            if o.get("value") and o.get("description")
        )
    lines = [line for line in lines if line not in instructions]
    if not lines:
        return instructions
    return f"{instructions.rstrip()}\n\nScoring guide:\n" + "\n".join(lines)


def _to_output_spec(
    output_type: str,
    min_val: Optional[float] = 1.0,
    max_val: Optional[float] = 5.0,
    options: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    if output_type.upper() == "REGRESSION":
        return {
            "type": "numeric",
            "min": float(min_val if min_val is not None else 1.0),
            "max": float(max_val if max_val is not None else 5.0),
        }
    labels = [o["value"] for o in (options or []) if o.get("value")] or ["good", "okay", "poor"]
    return {"type": "categorical", "labels": labels}


def _spec_to_judge_output(spec: Dict[str, Any]) -> Dict[str, Any]:
    spec_type = str(spec.get("type") or "").lower()
    if spec_type == "numeric":
        return {
            "type": "REGRESSION",
            "min": spec.get("min", 1.0),
            "max": spec.get("max", 5.0),
        }
    if spec_type == "boolean":
        return {
            "type": "CLASSIFICATION",
            "options": [
                {"value": "true", "description": ""},
                {"value": "false", "description": ""},
            ],
        }
    labels = spec.get("labels") or []
    return {
        "type": "CLASSIFICATION",
        "options": [{"value": str(lbl), "description": ""} for lbl in labels],
    }


def _scorer_to_judge(scorer_obj: Any) -> Dict[str, Any]:
    raw = obj_to_dict(scorer_obj)
    latest = obj_to_dict(raw.get("latest_version"))
    cfg = obj_to_dict(latest.get("config"))
    spec = obj_to_dict(cfg.get("output_spec"))
    slug = raw.get("slug") or raw.get("id") or ""
    params = cfg.get("params")
    variables = latest.get("variables")
    return {
        "id": slug,
        "slug": slug,
        "name": raw.get("name") or slug,
        "description": raw.get("description") or "",
        "model_name": cfg.get("model") or "mistral-medium-latest",
        "instructions": cfg.get("prompt_template") or "",
        "output": _spec_to_judge_output(spec) if spec else {"type": "CLASSIFICATION", "options": []},
        # Sampling settings of the scorer (temperature, top_p, max_tokens, random_seed), if any.
        "params": params if isinstance(params, dict) else {},
        # Template variables of the prompt, and the scorer version these settings come from.
        "variables": list(variables) if isinstance(variables, list) else [],
        "version": latest.get("version"),
        "tools": [],
        "kind": raw.get("kind", "llm_judge"),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
    }


def _hydrate(scorers_api: Any, summary: Any, origin: str) -> Dict[str, Any]:
    """The full judge for a listed scorer: from the cache while its `updated_at` is unchanged."""
    raw = obj_to_dict(summary)
    slug, stamp = raw.get("slug"), raw.get("updated_at")
    if not slug:
        return _scorer_to_judge(summary)
    with _hydrated_lock:
        hit = _hydrated.get(slug)
    if hit is not None and stamp is not None and hit[0] == stamp:
        return copy.deepcopy(hit[1])
    try:
        judge = _scorer_to_judge(scorers_api.get(scorer_slug=slug))
    except Exception as exc:
        log.debug("[%s] Could not hydrate scorer %r: %s", origin, slug, exc)
        return _scorer_to_judge(summary)
    if stamp is not None:
        with _hydrated_lock:
            _hydrated[slug] = (stamp, copy.deepcopy(judge))
    return judge


def list_judges(
    type_filter: Optional[List[str]] = None,
    model_filter: Optional[List[str]] = None,
    q: Optional[str] = None,
    page_size: int = 50,
    page: int = 1,
) -> dict[str, Any]:
    """Lists workspace scorers via `client.beta.observability.evaluations.scorers.list`."""
    _origin = "app.integrations.mistral.judges.list_judges"
    try:
        client = get_mistral_client()
        scorers_api = client.beta.observability.evaluations.scorers
        kwargs: dict[str, Any] = {"page_size": page_size, "page": page}
        if q:
            kwargs["q"] = q

        res = scorers_api.list(**kwargs)
        scorers_page = getattr(res, "scorers", None)
        summaries = getattr(scorers_page, "results", None) or []

        type_set = {t.upper() for t in type_filter} if type_filter else None
        model_set = set(model_filter) if model_filter else None

        judges: list[dict[str, Any]] = []
        for s in summaries:
            j = _hydrate(scorers_api, s, _origin)
            if type_set and (j["output"].get("type") or "").upper() not in type_set:
                continue
            if model_set and j.get("model_name") not in model_set:
                continue
            judges.append(j)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral scorers.list() failed: {exc}", origin=_origin) from exc

    return {"count": len(judges), "judges": judges}


def fetch_judge(judge_id: str, version: Optional[int] = None) -> dict[str, Any]:
    """
    Fetches a single scorer definition by slug (`judge_id`): its latest version, or the given
    `version` (scorers.get_version) so a re-run uses the exact prompt, model and spec of the
    verdict it re-checks.
    """
    _origin = "app.integrations.mistral.judges.fetch_judge"
    try:
        client = get_mistral_client()
        scorers_api = client.beta.observability.evaluations.scorers
        scorer = scorers_api.get(scorer_slug=judge_id)
        if not scorer:
            raise JudgeNotFoundError(judge_id, origin=_origin)
        if version is None:
            return _scorer_to_judge(scorer)
        raw = obj_to_dict(scorer)
        raw["latest_version"] = scorers_api.get_version(scorer_slug=judge_id, version=version)
        return _scorer_to_judge(raw)
    except (APIKeyMissingError, JudgeNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise JudgeNotFoundError(judge_id, origin=_origin) from exc
        raise MistralAPIError(f"Mistral scorers.get({judge_id!r}) failed: {exc}", origin=_origin) from exc


def create_judge(
    name: str,
    description: str,
    model_name: str,
    output_type: str,
    instructions: str,
    min_val: Optional[float] = 1.0,
    max_val: Optional[float] = 5.0,
    min_desc: Optional[str] = None,
    max_desc: Optional[str] = None,
    options: Optional[List[Dict[str, str]]] = None,
    tools: Optional[List[str]] = None,
    params: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Creates a new LLM-as-judge scorer via `evaluations.scorers.create`. Score and label
    descriptions are written into the prompt as a scoring guide (the output spec only holds
    labels or a range); `params` are the scorer's sampling settings.
    """
    del tools  # Scorers run no tools.
    _origin = "app.integrations.mistral.judges.create_judge"
    try:
        client = get_mistral_client()
        output_spec = _to_output_spec(output_type, min_val=min_val, max_val=max_val, options=options)
        config: Dict[str, Any] = {
            "model": model_name,
            "prompt_template": _with_scoring_guide(
                instructions, output_type, min_val, max_val, min_desc, max_desc, options
            ),
            "output_spec": output_spec,
        }
        if _clean_params(params):
            config["params"] = _clean_params(params)
        scorer = client.beta.observability.evaluations.scorers.create(
            name=name,
            description=description,
            kind="llm_judge",
            config=config,
        )
        return _scorer_to_judge(scorer)
    except (APIKeyMissingError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(f"Mistral scorers.create() failed: {exc}", origin=_origin) from exc


def eval_conversation(
    judge_id: str,
    messages: List[Dict[str, Any]],
    properties: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Evaluates an ad-hoc conversation payload with the fetched Mistral scorer definition through
    `judge_service.run_judge_on_payload`. (Batch scans reuse live-eval verdicts where they exist.)
    """
    _origin = "app.integrations.mistral.judges.eval_conversation"
    judge = fetch_judge(judge_id)
    try:
        from app.services.evaluation.judge_service import run_judge_on_payload

        payload_obj: Dict[str, Any] = {"messages": messages}
        if properties:
            payload_obj["properties"] = properties
        res = run_judge_on_payload(judge, json.dumps(payload_obj, indent=2, default=str)) or {}
        verdict = res.get("verdict")
        analysis = res.get("analysis", "")
        return {
            "verdict": verdict,
            "analysis": analysis,
            "reasoning": analysis,
            **({"score": verdict} if isinstance(verdict, (int, float)) else {"label": verdict}),
        }
    except (APIKeyMissingError, JudgeNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        raise MistralAPIError(
            f"Mistral scorer evaluation(judge_id={judge_id!r}) failed: {exc}",
            origin=_origin,
        ) from exc


def update_judge(
    judge_id: str,
    name: str | None = None,
    description: str | None = None,
    model_name: str | None = None,
    instructions: str | None = None,
    output_config: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Updates an existing scorer definition by slug (`judge_id`). Settings not given keep their
    current values, `params` included; descriptions in `output_config` (min_description,
    max_description, option descriptions) are written into the prompt's scoring guide.
    A changed config creates a new scorer version.
    """
    _origin = "app.integrations.mistral.judges.update_judge"
    try:
        client = get_mistral_client()
        scorers_api = client.beta.observability.evaluations.scorers
        current = obj_to_dict(scorers_api.get(scorer_slug=judge_id))
        cur_cfg = obj_to_dict(obj_to_dict(current.get("latest_version")).get("config"))

        prompt = instructions if instructions is not None else (cur_cfg.get("prompt_template") or "")
        if output_config is not None:
            prompt = _with_scoring_guide(
                prompt,
                str(output_config.get("type", "CLASSIFICATION")),
                output_config.get("min"),
                output_config.get("max"),
                output_config.get("min_description"),
                output_config.get("max_description"),
                output_config.get("options"),
            )
        cur_params = cur_cfg.get("params") if isinstance(cur_cfg.get("params"), dict) else None
        new_params = _clean_params(params if params is not None else cur_params)
        cfg: Dict[str, Any] = {
            "model": model_name if model_name is not None else (cur_cfg.get("model") or "mistral-medium-latest"),
            "prompt_template": prompt,
            **({"params": new_params} if new_params else {}),
            "output_spec": (
                _to_output_spec(
                    output_config.get("type", "CLASSIFICATION"),
                    min_val=output_config.get("min"),
                    max_val=output_config.get("max"),
                    options=output_config.get("options"),
                )
                if output_config is not None
                else (cur_cfg.get("output_spec") or _to_output_spec("CLASSIFICATION"))
            ),
        }

        updated = scorers_api.update(
            scorer_slug=judge_id,
            name=name if name is not None else current.get("name"),
            description=description if description is not None else current.get("description"),
            config=cfg,
        )
        _forget(judge_id)
        return _scorer_to_judge(updated)
    except (APIKeyMissingError, JudgeNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise JudgeNotFoundError(judge_id, origin=_origin) from exc
        raise MistralAPIError(f"Mistral scorers.update({judge_id!r}) failed: {exc}", origin=_origin) from exc


def delete_judge(judge_id: str) -> dict[str, Any]:
    """Deletes a scorer by slug (`judge_id`)."""
    _origin = "app.integrations.mistral.judges.delete_judge"
    try:
        client = get_mistral_client()
        client.beta.observability.evaluations.scorers.delete(scorer_slug=judge_id)
        _forget(judge_id)
        return {"status": "success", "judge_id": judge_id, "message": f"Judge '{judge_id}' deleted."}
    except (APIKeyMissingError, JudgeNotFoundError, MistralAPIError):
        raise
    except Exception as exc:
        if is_not_found_error(exc):
            raise JudgeNotFoundError(judge_id, origin=_origin) from exc
        raise MistralAPIError(f"Mistral scorers.delete({judge_id!r}) failed: {exc}", origin=_origin) from exc
