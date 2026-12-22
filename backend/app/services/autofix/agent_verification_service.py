"""
app/services/autofix/agent_verification_service.py
--------------------------------------------------
Shared helpers for testing Mistral agent instructions:
  - validate_arguments_against_schema(): checks tool-call arguments against a tool's JSON schema.
  - REFUSAL_PHRASES: phrases that mark a reply as a refusal.
"""

from __future__ import annotations

from typing import Optional, Tuple

try:
    import jsonschema
except ImportError:
    jsonschema = None

REFUSAL_PHRASES = [
    "i cannot",
    "i can't",
    "i don't know",
    "i am unable",
    "sorry, i",
    "as an ai",
    "i'm not able",
]


def validate_arguments_against_schema(arguments: dict, schema: dict) -> Tuple[bool, Optional[str]]:
    """Validates arguments against JSON schema with jsonschema or fallback validator."""
    if not schema or not isinstance(schema, dict):
        return True, None
    if jsonschema is not None:
        try:
            jsonschema.validate(instance=arguments, schema=schema)
            return True, None
        except jsonschema.ValidationError as err:
            return False, f"Schema validation error: {err.message}"
        except Exception as exc:
            return False, f"Schema validation error: {exc}"

    # Fallback validation
    required = schema.get("required") or []
    for req in required:
        if req not in arguments:
            return False, f"Missing required parameter '{req}'"

    properties = schema.get("properties") or {}
    type_map = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    for prop_name, prop_spec in properties.items():
        if prop_name in arguments and isinstance(prop_spec, dict):
            expected_type = prop_spec.get("type")
            if expected_type in type_map:
                val = arguments[prop_name]
                if expected_type == "integer" and isinstance(val, bool):
                    return False, f"Expected integer for '{prop_name}', got boolean"
                py_type = type_map[expected_type]
                if not isinstance(val, py_type):
                    return False, f"Expected {expected_type} for '{prop_name}', got {type(val).__name__}"

    return True, None
