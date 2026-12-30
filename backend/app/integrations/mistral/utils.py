"""
app/integrations/mistral/utils.py
---------------------------------
Helpers shared by the Mistral integration modules and the services built on them.

  - obj_to_dict:        SDK response object → plain dict
  - is_not_found_error: does an SDK exception represent an HTTP 404?
  - parsed_reply:       the validated model of a chat.parse reply
  - maybe_json:         JSON text from a span attribute → data
  - parse_llm_json:     pull the JSON object out of an LLM reply
"""

from __future__ import annotations

import json
from typing import Any


def obj_to_dict(obj: Any) -> dict[str, Any]:
    """Convert SDK Pydantic/dataclass objects to plain dicts."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}
    if isinstance(obj, dict):
        return obj
    return {}


def is_not_found_error(exc: BaseException) -> bool:
    """
    True when an SDK exception represents an HTTP 404.

    SDK HTTP errors carry `status_code` (or `response.status_code` for httpx errors),
    which is authoritative. Exceptions without one fall back to matching message text.
    """
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    if isinstance(status_code, int):
        return status_code == 404
    msg = str(exc)
    return "404" in msg or "not found" in msg.lower()


def parsed_reply(response: Any) -> Any:
    """The validated model of a `client.chat.parse(...)` reply (first choice), or None when there is none."""
    choices = getattr(response, "choices", None) if response is not None else None
    if not choices:
        return None
    message = getattr(choices[0], "message", None)
    return getattr(message, "parsed", None) if message is not None else None


def maybe_json(value: Any) -> Any:
    """JSON text as data; anything else, including text that is not JSON, unchanged."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def parse_llm_json(text: str, *, require: bool = False) -> Any:
    """
    Parse the JSON object embedded in an LLM reply.

    Takes the span from the first "{" to the last "}", so surrounding prose or
    markdown fences are ignored. Raises json.JSONDecodeError if that span is not valid JSON.

    When the text contains no object: returns None, or with `require=True` parses the
    whole text instead (empty text → {}, anything else non-JSON raises).
    """
    if "{" in text and "}" in text:
        return json.loads(text[text.find("{"):text.rfind("}") + 1])
    if require:
        return json.loads(text or "{}")
    return None
