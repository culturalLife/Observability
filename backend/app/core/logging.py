"""
app/core/logging.py
--------------------
Centralised logging configuration.

Call configure_logging() once at startup (done in app/core/lifespan.py).
All other modules obtain their logger via:
    import logging
    log = logging.getLogger("mistral_obs.<module_name>")
"""

from __future__ import annotations

import logging
import sys

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger — safe to call multiple times (idempotent)."""
    root = logging.getLogger()
    if root.handlers:
        return  # already configured (e.g., during reload)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
    root.addHandler(handler)
    root.setLevel(level)

    # Suppress verbose third-party loggers (keep uvicorn.access at INFO)
    for noisy in ("httpx", "pyspark"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
