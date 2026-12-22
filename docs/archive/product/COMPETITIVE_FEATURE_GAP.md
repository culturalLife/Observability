# Competitive feature comparison and gap backlog

Date: 2026-10-08 · Scope: `frontend-3` + `backend` on branch `himanshu-v2`

This file is the feature reference for later work. The UI critique lives in
[UI_UX_CRITIQUE.md](UI_UX_CRITIQUE.md).

## How to read this

- **Our column** was checked against the running app (`localhost:8080`) and the backend routes in `backend/app/api/v1/routes/`.
- **Competitor columns** come from each vendor's own docs and changelogs read on 2026-10-08 (links at the bottom), filled in where needed from general knowledge of the products. Vendor docs describe the product favourably and change often — re-check a cell before building a decision on it.
- Legend: ✅ has it · ◐ partial · — not present · ? not confirmed in what was read.

Platforms compared: **Mistral AI Studio** (the platform we sit on top of), **Langfuse**, **LangSmith**, **Arize** (Phoenix open source + AX), **Braintrust**, **Datadog LLM Observability**, **Helicone**.

## 1. What we have today

| Area | What exists | Where |
|---|---|---|
| Overview dashboard | Traces, latency p50/p95/p99, tokens, error rate, workflow stats, request volume by model, latency distribution, runs by project, token usage, recent traces | `/` |
| Projects | One project per workflow; health (Healthy / Failing / No runs), runs, error rate, latency, tokens; project detail lists runs | `/projects`, `/projects/:name` |
| Trace explorer | Table with status, model, latency, tokens in/out, spans; status + model filter; search; sort; drawer with span timeline, span attributes, and "Run judge suite" | `/traces` |
| Workflow execution detail | Agent hand-off graph, activity timeline, execution events, span inspector, workflow output, evaluate with judge (seen in source only — no executions existed in the workspace to view it with data) | `/workflows/:executionId` |
| Anomaly clustering | Rule-based + autoencoder detection, LLM-named clusters with root-cause text, unique errors, breakdown (sunburst, affected layer, detection channel), force graph / scatter map, pipeline view | `/clusters` |
| Token economics | 8 waste detectors (model tier, duplicate calls, runaway retries, context bloat, failed executions, context growth, tool amplification, cache collapse), waste by workflow, findings list, per-trace inspector | `/tokens` |
| Auto-Fix Studio | Scan N traces with judges + detectors, generate fix proposals, verify, apply, open PR against a GitOps target, session history | `/evaluations` |
| Judges | 8 LLM judges, multi-provider (Mistral, OpenAI, Anthropic, NVIDIA, Groq, Google, custom), create / delete / test | `/judges` |
| Datasets | CRUD, records, export | `/datasets` |
| Campaigns | Batch evaluation over sampled traffic — page and API exist, **not linked in the sidebar** | `/campaigns` |
| Live feed (beta) | Chat-completion events table with transcript view | `/live-feed` |
| Logs (beta) | Table + volume chart; backend returned no logs | `/logs` |
| Global | Time range, environment, model, search, auto-refresh toggle, light/dark theme | header |

## 2. Feature matrix

| # | Capability | Ours | Mistral Studio | Langfuse | LangSmith | Arize | Braintrust | Datadog | Helicone |
|---|---|---|---|---|---|---|---|---|---|
| **Tracing** | | | | | | | | | |
| 1 | Trace list with search and filters | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 2 | Trace detail: nested span **tree** | — (flat timeline only) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ◐ |
| 3 | Trace detail: timeline / waterfall | ✅ | ? | ✅ (toggle with tree) | ? | ✅ | ? | ✅ | ? |
| 4 | Prompt/response rendered as chat messages | — (raw JSON string) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 5 | Agent / hand-off graph | ✅ (workflow executions only) | ? | ✅ (beta) | ? | ? | ? | ? | ◐ (session tree) |
| 6 | Sessions / threads (multi-turn grouping) | — | ? | ✅ | ✅ | ✅ | ✅ | ? | ✅ |
| 7 | Per-user usage tracking | — | ? | ✅ | ? | ? | ? | ? | ✅ |
| 8 | Tags / custom metadata as filter dimensions | ◐ (environment, model) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 9 | Advanced query (field syntax, child-span queries) | — | ? | ◐ | ✅ | ✅ | ✅ (SQL/BTQL) | ✅ | ? |
| 10 | Saved views / shareable filter URLs | ◐ (trace id only) | ? | ✅ | ? | ? | ◐ | ✅ | ? |
| 11 | Custom table columns | — | ? | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 12 | Live tail | ◐ (beta) | ? | ? | ? | ✅ | ✅ | ✅ | ✅ |
| **Metrics** | | | | | | | | | |
| 13 | Out-of-the-box dashboard | ✅ | ? | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 14 | Cost in currency | — (tokens only, by design) | ? | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 15 | Custom dashboards / widgets | — | ? | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 16 | Alerts / monitors (Slack, webhook) | — | ? | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 17 | Period-over-period comparison | — | ? | ? | ? | ? | ? | ✅ | ? |
| **Evaluation** | | | | | | | | | |
| 18 | LLM-as-judge | ✅ (multi-provider) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 19 | User-defined code evaluators | ◐ (8 built-in detectors, not user-defined) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 20 | Online evaluation on production traffic | ◐ (manual scans; campaigns unlisted) | ✅ (campaigns) | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 21 | Scores shown as columns on trace list | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 22 | Human annotation / review queues | — | ? | ✅ | ✅ | ✅ | ✅ | ? | ? |
| 23 | End-user feedback capture | — | ? | ✅ | ✅ | ? | ✅ | ✅ | ? |
| 24 | Comments on traces / spans | — | ? | ✅ | ? | ? | ✅ | ? | ? |
| 25 | Datasets | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ? | ? |
| 26 | "Add to dataset" from trace explorer | — | ✅ | ✅ | ✅ | ✅ | ✅ | ? | ? |
| 27 | Experiments (run dataset, compare versions) | — | ✅ (SDK) | ✅ | ✅ | ✅ | ✅ | ? | ? |
| 28 | Prompt management + playground | — | ◐ (judge playground) | ✅ | ✅ | ✅ | ✅ | ? | ✅ |
| **Diagnosis** | | | | | | | | | |
| 29 | Automatic failure clustering | ✅ | ? | ? | ✅ (Insights / Engine) | ✅ (Signal) | ✅ (Topics) | ✅ (Patterns) | ? |
| 30 | Root cause + recommended fix per issue | ✅ | ? | ? | ✅ | ✅ | ? | ✅ (Insights) | ? |
| 31 | Token-waste detectors with quantified waste | ✅ | ? | ? | ? | ? | ? | ◐ (cost insights) | ? |
| 32 | **Generate code fix, verify, open PR** | ✅ | ? | ? | ? | ? | ? | ? | ? |
| 33 | In-app AI assistant over traces | — | ? | ✅ (cloud) | ✅ (Chat, ex-Polly) | ✅ (Alyx / PXI) | ✅ (Loop) | ? | ? |
| **Platform** | | | | | | | | | |
| 34 | PII / prompt-injection scanning, redaction | ◐ (safety judge) | ✅ (redaction) | ? | ? | ? | ? | ✅ | ◐ |
| 35 | Data export | ◐ (datasets) | ? | ✅ | ✅ | ✅ | ✅ (S3) | ✅ | ? |
| 36 | RBAC / SSO / audit log | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ? |
| 37 | CLI / MCP for coding agents | — | ? | ✅ | ? | ✅ | ? | ? | ? |
| 38 | Gateway (routing, caching, rate limits) | — | n/a | — | — | — | ◐ | — | ✅ |

## 3. Where we are ahead

1. **Closed loop to a pull request (row 32).** LangSmith Engine, Arize Signal and Datadog Insights stop at "root cause and recommended fix". None of the pages read describe generating the patch, verifying it and opening a PR. This is the product's clearest differentiator.
2. **Token-waste detection (row 31).** Named detectors with wasted-token totals per workflow. Competitors report cost; they do not attribute it to a cause in this way.
3. **Anomaly clustering without setup (row 29).** On par with the newest features of the largest competitors.

The implication for the UI: these three are buried two clicks deep while the Overview shows the same charts every competitor has.

## 4. Gap backlog

Priority reflects how much the gap blocks the core job (find a failing run → understand why → fix it), not how common the feature is.

### P0 — the debugging loop is incomplete without these

| Gap | Why it matters | Rows |
|---|---|---|
| Nested span tree, with tree/timeline toggle | Every platform shows parent-child structure; ours is a flat reversed list, so a 17-span agent loop is unreadable | 2, 3 |
| Chat-formatted input/output on LLM spans | Reading the prompt and response is the single most frequent action in trace debugging; ours shows an escaped JSON string | 4 |
| Error message on trace row and at top of trace detail | 13 of the first 15 traces in the list read "Error" with no reason shown anywhere in the row | 1 |
| Filters and time range in the URL | Links cannot be shared and a reload returns to an empty 24h view | 10 |
| Eval scores, cluster and waste findings shown on the trace | Our three differentiators are not reachable from a trace | 21, 29–31 |
| "Add to dataset" from a trace | Mistral's own loop is Explorer → Judge → Campaign → Dataset; ours has no path from a trace to a dataset | 26 |

### P1 — expected by anyone coming from another platform

| Gap | Why it matters | Rows |
|---|---|---|
| Alerts on error rate, latency, waste | Without alerts the product must be open to be useful | 16 |
| Online evaluation, with Campaigns in the nav | The page exists and is unreachable | 20 |
| Tags / metadata filters and custom columns | Needed once there are more than a few dozen traces | 8, 11 |
| Sessions / threads | Needed for conversational agents; skip if only workflows are in scope (open question) | 6 |
| Period-over-period deltas on KPIs | "12.71% error rate" is meaningless without knowing whether it rose | 17 |
| Human annotation on a trace (thumbs + note) | Lowest-cost way to calibrate judges | 22, 24 |
| Cost in currency (optional toggle) | Every competitor shows it; ours deliberately does not (open question) | 14 |

### P2 — valuable, not urgent

Experiments (27), prompt management and playground (28), custom dashboards (15), AI assistant (33), export (35), user tracking (7), advanced query language (9).

### Do not build (with reasons)

| Feature | Reason |
|---|---|
| Gateway, caching, rate limiting (38) | Different product category (Helicone, Portkey); we read from Mistral, we do not sit in the request path |
| RBAC / SSO / audit (36) | Mistral Studio already owns identity; revisit only if this ships as a standalone multi-tenant product |
| Custom dashboard builder (15) before alerts | High build cost; Grafana's own guidance warns that free-form dashboards sprawl. Curated views plus alerts cover the need first |
| A second "live feed" of the same traces | Duplicates Trace explorer with auto-refresh (see UI critique §4.9) |

## 5. Open questions that change this backlog

1. Who is the primary user — the engineer debugging one failing run, or a lead watching fleet health? This decides whether P0 leans to trace detail (assumed above) or to dashboards and alerts.
2. Is "tokens only, no pricing assumptions" a firm product decision, or is a cost view wanted?
3. Are conversational (multi-turn) agents in scope, or only workflows? Decides sessions (row 6).
4. Is this a layer on Mistral Studio only, or meant to ingest other providers' traces later? Decides rows 36–38.

## Sources

- Mistral: [Observability overview](https://docs.mistral.ai/studio-api/observability), [Distributed tracing](https://docs.mistral.ai/studio/observability/traces), [Quickstart](https://docs.mistral.ai/capabilities/observability/quickstart)
- Langfuse: [Docs overview](https://langfuse.com/docs), [Custom dashboards](https://langfuse.com/docs/metrics/features/custom-dashboards), [Data model](https://langfuse.com/docs/observability/data-model), [New trace view](https://langfuse.com/changelog/2025-03-19-new-trace-view), [Agent graphs](https://langfuse.com/docs/observability/features/agent-graphs), [Graph view modes](https://langfuse.com/changelog/2026-07-13-graph-view-modes), [Comments](https://langfuse.com/docs/observability/features/comments), [Annotation queues](https://langfuse.com/docs/evaluation/evaluation-methods/annotation-queues)
- LangSmith: [Observability](https://docs.langchain.com/langsmith/observability), [Chat (Polly)](https://docs.langchain.com/langsmith/polly), [Alerts](https://docs.langchain.com/langsmith/alerts), [Product page](https://www.langchain.com/langsmith/langsmith-observability)
- Arize: [Phoenix docs](https://arize.com/docs/phoenix), [AX docs](https://arize.com/docs/ax)
- Braintrust: [Docs index](https://www.braintrust.dev/docs/llms.txt), [Traces guide](https://www.braintrust.dev/docs/guides/traces)
- Datadog: [LLM Observability](https://docs.datadoghq.com/llm_observability/), [Querying](https://docs.datadoghq.com/llm_observability/monitoring/querying/)
- Helicone: [Platform overview](https://docs.helicone.ai/getting-started/platform-overview)
- Comparisons (vendor-written, treat as opinion): [Latitude](https://www.latitude.so/blog/llm-observability-tools-compared), [Braintrust on Arize alternatives](https://www.braintrust.dev/articles/arize-ai-alternatives-2026), [MLflow on observability UI](https://mlflow.org/articles/llm-observability-with-the-best-ui-a-2026-engineers-guide/)
