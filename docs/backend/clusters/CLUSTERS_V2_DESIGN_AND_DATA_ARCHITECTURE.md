# Clusters V2 — Design, Data Architecture & Visualization Guide

> **Branch:** `himanshu-v2`  
> **Last Updated:** September 27, 2026  
> **Status:** Core pipeline operational. UI in active redesign.

---

## 1. What Is the Clusters Page?

The Clusters page is the **anomaly intelligence layer** of the Mistral Observability platform. Its job is to take raw OpenTelemetry spans from production LLM workloads, identify which traces are broken (and *why*), group them into semantically coherent failure clusters, and present the results visually so an engineer can understand systemic patterns at a glance — then drill into individual traces to trigger Auto-Fix remediation.

**In plain terms:** It answers three questions.

1. **What went wrong?** — Which traces are anomalous, and what type of failure occurred?
2. **Is this a pattern?** — Are multiple traces failing for the same underlying reason?
3. **Where should I look first?** — Which clusters are the biggest and most impactful?

---

## 2. Pipeline Architecture (Backend)

The entire pipeline runs as a background worker (`cluster_worker.py`) triggered on first page load or on manual refresh. It progresses through six stages, reported to the frontend via a stepper UI.

```
Fetch Spans → Trace Rollup → Vector Embed → Triage (Rules + AE) → LLM Facet → Cosine Cluster
```

### Stage 1: Span Fetch

- **Source:** All recorded OpenTelemetry spans from Mistral API calls stored in the backend database.
- **What it does:** Pulls raw span data (operation name, model, tool called, duration, token counts, error messages, HTTP status codes, finish reasons, etc.).

### Stage 2: Trace Rollup

- **What it does:** Groups flat spans by `trace_id` into consolidated **Trace** objects.
- **Key decisions:**
  - A single trace = all spans sharing the same `trace_id`, sorted chronologically.
  - Aggregates: total duration (sum of span durations), distinct models, operations, tools called, error messages, exception types, HTTP errors, finish reasons.
  - Produces a `trace_text` — a compact concatenation of each span's key fields — used as input for embedding.
- **Why rollup instead of span-level?** A trace is the unit of work in an LLM pipeline (e.g., "user asked a question → model was called → tool was invoked → response was generated"). Analyzing at the trace level captures the *full execution context*, not just isolated span failures.

### Stage 3: Vector Embedding

- **Model:** `mistral-embed` (1024-dim vectors).
- **Input:** The `trace_text` for each trace.
- **What it produces:** A dense vector representation of what each trace "did" — its operations, errors, tools, durations, etc.
- **Usage downstream:** These embeddings feed the autoencoder (triage) and are also used to compute the mean embedding (centroid of normal behavior).

### Stage 4: Two-Phase Triage

This is the anomaly detection stage. It has two phases for **high recall** (catching as many anomalies as possible).

#### Phase 1 — Deterministic Hard Rules

Every trace is checked against six rules:

| Rule Tag | Condition |
|---|---|
| `explicit_error` | Any span has `status = error` |
| `exception` | Trace contains exception types |
| `api_error` | Trace contains error messages (no explicit error status) |
| `http_error` | Any span returned HTTP >= 400 |
| `truncated_output` | `finish_reason = "length"` (model ran out of tokens) |
| `empty_response` | Generative span produced 0 output tokens |
| `high_latency` | Trace duration exceeds the P95 threshold |

If any rule fires, the trace is immediately flagged `is_error = True` and `flagged_by = "rules"`.

#### Phase 2 — Semi-Supervised PyTorch Autoencoder

Traces that pass Phase 1 (i.e., look "clean" to the rules) are run through a PyTorch autoencoder trained **only on clean traces**.

- **Architecture:** `10 -> 32 -> 64 -> 8 -> 64 -> 32 -> 10` (encoder-decoder with MSE loss).
- **Feature vector (10 dims):** duration, span count, input tokens, output tokens, output ratio, has-generative flag, has-tool flag, tool density, model density, cosine distance from mean embedding.
- **Training:** 200 epochs on clean traces.
- **Threshold:** P75 reconstruction error — any clean trace with reconstruction error above this percentile is reclassified as anomalous (`flagged_by = "autoencoder"`).
- **Rationale:** The P75 threshold is intentionally aggressive for high recall. If a trace looks normal by rules but the AE can't reconstruct its behavior well, it's probably an unusual pattern worth investigating.

**After triage, every trace has:**
- `is_error: boolean` — Was this trace flagged as anomalous?
- `flagged_by: "rules" | "autoencoder" | null` — What caught it?
- `rule_tags: string[]` — Which specific rules fired?
- `ae_recon_error: float | null` — Autoencoder reconstruction error (for clean traces that were evaluated).

### Stage 5: LLM Facet Extraction

For every error trace, we extract a structured failure diagnosis.

- **Model:** `mistral-large-latest` (temperature 0, strict JSON output).
- **Prompt:** Contains the trace summary (spans, duration, operations, models, tools, errors, exceptions, HTTP codes, finish reasons, token counts).
- **Output schema:**
  ```json
  {
    "issue_type": "3-5 word failure category",
    "root_cause": "One sentence root cause",
    "affected_component": "model | tool | retrieval | api | unknown",
    "summary": "One concise sentence combining issue_type and root_cause"
  }
  ```
- **Fallback:** If the LLM call fails, a heuristic classifier (`_heuristic_facet`) maps rule tags to issue types deterministically.
- **After facet extraction:** The facet `summary` is embedded again with `mistral-embed` to produce a **facet embedding** — this is what gets clustered.

### Stage 6: Agglomerative Cosine Clustering

- **Algorithm:** `sklearn.cluster.AgglomerativeClustering` with `metric="cosine"`, `linkage="average"`.
- **Distance threshold:** `0.20` (cosine distance < 0.20 means cosine similarity > 0.80).
- **Input:** L2-normalized facet embeddings of error traces only.
- **Output logic:**
  - **Singletons** (clusters of size 1) -> routed to the **Unique Errors** catalog.
  - **Multi-trace clusters** (size >= 2) -> labeled by `mistral-large-latest` with a cluster name + description, assigned a `cluster_id`.

---

## 3. API Endpoints

All endpoints are under `/api/clusters/`.

| Endpoint | Method | Returns | Purpose |
|---|---|---|---|
| `/status` | GET | `ClusterStatusResponse` | Pipeline state (idle/running/done), auto-triggers if idle |
| `/refresh` | POST | `RefreshResponse` | Force re-run of the entire pipeline |
| *(root)* | GET | `List[ClusterSummary]` | All multi-trace error clusters |
| `/{cluster_id}` | GET | `ClusterDetail` | Single cluster with member trace IDs |
| `/{cluster_id}/traces` | GET | `List[TraceSummary]` | Traces belonging to a specific cluster |
| `/unique-errors` | GET | `List[UniqueError]` | Singleton anomalies that didn't cluster |
| `/traces` | GET | `List[TraceSummary]` | All traces (paginated, `?error_only=true`) |
| `/traces/{trace_id}` | GET | `TraceDetail` | Full trace detail (spans, errors, facet) |
| `/stats` | GET | `ClusterStatsResponse` | Global KPIs and distributions |
| `/points` | GET | `ClusterPointsResponse` | PCA-projected 2D/3D coordinates for scatter plot |
| `/graph` | GET | `ClusterGraphResponse` | Topological node-edge network for force graph |

### Key Data Shapes

**`ClusterStatsResponse`** — Powers the KPI strip and charts:
```
total_traces, error_traces, healthy_traces, error_rate_pct,
caught_by_rules, caught_by_autoencoder, error_clusters, unique_errors,
rule_tag_breakdown: { "explicit_error": 12, "truncated_output": 5, ... },
model_distribution: { "mistral-large-latest": 40, ... },
operation_distribution: { "chat": 30, "completion": 10, ... }
```

**`ClusterPointsResponse.points[]`** — Powers the Spatial Scatter Plot:
```
trace_id, cluster_id, cluster_label,
x, y, z,  // PCA-projected coordinates scaled to [-100, 100]
duration_ms, input_tokens, output_tokens, span_count,
is_error, flagged_by, rule_tags, ae_recon_error,
component, issue_type, start_time
```

**`ClusterGraphResponse`** — Powers the Topological Force Graph:
```
nodes[]: { id, label, type ("cluster"|"trace"|"component"), cluster_id, component, size, is_error, details }
links[]: { source, target, type ("membership"|"dependency"|"similarity"), weight }
```

---

## 4. Visualization Components (Frontend)

### 4.1 KPI Stats Strip

A horizontal grid of 5 stat cards at the top of the page.

| Metric | Source Field | Accent Color |
|---|---|---|
| Total Traces | `stats.total_traces` | `var(--foreground)` (white) |
| Anomalous Traces | `stats.error_traces` | `#e05252` (muted rose) |
| Semantic Clusters | `clusters.length` | `var(--foreground)` |
| Unique Errors | `uniqueErrors.length` | `var(--foreground)` |
| Triage Engine | `stats.caught_by_rules + caught_by_autoencoder` | `var(--foreground)` |

**Design:** Uniform `var(--panel)` background. 1px `var(--border)` separators (achieved by gap-px on a `var(--border)` background wrapper). 22px bold monospace values. Only "Anomalous Traces" breaks from white with rose accent.

### 4.2 Anomaly Temporal Density Strip

A 40-window heatmap strip showing error trace density across time. Each bar's height = proportional error count in that time window. Colors: `zinc-800/40` (empty) -> `amber-500/70` (low) -> `red-500/80` (hot). Scales vertically on hover.

**Source:** Built client-side from `traces[]` timestamps, bucketed into 40 equal-width windows.

### 4.3 Cluster Charts (Visual Analytics Bento)

Two visual analytics panels rendered by `ClusterCharts.tsx`:

| Panel | Type | What It Shows |
|---|---|---|
| **Sunburst Failure Distribution** | Native D3 Sunburst Chart | Hierarchical radial partition chart computed via `d3-hierarchy` partition layout and `d3-shape` arc generators. Inner Ring displays Infrastructure Layer (`Model Layer`, `Tool Execution`, `API / Schema`); Outer Ring displays concrete Semantic Failure Clusters mathematically anchored within their parent domain arc boundaries. Features reactive hover highlighting, floating tooltip hierarchy, and center interactive cutout hub. |
| **Infra Layer & Detection** | Progress tracks + Interactive Cards | Breakdown across affected infrastructure layers plus two interactive cards: **Deterministic Hard Rules** (5 active heuristics & counts) and **Anomalies Detected by ML Algorithm** (PyTorch autoencoder architecture & specs). |

**Color palette (harmonized parent/child):**
- Model Layer: `#c2855a` (inner) & shades `["#e59b66", "#c2855a", "#d98244", "#f2b582"]` (outer)
- Tool Execution: `#8b74c2` (inner) & shades `["#a58de0", "#8b74c2", "#755cae", "#bfa9f5"]` (outer)
- API / Schema: `#c25a5a` (inner) & shades `["#df7171", "#c25a5a", "#a94242", "#f08d8d"]` (outer)
- Singletons: `#64748b` (slate gray)

### 4.4 Topological Force Graph (Part 1)

A canvas-based D3 force-directed graph rendered by `TopologicalForceGraph.tsx`.

**Node types:**

| Type | Shape | Size Logic | Color |
|---|---|---|---|
| `component` | Diamond | Fixed 18px | Per-component (`model` = copper, `tool` = violet, `api` = crimson) |
| `cluster` | Circle | 14 + (size x 1.2), clamped 16-36px | Per-cluster-id from muted palette |
| `trace` | Circle | 8px (healthy) or 10px (error) | Cluster-inherited color |

**Link types:**
- `membership` — traces -> their cluster hub
- `dependency` — cluster hubs -> component anchors

**Interaction:**
- Hover: Glow ring + tooltip card (trace ID, duration, span count, facet summary; or cluster description + anomalous trace count).
- Click trace: Opens Auto-Fix trace inspection drawer.
- Click cluster: Filters to that cluster's traces.
- Drag: Repositions nodes with smooth simulation wake-up.
- Scroll: Zoom in/out. Right-drag: Pan.
- Filter controls: Component filter, health filter, link visibility toggle.

**Anti-jitter design:** Simulation starts at low alpha (0.1), decays to 0. Hover does NOT restart or re-heat the simulation. Only drag and filter changes wake it.

### 4.5 Spatial Scatter Plot (Part 2)

An SVG-based 2D/3D scatter plot rendered by `SpatialScatterPlot.tsx`.

**Two coordinate modes:**

| Mode | X-Axis | Y-Axis | Z-Axis (3D only) |
|---|---|---|---|
| `telemetry` | Duration (ms) | Output Tokens | Span Count |
| `pca` | PC1 (latency/throughput variance) | PC2 (crash/exception variance) | PC3 (3D only) |

**PCA computation (backend):** Feature vector per trace = `[log(duration), log(input_tokens), log(output_tokens), span_count, is_error, ae_recon_error x 100]`. Standardized, PCA'd to 3 components, scaled to [-100, 100].

**Point appearance:** Color by cluster ID (same muted palette). Error traces = 7px radius, healthy = 5px. Hover: glow ring + inspector card showing trace ID, issue type, duration, tokens, spans, layer.

**Category filter:** Click legend items to isolate a cluster category. Click again to deselect.

### 4.6 Graph Legend Panel

A structured panel below the graph area with three columns:
1. **Node Types** — Shape, size, color, label, and sub-description for each node category (switches content based on active graph view).
2. **Node Size** — What size encodes for cluster vs. trace nodes.
3. **Axes / Physics** — What the spatial dimensions or force physics represent (switches based on Force vs. Scatter mode).

---

## 5. Data Flow Diagram

```mermaid
flowchart TD
    A["OpenTelemetry Spans<br>from Mistral API"] --> B["Span Normalization"]
    B --> C["Trace Rollup<br>group by trace_id"]
    C --> D["mistral-embed<br>1024-dim vectors"]
    D --> E1["Hard Rules<br>6 deterministic checks"]
    D --> E2["PyTorch Autoencoder<br>P75 threshold"]
    E1 --> F{"is_error?"}
    E2 --> F
    F -->|Yes| G["mistral-large-latest<br>Facet Extraction"]
    F -->|No| H["Healthy Traces"]
    G --> I["mistral-embed<br>Facet Embeddings"]
    I --> J["Agglomerative Clustering<br>cosine distance < 0.20"]
    J -->|"size >= 2"| K["Multi-Trace Clusters<br>LLM-labeled"]
    J -->|"size = 1"| L["Unique Errors<br>Singleton Catalog"]

    K --> M["/api/clusters"]
    L --> N["/api/clusters/unique-errors"]
    H --> O["/api/clusters/traces"]
    
    subgraph Frontend_Visualizations
        P["KPI Strip"] --- Q["Cluster Charts"]
        Q --- R["Topological Force Graph"]
        R --- S["Spatial Scatter Plot"]
    end

    M --> P
    N --> P
    O --> P
```

---

## 6. Open Questions and Design Decisions

### Q1: Trace rollup vs. the v1 span-level approach — which is more robust?

**Answer:** Trace-level rollup (v2) is the correct approach.

- **v1** clustered individual spans, which fragmented multi-span failures into disconnected data points. A trace with 5 spans that all failed for the same root cause would appear as 5 separate anomalies.
- **v2** rolls up all spans sharing a `trace_id` first, then analyzes the *complete execution context* as one unit. This captures cascading failures, tool-to-model error propagation, and multi-hop patterns.
- The trade-off is that very long traces (20+ spans) produce verbose `trace_text` for embedding, but `mistral-embed` handles this well with its 8K token context.

### Q2: Why agglomerative clustering with cosine distance instead of HDBSCAN?

- Agglomerative with a fixed distance threshold (`0.20`) is deterministic, reproducible, and doesn't require tuning `min_cluster_size` or `min_samples`.
- Cosine distance on L2-normalized embeddings naturally captures semantic similarity regardless of embedding magnitude.
- HDBSCAN was used in v1 but produced unstable results across runs due to its density-based heuristics. Agglomerative produces identical clusters for the same input every time.

### Q3: Why P75 for the autoencoder threshold instead of P90 or P95?

P75 is an intentionally **high-recall** threshold — it errs on the side of flagging more traces as anomalous. The reasoning:

- False positives are cheap (the engineer glances at them and moves on).
- False negatives are expensive (a real anomaly goes undetected).
- The subsequent LLM facet extraction provides a natural second filter — if the LLM can't find a real issue, the facet summary will be generic and the trace will land in the "Unique Errors" catalog rather than polluting clusters.

### Q4: What happens if the Mistral API key is missing?

- Embedding falls back to zero vectors (1024-dim).
- Facet extraction falls back to heuristic classification.
- Clustering still runs on zero vectors (all traces collapse into one cluster).
- The page will render but with degraded intelligence.

### Q5: How does the page handle no data / empty state?

- If `traces.length === 0`, the KPI strip shows zeros, charts show empty state messages, and the Visual Graph tab shows an empty canvas.
- If `clusters.length === 0`, a dashed-border empty state panel says "No multi-trace error clusters discovered. All anomalies may be unique singletons or the system is operating cleanly."

---

## 7. Color System and Design Constraints

All visual components follow these rules:

| Rule | Enforcement |
|---|---|
| No neon colors | All cluster accents are muted/desaturated HSL values |
| CSS custom properties for shells | `var(--panel)`, `var(--panel-elevated)`, `var(--border)`, `var(--foreground)`, `var(--muted-foreground)` |
| Max 12px border radius | Cards use `rounded-xl` (12px) |
| No heavy shadows | Only `shadow-md` on cluster cards, `shadow-2xl` on floating tooltips |
| 1px solid borders | `border: 1px solid var(--border)` everywhere |
| Monospace for data | Font-mono for IDs, metrics, KPI values |
| Dark theme | Background: `var(--panel)`, text: `var(--foreground)` |

**Cluster Accent Palette (shared across all visualizations):**

| Index | Hex | Name | Usage |
|---|---|---|---|
| 0 | `#c2855a` | Warm copper | First cluster (often Output Truncation) |
| 1 | `#8b74c2` | Slate violet | Second cluster (often Tool Error) |
| 2 | `#c25a5a` | Muted crimson | Third cluster (often Missing Field) |
| 3 | `#5a8bc2` | Steel blue | Fourth cluster |
| 4 | `#5ac2a8` | Muted sage | Fifth cluster |
| unique | `#64748b` | Slate gray | Singleton outliers |
| healthy | `#4e9b7a` | Desaturated green | Clean baseline traces |

---

## 8. File Map

### Backend

| File | Purpose |
|---|---|
| `backend/app/services/clustering/cluster_worker.py` | The pipeline orchestrator: rollup, embed, triage, facet, cluster |
| `backend/app/services/clustering/cluster_service.py` | State management, query helpers, graph/points builders |
| `backend/app/api/v1/routes/clusters.py` | REST API endpoints |
| `backend/app/schemas/clusters.py` | Pydantic response models |
| `backend/data/cluster_cache.json` | Persistent disk cache for pipeline results |

### Frontend

| File | Purpose |
|---|---|
| `frontend/src/routes/clusters.tsx` | Main page component: KPI strip, tabs, data fetching, state management |
| `frontend/src/components/clusters/ClusterCharts.tsx` | Donut chart, ranked bar chart, triage breakdown |
| `frontend/src/components/clusters/TopologicalForceGraph.tsx` | Canvas D3 force-directed graph |
| `frontend/src/components/clusters/SpatialScatterPlot.tsx` | SVG 2D/3D PCA scatter visualization |

---

## 9. What Was Removed from V1 (and Why)

| V1 Feature | Removed? | Reason |
|---|---|---|
| Macro/Micro cluster hierarchy | **Replaced** | V2 uses flat agglomerative clusters. The macro/micro split added complexity without improving failure understanding. |
| Span-level clustering | **Replaced** | V2 clusters at trace-level. More accurate for LLM pipeline failures. |
| HDBSCAN + UMAP | **Replaced** | Agglomerative cosine clustering is deterministic and more interpretable. |
| Separate "Clusters" subfolder repo | **Absorbed** | All v2 logic lives in the main `observability-auto-fix` codebase. The external `Observability_Clusters` repo v1 is deprecated. |
| Neon color palette | **Replaced** | Muted desaturated tones per minimalist-ui design skill. |
| Per-card colored backgrounds on KPI strip | **Replaced** | Uniform `var(--panel)` with 1px separators. Only anomalous count gets a rose accent. |

---

## 10. Future Roadmap

### Near-Term
- **Cluster-to-AutoFix integration:** Clicking a cluster should pre-populate a batch Auto-Fix proposal for all member traces.
- **Temporal trending:** Track cluster sizes over time to detect growing failure patterns.
- **Cluster diff:** Compare two pipeline runs to see new vs. resolved clusters.

### Medium-Term
- **Live streaming mode:** WebSocket-based incremental updates as new traces arrive.
- **Cross-cluster similarity links:** Show `similarity` edges between cluster hubs when their centroids are close (cosine distance < 0.30).
- **Export:** Download cluster reports as PDF or CSV.

### Long-Term
- **Multi-model comparison:** Side-by-side cluster analysis across different Mistral models.
- **Anomaly root-cause chains:** Link cascading failures across multiple traces into causal chains.
- **Judge integration:** Use evaluation judges from the Eval pipeline to validate whether Auto-Fix remediations actually resolved the cluster's root cause.
