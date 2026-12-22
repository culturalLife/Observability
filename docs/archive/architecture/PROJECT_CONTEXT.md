# Mistral Observability Console — Complete Project Context

This document serves as the complete technical context snapshot for the **Mistral Observability Console** project. You can attach or reference this file (`@PROJECT_CONTEXT.md`) when starting a new chat session.

---

## 1. Executive Summary & Goal
A full-stack, enterprise-grade Observability Console designed to monitor, trace, analyze, and evaluate LLM traffic, multi-agent workflows, and LLM-as-a-Judge rubrics using the **Mistral AI Observability SDK** (`client.beta.observability`).

---

## 2. Technical Stack & Architecture

```
[ Frontend: Vite + React 18 + TanStack Router + TanStack Query ]
                            │  HTTP (REST API)
                            ▼
     [ Backend: FastAPI (Python 3.13 / uv) + PySpark Engine ]
                            │  Mistral Python SDK
                            ▼
          [ Mistral Observability Cloud API / SDK ]
```

### Frontend (`/fullApp/Frontend`)
- **Framework**: Vite + React + TypeScript + TanStack React Router + TanStack React Query.
- **Styling**: Vanilla CSS with OKLAB color space, Tailwind CSS utilities, custom design system (`popVar` tokens: cyan, violet, lime, amber, pink, slate, primary).
- **Icons & Motion**: Lucide React + Motion (`motion/react`).
- **Dev Server**: `http://localhost:5173` (`npm run dev`).

### Backend (`/fullApp/backend`)
- **Framework**: FastAPI + Uvicorn (`http://0.0.0.0:8000`).
- **Package Manager**: `uv` (`uv run uvicorn main:app --host 0.0.0.0 --port 8000 --reload`).
- **Analytics Engine**: **Apache Spark / PySpark** (`app/spark/session.py`) for in-memory trace aggregation, time-series metrics calculations, and cache management.
- **SDK**: `mistralai.client.Mistral` wrapping `client.beta.observability`.
- **Environment Config**: `backend/.env` containing `MISTRAL_API_KEY`, `MISTRAL_BASE_URL`, `CORS_ORIGINS`, `OVERVIEW_CACHE_TTL_S`.

---

## 3. Implemented Routes & Capabilities

1. **Overview Dashboard (`/`)**:
   - Real-time KPIs (Total Traces, Latency p95, Token Usage, Error Rate).
   - Time-series charts powered by PySpark backend pipeline.
2. **Traces & Spans (`/traces`)**:
   - Flame-graph waterfall timeline of nested spans across Mistral LLM and tool calls.
   - Search, model filters, and detailed span attribute drawer.
3. **Live Feed (`/live-feed`)**:
   - Live stream of chat completion events with token distribution donut & audio waveform player.
   - Connected to live Judges API for real-time evaluation pass.
4. **Workflows (`/workflows`)**:
   - Multi-agent workflow execution tree & status tracking.
5. **Judges (`/judges`)**:
   - Full LLM-as-a-Judge management connected to `client.beta.observability.judges`.
   - **Features**: List judges, filter by type (`REGRESSION` vs `CLASSIFICATION`), query search, Create Judge modal, Test Evaluation modal, Delete judge.
6. **Logs (`/logs`)**:
   - Terminal-style live-tail log stream connected to `client.beta.observability.logs.search`.

---

## 4. Code Structure

```
fullApp/
├── backend/
│   ├── app/
│   │   ├── api/v1/routes/   # FastAPI route handlers (traces, overview, workflows, logs, judges)
│   │   ├── core/            # Config & custom exceptions
│   │   ├── integrations/    # Mistral SDK wrappers (observability.py, judges.py, client.py)
│   │   ├── services/        # Business logic & PySpark aggregations (overview_service, judge_service, etc.)
│   │   └── spark/           # SparkSession manager
│   ├── main.py              # FastAPI app initialization & CORS middleware
│   └── .env                 # Environment secrets
└── frontend/
    ├── src/
    │   ├── components/obs/  # UI Primitives, AppShell, WaterfallTimeline, TranscriptView
    │   ├── lib/obs/         # API fetchers (api.ts), TanStack Query hooks (queries.ts), Filter Context
    │   └── routes/          # Page components (index.tsx, traces.tsx, judges.tsx, live-feed.tsx, etc.)
```

---

## 5. How to Start a New Session without Losing Context

When opening a new chat window in this workspace, simply paste this instruction:

> **New Session Prompt**:
> *"We are working on the Mistral Observability Console in `c:\Users\Himanshu\Downloads\mistralObservability\backendForTracing\fullApp`. Please read `PROJECT_CONTEXT.md` to load the current architecture, implementation status, and codebase setup before proceeding."*
