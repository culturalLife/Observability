# Mistral AI Observability & Evaluation: API Analysis

This document provides a comprehensive, production-grade analysis of Mistral AI's native **Beta Observability & Evaluation APIs** (under the `/v1/observability` namespace) as well as its execution-level tracing integrations. 

---

## Executive Summary & Core Workflow

Mistral AI provides an enterprise-focused, natively integrated Observability and Evaluation suite. It establishes a closed-loop feedback system designed to continuously monitor, evaluate, and refine LLM application behaviors in production. 

```mermaid
graph TD
    Explorer[Explorer: Search & Filter Live Events] -->|Export Data / Find Anomalies| Datasets[Datasets: Curated Evaluation & Regression Sets]
    Explorer -->|Define Judge Criteria| Judges[Judges: Define LLM-based Evaluators]
    Judges -->|Run Batch Evaluation| Campaigns[Campaigns: Scale Evaluation on Live Traffic]
    Campaigns -->|Generate Structured Annotations| Explorer
    Datasets -->|Provide Ground Truth & Properties| Judges
```

### The Continuous Improvement Loop
1. **Explorer**: Capture and filter production logs (chat completions, tool calls, metadata).
2. **Judges**: Construct automated LLM-based evaluators using custom criteria.
3. **Campaigns**: Run batch evaluation jobs using configured Judges against filtered Explorer events.
4. **Datasets**: Export flagged anomalies or verified production flows into curated datasets, appending ground-truth properties for regression testing.

---

## 1. Chat Completion Events API (`/v1/observability/chat-completion-events`)

The Chat Completion Events API allows developers to inspect, filter, and analyze production-level inference payloads. It serves as the data foundation for downstream evaluation.

### Endpoints Overview

| Method | Path | Description |
| :--- | :--- | :--- |
| **POST** | `/v1/observability/chat-completion-events/search` | Queries and retrieves full event payloads based on filters. |
| **POST** | `/v1/observability/chat-completion-events/search-ids` | Retrieves event IDs matching filters for lightweight batch processing. |
| **GET** | `/v1/observability/chat-completion-events/{event_id}` | Fetches a single event's complete history, metadata, and execution details. |
| **GET** | `/v1/observability/chat-completion-events/{event_id}/similar-events` | Vector searches for conversations similar to the target event (useful for anomaly clusters). |
| **POST** | `/v1/observability/chat-completion-events/{event_id}/live-judging` | Evaluates a single live production event against a designated Judge. |

### Core Schema & Filtering Fields
The search query accepts parameters to filter production traffic by:
*   `event_id`: Unique identifier of the transaction.
*   `page_size` / `page`: Pagination controls.
*   `filters`: Metadata key-value matches, token ranges, models, execution status, and timestamp limits.

---

## 2. Judges API (`/v1/observability/judges`)

Judges are LLM-powered evaluation definitions. They automate subjective human-evaluation tasks (e.g., determining if a model's response is professional, safe, or hallucinated) by using structured scoring schemas.

### Endpoints Overview

| Method | Path | Description |
| :--- | :--- | :--- |
| **POST** | `/v1/observability/judges` | Creates a new Judge configuration. |
| **GET** | `/v1/observability/judges` | Lists all active and archived Judges. |
| **GET** | `/v1/observability/judges/{judge_id}` | Retrieves detailed metadata and instructions for a specific Judge. |
| **PATCH** | `/v1/observability/judges/{judge_id}` | Updates a Judge configuration (creating a new revision). |
| **DELETE** | `/v1/observability/judges/{judge_id}` | Archives or deletes a Judge. |
| **POST** | `/v1/observability/judges/{judge_id}/live-judging` | Evaluates a general completion payload against this Judge immediately. |

### Configuration Payload Schema

When creating a Judge via `POST /v1/observability/judges`, the payload requires selecting the base model and specifying the scoring type (Classification vs. Regression).

```json
{
  "name": "Hallucination-Detector-Judge",
  "description": "Evaluates response alignment against provided context.",
  "model_name": "mistral-large-latest",
  "instructions": "Compare the model answer with the ground-truth properties. Classify the answer based on adherence.",
  "tools": [],
  "output": {
    "type": "CLASSIFICATION",
    "options": [
      {
        "value": "NO_HALLUCINATION",
        "description": "The response is fully supported by the reference text."
      },
      {
        "value": "PARTIAL_HALLUCINATION",
        "description": "The response contains unsupported claims but is mostly correct."
      },
      {
        "value": "HALLUCINATED",
        "description": "The response makes claims completely contradicted by the context."
      }
    ]
  }
}
```

#### Output Schema Typologies
*   **Classification (`CLASSIFICATION`)**: Maps outputs to defined categories. Each option requires a `value` (categorical ID) and a `description` (prompting context for the LLM).
*   **Regression (`REGRESSION`)**: Maps outputs to a numerical scale. Requires configuring `min`, `max`, `min_description`, and `max_description`.

---

## 3. Campaigns API (`/v1/observability/campaigns`)

Campaigns orchestrate bulk evaluation jobs. Instead of calling the live-judging API event-by-event, a Campaign runs a designated Judge against a query-defined cohort of Explorer events.

### Endpoints Overview

| Method | Path | Description |
| :--- | :--- | :--- |
| **POST** | `/v1/observability/campaigns` | Instantiates and begins an evaluation campaign. |
| **GET** | `/v1/observability/campaigns` | Lists existing campaigns and their execution statistics. |
| **GET** | `/v1/observability/campaigns/{campaign_id}/status` | Checks progress, status (`RUNNING`, `COMPLETED`, `FAILED`), and metric summaries. |
| **DELETE** | `/v1/observability/campaigns/{campaign_id}` | Cancels or deletes a campaign. |

### Configuration Payload Schema

```json
{
  "name": "Weekly-Safety-Audit",
  "description": "Running safety check against all production events logged in the last 7 days.",
  "judge_id": "jdg_abcd1234",
  "max_nb_events": 1000,
  "filters": {
    "model": "mistral-medium-latest",
    "start_time": "2026-06-02T00:00:00Z"
  }
}
```

> [!TIP]
> **Validation Rule**: Before executing a large-scale Campaign, test your Judge instructions on a handful of single records using the `live-judging` endpoint to prevent costly run failures and correct prompt ambiguities.

---

## 4. Datasets & Records API (`/v1/observability/datasets`)

Datasets hold curated, editable logs of user-assistant interactions. They are typically used for regression testing, benchmarking prompt variations, and fine-tuning.

### Endpoints Overview

| Method | Path | Description |
| :--- | :--- | :--- |
| **POST** | `/v1/observability/datasets` | Creates an empty dataset. |
| **GET** | `/v1/observability/datasets` | Lists all datasets under the active workspace. |
| **GET** | `/v1/observability/datasets/{dataset_id}` | Fetches metadata and record counts for a dataset. |
| **PATCH** | `/v1/observability/datasets/{dataset_id}` | Modifies dataset metadata (name, description). |
| **DELETE** | `/v1/observability/datasets/{dataset_id}` | Deletes a dataset. |
| **POST** | `/v1/observability/datasets/{dataset_id}/records` | Appends new records/conversations to the dataset. |
| **POST** | `/v1/observability/dataset-records/bulk-delete` | Batch deletes records across a dataset. |
| **POST** | `/v1/observability/dataset-records/{record_id}/live-judging` | Runs a Judge on a specific dataset record. |

### Dataset Record Schema & Ground Truth Properties
Each record contains the raw transaction payload and an optional `properties` field. 

```json
{
  "dataset_record_id": "rec_9876",
  "payload": {
    "messages": [
      { "role": "user", "content": "Who founded Mistral AI?" },
      { "role": "assistant", "content": "Arthur Mensch, Guillaume Lample, and Timothée Lacroix." }
    ]
  },
  "properties": {
    "expected_output": "Arthur Mensch, Guillaume Lample, and Timothée Lacroix",
    "difficulty": "easy",
    "category": "factual-knowledge"
  },
  "source": "explorer_export"
}
```

> [!IMPORTANT]
> **Dynamic Templating**: When executing a Judge on a dataset record, the Judge can dynamically pull values from the record's properties. For example, the Judge instructions can reference `{{ properties.expected_output }}` or `{{ properties.difficulty }}` to make context-aware determinations.

---

## 5. Execution-Level Tracing & External Integrations

Mistral AI separates high-level evaluation metrics (Judges, Campaigns) from low-level execution traces (latencies, span trees). Tracing is supported natively via open-source standards and partner configurations.

### Native OpenTelemetry (OTel) Tracing
Mistral’s platform exposes execution traces in the standard **OpenTelemetry** format:
*   **Timing Diagnostics**: Measure individual token latencies, API execution time, and system overhead.
*   **Dependency Hierarchy**: Spans trace parent-child relationships, showing where time is spent (e.g., tool-call execution, DB queries, LLM latency).
*   **Standard Backend Exports**: Traces can be piped directly into analytics backends like **Jaeger**, **Grafana Tempo**, and **SigNoz**.

### Third-Party Observability Bridges
For teams utilizing unified observability panels, Mistral integrates with:

*   **Arize Phoenix**: Utilizes the `OpenInference` tracing format. Enables automatic tracing for `Client.chat` and `Agent.chat` calls, making it highly effective for RAG pipeline evaluation.
*   **Maxim AI**: A low-overhead integration providing tracing, prompt version control, and real-time dashboard analytics.
*   **Langtrace AI**: Auto-instruments Mistral SDKs via OpenTelemetry wrapper libraries.
*   **OpenLIT**: Focuses on cost monitoring, tracking token expenditures alongside latency performance indicators.
*   **Langfuse & LangSmith**: Provides request lifecycle logging, prompt tracking, and user feedback collection loops.

---

## Observability Features Matrix

| Feature | Scope | Native Tooling | External Tooling | Target Audience |
| :--- | :--- | :--- | :--- | :--- |
| **Payload Inspection** | Individual requests | Explorer | Langfuse, LangSmith | Developers, QA |
| **Quality Evaluation** | Automated grading | Judges | Phoenix (RAG Eval) | AI Product Managers |
| **Scale Verification** | Batch traffic grading | Campaigns | CI/CD test runners | DevOps, ML Engineers |
| **Regression Testing** | Datasets & evaluation sets | Datasets | Maxim AI, W&B | ML Engineers, Scientists |
| **System Performance** | Timings, latency, errors | OTel traces | Grafana, Datadog | Platform Engineers |

---

> [!WARNING]
> **Beta Availability**: The `/v1/observability` API endpoints are currently in **Beta** and primarily accessible to **Enterprise-tier** organizations on La Plateforme. Developers using SDKs must pin their library versions to avoid breaking changes, as request parameters under `beta.observability` are subject to change.
