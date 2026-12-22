"""
app/services/clustering/__init__.py
------------------------------------
Public surface of the clustering service.

Import from here in route handlers — never import cluster_worker.py directly
from outside this package (it is a subprocess function, not a public API).
"""

from app.services.clustering.cluster_service import (
    ClusterPipelineState,
    get_cluster_state,
    trigger_pipeline,
    invalidate_cluster_cache,
)

__all__ = [
    "ClusterPipelineState",
    "get_cluster_state",
    "trigger_pipeline",
    "invalidate_cluster_cache",
]
