"""
app/main.py
-----------
FastAPI application factory.

Creates and configures the FastAPI app instance with:
  - Lifespan manager (Spark startup/shutdown)
  - CORS middleware (outermost — handles preflight before anything else)
  - Request logging middleware (innermost — measures only real handler time)
  - All API routers mounted under /api

Usage:
    uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload

Or via the thin root entrypoint:
    uvicorn main:app --host 0.0.0.0 --port 8001 --reload
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import CORS_ORIGINS
from app.core.exceptions import MistralRateLimitError
from app.core.lifespan import lifespan
from app.core.middleware import RequestLoggingMiddleware

app = FastAPI(
    title="Mistral Observability Workflow Reliability API",
    description=(
        "PySpark-powered analytics backend for the Mistral Observability Workflow Reliability dashboard. "
        "Provides real-time trace analytics, workflow execution monitoring, and aggregated metrics."
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# ── Middleware stack (applied in reverse — last added = outermost) ────────────
# 1. Request logging: innermost — times only the actual handler, after CORS
app.add_middleware(RequestLoggingMiddleware)

# 2. CORS: outermost — handles OPTIONS preflight before any other middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

@app.exception_handler(MistralRateLimitError)
async def mistral_rate_limit_handler(_request: Request, exc: MistralRateLimitError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after_s)} if exc.retry_after_s is not None else None
    return JSONResponse(status_code=429, content={"detail": exc.message}, headers=headers)


# ── Routes ────────────────────────────────────────────────────────────────────
# All routes are prefixed with /api via the v1 router.
# To add a new version: create app/api/v2/router.py and include it here
# with prefix="/api/v2" (or keep /api for backward compat).
app.include_router(api_router, prefix="/api")
