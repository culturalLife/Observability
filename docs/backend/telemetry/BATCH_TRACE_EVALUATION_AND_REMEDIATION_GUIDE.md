# Technical Guide: Batch Trace Evaluation, Anomaly Detection & Actionable Remediation Engine

This document details the architecture, data sources, prerequisites, judge suite definitions, anomaly detection predicates, and remediation engines for evaluating multi-agent OpenTelemetry traces.

---

## 1. Executive Summary & Core Objective

The **Batch Trace Evaluation & Remediation Engine** provides an automated, LLM-as-a-Judge system that:
1. Ingests raw OpenTelemetry (OTel) traces from `GET /api/v1/traces`.
2. Groups spans by **`gen_ai.workflow.execution_id`** (`document_id` / `claim_id`) to aggregate multi-activity workflow runs into unified execution units.
3. Dynamically extracts or infers workflow objectives (`workflow.description`, `gen_ai.workflow.goal`) for **any arbitrary workflow name**.
4. Implements **Tiered Scope-Based Judge Routing**:
   - `Workflow Goal Attainment` runs **strictly at Session/Workflow level** (`handoff_steps > 1` or root workflow name).
   - Atomic sub-routine tool executions output `VERDICT -> N/A (Sub-routine Execution)`, eliminating false-positive goal failures.
5. Executes a suite of registered Mistral Cloud Judges in parallel across unified multi-agent payloads.
6. Identifies execution anomalies, tool parameter errors, silent goal failures, and quality regressions.
7. Invokes a specialized **Remediation Engine** (`mistral-large-latest`) for flagged traces to generate structured **Actionable Remediation Cards** pointing directly to failing components, exact 64-bit `span_id`s, and deterministic anomaly categories (`GOAL_FAILED`, `TOOL_INVALID_ARGUMENTS`, `POOR_CORRECTNESS`, `LOW_QUALITY_SCORE`, `SPAN_EXCEPTION_ERROR`).

---

## 2. Dynamic Workflow Objective Extraction & Scope-Based Routing

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ DYNAMIC WORKFLOW OBJECTIVE EXTRACTION (trace_eval_service.py)                         │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ workflow_name = root_attrs.get("gen_ai.workflow.name") or root_span.get("name")      │
│ workflow_goal = root_attrs.get("gen_ai.workflow.description")                         │
│                or root_attrs.get("workflow.description")                              │
│                or f"Execute end-to-end operations for {workflow_name.replace('_', ' ')}"│
└────────────────────────────────────────────────────────────────────────────────────────┘

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ TIERED SCOPE-BASED JUDGE ROUTING                                                      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ • WORKFLOW LEVEL JUDGE (Workflow Goal Attainment):                                     │
│   ├── If handoff_steps > 1 OR root_name ends with "_workflow":                         │
│   │   └── Runs full Goal Attainment evaluation across unified multi-agent payload     │
│   └── Else (Single Sub-routine Tool execution):                                        │
│       └── Verdict: "N/A (Sub-routine Execution)"                                       │
│                                                                                        │
│ • SPAN LEVEL JUDGES (Tool Validity, Instruction Adherence, Correctness):               │
│   └── Evaluates tool parameters and schema adherence across all activity spans         │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Codebase File References

- **Backend Engine**: [trace_eval_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/trace_eval_service.py)
- **Standalone Test Script**: [test_batch_remediation_engine.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/scratch/test_batch_remediation_engine.py)
- **Architecture Evolution Guide**: [EVOLUTION_OF_JUDGES_AND_EXECUTION_ID_DESIGN.md](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/knowledge/judgesDesign/EVOLUTION_OF_JUDGES_AND_EXECUTION_ID_DESIGN.md)
