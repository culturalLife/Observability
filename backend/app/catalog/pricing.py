"""
app/catalog/pricing.py
----------------------
Pricing Registry and Catalog Loader for Cost Computation.

Features:
- Version-pinned pricing catalog from backend/data/pricing_catalog.json
- Canonical model name & alias resolution
- Override support via PRICING_CATALOG_PATH env variable
- Exact per-1M token rates for prompt, completion, cache_read, cache_write
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("mistral_obs.core.pricing")

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "pricing_catalog.json"


@dataclass
class PricingRate:
    provider: str
    tier: str
    input: float
    output: float
    cache_read: float
    cache_write: float
    downgrade_candidates: List[str] = field(default_factory=list)


class PricingCatalog:
    def __init__(
        self,
        catalog_version: str,
        effective_date: str,
        currency: str,
        unit: str,
        cache_tokens_included_in_input: bool,
        models: Dict[str, PricingRate],
        aliases: Dict[str, str],
    ) -> None:
        self.version = catalog_version
        self.effective_date = effective_date
        self.currency = currency
        self.unit = unit
        self.cache_tokens_included_in_input = cache_tokens_included_in_input
        self.models = models
        self.aliases = aliases

    def resolve_model(self, model_name: Optional[str]) -> Optional[str]:
        """Resolves request/response model string to canonical model key in catalog."""
        if not model_name:
            return None
        cleaned = model_name.strip()
        if cleaned in self.models:
            return cleaned
        if cleaned in self.aliases:
            return self.aliases[cleaned]
        # Try lowercased / trimmed
        lowered = cleaned.lower()
        if lowered in self.models:
            return lowered
        if lowered in self.aliases:
            return self.aliases[lowered]
        return None

    def lookup(self, model_name: Optional[str]) -> Optional[PricingRate]:
        """Returns PricingRate for the model, or None if unknown."""
        resolved = self.resolve_model(model_name)
        if resolved:
            return self.models.get(resolved)
        return None

    def to_dict(self) -> Dict[str, Any]:
        """Serializes catalog for API responses."""
        return {
            "catalog_version": self.version,
            "effective_date": self.effective_date,
            "currency": self.currency,
            "unit": self.unit,
            "cache_tokens_included_in_input": self.cache_tokens_included_in_input,
            "models": {
                name: {
                    "provider": rate.provider,
                    "tier": rate.tier,
                    "input": rate.input,
                    "output": rate.output,
                    "cache_read": rate.cache_read,
                    "cache_write": rate.cache_write,
                    "downgrade_candidates": rate.downgrade_candidates,
                }
                for name, rate in self.models.items()
            },
            "aliases": self.aliases,
        }


_CACHED_CATALOG: Optional[PricingCatalog] = None


def load_pricing_catalog(catalog_path: Optional[Path] = None) -> PricingCatalog:
    """Loads and parses the pricing catalog JSON from disk."""
    path = catalog_path or Path(os.getenv("PRICING_CATALOG_PATH", str(DEFAULT_CATALOG_PATH)))
    if not path.exists():
        log.warning("Pricing catalog not found at %s. Using built-in fallback defaults.", path)
        return PricingCatalog(
            catalog_version="fallback-v1",
            effective_date="2026-08-26",
            currency="USD",
            unit="per_1M_tokens",
            cache_tokens_included_in_input=True,
            models={
                "mistral-large-latest": PricingRate("mistral", "frontier", 2.00, 6.00, 0.25, 2.00, ["mistral-medium-latest", "mistral-small-latest"]),
                "mistral-medium-latest": PricingRate("mistral", "standard", 0.40, 1.20, 0.05, 0.40, ["mistral-small-latest"]),
                "mistral-small-latest": PricingRate("mistral", "mini", 0.20, 0.60, 0.02, 0.20, []),
            },
            aliases={"mistral-large-2411": "mistral-large-latest"},
        )

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        models: Dict[str, PricingRate] = {}
        for m_name, m_data in data.get("models", {}).items():
            models[m_name] = PricingRate(
                provider=m_data.get("provider", "mistral"),
                tier=m_data.get("tier", "standard"),
                input=float(m_data.get("input", 0.0)),
                output=float(m_data.get("output", 0.0)),
                cache_read=float(m_data.get("cache_read", 0.0)),
                cache_write=float(m_data.get("cache_write", 0.0)),
                downgrade_candidates=m_data.get("downgrade_candidates", []),
            )

        return PricingCatalog(
            catalog_version=data.get("catalog_version", "unknown"),
            effective_date=data.get("effective_date", ""),
            currency=data.get("currency", "USD"),
            unit=data.get("unit", "per_1M_tokens"),
            cache_tokens_included_in_input=bool(data.get("cache_tokens_included_in_input", True)),
            models=models,
            aliases=data.get("aliases", {}),
        )
    except Exception as exc:
        log.error("Failed to parse pricing catalog from %s: %s", path, exc)
        raise


def get_pricing_catalog(reload: bool = False) -> PricingCatalog:
    """Returns the singleton PricingCatalog instance."""
    global _CACHED_CATALOG
    if _CACHED_CATALOG is None or reload:
        _CACHED_CATALOG = load_pricing_catalog()
    return _CACHED_CATALOG
