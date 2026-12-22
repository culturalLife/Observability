# Complete Reference: Registered Judges, Prompt Instructions, Context & Architecture

This document serves as a self-contained, copy-pasteable technical context reference detailing the AI Observability & Evaluation System, all registered workspace Judges, prompt instructions, prerequisite context schemas, and remediation contracts.

---

## 1. Core System Objective

### Primary Goal
To build an **autonomous, end-to-end AI Observability, Evaluation & Actionable Remediation Engine** for complex multi-agent LLM workflows (e.g. claim processing, KYC verification, document analysis) instrumented with OpenTelemetry (OTel) and hosted on Mistral Cloud.

### Specific Technical & Business Objectives
1. **Automated Batch Trace Filtering**: Retrieve raw OpenTelemetry telemetry traces from `GET /api/v1/traces` with support for time ranges, service names, and execution status filters.
2. **Workflow Execution Grouping (`gen_ai.workflow.execution_id`)**: Aggregate fragmented activity spans (`intake`, `pre_validator`, `classifier`, `extractor`, `validator`, `reviewer`) that share the same `execution_id` (`document_id` / `claim_id`) into **one unified multi-agent workflow unit**.
3. **Dynamic Prerequisite Assembly**: Extract dynamic workflow goals and assemble **4 mandatory prerequisite payloads** (`WORKFLOW_OBJECTIVE`, `AGENT_HANDOFF_STEPS`, `TOOL_CALLS`, `FINAL_RESULT / FAILURE_DIAGNOSTICS`) to prevent evaluator hallucination.
4. **Multi-Judge Suite Evaluation**: Execute a suite of 5 registered Mistral Cloud evaluators (`Goal Attainment`, `Tool Validity`, `Instruction Adherence`, `Completeness`, `Correctness`) using **Tiered Scope-Based Routing** to eliminate false-positive goal failures on sub-routine tool steps.
5. **Actionable Root-Cause Remediation**: When any quality, goal, or tool execution anomaly is flagged, invoke a specialized **Remediation Engine** (`mistral-large-latest`) to generate structured JSON **Remediation Cards** pinpointing the exact failing activity component, 64-bit `span_id`, root cause, and concrete actionable code/schema suggestions.

---

## 2. System Architecture & Current Pipeline


The system evaluates multi-agent OpenTelemetry (OTel) workflow runs ingested from Mistral Cloud Telemetry (`GET /api/v1/traces`).

```
                                  GET /api/v1/traces
                        (Batch of Raw Spans across Activities)
                                          │
                                          ▼
 ┌─────────────────────────────────────────────────────────────────────────────────┐
 │ STEP 1: WORKFLOW EXECUTION GROUPING (gen_ai.workflow.execution_id)              │
 │ • Groups spans by execution_id (document_id / claim_id) into unified           │
 │   Workflow Execution Units.                                                     │
 └────────────────────────────────────────┬────────────────────────────────────────┘
                                          │
                                          ▼
 ┌─────────────────────────────────────────────────────────────────────────────────┐
 │ STEP 2: DYNAMIC PREREQUISITE ASSEMBLY                                           │
 │ • Dynamically extracts workflow.description / gen_ai.workflow.goal              │
 │ • Assembles 4 Prerequisites: Objective, Handoff Chain, Tool Calls, Terminal Result│
 └────────────────────────────────────────┬────────────────────────────────────────┘
                                          │
                                          ▼
 ┌─────────────────────────────────────────────────────────────────────────────────┐
 │ STEP 3: TIERED SCOPE-BASED JUDGE EVALUATION                                     │
 │ • Workflow Goal Attainment (Session Level: Only runs if handoff_steps > 1)      │
 │ • Tool-Call Parameter Validity (Span Level: Only runs if tool_calls > 0)        │
 │ • Instruction Adherence, Completeness & Quality (Regression: 0.0 - 1.0)         │
 │ • Correctness (Classification: good / okay / poor)                              │
 └────────────────────────────────────────┬────────────────────────────────────────┘
                                          │
                                          ▼
                      ┌──────────────────────────────────────┐
                      │ Is Anomaly Triggered?                │
                      │ (GOAL_FAILED | POOR | Invalid | <0.70│
                      └──────────────────┬───────────────────┘
                                         │
                        ┌────────────────┴────────────────┐
                        │ YES                             │ NO
                        ▼                                 ▼
 ┌───────────────────────────────────────────────┐ ┌───────────────┐
 │ STEP 4: ACTIONABLE REMEDIATION ENGINE         │ │ Mark Trace    │
 │ Generates structured Remediation Cards        │ │ "HEALTHY"     │
 │ pinpointing exact failing activity & span_id. │ └───────────────┘
 └───────────────────────────────────────────────┘
```

---

## 2. Complete List of Registered Workspace Judges & System Instructions

The workspace registers **5 core Judges** in Mistral Cloud via `POST /v1/observability/judges`:

### Judge 1: Workflow Goal Attainment
* **ID**: `db0e0282-0489-4bc0-97bd-c9339e561d52`
* **Model**: `mistral-large-latest`
* **Output Type**: `CLASSIFICATION` (`["GOAL_ACHIEVED", "GOAL_FAILED", "LOOP_THRASH_DETECTED"]`)
* **Evaluation Scope**: Session / Workflow Execution Level (`handoff_steps > 1`). Bypassed on atomic sub-routine tool steps.
* **System Instructions**:
  > *"You are an expert evaluator assessing multi-agent workflow goal completion. Analyze the provided workflow objective, agent handoff chain, tool calls, and final output. Determine whether the multi-agent system successfully achieved its goal without unhandled exceptions or loop thrashing."*

### Judge 2: Tool-Call & Parameter Validity
* **ID**: `af4e360f-fea8-45f3-b230-e9578b9ea535`
* **Model**: `mistral-small-latest`
* **Output Type**: `CLASSIFICATION` (`["CORRECT_CALL", "INVALID_ARGUMENTS"]`)
* **Evaluation Scope**: Span Level. Bypassed when `len(tool_calls) == 0`.
* **System Instructions**:
  > *"You are an expert evaluator inspecting tool execution parameters. Analyze the tool names, input arguments JSON, and return results. Determine whether the arguments were valid, non-hallucinated, and grounded in the prerequisite context."*

### Judge 3: Instruction Adherence & Format Conformance
* **ID**: `d3829209-cb11-4683-ab38-e23ad10922d6`
* **Model**: `mistral-large-latest`
* **Output Type**: `REGRESSION` (`0.0` to `1.0`)
* **Evaluation Scope**: Workflow Execution Level.
* **System Instructions**:
  > *"You are an expert evaluator scoring prompt instruction adherence and schema conformance. Analyze the final output against formatting rules and negative constraints. Output a score from 0.0 (total failure) to 1.0 (perfect adherence)."*

### Judge 4: Answer Completeness & Response Quality
* **ID**: `7e958038-290c-4f78-8aab-8e2db396290f`
* **Model**: `mistral-large-latest`
* **Output Type**: `REGRESSION` (`0.0` to `1.0`)
* **Evaluation Scope**: Workflow Execution Level.
* **System Instructions**:
  > *"You are an expert evaluator scoring output completeness and information quality. Assess whether all requested fields and entity extraction requirements were thoroughly resolved."*

### Judge 5: Correctness
* **ID**: `4a125497-6ea7-47a6-b0d1-8b52f0af5685`
* **Model**: `mistral-small-latest`
* **Output Type**: `CLASSIFICATION` (`["good", "okay", "poor"]`)
* **Evaluation Scope**: Workflow Execution Level.
* **System Instructions**:
  > *"You are an expert evaluator scoring logical correctness and factual consistency. Output 'good' for sound reasoning, 'okay' for minor flaws, or 'poor' for logical contradictions."*

---

## 3. Prerequisite Context Structure Sent to Judges

When `evaluate_conversation()` is called, the backend formats the 4 prerequisites into a 3-role conversation payload:

```json
[
  {
    "role": "system",
    "content": "Trace Telemetry Prerequisite Data:\nWorkflow Name: document_processing_workflow\nDeclared Goal: Process, classify, extract entities, and validate document claim.\nExecution ID: 7f565915-b8e4-4624-8d02-3e796bef17b3\nTotal Spans: 7"
  },
  {
    "role": "user",
    "content": "Agent Handoff Chain:\n[\n  { \"span_id\": \"...\", \"step_name\": \"intake_activity\", \"status\": \"ok\", \"duration_ms\": 188 },\n  { \"span_id\": \"...\", \"step_name\": \"classifier_activity\", \"status\": \"ok\", \"result_summary\": \"{...}\" },\n  { \"span_id\": \"...\", \"step_name\": \"extractor_activity\", \"status\": \"ok\", \"result_summary\": \"{...}\" },\n  { \"span_id\": \"...\", \"step_name\": \"reviewer_activity\", \"status\": \"ok\", \"result_summary\": \"{...}\" }\n]\n\nTool Calls:\n[\n  { \"span_id\": \"...\", \"tool_name\": \"crop_kyc_images\", \"arguments\": \"{...}\", \"result\": \"{...}\" },\n  { \"span_id\": \"...\", \"tool_name\": \"extract_with_ocr\", \"arguments\": \"{...}\", \"result\": \"{...}\" }\n]"
  },
  {
    "role": "assistant",
    "content": "Final Output: {\"approved\": null, \"auto_approved\": false, \"needs_review\": true, \"summary\": \"PAN number format warning...\"}\nFailure Details: []"
  }
]
```

---

## 4. Actionable Remediation Cards Output Contract

When an anomaly is flagged, `generate_remediation_card()` produces a structured JSON Remediation Card:

```json
{
  "anomaly_detected": true,
  "trace_id": "7f565915-b8e4-4624-8d02-3e796bef17b3",
  "failing_component": "reviewer_activity",
  "failing_span_id": "726f5c738d4a6b36",
  "anomaly_category": "GOAL_FAILED",
  "diagnosis": {
    "summary": "Execution unit 7f565915-b8e4-4624-8d02-3e796bef17b3 failed or exhibited quality degradation (Trigger: GOAL_FAILED).",
    "root_cause": "Evaluation trigger: GOAL_FAILED.",
    "actionable_suggestion": "Verify input parameter schemas, tool definitions, and worker execution logs."
  }
}
```

### Component Resolution Chain
If an LLM output parse falls back, component names are resolved via:
`failing_span` → `step_name` → `tool:tool_name` → `root_span_name` → `"workflow_root"`

---

## 5. Codebase File Locations

* **Backend Engine**: [trace_eval_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/trace_eval_service.py)
* **Test Runner**: [test_batch_remediation_engine.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/scratch/test_batch_remediation_engine.py)
* **Architecture Evolution Guide**: [EVOLUTION_OF_JUDGES_AND_EXECUTION_ID_DESIGN.md](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/knowledge/judgesDesign/EVOLUTION_OF_JUDGES_AND_EXECUTION_ID_DESIGN.md)
