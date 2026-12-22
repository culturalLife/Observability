# Mistral Observability Backend

Self-contained FastAPI + PySpark backend for the Mistral AI Observability dashboard.

## Quick Start

```bash
# 1. Set your API key
cp .env.example .env
#    → set MISTRAL_API_KEY=<your key>

# 2. Install (uv creates backend/.venv automatically)
uv sync

# 3. Run
uv run uvicorn main:app --host 0.0.0.0 --port 8001 --reload
```

Without uv:
```bash
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8001 --reload
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Liveness probe |
| GET | `/api/overview` | KPIs + charts (PySpark pipeline) |
| GET | `/api/traces` | Trace list (`?page_size=&service_name=&status=`) |
| GET | `/api/traces/{id}` | Single trace with embedded spans |
| GET | `/api/traces/{id}/spans` | Waterfall span list |
| GET | `/api/projects` | Projects (one per workflow) with trace stats + workspace totals |
| GET | `/api/projects/{name}` | One project with its traces (workflow runs) |
| GET | `/api/workflows` | Workflow definitions + execution list |
| GET | `/api/workflows/metrics/{name}` | Per-workflow metrics |
| GET | `/api/workflows/{execution_id}` | Execution detail + agent graph |

Interactive docs: **http://localhost:8001/docs**

## Project Structure

```
backend/
│
├── main.py                   # Thin entrypoint → delegates to app/main.py
├── pyproject.toml            # Dependencies + Pyright config
├── requirements.txt          # pip-compatible deps
├── .env                      # Local secrets (gitignored)
├── .env.example              # Template
│
└── app/                      # Application package
    │
    ├── main.py               # FastAPI app factory (CORS, routers, lifespan)
    │
    ├── core/                 # Cross-cutting concerns
    │   ├── config.py         # All settings loaded from .env
    │   ├── exceptions.py     # Custom exception hierarchy
    │   ├── logging.py        # Centralised logging setup
    │   └── lifespan.py       # Startup (Spark warm-up) + shutdown
    │
    ├── api/
    │   └── v1/
    │       ├── router.py     # Aggregates all route modules
    │       └── routes/
    │           ├── health.py     # GET /api/health
    │           ├── overview.py   # GET /api/overview
    │           ├── traces.py     # GET /api/traces[/...]
    │           └── workflows.py  # GET /api/workflows[/...]
    │
    ├── services/             # Business logic (no HTTP awareness)
    │   ├── overview_service.py
    │   ├── trace_service.py
    │   └── workflow_service.py
    │
    └── integrations/         # External SDK / infrastructure wrappers
        ├── mistral/
        │   ├── client.py         # Mistral SDK singleton
        │   ├── observability.py  # Trace + span fetching
        │   └── workflows.py      # Workflow + execution API
        └── spark/
            ├── session.py        # SparkSession singleton
            ├── schema.py         # PySpark StructType schemas
            └── pipeline.py       # Aggregation + mapping functions
```

## Adding a New Feature

1. **Integration** — if it calls an external API/SDK, add `app/integrations/<name>/`.
2. **Service** — add `app/services/<name>_service.py` with business logic.
3. **Route** — add `app/api/v1/routes/<name>.py` with thin HTTP handlers.
4. **Register** — import and `include_router(...)` in `app/api/v1/router.py`.
5. **Exceptions** — add domain-specific classes to `app/core/exceptions.py`.

## Prerequisites

- Python ≥ 3.10  
- Java 17 or 21 (for PySpark)  
- [`uv`](https://docs.astral.sh/uv/) (recommended)
