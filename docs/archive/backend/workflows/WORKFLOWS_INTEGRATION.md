# Workflows Integration — Architecture & Observations

## What We're Doing

Wiring the `/workflows` page in the frontend to real data from the **Mistral Workflows API**, replacing the mock `executions` array from `@/lib/obs/mock`.

This is separate from the Observability API we used for traces/spans. The Workflows API is a higher-level orchestration surface that gives us workflow definitions, execution lifecycle, trace trees, and metrics.

---

## Data Source: Mistral SDK `client.workflows`

The `mistralai` SDK exposes a `Workflows` class at `client.workflows` with the following sub-clients:

| Sub-client | Purpose |
|---|---|
| `client.workflows` (root) | List/get/execute/archive workflows |
| `client.workflows.executions` | List/get executions, trace summary, trace events, stream |
| `client.workflows.runs` | List/get runs (an execution can have multiple runs) |
| `client.workflows.metrics` | Per-workflow metrics (execution_count, error_count, avg latency) |
| `client.workflows.schedules` | CRON schedules for recurring workflows |
| `client.workflows.deployments` | Deployment management |
| `client.workflows.events` | Workflow event stream/list |

### Key SDK Methods Used

```
client.workflows.list()                                → WorkflowListResponse
client.workflows.executions.list(workflow_name=...)     → WorkflowExecutionListResponse
client.workflows.executions.get_trace_summary(exec_id) → WorkflowExecutionTraceSummaryResponse
client.workflows.executions.get_trace_events(exec_id)  → WorkflowExecutionTraceEventsResponse
client.workflows.metrics.get(workflow_name)             → WorkflowMetrics
```

### Execution Status Enum (matches frontend exactly)

```
RUNNING | COMPLETED | FAILED | CANCELED | TERMINATED | TIMED_OUT | RETRYING_AFTER_ERROR | CONTINUED_AS_NEW
```

---

## Key Model Shapes (from SDK source inspection)

### `Workflow`
```python
id: str
name: str
display_name: str
type: WorkflowType           # "basic" | "code"
description: str | None
archived: bool
tags: list[str] | None
```

### `WorkflowExecutionWithoutResultResponse` (used in list)
```python
execution_id: str
workflow_name: str
root_execution_id: str
status: WorkflowExecutionStatus
start_time: datetime
end_time: datetime | None
total_duration_ms: int | None
deployment_name: str | None
run_id: str | None
```

### `WorkflowExecutionTraceSummaryResponse` (for detail view)
```python
workflow_name: str
execution_id: str
status: WorkflowExecutionStatus
start_time: datetime
end_time: datetime | None
total_duration_ms: int | None
result: Any | None
span_tree: WorkflowExecutionTraceSummarySpan | None  # recursive tree!
```

### `WorkflowExecutionTraceSummarySpan` (the span tree)
```python
span_id: str
name: str
start_time_unix_nano: int
end_time_unix_nano: int | None
attributes: dict[str, Any]
events: list[WorkflowExecutionTraceEvent]
children: list[WorkflowExecutionTraceSummarySpan] | None  # recursive
```

### `WorkflowMetrics`
```python
execution_count: ScalarMetric
success_count: ScalarMetric
error_count: ScalarMetric
average_latency_ms: ScalarMetric
latency_over_time: TimeSeriesMetric
retry_rate: ScalarMetric
```

---

## Frontend → Backend Field Mapping

### List page (`/workflows`)

| Frontend `WorkflowExecution` field | Source |
|---|---|
| `execution_id` | SDK `execution_id` |
| `workflow_name` | SDK `workflow_name` |
| `status` | SDK `status` (same enum) |
| `started_at` | SDK `start_time.isoformat()` |
| `duration_ms` | SDK `total_duration_ms` or computed from start/end |
| `nb_activities` | Count from span_tree children (requires trace summary) or 0 |
| `nb_errors` | From metrics `error_count` or derived from events |
| `runs` | From runs API or `[{run_id, attempt:1, status}]` |
| `trace_id` | `execution_id` (executions are their own trace root) |

### Detail page (`/workflows/$executionId`)

| Frontend component | Data source |
|---|---|
| AgentFlowGraph | `span_tree` → build node/edge graph from span hierarchy |
| AgentSwimlane | `span_tree` → flatten spans with timing offsets |
| Event history | `get_trace_events()` → flat event list |
| Agent health | `metrics.get()` → error_count, retry_rate |
| Shared state | `result` from trace summary |

---

## Design Decision: No PySpark for Workflows

PySpark is only used for the overview page (trace aggregations). Workflow data is:
- Small (tens to hundreds of executions, not thousands of traces)
- Already structured (SDK returns typed Pydantic models)
- Per-request (list/get, not batch aggregation)

Pure Python mapping is faster and simpler. The backend just proxies SDK calls with field mapping.

---

## File Structure (what gets created/modified)

### Backend (new files)
```
backend/
├── workflow_client.py       ← SDK wrapper for workflow API calls
└── routers/workflows.py     ← GET /api/workflows, GET /api/workflows/:id
```

### Backend (modified)
```
backend/main.py              ← mount workflows router
```

### Frontend (new/modified)
```
frontend/src/lib/obs/api.ts      ← add workflow API types + fetch calls
frontend/src/lib/obs/queries.ts  ← add useWorkflowList, useWorkflowDetail hooks
frontend/src/routes/
  workflows.index.tsx            ← swap mock → useWorkflowList()
  workflows.$executionId.tsx     ← swap mock → useWorkflowDetail()
```
