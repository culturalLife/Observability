"""
app/services/evaluation/multi_provider_eval_service.py
------------------------------------------------------
Execution engine for evaluating conversations across multiple LLM providers:
  - OpenAI
  - NVIDIA NIM
  - Anthropic
  - Groq
  - Google Gemini
  - Custom OpenAI-Compatible endpoints
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional
import httpx

from app.core.exceptions import MistralAPIError
from app.catalog.llm_providers import get_resolved_credentials

log = logging.getLogger("mistral_obs.services.multi_provider_eval")


def _build_evaluation_prompt(
    instructions: str,
    output_type: str,
    min_val: Optional[float] = 1.0,
    max_val: Optional[float] = 5.0,
    options: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Constructs system prompt enforcing strict JSON output."""
    output_rules = []
    if output_type.upper() == "REGRESSION":
        output_rules.append(
            f"- 'answer': A float score between {min_val or 1.0} and {max_val or 5.0}."
        )
    else:
        valid_options = [opt.get("value") for opt in (options or []) if opt.get("value")]
        if valid_options:
            output_rules.append(
                f"- 'answer': EXACTLY one classification label from: {json.dumps(valid_options)}."
            )
        else:
            output_rules.append(
                "- 'answer': The classification label string matching your criteria."
            )

    return (
        f"You are an expert LLM-as-a-Judge evaluation model.\n\n"
        f"EVALUATION RUBRIC / INSTRUCTIONS:\n{instructions}\n\n"
        f"OUTPUT FORMAT REQUIREMENT:\n"
        f"You MUST respond ONLY with a valid JSON object containing exactly two keys:\n"
        f"- 'analysis': A concise string explaining your detailed step-by-step reasoning and evaluation.\n"
        + "\n".join(output_rules)
        + "\n\nDo not include markdown code block backticks (like ```json), just return raw valid JSON."
    )


def _extract_json_response(raw_text: str) -> Dict[str, Any]:
    """Robustly extracts and parses JSON from model output."""
    cleaned = raw_text.strip()
    # Strip markdown fence if present
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except Exception:
        # Regex search for the first outermost { ... }
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass

    return {
        "analysis": raw_text,
        "answer": raw_text.splitlines()[-1] if raw_text else "UNKNOWN",
    }


def evaluate_with_custom_provider(
    provider: str,
    model_name: str,
    instructions: str,
    messages: List[Dict[str, Any]],
    output_type: str = "REGRESSION",
    min_val: Optional[float] = 1.0,
    max_val: Optional[float] = 5.0,
    options: Optional[List[Dict[str, str]]] = None,
    api_key_override: Optional[str] = None,
    base_url_override: Optional[str] = None,
    timeout_sec: float = 45.0,
) -> Dict[str, Any]:
    """
    Dispatches evaluation call to the target LLM provider via HTTP.
    """
    api_key, base_url = get_resolved_credentials(
        provider_id=provider,
        override_api_key=api_key_override,
        override_base_url=base_url_override,
    )

    if not api_key and provider != "custom":
        raise ValueError(
            f"API Key for provider '{provider}' is not configured. "
            f"Please configure it in backend settings or provide it in the request."
        )

    system_prompt = _build_evaluation_prompt(
        instructions=instructions,
        output_type=output_type,
        min_val=min_val,
        max_val=max_val,
        options=options,
    )

    # Format user payload from conversation history
    convo_str_parts = []
    for m in messages:
        role = m.get("role", "user").upper()
        content = m.get("content", "")
        convo_str_parts.append(f"[{role}]:\n{content}")
    user_content = "\n\n".join(convo_str_parts)

    if provider == "anthropic":
        return _call_anthropic(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            system_prompt=system_prompt,
            user_content=user_content,
            output_type=output_type,
            timeout_sec=timeout_sec,
        )
    else:
        # Standard OpenAI-compatible format (OpenAI, NVIDIA, Groq, Google, Custom)
        return _call_openai_compatible(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            system_prompt=system_prompt,
            user_content=user_content,
            output_type=output_type,
            timeout_sec=timeout_sec,
            provider_name=provider,
        )


def _call_openai_compatible(
    base_url: str,
    api_key: str,
    model_name: str,
    system_prompt: str,
    user_content: str,
    output_type: str,
    timeout_sec: float,
    provider_name: str,
) -> Dict[str, Any]:
    """Handles OpenAI, NVIDIA NIM, Groq, Google Gemini OpenAI-compatible endpoint, and Ollama/vLLM."""
    clean_base_url = (base_url or "").strip().strip('"').strip("'").rstrip("/")
    if clean_base_url.endswith("/chat/completions"):
        clean_base_url = clean_base_url[:-len("/chat/completions")].rstrip("/")

    clean_api_key = (api_key or "").strip().strip('"').strip("'")

    if not clean_api_key and provider_name.lower() not in ("custom",):
        env_var_hint = f"{provider_name.upper()}_API_KEY"
        raise MistralAPIError(
            f"No API key provided for {provider_name.upper()}. "
            f"Please enter your API key in the judge credentials box or set {env_var_hint} in backend/.env."
        )

    endpoint = f"{clean_base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if clean_api_key:
        headers["Authorization"] = f"Bearer {clean_api_key}"

    # For reasoning models (e.g., o1, o3-mini) or models without system support
    is_o_series = model_name.startswith("o1") or model_name.startswith("o3")
    messages = []
    if is_o_series:
        messages.append({"role": "user", "content": f"{system_prompt}\n\nEVALUATE THIS CONVERSATION:\n{user_content}"})
    else:
        messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": f"EVALUATE THIS CONVERSATION:\n\n{user_content}"})

    payload: Dict[str, Any] = {
        "model": model_name,
        "messages": messages,
    }

    if not is_o_series:
        payload["temperature"] = 0.0
        # Try JSON mode if supported
        if provider_name in ("openai", "groq", "nvidia", "google"):
            payload["response_format"] = {"type": "json_object"}

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            if resp.status_code != 200:
                # If json_object failed, retry once without response_format
                if "response_format" in payload:
                    payload.pop("response_format", None)
                    resp = client.post(endpoint, headers=headers, json=payload)

            if resp.status_code != 200:
                raise MistralAPIError(
                    f"{provider_name.upper()} API error ({resp.status_code}): {resp.text}"
                )

            data = resp.json()
            raw_content = data["choices"][0]["message"]["content"] or ""
            parsed = _extract_json_response(raw_content)

            answer = parsed.get("answer")
            analysis = parsed.get("analysis") or parsed.get("reasoning") or raw_content

            score = None
            label = None
            if output_type.upper() == "REGRESSION":
                try:
                    score = float(answer) if answer is not None else None
                except (ValueError, TypeError):
                    score = None
            else:
                label = str(answer) if answer is not None else "UNKNOWN"

            return {
                "label": label,
                "score": score,
                "reasoning": analysis,
                "analysis": analysis,
                "answer": answer,
                "raw": data,
            }
    except MistralAPIError:
        raise
    except Exception as exc:
        log.error("Failed executing %s evaluation on model %s: %s", provider_name, model_name, exc)
        raise MistralAPIError(f"Evaluation failed via {provider_name}: {exc}") from exc


def _call_anthropic(
    base_url: str,
    api_key: str,
    model_name: str,
    system_prompt: str,
    user_content: str,
    output_type: str,
    timeout_sec: float,
) -> Dict[str, Any]:
    """Handles Anthropic Messages API."""
    endpoint = f"{base_url.rstrip('/')}/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model_name,
        "max_tokens": 1500,
        "system": system_prompt,
        "messages": [
            {"role": "user", "content": f"EVALUATE THIS CONVERSATION:\n\n{user_content}"}
        ],
        "temperature": 0.0,
    }

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            if resp.status_code != 200:
                raise MistralAPIError(
                    f"Anthropic API error ({resp.status_code}): {resp.text}"
                )

            data = resp.json()
            blocks = data.get("content", [])
            raw_content = "".join([b.get("text", "") for b in blocks if b.get("type") == "text"])
            parsed = _extract_json_response(raw_content)

            answer = parsed.get("answer")
            analysis = parsed.get("analysis") or parsed.get("reasoning") or raw_content

            score = None
            label = None
            if output_type.upper() == "REGRESSION":
                try:
                    score = float(answer) if answer is not None else None
                except (ValueError, TypeError):
                    score = None
            else:
                label = str(answer) if answer is not None else "UNKNOWN"

            return {
                "label": label,
                "score": score,
                "reasoning": analysis,
                "analysis": analysis,
                "answer": answer,
                "raw": data,
            }
    except MistralAPIError:
        raise
    except Exception as exc:
        log.error("Failed executing Anthropic evaluation on model %s: %s", model_name, exc)
        raise MistralAPIError(f"Evaluation failed via Anthropic: {exc}") from exc
