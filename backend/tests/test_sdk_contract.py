"""
Contract between the app and the installed Mistral SDK.

Test fakes (SimpleNamespace, MagicMock) accept any attribute, so they cannot notice when the SDK
drops an API the app calls (as mistralai 3.12 dropped `beta.observability.campaigns`). This test
scans app/ for Mistral client call chains and checks each one exists on a real, offline client.
"""

from __future__ import annotations

import re
from pathlib import Path

from mistralai.client import Mistral

APP_DIR = Path(__file__).resolve().parents[1] / "app"

# `client.beta.observability.traces.search(`, `mc.chat.complete(`, `get_mistral_client().chat.complete(`
_CALL = re.compile(
    r"\b(?:client|mc|get_mistral_client\(\))\."
    r"((?:beta|chat|embeddings|workflows|agents|fim|models|ocr|batch|files)(?:\.\w+)+)\("
)


def _sdk_calls() -> dict[str, str]:
    """Dotted call path -> first file that uses it. The Auto-Fix conftest template is client code."""
    found: dict[str, str] = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        if "templates" in path.parts:
            continue
        for match in _CALL.finditer(path.read_text(encoding="utf-8")):
            found.setdefault(match.group(1), str(path.relative_to(APP_DIR)))
    return found


def _resolves(client: Mistral, dotted: str) -> bool:
    obj: object = client
    for part in dotted.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return False
    return callable(obj)


def test_app_calls_only_existing_sdk_methods():
    client = Mistral(api_key="offline-contract-check")
    calls = _sdk_calls()
    assert "beta.observability.traces.search" in calls  # the scan sees the integration layer

    missing = [f"{dotted} (app/{where})" for dotted, where in calls.items() if not _resolves(client, dotted)]
    assert missing == [], "The app calls SDK methods that mistralai does not have: " + ", ".join(missing)


def test_contract_check_flags_a_removed_api():
    client = Mistral(api_key="offline-contract-check")
    assert not _resolves(client, "beta.observability.campaigns.list")
    assert _resolves(client, "beta.observability.evaluations.scorers.list")
