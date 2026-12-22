"""
app/catalog/__init__.py
-----------------------
Model tier catalog and LLM provider abstractions.

Moved from app/core/ — these are domain-level, not core infrastructure.
"""
from app.catalog.pricing import PricingCatalog, PricingRate, get_pricing_catalog, load_pricing_catalog

__all__ = [
    "PricingCatalog",
    "PricingRate",
    "get_pricing_catalog",
    "load_pricing_catalog",
]
