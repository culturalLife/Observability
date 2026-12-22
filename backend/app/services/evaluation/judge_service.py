"""
app/services/evaluation/judge_service.py
----------------------------------------
Business logic layer for Mistral and Multi-Provider LLM-as-a-Judge systems.

Responsibilities:
  - Coordinate native Mistral Observability judges and external multi-provider judges
  - Automatic detection and persistence of provider API credentials to .env
  - Unified evaluation dispatcher across Mistral, OpenAI, Anthropic, NVIDIA NIM, Groq, Google
  - Filter and aggregate judge definitions for frontend consumption
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from jinja2 import TemplateSyntaxError, meta
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel, Field, create_model

from app.core.exceptions import JudgeNotFoundError
from app.catalog.llm_providers import save_provider_credentials
from app.catalog.token_detectors import TOKEN_DETECTORS_METADATA
from app.integrations.mistral import judges as judges_integration
from app.integrations.mistral.client import get_mistral_client
from app.repositories import custom_judge_storage
from app.services.evaluation.multi_provider_eval_service import evaluate_with_custom_provider

log = logging.getLogger("mistral_obs.services.judge")


# Scorer prompt templates are Jinja2 (rendered in a sandbox, like the platform does). The platform
# also provides these helpers; a local run has no span to read them from, so they render empty.
_TEMPLATE_ENV = SandboxedEnvironment(autoescape=False)
_TEMPLATE_HELPERS = {
    "attr": lambda *_a, **_k: "",
    "format_input_transcript": lambda *_a, **_k: "",
    "format_output_transcript": lambda *_a, **_k: "",
}
_JUDGE_PARAMS = ("temperature", "top_p", "max_tokens", "random_seed")


def _render_scorer_prompt(template: str, payload: str) -> Optional[str]:
    """
    The scorer's prompt rendered for one payload, or None when the template uses no variables
    (plain instructions, as the workspace judges are written).

    A local run has one input, the trace text. It fills the built-in `transcript`, and the
    template's own variable when it declares exactly one; other variables render empty, as
    unmapped variables do on the platform.
    """
    try:
        names = meta.find_undeclared_variables(_TEMPLATE_ENV.parse(template)) - set(_TEMPLATE_HELPERS)
    except TemplateSyntaxError:
        return None
    if not names:
        return None
    values: Dict[str, Any] = {"transcript": payload}
    own = names - {"transcript"}
    if len(own) == 1 and "transcript" not in names:
        values[next(iter(own))] = payload
    return _TEMPLATE_ENV.from_string(template).render(**_TEMPLATE_HELPERS, **values)


def _verdict_model(output: Dict[str, Any]) -> tuple[type[BaseModel], str]:
    """The reply model for a judge's output spec, and the sentence telling the model how to answer."""
    if str(output.get("type") or "").upper() == "REGRESSION":
        lo, hi = output.get("min", 1.0), output.get("max", 5.0)
        answer: Any = float
        how = f"a number from {lo} to {hi}"
    else:
        labels = tuple(str(o["value"]) for o in output.get("options") or [] if o.get("value") not in (None, ""))
        answer = Literal[labels] if labels else str  # type: ignore[valid-type]  # labels known at runtime
        how = f"exactly one of: {', '.join(labels)}" if labels else "a short label"
    model = create_model(
        "JudgeVerdict",
        analysis=(str, Field(description="Reasoning for this judge's criteria only.")),
        answer=(answer, Field(description=f"The verdict: {how}.")),
    )
    return model, how


def run_judge_on_payload(
    judge: Dict[str, Any],
    payload: str,
    model: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Runs one Mistral judge over a text payload the way the platform runs the scorer: the reply is
    constrained to the judge's output spec (`chat.parse` with a strict JSON schema), and the scorer's
    `params` (temperature, top_p, max_tokens, random_seed) apply. A template with variables is rendered
    and sent as one user message; plain instructions are the system prompt and the payload the user
    message. Rate limits are retried by the client (see integrations/mistral/client.py).

    Returns {"verdict": label or score, "analysis": str}, or None when the model gave no answer.
    """
    reply_model, how = _verdict_model(judge.get("output") or {})
    instructions = str(judge.get("instructions") or "")
    rendered = _render_scorer_prompt(instructions, payload)
    if rendered is not None:
        messages = [{"role": "user", "content": rendered}]
    else:
        messages = [
            {
                "role": "system",
                "content": (
                    f"{instructions}\n\nEvaluate ONLY the criteria defined above. Explain your reasoning "
                    f"in 'analysis', then give the verdict in 'answer' as {how}."
                ),
            },
            {"role": "user", "content": payload},
        ]

    params = {k: v for k, v in (judge.get("params") or {}).items() if k in _JUDGE_PARAMS and v is not None}
    params.setdefault("temperature", 0.0)

    res = get_mistral_client().chat.parse(
        response_format=reply_model,
        model=model or judge.get("model_name") or "mistral-medium-latest",
        messages=messages,
        **params,
    )
    choice = res.choices[0] if res is not None and res.choices else None
    parsed = choice.message.parsed if choice is not None and choice.message is not None else None
    if parsed is None:
        return None
    reply = parsed.model_dump()
    return {"verdict": reply["answer"], "analysis": reply["analysis"]}


def get_judges_list(
    type_filter: Optional[List[str]] = None,
    model_filter: Optional[List[str]] = None,
    provider_filter: Optional[List[str]] = None,
    q: Optional[str] = None,
    page_size: int = 50,
    page: int = 1,
) -> dict[str, Any]:
    """
    Returns unified list of native Mistral judges and external custom judges.
    """
    _origin = "app.services.evaluation.judge_service.get_judges_list"
    all_judges: List[Dict[str, Any]] = []

    # 1. Fetch native Mistral judges
    try:
        res = judges_integration.list_judges(
            type_filter=type_filter,
            model_filter=model_filter,
            q=q,
            page_size=page_size,
            page=page,
        )
        for j in res.get("judges", []):
            j["provider"] = "mistral"
            j["is_custom_provider"] = False
            all_judges.append(j)
    except Exception as exc:
        log.warning("[%s] Could not list native Mistral judges: %s", _origin, exc)

    # 2. Fetch custom multi-provider judges
    custom_judges = custom_judge_storage.load_custom_judges()
    for cj in custom_judges:
        cj["is_custom_provider"] = True
        if not cj.get("provider"):
            cj["provider"] = "custom"

        # Apply filters in Python for custom judges
        out_type = (cj.get("output") or {}).get("type", "").upper()
        if type_filter and out_type not in [t.upper() for t in type_filter]:
            continue

        model_name = cj.get("model_name", "")
        if model_filter and model_name not in model_filter:
            continue

        provider_name = cj.get("provider", "").lower()
        if provider_filter and provider_name not in [p.lower() for p in provider_filter]:
            continue

        if q:
            q_lower = q.lower()
            name_match = q_lower in cj.get("name", "").lower()
            desc_match = q_lower in cj.get("description", "").lower()
            if not (name_match or desc_match):
                continue

        all_judges.append(cj)

    # Filter native judges by provider_filter if specified
    if provider_filter:
        p_filters_lower = [p.lower() for p in provider_filter]
        all_judges = [j for j in all_judges if j.get("provider", "mistral").lower() in p_filters_lower]

    log.debug("[%s] Returned %d total judges (native + custom).", _origin, len(all_judges))
    return {
        "status": "ok",
        "count": len(all_judges),
        "judges": all_judges,
    }


def get_judge_detail(judge_id: str) -> dict[str, Any]:
    """
    Returns full detail for a single judge (checking custom storage first, then Mistral API).
    """
    _origin = "app.services.evaluation.judge_service.get_judge_detail"

    # Check custom storage
    custom = custom_judge_storage.get_custom_judge(judge_id)
    if custom:
        return {"status": "ok", "judge": custom}

    # Check native Mistral API
    judge = judges_integration.fetch_judge(judge_id)
    if not judge:
        raise JudgeNotFoundError(judge_id, origin=_origin)
    judge["provider"] = "mistral"
    judge["is_custom_provider"] = False
    log.debug("[%s] Fetched detail for native judge %r.", _origin, judge_id)
    return {"status": "ok", "judge": judge}


def create_new_judge(
    name: str,
    description: str,
    model_name: str,
    output_type: str,
    instructions: str,
    provider: str = "mistral",
    min_val: Optional[float] = 1.0,
    max_val: Optional[float] = 5.0,
    min_desc: Optional[str] = None,
    max_desc: Optional[str] = None,
    options: Optional[List[Dict[str, str]]] = None,
    tools: Optional[List[str]] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Creates a new judge definition.
    If an API key or base URL is provided, persists it to backend/.env for future usage.
    `params` (temperature, top_p, max_tokens, random_seed) apply to native Mistral judges.
    """
    _origin = "app.services.evaluation.judge_service.create_new_judge"
    provider_clean = provider.lower().strip() if provider else "mistral"

    # 1. Persist credentials if passed
    if api_key or base_url:
        try:
            save_provider_credentials(
                provider_id=provider_clean,
                api_key=api_key,
                base_url=base_url,
            )
            log.info("[%s] Saved credentials for provider %r", _origin, provider_clean)
        except Exception as exc:
            log.warning("[%s] Failed persisting credentials: %s", _origin, exc)

    # 2. If provider is native Mistral, create through Mistral SDK
    if provider_clean == "mistral":
        judge = judges_integration.create_judge(
            name=name,
            description=description,
            model_name=model_name,
            output_type=output_type,
            instructions=instructions,
            min_val=min_val,
            max_val=max_val,
            min_desc=min_desc,
            max_desc=max_desc,
            options=options,
            tools=tools,
            params=params,
        )
        judge["provider"] = "mistral"
        judge["is_custom_provider"] = False
        log.info("[%s] Created native Mistral judge %r (id=%s).", _origin, name, judge.get("id"))
        return {"status": "created", "judge": judge}

    # 3. For all other providers (OpenAI, Anthropic, NVIDIA, Groq, Google, Custom)
    if output_type.upper() == "REGRESSION":
        output_config: dict[str, Any] = {
            "type": "REGRESSION",
            "min": min_val if min_val is not None else 1.0,
            "max": max_val if max_val is not None else 5.0,
        }
        if min_desc:
            output_config["min_description"] = min_desc
        if max_desc:
            output_config["max_description"] = max_desc
    else:
        output_config = {
            "type": "CLASSIFICATION",
            "options": options or [
                {"value": "good", "description": "Good quality response"},
                {"value": "okay", "description": "Acceptable response"},
                {"value": "poor", "description": "Poor response"},
            ],
        }

    custom_judge_data = {
        "name": name,
        "description": description,
        "provider": provider_clean,
        "model_name": model_name,
        "base_url": base_url,
        "output": output_config,
        "instructions": instructions,
        "tools": tools or [],
        "is_custom_provider": True,
    }

    saved_judge = custom_judge_storage.save_custom_judge(custom_judge_data)
    log.info("[%s] Created custom %s judge %r (id=%s).", _origin, provider_clean.upper(), name, saved_judge.get("id"))
    return {"status": "created", "judge": saved_judge}


def evaluate_conversation(
    judge_id: str,
    messages: List[Dict[str, Any]],
    properties: Optional[Dict[str, Any]] = None,
    api_key_override: Optional[str] = None,
    base_url_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Evaluates a conversation payload using either a native Mistral judge or a multi-provider judge.
    """
    _origin = "app.services.evaluation.judge_service.evaluate_conversation"

    # 1. Check if it's a custom judge
    custom = custom_judge_storage.get_custom_judge(judge_id)
    if custom:
        provider = custom.get("provider", "custom")
        model_name = custom.get("model_name", "gpt-4o")
        instructions = custom.get("instructions", "")
        out_cfg = custom.get("output", {})
        output_type = out_cfg.get("type", "REGRESSION")

        eval_result = evaluate_with_custom_provider(
            provider=provider,
            model_name=model_name,
            instructions=instructions,
            messages=messages,
            output_type=output_type,
            min_val=out_cfg.get("min", 1.0),
            max_val=out_cfg.get("max", 5.0),
            options=out_cfg.get("options"),
            api_key_override=api_key_override,
            base_url_override=base_url_override or custom.get("base_url"),
        )
        log.info("[%s] Evaluated conversation with %s judge %r.", _origin, provider.upper(), judge_id)
        return {"status": "ok", "judge_id": judge_id, "evaluation": eval_result}

    # 2. Native Mistral Judge
    result = judges_integration.eval_conversation(
        judge_id=judge_id,
        messages=messages,
        properties=properties,
    )
    log.info("[%s] Evaluated conversation with native judge %r.", _origin, judge_id)
    return {"status": "ok", "judge_id": judge_id, "evaluation": result}


def update_judge_config(
    judge_id: str,
    name: str | None = None,
    description: str | None = None,
    model_name: str | None = None,
    instructions: str | None = None,
    output_config: dict | None = None,
    params: dict | None = None,
) -> dict[str, Any]:
    """
    Updates an existing judge's configuration. `params` applies to native Mistral judges.
    """
    _origin = "app.services.evaluation.judge_service.update_judge_config"

    custom = custom_judge_storage.get_custom_judge(judge_id)
    if custom:
        if name is not None:
            custom["name"] = name
        if description is not None:
            custom["description"] = description
        if model_name is not None:
            custom["model_name"] = model_name
        if instructions is not None:
            custom["instructions"] = instructions
        if output_config is not None:
            custom["output"] = output_config
        saved = custom_judge_storage.save_custom_judge(custom)
        return {"status": "updated", "judge": saved}

    judge = judges_integration.update_judge(
        judge_id=judge_id,
        name=name,
        description=description,
        model_name=model_name,
        instructions=instructions,
        output_config=output_config,
        params=params,
    )
    log.info("[%s] Updated native judge %r.", _origin, judge_id)
    return {"status": "updated", "judge": judge}


def remove_judge(judge_id: str) -> dict[str, Any]:
    """
    Deletes a judge by ID (from custom storage or Mistral API).
    """
    _origin = "app.services.evaluation.judge_service.remove_judge"

    if custom_judge_storage.delete_custom_judge(judge_id):
        log.info("[%s] Deleted custom judge %r.", _origin, judge_id)
        return {"status": "success", "judge_id": judge_id, "message": f"Custom judge '{judge_id}' deleted."}

    res = judges_integration.delete_judge(judge_id)
    log.info("[%s] Deleted native judge %r.", _origin, judge_id)
    return res


# ── Token Efficiency Detectors Catalog ────────────────────────────────────────

def get_detectors_list() -> List[Dict[str, Any]]:
    """Returns the unified list of token efficiency detectors."""
    return list(TOKEN_DETECTORS_METADATA)

