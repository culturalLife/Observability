# Technical Specification: Trace Evaluation & Remediation Engine (`trace_eval_service.py`)

## 1. Executive Summary & Core Responsibilities

The **Trace Evaluation & Remediation Engine** (`trace_eval_service.py`) is an automated observability intelligence framework designed for multi-agent workflows running on **Temporal** and **Mistral Workflows**. 

Rather than inspecting single isolated spans or raw logs, this engine reconstructs end-to-end multi-step workflow execution graphs, aggregates prerequisite execution context, evaluates workspace judges, flags anomalies, and generates structured **Actionable Remediation Cards** with concrete root-cause diagnoses.

### Key Responsibilities
1. **Trace Ingestion & Filtering**: Fetch raw trace spans via `GET /api/v1/traces` with filtering support by `service_name`, `status`, or explicit `target_trace_id`.
2. **Execution ID Grouping**: Aggregate non-contiguous activity traces across Temporal boundaries using `gen_ai.workflow.execution_id`.
3. **4-Part Prerequisite Payload Construction**: Reconstruct tree root spans and assemble rich prerequisite context (Workflow Objective, Handoff Steps, Tool Executions, Failure Details).
4. **Gated Multi-Judge Evaluation**: Execute workspace evaluation judges with conditional skipping logic to eliminate false positives.
5. **Anomaly Classification**: Deterministically detect and categorize execution defects (`SPAN_EXCEPTION_ERROR`, `GOAL_FAILED`, `TOOL_INVALID_ARGUMENTS`, `POOR_CORRECTNESS`, `LOW_QUALITY_SCORE`).
6. **Remediation Diagnosis**: Generate structured JSON Actionable Remediation Cards pointing to failing components, root cause, and concrete fixes.

---

## 2. Architecture & Pipeline Flow

```
 ┌─────────────────────────┐
 │ GET /api/v1/traces      │
 └────────────┬────────────┘
              │
              ▼
 ┌─────────────────────────┐
 │ group_spans_by_exec_id  │ ◄── Aggregates activity traces into 1 Workflow Execution Unit
 └────────────┬────────────┘
              │
              ▼
 ┌─────────────────────────┐
 │ build_rich_prerequisites│ ◄── Reconstructs tree root & 4-part prerequisite payload
 └────────────┬────────────┘
              │
              ▼
 ┌─────────────────────────┐
 │ Multi-Judge Suite       │ ◄── Evaluates workspace judges (with conditional skipping)
 └────────────┬────────────┘
              │
              ▼
 ┌─────────────────────────┐
 │ Anomaly Detection       │ ◄── Evaluates failure rules & score thresholds (< 0.70)
 └────────────┬────────────┘
              │
       [Anomaly Flagged?]
        /             \
      YES              NO
      /                 \
     ▼                   ▼
┌──────────────────┐  ┌──────────────────┐
│ Generate         │  │ Mark Execution   │
│ Remediation Card │  │ [PASSED]         │
└──────────────────┘  └──────────────────┘
```

---

## 3. Function Specifications

### 3.1. `group_spans_by_execution_id(mapped_traces)`
- **Input**: List of mapped trace metadata dictionaries (`trace_id`, `root`, `status`, `duration_ms`).
- **Processing**:
  1. Calls `fetch_spans_raw(trace_id)` and `map_spans(trace_id, raw_spans)` for each trace item.
  2. Inspects span attributes for correlation keys in precedence order:
     `gen_ai.workflow.execution_id` ➔ `document.id` ➔ `claim.id` ➔ `trace_id`.
  3. Groups non-contiguous spans sharing the same execution ID into a single unified `Workflow Unit`.
  4. Sorts execution spans chronologically by `start_ms`.
- **Output**: List of aggregated `Workflow Execution Units` containing total duration, root metadata, and sorted spans.

---

### 3.2. `build_rich_prerequisite_payload(trace_id, flat_spans)`
- **Input**: Execution ID (`trace_id`) and list of flat mapped span dictionaries.
- **Processing**:
  1. Calls `build_trace_tree(flat_spans)` to locate the true root span (span without `parent_span_id`).
  2. **Part 1 — WORKFLOW_OBJECTIVE**: Extracts `gen_ai.workflow.name`, `gen_ai.workflow.description`/`goal`, `document.path`, and `input` parameters into a structured objective string.
  3. **Part 2 — AGENT_HANDOFF_STEPS**: Scans spans for activity/agent markers (`gen_ai.activity.name`, `gen_ai.agent.name`). Extracts `span_id`, `step_name`, `agent_name`, `status`, `duration_ms`, and `result_summary` (truncated to 300 chars).
  4. **Part 3 — TOOL_CALLS**: Scans spans for valid non-empty tool names (`gen_ai.tool.name`). Extracts `span_id`, `tool_name`, `arguments`, `result`, and `status`. Empty or whitespace tool names are strictly filtered out.
  5. **Part 4 — FAILURE_DETAILS**: Captures diagnostic details for spans where `status == "error"`, `gen_ai.activity.status != "SUCCESS"`, or `exception.message` is present. Extracts `failing_span`, `span_id`, `error_message`, and `stacktrace`.
  6. **Final Result**: Resolves `final_result` from `root_span.attributes.gen_ai.activity.result`, `outputMessages`, or `output`.
- **Output**: Dict containing the 4 prerequisite sections, `root_span`, and `total_spans`.

---

### 3.3. `scan_and_remediate_trace_batch(...)`
- **Input Parameters**:
  - `count: int = 10` — Number of recent raw traces to fetch from API.
  - `service_name: str | None = None` — Filter traces by root service name substring.
  - `status: str | None = None` — Filter traces by status (`"ok"` or `"error"`).
  - `target_trace_id: str | None = None` — Target a specific Trace/Execution ID directly (bypassing batch fetch).
- **Processing & Judge Execution**:
  - Retrieves registered judges via `get_judges_list()`.
  - Dispatches judges sequentially over the combined prerequisite prompt.
  - **Conditional Skipping Rules**:
    - *Tool Judges*: If judge name/ID contains `"Tool"` or `"tool"`, but `len(tool_calls) == 0`, the judge is **SKIPPED** (`verdict: "N/A (No Tools Used)"`).
    - *Goal/Workflow Judges*: If judge name contains `"Workflow"` or `"Goal"`, but handoff step count `≤ 1` (atomic sub-routine), the judge is **SKIPPED** (`verdict: "N/A (Sub-routine Execution)"`).
  - **Critical Evaluation Rule**: Operational business outputs (`needs_review: true`, `auto_approved: false`) are treated as valid operational results, NOT execution goal failures. `GOAL_FAILED` is only triggered if an activity crashed or threw an unhandled exception.
  - **Rate Limit & Retry Handling**: Calls `mc.chat.complete()` with `response_format={"type": "json_object"}`. Implements up to 3 retries with exponential backoff on HTTP 429 errors (`time.sleep(2 ** attempt)`).
  - **Transient 503 Protection**: Unhandled judge API exceptions are recorded with `status: "judge_unavailable"` and do **NOT** flag the trace as an anomaly.
- **Output**: Summary dictionary containing `total_traces_scanned`, `total_anomalies_detected`, `batch_trace_reports`, and `remediation_cards`.

---

### 3.4. `generate_remediation_card(trace_id, prereqs, evaluation_summary, trigger_type)`
- **Input**: Execution ID, prerequisites dict, judge evaluation summary list, and deterministic `trigger_type`.
- **Processing**:
  1. Formats system & user prompts presenting all 4 prerequisites and judge findings to `mistral-large-latest`.
  2. Prompts the LLM to output a JSON Actionable Remediation Card adhering strictly to the schema.
  3. **Robust JSON Parsing**: Cleans response string by stripping markdown code block fences (` ```json ... ``` `) before `json.loads`.
  4. **Intelligent Fallback Engine**: If LLM completion or parsing fails, constructs a deterministic card via component resolution chain:
     `first_failure.failing_span` ➔ `first_step.step_name` ➔ `first_tool.tool_name` ➔ `root_span.name`.
- **Output**: JSON Remediation Card.

---

## 4. Input & Output Schemas

### 4.1. Input Schema — `scan_and_remediate_trace_batch()`

```python
def scan_and_remediate_trace_batch(
    count: int = 10,
    service_name: str | None = None,
    status: str | None = None,
    verbose: bool = True,
    target_trace_id: str | None = None,
) -> dict[str, Any]
```

### 4.2. Output Schema — Batch Evaluation Result

```json
{
  "status": "success",
  "total_traces_scanned": 1,
  "total_anomalies_detected": 1,
  "batch_trace_reports": [
    {
      "execution_id": "c9e72f7499f8599f93d1a2c083e143e26cbea1a6c98656ee862befda11f0b7aa",
      "root_span": "order-processing-pipeline",
      "status": "error",
      "duration_ms": 7500,
      "is_anomaly": true,
      "trigger_type": "SPAN_EXCEPTION_ERROR",
      "prerequisites_assembled": true,
      "judges_evaluated": 4,
      "evaluation_summary": [
        {
          "judge_id": "jdg_tool_correctness",
          "judge_name": "Tool Execution Judge",
          "verdict": "N/A (No Tools Used)",
          "analysis": "No tool call spans were present in this trace."
        },
        {
          "judge_id": "jdg_goal_attainment",
          "judge_name": "Workflow Goal Attainment Judge",
          "verdict": "GOAL_FAILED",
          "analysis": "The workflow execution failed at step 3 'calculate_tax_and_shipping' due to a ZeroDivisionError."
        }
      ]
    }
  ],
  "remediation_cards": [
    {
      "anomaly_detected": true,
      "trace_id": "c9e72f7499f8599f93d1a2c083e143e26cbea1a6c98656ee862befda11f0b7aa",
      "failing_component": "calculate_tax_and_shipping",
      "failing_span_id": "aaaa3f043e341a97",
      "anomaly_category": "SPAN_EXCEPTION_ERROR",
      "diagnosis": {
        "summary": "Activity 'calculate_tax_and_shipping' crashed with ZeroDivisionError.",
        "root_cause": "tax_per_item = regional_tax_pool / non_exempt_count division by zero when all items are tax-exempt.",
        "actionable_suggestion": "Add guard check `if non_exempt_count > 0:` before dividing regional tax pool, or default tax_per_item to 0.0."
      }
    }
  ]
}
```

---

## 5. Anomaly Categories & Deterministic Triggers

| Anomaly Category | Trigger Condition | Example Cause |
|---|---|---|
| `SPAN_EXCEPTION_ERROR` | Trace status is `"error"` or `failure_details` list non-empty | `ZeroDivisionError`, `KeyError`, `ValueError`, HTTP 500 in activity |
| `GOAL_FAILED` | Workflow Goal Judge returns `"GOAL_FAILED"` or `"LOOP_THRASH_DETECTED"` | Unhandled activity crash, workflow abortion |
| `TOOL_INVALID_ARGUMENTS` | Tool Judge verdict contains `"INVALID"` or `"FAILED"` | Invalid JSON arguments passed to tool, schema mismatch |
| `TOOL_UNNECESSARY_CALL` | Tool Judge verdict contains `"UNNECESSARY"` | Agent invoked redundant tool calls repeatedly |
| `POOR_CORRECTNESS` | Correctness Judge returns `"POOR"` or `"FAILED"` | Extracted fields conflict with raw document ground truth |
| `LOW_QUALITY_SCORE` | Numerical regression score `< 0.70` | Low instruction adherence, partial response |

---

## 6. Edge Cases & Resilience Strategy

| Edge Case / Failure Mode | Mitigating Strategy in Code | Location |
|---|---|---|
| **Non-contiguous Spans across Temporal Activities** | Groups spans across traces using `gen_ai.workflow.execution_id` | `group_spans_by_execution_id` |
| **Missing / Flat Span Root Selection** | Reconstructs span tree hierarchy (`build_trace_tree`) to select parentless root | `build_rich_prerequisite_payload` |
| **Empty or Whitespace Tool Names** | `if tool_name and str(tool_name).strip():` filters out empty string tool names | `build_rich_prerequisite_payload` |
| **HTTP 429 API Rate-Limiting** | Retries up to 3 times with exponential backoff (`time.sleep(2 ** attempt)`) | `scan_and_remediate_trace_batch` |
| **Transient LLM 503 Downtime** | Catches exceptions, records `status: "judge_unavailable"`, does **NOT** flag trace as anomaly | `scan_and_remediate_trace_batch` |
| **Markdown-Wrapped LLM JSON Output** | Strips ` ```json ` and ` ``` ` fences before calling `json.loads()` | `generate_remediation_card` |
| **LLM Output Parsing Failure** | Deterministic fallback card generated via component resolution chain | `generate_remediation_card` |
| **Tool Judge on Toolless Trace** | Skips evaluation with `N/A (No Tools Used)` | `scan_and_remediate_trace_batch` |
| **Goal Judge on Atomic Execution** | Skips evaluation with `N/A (Sub-routine Execution)` | `scan_and_remediate_trace_batch` |
