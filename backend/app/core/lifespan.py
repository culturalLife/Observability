"""
app/core/lifespan.py
---------------------
FastAPI application lifespan — startup and graceful shutdown.

Responsibilities:
  - Configure logging before anything else
  - Open the sign-in database and create the administrator
  - Warm up the SparkSession in a background thread (avoids blocking the event loop)
  - Gracefully stop Spark on shutdown

Usage (in app/main.py):
    from app.core.lifespan import lifespan
    app = FastAPI(lifespan=lifespan, ...)
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.core.logging import configure_logging


configure_logging()
log = logging.getLogger("mistral_obs.lifespan")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manages application startup and shutdown lifecycle."""
    # ── Startup ───────────────────────────────────────────────────────────────
    log.info("Starting Mistral Observability backend …")

    # Not optional: without it nobody can sign in, so an error here stops the startup.
    from app.auth import bootstrap, database as auth_database

    bootstrap.start()

    try:
        # Import here so the import error is caught cleanly during startup
        from app.integrations.spark.session import get_spark

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, get_spark)
        log.info("✓ SparkSession ready.")
    except Exception as exc:
        # Non-fatal: the overview endpoint will fail but traces/workflows still work
        log.warning("SparkSession failed to start — overview metrics will be unavailable: %s", exc)

    yield  # ── Server is running ─────────────────────────────────────────────

    # ── Shutdown ──────────────────────────────────────────────────────────────
    auth_database.close()
    log.info("Shutdown — stopping SparkSession …")
    try:
        from app.integrations.spark.session import stop_spark
        stop_spark()
        log.info("✓ SparkSession stopped.")
    except Exception as exc:
        log.warning("Error stopping SparkSession: %s", exc)
