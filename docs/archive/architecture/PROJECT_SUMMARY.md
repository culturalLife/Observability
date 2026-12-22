# Mistral Observability Console — Project Summary & Architecture Guide

## 1. Project Context & Purpose

The **Mistral Observability Console** is a dark-mode, mission-control analytics platform built to monitor, evaluate, and automate LLM traffic on the **Mistral AI API**. It provides real-time visibility into request volume, span waterfall latency distributions, token consumption by model, multi-agent workflow executions, LLM judge evaluations, and structured log streams.

---

## 2. Technical Stack

### Frontend
- **Framework**: TanStack Start (SSR file-based routing) with Vite.
- **State & Data Fetching**: TanStack React Query (auto-refetching, stale-time management, query key factories) and React Context (`FilterContext`).
- **Styling**: Vanilla CSS variables, dark-mode design system (`oklab` color mixing, glassmorphism backdrop blurs), Tailwind CSS utilities.
- **UI Components & Visualization**: Recharts (AreaChart, BarChart, sparklines), Framer Motion (`motion/react`), Lucide Icons.

### Backend
- **Framework**: FastAPI with Uvicorn server and async routing.
- **Analytics Engine**: **PySpark** session for distributed aggregation of KPIs, request volume time-series, latency bucket distributions, and token usage by model.
- **Integration Layer**: Official `mistralai` Python SDK for communicating with Mistral Observability API endpoints (`traces`, `spans`, `logs`, `workflows`, `chat_completion_events`).

---

## 3. Standard Architecture & Patterns Followed

We strictly enforced a **Clean Layered Architecture** across the repository to ensure separation of concerns, scalability, and type safety:

```
[ Mistral Observability API / SDK ]
               │
               ▼
┌─────────────────────────────────────────┐
│  app/integrations/mistral/observability │  <-- Converts SDK objects to standardized dicts
└────────────────────┬────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────┐
│  app/services/                          │  <-- Thread-safe caching & PySpark invocation
└────────────────────┬────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────┐
│  app/api/v1/routes/                     │  <-- Thin FastAPI endpoints & query parameter parsing
└────────────────────┬────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────┐
│  Frontend src/lib/obs/api.ts            │  <-- Strongly-typed API client (apiFetch)
└────────────────────┬────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────┐
│  Frontend src/lib/obs/queries.ts        │  <-- React Query hooks & cache management
└────────────────────┬────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────┐
│  Frontend React Components & Routes     │  <-- Consumer components & pages
└─────────────────────────────────────────┘
```

### Core Architectural Rules Adhered To:
1. **Zero Direct API Calls in Components**: UI components never invoke `fetch()` directly; all network requests flow through `api.ts` and `queries.ts`.
2. **Unified Router Aggregation**: Routes are modularized under `backend/app/api/v1/routes/` and aggregated cleanly in `backend/app/api/v1/router.py`.
3. **Thread-Safe In-Memory Caching**: Heavy endpoints (overview metrics, trace lists, log streams) use thread-safe TTL caching (`OVERVIEW_CACHE_TTL_S`) to protect external API rate limits.
4. **Strict TypeScript & Zero `any` Smells**: All props, API responses, and query hook outputs are explicitly typed with defensive null handling.

---

## 4. Key Work & Enhancements Completed

### A. TypeScript Defensiveness & Null Safety
- Resolved `TS2322` compilation error where `null` delta values caused component errors in `KpiCard`. Updated prop interface to accept `number | null` with conditional formatting.

### B. Global Filter Bar & Shared Context (`FilterContext`)
- Created `FilterContext` (`frontend/src/lib/obs/filter-context.tsx`) and wrapped the root shell (`__root.tsx`) with `FilterProvider`.
- Wired top header controls in `AppShell.tsx`:
  - **Search**: Free-text search matching trace IDs, span names, workflow executions, and log messages.
  - **Environment**: Environment selector (`prod-eu`, `prod-us`, `staging`).
  - **Model**: Model selector filtering charts and tables.
  - **Time Range**: Range pills (`1h`, `24h`, `7d`, `30d`, `custom`) with an interactive `datetime-local` custom date-picker popover.
  - **Streaming / Paused**: Toggle button that pauses or resumes auto-refetch polling in React Query.
- Connected `FilterContext` across all routes (`Overview`, `Traces`, `Workflows`, `Live Feed`, `Logs`).

### C. Live Trace Count Badge Fix
- Fixed pagination clamping bug in `backend/app/services/trace_service.py` where `len(traces)` was evaluated *after* `[:page_size]`, forcing total count to show `15`.
- Updated badge in `Overview` page (`index.tsx`) to render `(overview?.kpis.total_traces ?? tracesData?.total ?? 0).toLocaleString()` directly from PySpark overview metrics.

### D. PySpark In-Process Filtering (API Cost Optimization)
- Updated `/api/overview` endpoint and PySpark `compute_overview` pipeline (`pipeline.py`) to accept `hours` and `model` parameters.
- Maintained a shared 30-day raw trace cache in `overview_service.py` and performed time-cutoff and model filtering in PySpark DataFrames in-process, avoiding redundant external API calls while providing instant filter responses.

### E. Mistral Observability Logs API Integration & Mock Removal
- Integrated `POST /v1/observability/logs/search` via SDK function `fetch_logs_raw()`.
- Implemented `log_service.py` and `GET /api/logs` endpoint.
- Updated `logs.tsx` to render real backend logs with collapsible JSON inspection and severity filtering.
- Removed all mock/synthetic log fallback generators from backend and frontend.

---

## 5. Challenges Faced & Technical Solutions

| # | Challenge | Root Cause | Technical Solution |
|---|-----------|------------|-------------------|
| **1** | **Strict TypeScript `exactOptionalPropertyTypes` Violations** | `tsconfig` disallows passing `{ model: undefined }` when `model?: string` is specified. | Dynamically constructed parameter objects so optional keys are completely omitted when undefined. |
| **2** | **Pagination Clamping Bug in Trace Count** | `trace_service.py` applied `traces = traces[:page_size]` before computing `"total": len(traces)`. | Evaluated `total_count = len(traces)` *before* applying `[:page_size]` slice. |
| **3** | **API Overhead vs. Real-Time Range Filtering** | Re-querying Mistral API for every time-range preset click (1h, 24h, 7d, 30d) introduced latency and hit API limits. | Maintained 30-day raw trace cache in `overview_service.py` and executed time-window and model filtering in PySpark DataFrames in-memory. |
| **4** | **Browser Extension Console Noise** | Web3/MetaMask browser extensions injected `MaxListenersExceededWarning` and `runtime.lastError` into dev console. | Identified and isolated extension-injected script errors from core application runtime. |

---

## 6. Verification & Quality Assurance

- **TypeScript Compilation**: Executed `npx tsc --noEmit` across `frontend` — **0 errors**.
- **Backend Service Health**: Verified FastAPI server running cleanly on `http://localhost:8000`.
- **Frontend HMR**: Verified Vite dev server running on `http://localhost:5173`.
