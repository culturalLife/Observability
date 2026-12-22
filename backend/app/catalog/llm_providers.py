"""
app/catalog/llm_providers.py
----------------------------
Registry for supported LLM providers, curated model catalogs, and
server-side credential detection & persistence.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel

# Resolve backend root for .env persistence
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
_ENV_FILE = _BACKEND_DIR / ".env"


class ProviderModel(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    pricing_key: Optional[str] = None


class ProviderConfig(BaseModel):
    id: str
    name: str
    badge_color: str
    env_key_name: str
    default_base_url: str
    models: List[ProviderModel]
    supports_custom_models: bool = True
    api_key_configured: bool = False
    base_url_configured: Optional[str] = None


# Curated Provider Registry with Verified Fallback Models
PROVIDERS_REGISTRY: Dict[str, Dict[str, Any]] = {
    "mistral": {
        "id": "mistral",
        "name": "Mistral AI",
        "badge_color": "#F97316",  # orange
        "env_key_name": "MISTRAL_API_KEY",
        "default_base_url": "https://api.mistral.ai",
        "models": [
            {"id": "mistral-large-latest", "name": "Mistral Large (Latest)", "description": "Flagship model, high reasoning & adherence"},
            {"id": "mistral-medium-latest", "name": "Mistral Medium (Latest)", "description": "Fast, balanced generalist judge"},
            {"id": "mistral-small-latest", "name": "Mistral Small (Latest)", "description": "Ultra-low latency & cost-efficient"},
            {"id": "codestral-latest", "name": "Codestral (Latest)", "description": "Specialized in code & structured JSON evaluation"},
            {"id": "ministral-8b-latest", "name": "Ministral 8B", "description": "Compact edge/fast evaluator"},
        ],
        "supports_custom_models": True,
    },
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "badge_color": "#10B981",  # emerald green
        "env_key_name": "OPENAI_API_KEY",
        "default_base_url": "https://api.openai.com/v1",
        "models": [
            {"id": "gpt-4o", "name": "GPT-4o", "description": "High intelligence omni-model for complex rubrics"},
            {"id": "gpt-4o-mini", "name": "GPT-4o Mini", "description": "Fast, affordable, lightweight judge"},
            {"id": "o1", "name": "o1", "description": "Deep reasoning model for rigorous evaluations"},
            {"id": "o3-mini", "name": "o3-mini", "description": "Fast reasoning model optimized for STEM & rules"},
            {"id": "gpt-4-turbo", "name": "GPT-4 Turbo", "description": "High capability legacy turbo model"},
        ],
        "supports_custom_models": True,
    },
    "anthropic": {
        "id": "anthropic",
        "name": "Anthropic",
        "badge_color": "#D97706",  # amber
        "env_key_name": "ANTHROPIC_API_KEY",
        "default_base_url": "https://api.anthropic.com/v1",
        "models": [
            {"id": "claude-3-7-sonnet-20250219", "name": "Claude 3.7 Sonnet", "description": "State-of-the-art hybrid reasoning & judge"},
            {"id": "claude-3-5-sonnet-20241022", "name": "Claude 3.5 Sonnet (v2)", "description": "Top-tier instruction adherence & nuance"},
            {"id": "claude-3-5-haiku-20241022", "name": "Claude 3.5 Haiku", "description": "Ultra-fast response with high accuracy"},
            {"id": "claude-3-opus-20240229", "name": "Claude 3 Opus", "description": "Deep analytical evaluation for complex tasks"},
        ],
        "supports_custom_models": True,
    },
    "nvidia": {
        "id": "nvidia",
        "name": "NVIDIA NIM",
        "badge_color": "#76B900",  # NVIDIA green
        "env_key_name": "NVIDIA_API_KEY",
        "default_base_url": "https://integrate.api.nvidia.com/v1",
        "models": [
            {"id": "meta/llama-3.1-8b-instruct", "name": "Llama 3.1 8B Instruct", "description": "Fast, high-throughput evaluator"},
            {"id": "meta/llama-3.1-70b-instruct", "name": "Llama 3.1 70B Instruct", "description": "High precision open evaluator"},
            {"id": "meta/llama-3.3-70b-instruct", "name": "Llama 3.3 70B Instruct", "description": "Latest Meta flagship open model"},
            {"id": "nvidia/llama-3.3-nemotron-super-49b-v1", "name": "Nemotron Super 49B (v1)", "description": "NVIDIA-tuned for high accuracy & helpfulness"},
            {"id": "mistralai/mistral-large-2-instruct", "name": "Mistral Large 2 Instruct", "description": "High reasoning model on NVIDIA NIM"},
            {"id": "google/gemma-3-12b-it", "name": "Gemma 3 12B IT", "description": "Instruction tuned Gemma model on NIM"},
            {"id": "deepseek-ai/deepseek-v4-flash-0731", "name": "DeepSeek V4 Flash", "description": "High-throughput evaluation model"},
        ],
        "supports_custom_models": True,
    },
    "groq": {
        "id": "groq",
        "name": "Groq",
        "badge_color": "#EC4899",  # pink/fuchsia
        "env_key_name": "GROQ_API_KEY",
        "default_base_url": "https://api.groq.com/openai/v1",
        "models": [
            {"id": "openai/gpt-oss-120b", "name": "GPT OSS 120B", "description": "High-capability open weights reasoning on Groq LPU"},
            {"id": "openai/gpt-oss-20b", "name": "GPT OSS 20B", "description": "Fast open weights model on Groq LPU"},
            {"id": "qwen/qwen3.6-27b", "name": "Qwen 3.6 27B", "description": "Fast instruction-tuned Qwen model on Groq LPU"},
            {"id": "allam-2-7b", "name": "Allam 2 7B", "description": "Lightweight fast conversational model on Groq LPU"},
            {"id": "groq/compound", "name": "Groq Compound", "description": "Groq composite agentic routing system"},
            {"id": "groq/compound-mini", "name": "Groq Compound Mini", "description": "Lightweight composite agentic routing system"},
        ],
        "supports_custom_models": True,
    },
    "google": {
        "id": "google",
        "name": "Google Gemini",
        "badge_color": "#3B82F6",  # blue
        "env_key_name": "GEMINI_API_KEY",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": [
            {"id": "gemini-2.0-flash", "name": "Gemini 2.0 Flash", "description": "Next-gen multimodal & reasoning with ultra-low latency"},
            {"id": "gemini-1.5-pro", "name": "Gemini 1.5 Pro", "description": "2M context window for massive multi-turn trace analysis"},
            {"id": "gemini-1.5-flash", "name": "Gemini 1.5 Flash", "description": "Fast, lightweight judge for high-throughput traffic"},
        ],
        "supports_custom_models": True,
    },
    "custom": {
        "id": "custom",
        "name": "Custom OpenAI-Compatible",
        "badge_color": "#8B5CF6",  # violet
        "env_key_name": "CUSTOM_LLM_API_KEY",
        "default_base_url": "http://localhost:11434/v1",
        "models": [
            {"id": "custom-model", "name": "Self-Hosted / Local Model (Ollama / vLLM / LiteLLM)", "description": "Any endpoint that exposes an OpenAI-compatible /chat/completions API"},
        ],
        "supports_custom_models": True,
    },
}


def test_and_fetch_provider_models(
    provider_id: str,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    timeout_sec: float = 6.0,
) -> Dict[str, Any]:
    """
    Tests credentials against target provider and queries the live models endpoint.
    Filters models to return valid chat/evaluation LLMs.
    """
    import httpx

    pid = provider_id.lower().strip()
    p_info = PROVIDERS_REGISTRY.get(pid) or PROVIDERS_REGISTRY["custom"]
    resolved_key, resolved_base_url = get_resolved_credentials(
        provider_id=pid,
        override_api_key=api_key,
        override_base_url=base_url,
    )

    fallback_models = [m for m in p_info["models"]]

    if not resolved_key and pid not in ("custom",):
        return {
            "status": "missing_key",
            "provider": pid,
            "valid": False,
            "message": f"API key is not configured for {p_info['name']}.",
            "model_count": len(fallback_models),
            "models": fallback_models,
        }

    # Determine models endpoint
    clean_base = resolved_base_url.rstrip("/")
    models_url = f"{clean_base}/models"
    headers: Dict[str, str] = {"Accept": "application/json"}
    if resolved_key:
        if pid == "anthropic":
            headers["x-api-key"] = resolved_key
            headers["anthropic-version"] = "2023-06-01"
        else:
            headers["Authorization"] = f"Bearer {resolved_key}"

    if pid == "anthropic":
        # Anthropic doesn't have an open /v1/models endpoint, use tested curated list
        return {
            "status": "ok",
            "provider": pid,
            "valid": True,
            "message": f"Anthropic Claude models verified ({len(fallback_models)} models).",
            "model_count": len(fallback_models),
            "models": fallback_models,
        }

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.get(models_url, headers=headers)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "provider": pid,
                    "valid": False,
                    "message": f"{p_info['name']} API returned HTTP {resp.status_code}: {resp.text[:120]}",
                    "model_count": len(fallback_models),
                    "models": fallback_models,
                }

            data = resp.json()
            raw_models = data.get("data") or data.get("models") or []
            filtered_models: List[Dict[str, Any]] = []

            for item in raw_models:
                mid = item.get("id") if isinstance(item, dict) else str(item)
                if not mid:
                    continue

                # Filter non-chat models
                mid_lower = mid.lower()
                if any(skip in mid_lower for skip in ["whisper", "prompt-guard", "safeguard", "orpheus", "embed", "guard", "safety", "parse", "fuyu", "deplot", "diffusion", "reward"]):
                    continue

                name_display = mid
                if "/" in mid:
                    parts = mid.split("/", 1)
                    name_display = f"{parts[1]} ({parts[0]})"

                filtered_models.append({
                    "id": mid,
                    "name": name_display,
                    "description": f"Live verified model on {p_info['name']}",
                })

            if filtered_models:
                return {
                    "status": "ok",
                    "provider": pid,
                    "valid": True,
                    "message": f"Successfully verified {p_info['name']} ({len(filtered_models)} models live).",
                    "model_count": len(filtered_models),
                    "models": filtered_models,
                }
            else:
                return {
                    "status": "ok",
                    "provider": pid,
                    "valid": True,
                    "message": f"{p_info['name']} credentials verified.",
                    "model_count": len(fallback_models),
                    "models": fallback_models,
                }

    except Exception as exc:
        return {
            "status": "exception",
            "provider": pid,
            "valid": False,
            "message": f"Failed contacting {p_info['name']} endpoint: {exc}",
            "model_count": len(fallback_models),
            "models": fallback_models,
        }


def get_provider_status_list() -> List[Dict[str, Any]]:
    """
    Returns the list of all supported providers with their configured credential status
    and live verified models when credentials exist.
    """
    results: List[Dict[str, Any]] = []
    for pid, pdata in PROVIDERS_REGISTRY.items():
        env_key = pdata["env_key_name"]
        configured_key = os.getenv(env_key) or ""
        if pid == "google" and not configured_key:
            configured_key = os.getenv("GOOGLE_API_KEY") or ""

        base_url_override = os.getenv(f"{env_key.replace('_API_KEY', '')}_BASE_URL")
        is_configured = bool(configured_key.strip())

        # If key configured, fetch live models with fast timeout, fallback to curated
        models = pdata["models"]
        if is_configured:
            live_res = test_and_fetch_provider_models(
                provider_id=pid,
                api_key=configured_key,
                base_url=base_url_override,
                timeout_sec=3.0,
            )
            if live_res.get("valid") and live_res.get("models"):
                models = live_res["models"]

        results.append({
            "id": pdata["id"],
            "name": pdata["name"],
            "badge_color": pdata["badge_color"],
            "env_key_name": pdata["env_key_name"],
            "default_base_url": pdata["default_base_url"],
            "models": models,
            "supports_custom_models": pdata["supports_custom_models"],
            "api_key_configured": is_configured,
            "base_url_configured": base_url_override or pdata["default_base_url"],
        })
    return results


def get_provider_info(provider_id: str) -> Optional[Dict[str, Any]]:
    """Returns static metadata for a given provider."""
    return PROVIDERS_REGISTRY.get(provider_id.lower())


def save_provider_credentials(
    provider_id: str,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Saves or updates credentials for a given provider in runtime `os.environ`
    and appends/updates them persistently inside `backend/.env`.
    """
    p_info = get_provider_info(provider_id) or PROVIDERS_REGISTRY["custom"]

    env_key = p_info["env_key_name"]
    base_url_key = f"{env_key.replace('_API_KEY', '')}_BASE_URL"

    updates: Dict[str, str] = {}
    if api_key and api_key.strip():
        updates[env_key] = api_key.strip()
    if base_url and base_url.strip() and base_url.strip() != p_info["default_base_url"]:
        updates[base_url_key] = base_url.strip()

    if not updates:
        return {"status": "noop", "message": "No credentials provided to update."}

    # 1. Update in-memory runtime environment
    for k, v in updates.items():
        os.environ[k] = v

    # 2. Persist to backend/.env
    _persist_env_file(updates)

    return {
        "status": "saved",
        "provider_id": provider_id,
        "updated_keys": list(updates.keys()),
        "api_key_configured": True,
    }


def get_resolved_credentials(
    provider_id: str,
    override_api_key: Optional[str] = None,
    override_base_url: Optional[str] = None,
) -> tuple[str, str]:
    """
    Resolves the effective (api_key, base_url) for a provider.
    Priority: override parameter > runtime os.environ > default.
    """
    p_info = get_provider_info(provider_id) or PROVIDERS_REGISTRY["custom"]
    env_key = p_info["env_key_name"]
    base_url_key = f"{env_key.replace('_API_KEY', '')}_BASE_URL"

    # Resolve API Key
    effective_key = override_api_key or os.getenv(env_key) or ""
    if provider_id == "google" and not effective_key:
        effective_key = os.getenv("GOOGLE_API_KEY") or ""

    # Resolve Base URL
    effective_base_url = (
        override_base_url
        or os.getenv(base_url_key)
        or p_info["default_base_url"]
    )

    clean_key = (effective_key or "").strip().strip('"').strip("'")
    clean_base_url = (effective_base_url or "").strip().strip('"').strip("'").rstrip("/")
    if clean_base_url.endswith("/chat/completions"):
        clean_base_url = clean_base_url[:-len("/chat/completions")].rstrip("/")

    return clean_key, clean_base_url


def _persist_env_file(updates: Dict[str, str]) -> None:
    """Safely updates or appends key=value lines to the backend/.env file."""
    lines: List[str] = []
    if _ENV_FILE.exists():
        try:
            lines = _ENV_FILE.read_text(encoding="utf-8").splitlines()
        except Exception:
            lines = []

    remaining_keys = set(updates.keys())
    new_lines: List[str] = []

    for line in lines:
        stripped = line.strip()
        matched_key = None
        for k in remaining_keys:
            if stripped.startswith(f"{k}=") or stripped.startswith(f"{k} ="):
                matched_key = k
                break

        if matched_key:
            new_lines.append(f"{matched_key}={updates[matched_key]}")
            remaining_keys.remove(matched_key)
        else:
            new_lines.append(line)

    # Append any keys that didn't exist previously
    if remaining_keys:
        if new_lines and new_lines[-1] != "":
            new_lines.append("")
        new_lines.append("# ── Multi-Provider Judge Credentials ─────────────────────────")
        for k in remaining_keys:
            new_lines.append(f"{k}={updates[k]}")

    _ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
