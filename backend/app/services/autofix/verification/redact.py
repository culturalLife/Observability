"""
app/services/autofix/verification/redact.py
-------------------------------------------
Redaction and trimming for trace payloads that end up in saved test fixtures.

Replay fixtures are committed to the target repository next to the regression test, so
anything copied from production traces is masked first: e-mail addresses, phone numbers,
API keys / bearer tokens / secrets, card-like numbers and long opaque identifiers.
Structure is preserved (a JSON string stays the same JSON shape with masked values), so a
malformed-LLM-output crash still reproduces after redaction.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

def _luhn_ok(digits: str) -> bool:
    total, double = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if double:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        double = not double
    return total % 10 == 0


def _mask_card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "<card-number>" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else match.group(0)


def _mask_opaque(match: re.Match[str]) -> str:
    token = match.group(0)
    # Long identifiers like snake_case function names are kept; random tokens mix digits and case.
    has_digit = any(c.isdigit() for c in token)
    has_mixed = any(c.isupper() for c in token) and any(c.islower() for c in token)
    return "<opaque>" if has_digit and (has_mixed or "+" in token or "/" in token) else token


# Order matters: secrets first, then contact data, then long opaque values.
_PATTERNS: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-~+/]{8,}=*"), r"\1 <redacted-token>"),
    (re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghs|xox[abprs]|AKIA)[-_A-Za-z0-9]{12,}\b"), "<redacted-key>"),
    (
        re.compile(r"(?i)(\"?(?:api[_-]?key|secret|password|passwd|token|access[_-]?key|private[_-]?key)\"?\s*[:=]\s*\"?)([^\s\"',}]{4,})"),
        r"\1<redacted>",
    ),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "<email>"),
    (re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), _mask_card),
    # International (+CC …) or 3-3-4 grouped numbers; plain dates and amounts are left alone.
    (re.compile(r"\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?(?:[\s.\-]?\d{2,4}){2,4}\b"), "<phone>"),
    (re.compile(r"(?<![\w-])\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b"), "<phone>"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "<id>"),
    (re.compile(r"[A-Za-z0-9+/_\-]{40,}={0,2}"), _mask_opaque),
]

# Keys whose values are identifiers we need to keep (they are not personal data).
DEFAULT_KEEP_KEYS = frozenset({
    "trace_id", "span_id", "parent_span_id", "execution_id", "run_id", "tool_call_id",
    "model", "request_model", "response_model", "span_name", "name", "role", "type",
    "function", "file", "module_path", "function_name", "latency_type", "kind",
})

DEFAULT_MAX_STRING = 20_000   # large enough to keep whole LLM answers (truncated JSON would fake a crash)
DEFAULT_MAX_ITEMS = 100


def redact_text(text: str) -> str:
    """Masks personal data and secrets in one string."""
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact(
    value: Any,
    *,
    keep_keys: Iterable[str] = DEFAULT_KEEP_KEYS,
    max_string: int = DEFAULT_MAX_STRING,
    max_items: int = DEFAULT_MAX_ITEMS,
    notes: list[str] | None = None,
    _path: str = "",
) -> Any:
    """
    Returns a redacted, size-capped deep copy of `value`.

    Strings are masked with redact_text; strings longer than `max_string` are cut and the
    cut is recorded in `notes` (when given). Lists keep their first `max_items` entries.
    Values under a key in `keep_keys` are copied unchanged.
    """
    keep = frozenset(keep_keys)
    if isinstance(value, str):
        masked = redact_text(value)
        if len(masked) > max_string:
            if notes is not None:
                notes.append(f"{_path or 'value'} was cut from {len(masked)} to {max_string} characters")
            masked = masked[:max_string]
        return masked
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            child_path = f"{_path}.{key}" if _path else key
            if key in keep and not isinstance(v, (dict, list)):
                out[key] = v
            else:
                out[key] = redact(v, keep_keys=keep, max_string=max_string, max_items=max_items,
                                  notes=notes, _path=child_path)
        return out
    if isinstance(value, (list, tuple)):
        items = list(value)
        if len(items) > max_items:
            if notes is not None:
                notes.append(f"{_path or 'list'} was cut from {len(items)} to {max_items} items")
            items = items[:max_items]
        return [
            redact(v, keep_keys=keep, max_string=max_string, max_items=max_items,
                   notes=notes, _path=f"{_path}[{i}]")
            for i, v in enumerate(items)
        ]
    return value
