# Mistral Observability: Clusters Subsystem Architecture & Roadmap

This document serves as the authoritative architectural specification and implementation guide for the **Anomaly Clustering Subsystem** within Mistral Observability. It details the system goals, prerequisites, data lineage, technological stack, current implementation, and upcoming milestones—including graph visualization and the end-to-end bridge to the automated multi-agent code remediation pipeline.

---

## 1. Executive Summary & Problem Statement

### The Problem
Modern distributed multi-agent systems and LLM pipelines produce high volumes of telemetry data (traces and spans). When anomalies occur (API rate limits, schema validation failures, token blowups, high latency, tool execution exceptions), diagnosing them on a span-by-span basis creates cognitive overload. 

Engineers face two major bottlenecks:
1. **Siloed Diagnostics**: An error in a downstream tool or model invocation often repeats hundreds of times across different traces without being recognized as a single systematic defect.
2. **Disconnected Remediation**: Even when a pattern is spotted, translating an observability finding into a verified code patch requires manual context-switching across logs, source code, test writing, and git commits.

### The Solution
The **Clusters Subsystem** introduces a two-level hierarchical unsupervised machine learning pipeline:
1. **Macro Clustering**: Groups spans into high-level semantic failure categories (e.g. *Silent Workflow Structural Timeouts*, *Premature Response Truncation*) using `mistral-embed`, UMAP dimensionality reduction, and HDBSCAN.
2. **Micro Clustering**: Sub-divides each macro cluster into fine-grained mechanical variations.
3. **Automated LLM Labelling**: Uses `mistral-large-latest` to synthesize human-readable semantic titles and one-sentence diagnoses for each cluster.
4. **Span-Level Trace Exploration**: Enables developers to drill down into individual spans, inspect the complete trace execution waterfall, and seamlessly hand off the failure into the **Auto-Fix Studio** for autonomous code remediation and automated verification.

---

## 2. Structured Intent & Core System Goals

| Goal | Description | Verification / Success Metric |
| :--- | :--- | :--- |
| **G1: Anomaly Triage at Scale** | Filter normal/healthy spans and pinpoint statistically anomalous and rule-violating spans across the fleet. | LOF (Local Outlier Factor) + deterministic triage rules; up to 200 spans or last 30 days. |
| **G2: Two-Level Hierarchical Clustering** | Group problematic spans into coarse macro clusters and granular micro subclusters. | UMAP (10D macro, 5D micro) + HDBSCAN density clustering with noise handling (`cid = -1`). |
| **G3: Zero-Contention Execution** | Run heavy ML and LLM embedding jobs without freezing the FastAPI event loop or locking PySpark resources. | Dedicated OS child process via `ProcessPoolExecutor`, isolated from parent memory and GIL. |
| **G4: In-Memory State & Caching** | Allow reactive UI polling while caching completed clustering results. | Thread-safe `ClusterPipelineState` singleton with 10-minute TTL (`600s`). |
| **G5: End-to-End Remediation Bridge** | Enable a single click on any cluster span to initiate autonomous code repair. | Handoff to Auto-Fix Studio: Cloud Remediation Agent (verbal directive) &rarr; Cloud Codestral Agent (3 input test cases) &rarr; Vibe CLI Patcher (workspace code fix) &rarr; Vibe CLI Verifier (test execution) &rarr; Direct commit to `dev`. |

---

## 3. Technology Stack & Prerequisites

### 3.1 Technological Stack

```mermaid
graph TD
    subgraph Frontend ["Frontend (TanStack Start / React)"]
        UI["/clusters Route (clusters.tsx)"]
        CLIENT["Typed HTTP Client (apiFetch)"]
        DRAWER["Trace Waterfall Tree Drawer"]
        CHART_FUTURE["Future: Recharts 2D Scatter Map"]
    end

    subgraph BackendGateway ["Backend API Gateway (FastAPI / Uvicorn)"]
        ROUTER["/api/clusters Router (clusters.py)"]
        SERVICE["ClusterService Orchestrator (cluster_service.py)"]
        STATE["ClusterPipelineState Singleton"]
    end

    subgraph SubprocessWorker ["Isolated Worker Process (ProcessPoolExecutor)"]
        WORKER["Subprocess Worker (cluster_worker.py)"]
        EMBED["mistral-embed API Client"]
        TRIAGE["LOF + Deterministic Rules"]
        UMAP["UMAP (umap-learn)"]
        HDBSCAN["HDBSCAN (hdbscan)"]
        LLM["mistral-large-latest Cluster Labeller"]
    end

    subgraph DataSources ["Telemetry & Data Layer"]
        MISTRAL_API["Mistral Cloud Observability API"]
        SPARK["PySpark Batch Aggregate Tables"]
    end

    UI --> CLIENT
    CLIENT --> ROUTER
    ROUTER --> SERVICE
    SERVICE --> STATE
    SERVICE -->|Spawn Subprocess| WORKER
    SERVICE -->|Fetch Spans| MISTRAL_API
    WORKER --> EMBED
    WORKER --> TRIAGE
    WORKER --> UMAP
    WORKER --> HDBSCAN
    WORKER --> LLM
    WORKER -.->|multiprocessing.Queue| SERVICE
```

* **Core Runtime**: Python 3.11+ (Backend), Node.js v20+ / TypeScript (Frontend).
* **Machine Learning & Dimensionality Reduction**:
  * `umap-learn >= 0.5.12`: Non-linear dimensionality reduction preserving global and local manifold structure.
  * `hdbscan >= 0.8.44`: Hierarchical density-based spatial clustering for arbitrary shape clusters with outlier rejection.
  * `scikit-learn >= 1.7.2`: `LocalOutlierFactor` (LOF) anomaly detection.
  * `numpy >= 2.0.0`: High-performance vector transformations.
* **LLM & Embeddings**:
  * `mistralai.client.Mistral`: SDK client for `mistral-embed` (1024-dim dense vectors) and `mistral-large-latest` (cluster semantic labelling).
* **Web Frameworks**:
  * **Backend**: FastAPI with Uvicorn, Pydantic v2 data models.
  * **Frontend**: TanStack Start (SSR), TanStack Router, TanStack Query, Tailwind CSS, Lucide Icons.

### 3.2 Prerequisites & Dependencies

1. **Environment Variables**:
   * `MISTRAL_API_KEY`: Required for span fetching, `mistral-embed` vector generation, and `mistral-large-latest` auto-labelling.
   * `MISTRAL_BASE_URL`: Optional custom or proxy endpoint.
   * `VITE_API_URL`: Points frontend client to backend (`http://localhost:8000`).
2. **Python Dependencies** (declared in `backend/pyproject.toml`):
   * `mistralai>=1.0.0`
   * `umap-learn>=0.5.12`
   * `hdbscan>=0.8.44`
   * `scikit-learn>=1.7.2`
   * `pyspark>=3.5.0`

---

## 4. Data Lineage & Sources of Data

The clustering pipeline processes spans through four progressive data tiers:

```
[Mistral Observability Cloud / PySpark Engine]
                     │
                     ▼
          1. Raw Telemetry Spans
                     │
                     ▼
       2. Normalized Internal Schema
                     │
                     ▼
   3. Dense Embeddings & Anomaly Triage
                     │
                     ▼
4. Macro/Micro Clusters & Semantic Diagnoses
```

1. **Raw Telemetry Ingestion**:
   * Sourced directly via `app.integrations.mistral.observability.fetch_spans_raw` and aggregated PySpark trace schemas (`app.integrations.spark.schema.py`).
   * Window: Up to 200 spans across the last 30 days (`CLUSTER_MAX_SPANS = 200`, `CLUSTER_DATE_WINDOW_DAYS = 30`).
2. **Span Normalization**:
   * Raw attributes mapped into canonical fields: `span_id`, `trace_id`, `operation_name`, `model`, `tool_called`, `duration_ms`, `status`, `error_message`, `exception_type`, `input_summary`, `output_summary`, `input_tokens`, `output_tokens`, `timestamp`.
3. **Embedding Vectorization**:
   * Structured text representation built from error messages, exception types, input/output summaries, operations, and models.
   * Batched into `mistral-embed` (batch size = 64) producing 1024-dimensional dense vectors.
4. **Deterministic & Statistical Triage**:
   * **Rule Engine**: Evaluates `api_error`, `tool_error`, `exception_error`, `truncated_output`, `high_latency` (P95 threshold), and `empty_response`.
   * **LOF Engine**: Runs unsupervised `LocalOutlierFactor` on UMAP-reduced embeddings to flag un-modeled statistical anomalies (`ml_anomaly`, `ml_confirmed`).

---

## 5. Current Implementation Architecture

### 5.1 Subprocess Worker Isolation (`cluster_worker.py`)
To prevent heavy vector crunching and UMAP JIT compilation from blocking the asynchronous FastAPI event loop or contending with PySpark JVM workers:
* The entire ML execution runs in an OS-level child process via `concurrent.futures.ProcessPoolExecutor(max_workers=1)`.
* **Zero Host Imports**: `cluster_worker.py` imports no modules from `app.*`. All inputs are plain Python dicts; all outputs are pure JSON-serializable dictionaries.
* **Inter-Process Stage Telemetry**: A `multiprocessing.Manager().Queue()` streams real-time stage transitions (`normalizing` &rarr; `embedding` &rarr; `triaging` &rarr; `clustering` &rarr; `labelling` &rarr; `done`) to the main process.

### 5.2 Service & In-Memory Caching (`cluster_service.py`)
* Singleton `ClusterPipelineState` maintains pipeline status:
  * `status`: `"idle" | "running" | "done" | "error"`
  * `stage`: Current progress indicator
  * `result`: Complete cluster hierarchy and span details
  * `completed_at`: Timestamp for cache invalidation (10-minute TTL)
* Exposed helper queries:
  * `get_macro_clusters()`: Sorted by cluster size descending, noise last.
  * `get_micro_clusters(macro_id)`: Subclusters inside a macro group.
  * `get_spans_for_macro(...)` & `get_spans_for_micro(...)`: Paginated span lists.

### 5.3 REST API Surface (`api/v1/routes/clusters.py`)
* `GET /api/clusters/status`: Returns pipeline status; automatically triggers background execution if `status == "idle"`.
* `POST /api/clusters/refresh`: Forces cache invalidation and kicks off an immediate re-run.
* `GET /api/clusters/macro`: Returns macro cluster cards with problem distributions.
* `GET /api/clusters/macro/{id}`: Returns details and micro subclusters.
* `GET /api/clusters/macro/{id}/spans`: Paginated span records.
* `GET /api/clusters/micro/{macro_id}/{micro_id}/spans`: Paginated sub-cluster spans.
* `GET /api/clusters/span/{span_id}`: Single span detail.

### 5.4 Frontend UX (`frontend/src/routes/clusters.tsx`)
* **Live Pipeline Spinner**: Displays elapsed timer and animated progress tracker across all 6 stages.
* **3-Panel Anomaly Explorer**:
  * **Left Panel**: Macro cluster cards with badge counts, problem-type distribution, and noise indicator.
  * **Detail Panel**: Micro cluster chips, summary KPI cards, and paginated span table.
  * **Trace Tree Waterfall Drawer**: Clicking any span slides in an interactive trace tree drawer (`GET /api/traces/{trace_id}`) detailing agent handoffs, tools, and execution duration.

---

## 6. Next Milestones & Technical Roadmap

```mermaid
timeline
    title Clusters Subsystem Roadmap
    section Milestone 1 (Completed)
        Core ML Pipeline : Normalization, mistral-embed, LOF, UMAP + HDBSCAN
        Subprocess Architecture : ProcessPoolExecutor, IPC queue, thread-safe cache
        Frontend Explorer : 3-panel UI, stage spinner, trace waterfall drawer
    section Milestone 2 (Next Up: Visualization)
        2D Coordinate Projection : UMAP n_components=2 normalized to [-100, 100]
        Interactive Scatter Plot : Recharts 2D cluster map with problem/cluster color modes
        Cluster Distribution Charts : Donut chart for volume share, horizontal bar chart
    section Milestone 3 (Auto-Fix Integration)
        Span-to-AutoFix Bridge : "Send to Auto-Fix" button in drawer and table
        Cloud Remediation Agent : Root-cause diagnosis & suggested fix as verbal directive
        Cloud Codestral Agent : AST codebase inspection & 3 synthetic input test cases
        Vibe CLI Patcher Agent : Autonomous workspace code remediation based on directive
        Vibe CLI Verifier Agent : Pre-flight AST check & test scenario validation
        GitOps Dev Commit : Automatic direct commit to dev branch
```

### Milestone 2: Graphical Cluster Visualizations (In Progress)
1. **2D UMAP Projection Endpoint**:
   * Compute 2D coordinate projections `(x, y)` normalized to `[-100, 100]` for every problematic span embedding using `umap.UMAP(n_components=2, metric="cosine")`.
   * Serve coordinates via `GET /api/clusters/points`.
2. **Interactive 2D Cluster Map**:
   * Port `ClusterScatterPlot.tsx` into `/clusters` using Recharts `<ScatterChart>`.
   * Support dual color modes: **By Problem Type** (color-coded by failure mode) and **By Cluster**.
   * Add cluster pill filters and interactive tooltips showing span metadata.
3. **Distribution Breakdown Charts**:
   * Port `ClusterCharts.tsx` (donut chart of cluster volume share, horizontal bar chart of span counts).

---

### Milestone 3: End-to-End Span-to-AutoFix Pipeline

The ultimate goal of anomaly clustering is closing the loop between **anomaly detection** and **autonomous code remediation**.

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer
    participant UI as Clusters Page (/clusters)
    participant Drawer as Trace Waterfall Drawer
    participant AutoFix as Auto-Fix Studio (/evaluations)
    participant CloudRemed as Cloud Remediation Agent
    participant CloudCode as Cloud Codestral Agent
    participant VibePatch as Vibe CLI Patcher Agent
    participant VibeVerify as Vibe CLI Verifier Agent
    participant GitOps as GitOps Service

    Dev->>UI: Select Macro / Micro Cluster
    UI->>Drawer: Open Span Detail Waterfall
    Dev->>Drawer: Click "Dispatch to Auto-Fix"
    Drawer->>AutoFix: Navigate with Span Context (trace_id, span_id, error, AST context)
    
    rect rgb(30, 40, 60)
        Note over AutoFix,CloudCode: Phase 1: Dual Cloud Mistral Agents
        AutoFix->>CloudRemed: BatchRemediationAgent (Analyze span failure)
        CloudRemed-->>AutoFix: Suggested Fix in Verbal Statement (remediation directive)
        AutoFix->>CloudCode: BatchCodestralAgent (Inspect local codebase AST tools)
        CloudCode-->>AutoFix: 3 Synthetic Input Test Cases (Pydantic test scenarios)
    end

    rect rgb(40, 50, 40)
        Note over AutoFix,VibeVerify: Phase 2: Dual Local Vibe CLI Workspace Agents
        AutoFix->>VibePatch: Invoke 1st Vibe CLI Agent with Verbal Directive
        VibePatch-->>AutoFix: Code Patched in Workspace Target File (py_compile AST check OK)
        AutoFix->>VibeVerify: Invoke 2nd Vibe CLI Agent with 3 Input Test Cases
        VibeVerify-->>AutoFix: Test Cases Verified (All scenarios pass on patched code)
    end

    rect rgb(50, 40, 30)
        Note over AutoFix,GitOps: Phase 3: Automated Branch Commit
        AutoFix->>GitOps: GitOpsService.commit_to_dev(verified_patch)
        GitOps-->>Dev: Patch committed directly to 'dev' branch with evidence audit trail
    end
```

#### Detailed Execution Steps for Milestone 3:
1. **Span Context Serialization**:
   * The trace drawer in `clusters.tsx` packages the span's error message, exception stack, operation type, model, tool name, duration, and parent trace into an `AutoFixPayload`.
2. **Auto-Fix Studio Ingestion**:
   * Routes the user to the Auto-Fix view (`/evaluations` or `/autofix`) pre-loaded with the span finding.
3. **Mistral Cloud Remediation Agent (`BatchRemediationAgent`)**:
   * Performs root-cause analysis on the anomaly.
   * Outputs a **suggested fix strictly as a verbal statement / plain-English remediation directive** (it does not modify code or write test files).
4. **Mistral Cloud Codestral Agent (`BatchCodestralAgent`)**:
   * Inspects the local repository files using codebase inspection tools (`get_local_codebase_context`, `search_local_codebase`, `read_codebase_file`).
   * Synthesizes **3 input test cases** (dynamic Pydantic test input scenarios) tailored to the failure pattern and schemas.
5. **Local Vibe CLI Code Patching Agent**:
   * Autonomous Mistral `vibe` CLI subprocess running in the user's workspace receives the verbal remediation directive and applies the actual code modification directly to the target file.
6. **Local Vibe CLI Test Verification Agent**:
   * A separate, dedicated Vibe CLI verification agent compiles the AST (`py_compile`) and runs the 3 Codestral-generated input test cases against the newly modified code.
7. **GitOps Direct Commit**:
   * Once the verification agent confirms all 3 test scenarios pass without regressions, `GitOpsService` commits the patch directly to the `dev` branch with a full observability audit log.
