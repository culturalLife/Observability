# Mistral Observability Platform — Architecture & Recreation Guide

This guide provides full context, file structures, data schemas, API routes, environment configurations, testing suites, and step-by-step instructions required to recreate the entire **Mistral Observability Platform** (`fullApp`) from scratch.

---

## 1. Executive Summary & Core Design Architecture

The application is a full-stack observability console for monitoring **Mistral AI traces, spans, and workflows**.

```
                           ┌──────────────────────────────────────────┐
                           │      Mistral AI Observability Cloud      │
                           │     (https://api.mistral.ai/v1/...)      │
                           └────────────────────▲─────────────────────┘
                                                │
                                    (Mistral SDK / REST)
                                                │
 ┌──────────────────────────────────────────────▼──────────────────────────────────────────────┐
 │                                FastAPI Backend (Port 8000)                                  │
 │                                                                                             │
 │  ┌─────────────────────────┐   ┌───────────────────────────┐   ┌──────────────────────────┐ │
 │  │   routers/overview.py   │   │     routers/traces.py     │   │   routers/workflows.py   │ │
 │  └────────────┬────────────┘   └─────────────┬─────────────┘   └────────────┬─────────────┘ │
 │               │                              │                              │               │
 │        (PySpark Engine)               (Pure Python)                  (Pure Python)          │
 │   compute_overview(spark,...)         map_trace_list()              workflow_client.py     │
 │   - KPI Aggregations                  map_spans()                     SDK proxy & mapping    │
 │   - Latency Histograms                                                                      │
 │   - Time-series Volume                                                                      │
 └──────────────────────────────────────────────▲──────────────────────────────────────────────┘
                                                │
                                       (HTTP JSON API)
                                                │
 ┌──────────────────────────────────────────────┴──────────────────────────────────────────────┐
 │                              Frontend (TanStack Router on Port 8080)                        │
 │                                                                                             │
 │   - http://localhost:8080/traces    → Flame-graph waterfall timeline & table view           │
 │   - http://localhost:8080/workflows → Execution lifecycle, agent node graphs & swimlanes    │
 │   - http://localhost:8080/           → KPI cards, model token charts & latency distribution   │
 └─────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. PySpark vs. Pure Python Processing Rationale

* **`/api/overview` (PySpark Used)**:
  Uses PySpark (`pyspark.sql.SparkSession`) because it performs multi-pass analytics (95th/99th percentile durations, 22-band latency histograms, and 30-minute time-bucketed request volume series grouped by model) over large raw trace datasets. Spark Catalyst optimization avoids Python loop bottlenecks.
* **`/api/traces` & `/api/traces/{id}/spans` (Pure Python Used)**:
  Does **NOT** use PySpark. Fetching live trace lists and span flame-graphs operates on small per-request payloads (1 to 50 traces/spans). Pure Python mapping in `pipeline.py` (`map_trace_list` and `map_spans`) eliminates Spark RDD/DataFrame serialization overhead and returns instantaneous responses.
* **`/api/workflows` (Pure Python Used)**:
  Direct proxy and shape transformation using the Mistral SDK `client.workflows` Pydantic models.

---

## 3. Complete Project Directory Structure

```
mistralObservability/
├── .env                                       # Root environment file (MISTRAL_API_KEY)
├── fetch_mistral_data.py                      # Bridge fetching raw SDK traces/spans as dicts
├── spark_session.py                           # PySpark session factory
├── schema.py                                  # PySpark StructType schema for Mistral traces
├── MistralExploreTraces/                      # Reference & Testing Suite
│   ├── test_00_seed_traces.py                # Telemetry seeding script
│   ├── test_01_filter_by_service.py          # Service name filtering sample
│   ├── test_02_filter_by_agent_workflow.py    # Agent & workflow search sample
│   ├── test_03_filter_by_span_attribute.py   # Global span attribute search sample
│   ├── test_04_filter_by_latency_and_tokens.py# Latency & token threshold filtering sample
│   ├── test_05_fetch_recent_and_paginate.py  # Cursor-based pagination sample
│   ├── filterTraces.py                        # All-in-one exploration & field discovery script
│   ├── find_by_span_attribute.py              # Custom attribute lookup utility
│   ├── trace_filtering_guide.md               # Search expression language reference
│   ├── MISTRAL_OBSERVABILITY_DATA_REFERENCE.md# Complete field catalog for traces/spans
│   └── trace_initialization_guide.md          # Telemetry SDK initialization guide
└── backendForTracing/fullApp/
    ├── backend/
    │   ├── .env                               # Local backend env overrides
    │   ├── config.py                          # Settings & env parser
    │   ├── main.py                            # FastAPI app, lifespan, CORS, health probe
    │   ├── spark_engine.py                    # Singleton PySpark JVM warm-up bridge
    │   ├── mistral_client.py                  # Wrapper calling fetch_mistral_data.py
    │   ├── workflow_client.py                 # Wrapper calling client.workflows SDK
    │   ├── pipeline.py                        # PySpark overview aggregations & Python mappers
    │   ├── requirements.txt                   # Python dependencies
    │   ├── routers/
    │   │   ├── overview.py                    # GET /api/overview
    │   │   ├── traces.py                      # GET /api/traces, /api/traces/{id}/spans
    │   │   └── workflows.py                   # GET /api/workflows, /api/workflows/{id}
    │   └── docs/
    │       ├── WORKFLOWS_INTEGRATION.md       # Workflows architecture documentation
    │       └── RECREATION_GUIDE.md            # THIS FILE (Complete recreation blueprint)
    └── frontend/
        ├── package.json
        ├── vite.config.ts
        └── src/
            ├── router.tsx                     # TanStack Router setup
            ├── routes/
            │   ├── index.tsx                  # Overview dashboard page (http://localhost:8080/)
            │   ├── traces.tsx                 # Traces waterfall & table (http://localhost:8080/traces)
            │   ├── workflows.index.tsx        # Workflow executions list
            │   └── workflows.$executionId.tsx # Workflow execution graph & detail view
            ├── lib/obs/
            │   ├── api.ts                     # Typed HTTP fetch client
            │   ├── queries.ts                 # React Query (TanStack Query) hooks
            │   └── types.ts                   # Frontend TypeScript domain types
            └── components/obs/
                ├── AppShell.tsx               # Navigation & top header
                ├── WaterfallTimeline.tsx      # Flame-graph canvas & span bar renderer
                └── primitives.tsx             # CopyId, StatusPill, JsonInspector components
```

---

## 4. Source Files Detail & Responsibility Matrix

| File Path | Primary Responsibility | Key Functions / Exports |
|---|---|---|
| `backend/main.py` | FastAPI application entry point | Lifespan context, router mounts (`/api`), CORS configuration |
| `backend/config.py` | Environment variable loader | `MISTRAL_API_KEY`, `TRACE_PAGE_SIZE`, `OVERVIEW_CACHE_TTL_S` |
| `backend/spark_engine.py` | PySpark singleton manager | `get_spark()`, `stop_spark()`, `MISTRAL_TRACE_SCHEMA` bridge |
| `backend/mistral_client.py` | SDK trace data client | `fetch_traces()`, `fetch_spans(trace_id)` |
| `backend/pipeline.py` | Aggregation & Field Mapping | `compute_overview()` (Spark), `map_trace_list()` (Python), `map_spans()` (Python) |
| `backend/routers/traces.py` | Traces REST Router | `GET /api/traces`, `GET /api/traces/{id}`, `GET /api/traces/{id}/spans` |
| `backend/routers/overview.py`| Overview REST Router | `GET /api/overview` (cached in-memory) |
| `backend/routers/workflows.py`| Workflows REST Router | `GET /api/workflows`, `GET /api/workflows/{id}` |
| `frontend/src/lib/obs/api.ts` | Frontend API client | `api.health()`, `api.overview()`, `api.traces()`, `api.traceSpans()` |
| `frontend/src/lib/obs/queries.ts`| React Query hooks | `useOverview()`, `useTraceList()`, `useTraceSpans()` |
| `frontend/src/routes/traces.tsx`| Traces page route | Waterfall view, Table view, Trace selector, Detail Drawer |

---

## 5. MistralExploreTraces Reference & Testing Suite

The `MistralExploreTraces` folder contains executable Python scripts and guides for testing, querying, and seeding data:

* **`test_00_seed_traces.py`**: Initializes SDK telemetry (`configure_telemetry(client, provider="dedicated")`) and sends multi-span traces (LLM calls, tool executions, agent handoffs).
* **`test_01_filter_by_service.py`**: Queries traces matching a specific service name pattern (`service_name LIKE '%agent%' OR service_name = 'mistralai_sdk'`).
* **`test_02_filter_by_agent_workflow.py`**: Queries traces by agent name or workflow name (`workflow_name = 'customer_support_pipeline'`).
* **`test_03_filter_by_span_attribute.py`**: Queries spans globally across traces by custom OpenTelemetry attribute (`span_attributes['gen_ai.tool.name'] = 'get_current_weather'`).
* **`test_04_filter_by_latency_and_tokens.py`**: Queries traces exceeding latency and token thresholds (`duration_ns > 2000000000 AND input_tokens > 50`).
* **`test_05_fetch_recent_and_paginate.py`**: Demonstrates cursor-based pagination using `cursor` and time bounds (`from_`, `to`).
* **`filterTraces.py`**: All-in-one reference script enumerating available trace/span fields (`get_trace_fields()`, `get_span_fields()`), enum options (`get_trace_field_options()`), and complex search expressions.

---

## 6. API Data Specifications & Data Models

### A. Trace List Response (`GET /api/traces`)
```json
{
  "status": "success",
  "total": 2,
  "traces": [
    {
      "trace_id": "c28517956835a467cbd03c6ccdf69592",
      "root": "pipeline_root",
      "duration_ms": 2246,
      "nb_spans": 2,
      "status": "ok",
      "started_at": "2026-08-06T21:27:17.534216Z",
      "spans": []
    }
  ]
}
```

### B. Trace Spans Response (`GET /api/traces/{trace_id}/spans`)
```json
{
  "status": "success",
  "trace_id": "c28517956835a467cbd03c6ccdf69592",
  "total_spans": 2,
  "spans": [
    {
      "span_id": "f015916724308ba7",
      "parent_span_id": "9f27868efc441574",
      "trace_id": "c28517956835a467cbd03c6ccdf69592",
      "name": "chat mistral-small-latest",
      "kind": "llm",
      "start_ms": 6,
      "duration_ms": 2239,
      "status": "ok",
      "agent_name": null,
      "tokens": 317,
      "event_id": null,
      "attributes": {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": "mistral-small-latest",
        "gen_ai.usage.input_tokens": "22",
        "gen_ai.usage.output_tokens": "295"
      }
    }
  ]
}
```

---

## 7. Environment Configuration (`.env`)

Create `backendForTracing/fullApp/backend/.env`:
```env
# Mistral API Configuration
MISTRAL_API_KEY=your_mistral_api_key_here
MISTRAL_BASE_URL=https://api.mistral.ai

# Server settings
BACKEND_PORT=8000
CORS_ORIGINS=http://localhost:3000,http://localhost:5173,http://localhost:8080

# Pipeline tuning
TRACE_PAGE_SIZE=100
TRACES_LIST_SIZE=50
OVERVIEW_CACHE_TTL_S=60
```

---

## 8. Step-by-Step Instructions to Recreate & Run from Scratch

### Step 1: Environment & Dependencies Setup
```bash
# Navigate to backend
cd backendForTracing/fullApp/backend

# Install backend dependencies with uv (or pip)
uv pip install -r requirements.txt

# Navigate to frontend
cd ../Frontend

# Install Node modules
npm install
```

### Step 2: Seed Initial Traces (Using Reference Test Suite)
Run the seed script from `MistralExploreTraces` to generate sample telemetry traces in your Mistral account:
```bash
cd MistralExploreTraces
uv run python test_00_seed_traces.py
```

### Step 3: Run Backend Server
```bash
cd backendForTracing/fullApp/backend
uv run uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```
* Backend interactive OpenAPI documentation: `http://localhost:8000/docs`
* Liveness probe: `http://localhost:8000/api/health`

### Step 4: Run Frontend Server
```bash
cd backendForTracing/fullApp/Frontend
npm run dev
```
* Frontend Dashboard: `http://localhost:8080/`
* Live Traces & Flame-Graph Page: `http://localhost:8080/traces`
* Workflows Monitor: `http://localhost:8080/workflows`
