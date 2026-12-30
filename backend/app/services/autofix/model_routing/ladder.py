"""
app/services/autofix/model_routing/ladder.py
--------------------------------------------
Maps (routing mode, defect class, attempt) -> Vibe model and thinking level.

Model names come from routes.toml (loaded via router.load_routing_config), so there is only
one place to update when preview model IDs change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

VALID_MODES = ("off", "shadow", "on")
VALID_CLASSES = ("simple", "complex")

# (target_key_in_routes_toml, thinking_level) for attempts 1, 2, 3+.
_LADDER: Dict[str, tuple[tuple[str, str], ...]] = {
    "simple": (
        ("nano", "low"),
        ("nano", "high"),
        ("flash", "high"),
    ),
    "complex": (
        ("flash", "high"),
        ("flash", "max"),
        ("flash", "max"),
    ),
}

# Short Vibe CLI aliases corresponding to upstream model IDs (kept in sync with routes.toml).
DEFAULT_ALIASES: Dict[str, str] = {
    "mistral-5-0-nano": "mistral-5-nano",
    "mistral-5-0-flash": "mistral-5-flash",
}


@dataclass(frozen=True)
class ModelStep:
    """The model and thinking level chosen for one Vibe run."""

    model_id: str
    alias: str
    thinking: Optional[str]
    target_key: str
    routed: bool

    def to_dict(self) -> Dict[str, Optional[str | bool]]:
        return {
            "model": self.alias,
            "model_id": self.model_id,
            "thinking": self.thinking,
            "target": self.target_key,
            "routed": self.routed,
        }


def normalize_mode(raw: Optional[str]) -> str:
    value = (raw or "shadow").strip().lower()
    return value if value in VALID_MODES else "shadow"


def vibe_alias_for(model_id: str) -> str:
    """Short CLI alias for a known Mistral model ID, or the ID itself."""
    return DEFAULT_ALIASES.get(model_id, model_id)


def select_model(
    mode: str,
    defect_class: str,
    attempt: int,
    *,
    targets: Dict[str, str],
    fallback_model: str,
) -> ModelStep:
    """
    Chooses the Vibe model and thinking level for one test-author round or fixer attempt.

    - mode "off" or "shadow": keeps `fallback_model` (VIBE_MODEL) with no thinking override.
    - mode "on": follows the simple/complex ladder using model IDs from routes.toml.
    - `attempt` is 1-based; attempts beyond the table stay on the highest rung.
    """
    normalized_mode = normalize_mode(mode)
    if normalized_mode != "on":
        return ModelStep(
            model_id=fallback_model,
            alias=vibe_alias_for(fallback_model),
            thinking=None,
            target_key="default",
            routed=False,
        )

    cls = defect_class if defect_class in _LADDER else "complex"
    rungs = _LADDER[cls]
    index = max(0, min(attempt - 1, len(rungs) - 1))
    target_key, thinking = rungs[index]
    model_id = targets.get(target_key) or fallback_model
    return ModelStep(
        model_id=model_id,
        alias=vibe_alias_for(model_id),
        thinking=thinking,
        target_key=target_key,
        routed=True,
    )
