"""
app/services/autofix/model_routing/__init__.py
----------------------------------------------
NeMo Switchyard model selection for Auto-Fix Route B.
"""

from .ladder import ModelStep, normalize_mode, select_model, vibe_alias_for
from .router import (
    DefectClassification,
    DefectRouter,
    RoutingConfig,
    build_classification_input,
    classify_defect,
    extract_function_source,
    get_default_router,
    get_routing_targets,
    load_routing_config,
    reset_default_router,
)

__all__ = [
    "DefectClassification",
    "DefectRouter",
    "ModelStep",
    "RoutingConfig",
    "build_classification_input",
    "classify_defect",
    "extract_function_source",
    "get_default_router",
    "get_routing_targets",
    "load_routing_config",
    "normalize_mode",
    "reset_default_router",
    "select_model",
    "vibe_alias_for",
]
