# UI/UX critique — frontend-3

Date: 2026-10-08 · Reviewed: every route of `frontend-3` running against the live backend (47 traces, 28 workflows, 30-day window), at 1440×900, dark theme.

Companion file: [COMPETITIVE_FEATURE_GAP.md](COMPETITIVE_FEATURE_GAP.md).

Not reviewed: light theme, mobile widths, keyboard-only navigation, colour-contrast measurements, and the workflow execution page with real data (the workspace has no executions). The Auto-Fix scan was not run, so everything after "Start scan" is unreviewed.

## 1. The standard this is judged against

An observability product has one job: get a person from "something is wrong" to "this is why" in as few steps as possible. Five criteria follow from that, each taken from how the reference platforms behave.

| # | Criterion | Reference |
|---|---|---|
| C1 | **Overview first, then filter, then detail.** Each level answers one question and links to the next. | Datadog: dashboard → trace explorer → side panel. Grafana guidance: dashboards should cross-link for drill-down. |
| C2 | **Symptoms before causes.** Lead with error rate, latency, volume (RED / golden signals) and what changed. | Grafana and Google SRE guidance; Langfuse Home; Datadog Operational Insights. |
| C3 | **The trace view is the product.** Hierarchy, timing, and readable input/output in one place. | Langfuse tree/timeline toggle; every platform renders messages as chat. |
| C4 | **One vocabulary, one filter model.** The same thing has one name and the same filter applies everywhere. | MLflow's guide: filters "must cascade correctly across all dependent selectors". |
| C5 | **Numbers must be trustworthy.** One wrong figure discredits the rest. | Applies to any monitoring tool. |

## 2. Verdict

The visual layer is good: consistent cards, restrained colour, sensible type scale, clear empty states. Token Economics and the Clusters list are well-structured pages.

The problems are structural, not cosmetic:

1. **The product's best features are hidden and its commodity features lead.** Overview shows what every competitor shows; the anomaly clusters, the 91% token waste and Auto-Fix do not appear on it.
2. **The trace view — the place users spend most time — is the weakest screen.**
3. **The same concept has several names and the filter bar behaves differently on each page.**
4. **Several visible numbers are wrong or contradict each other.**

## 3. Cross-cutting issues

Severity: **High** blocks the core task or misleads · **Medium** slows it · **Low** polish.

### 3.1 Default state is an empty console — High (C1, C2)

The default range is 24h and the newest data is 3 days old, so every page opens to zeros and dashes. The first impression is "nothing works".

The range is held in React state only (`filter-context.tsx`), so a reload or a pasted link silently returns to 24h. Selecting 30d on Traces, then opening `/projects` in a new tab, shows "No runs" for all 28 projects.

**Change:** keep range, environment, model and search in the URL. When the selected window is empty but older data exists, say so and offer one click: "No traces in the last 24 hours — latest activity 3 days ago. Show last 7 days."

### 3.2 The filter bar means something different on every page — High (C4)

| Page | Global bar | Own controls |
|---|---|---|
| Overview, Projects, Traces | shown, used | Traces and Projects add a second search box bound to the same state; Traces adds a second model select |
| Datasets, Campaigns | shown; time range, environment, model have no effect | own search |
| Logs, Live feed | shown, partly used | own model / level selects |
| Token Economics | hidden | own range with different options (24h / 7d / 30d / All time) |
| Clusters | hidden | none — shows "Updated 16h ago" over a fixed pipeline run |
| Judges, Auto-Fix | hidden | Judges still reads the hidden global search |

The user cannot predict whether changing the time range will change the page.

**Change:** one rule — the bar shows only the controls the page honours, and every analytical page (including Tokens and Clusters) honours the time range. Remove the duplicated search and model inputs. Where a page works on a snapshot (Clusters), state the window it covers next to the title.

### 3.3 One concept, several names — High (C4)

| Concept | Names in the UI |
|---|---|
| A workflow | "Project" (nav, table), "Workflow" (Overview KPI "Workflows 28" directly above a "Projects 28" table), "wf_…" |
| One execution | "Trace", "Run", "Execution", "Event" (`evt_…` in Live feed) |
| Failure status | "Error" / "OK" (Traces), "Failed" / "Completed" (Project runs), "Failing" / "Healthy" (Projects), "Running" on 9-day-old events (Live feed) |
| Failure grouping | Nav says "Clusters", page title says "Anomalies" |
| Evaluation | Route `/evaluations`, nav "Auto-Fix Studio", inside it "Auto-Fix scan" and "Evaluation scan" on two buttons for the same action |
| Product | Tab title "Observability Console" on most pages, "Mistral Observability" on Logs |

**Change:** write a glossary and apply it. Suggested: Workflow → Run → Span; status Success / Failed / Running everywhere; "Issues" for clusters. Whether "Project" stays is an open question (§6).

### 3.4 Information architecture — Medium (C1)

- **Monitor** contains Clusters and Token Economics. Those are diagnosis, not monitoring; they answer "why", not "is it healthy".
- **Campaigns** has a full page and no nav entry; its breadcrumb reads "Platform / Not found".
- A run opened from a project lands in the Trace explorer drawer: breadcrumb and highlighted nav item switch from Projects to Traces, and Back does not return to the project context.
- "Live" holds two beta pages, one a duplicate of Traces (§4.9), one empty.

**Proposed grouping** (follows the find → understand → fix loop):

| Group | Items |
|---|---|
| Monitor | Overview · Workflows · Traces |
| Diagnose | Issues (clusters) · Token waste |
| Improve | Auto-Fix · Judges · Campaigns · Datasets |

### 3.5 Numbers that undermine trust — High (C5)

| Where | What is shown | Problem |
|---|---|---|
| Token Economics → Workflows by waste | Waste share **15115.9%** and **200%** | Wasted tokens exceed total tokens; a share above 100% is impossible |
| Token Economics → Tokens by model | **unknown-model 70.6%** | Most tokens are unattributed; same cause as "—" in the Model column for most traces |
| Traces vs Clusters | Trace `165f6325…` is **4.92s** in Traces, **14.34s** in Clusters | Same trace, two durations |
| Overview | "Error rate 12.71%" beside "Run success rate 59.57%, 19 failed" | Two failure rates with different denominators (spans vs runs) and no label saying so |
| Traces | 0 / 0 tokens on a 3.81s errored trace | Missing data shown as zero rather than "—" |
| Token Economics while loading | Skeletons next to "0.0% of tokens", "No waste detected in this window" | States a conclusion before data arrives |

These are partly backend issues, but the UI must not present an impossible value. **Change:** clamp or flag out-of-range values, label the denominator on every rate, show "—" for missing rather than 0, and never render a conclusion string during loading.

### 3.6 Copy and consistency — Low

- Datasets and Campaigns subtitles expose the API path: "GET /v1/observability/datasets · curated evaluation corpora…".
- Auto-Fix: "Autonomous self-healing engine powered by 8 workspace judges and surgical code auto-remediation." Marketing register inside a tool. Compare Token Economics: "Where tokens are wasted across workflows, and what to change to get them back." — the right register.
- Judges and Auto-Fix use Title Case headings and ALL-CAPS badges; `AGENTS.md` specifies sentence case.
- Auto-Fix tip says "use the evaluator packages below"; they are above.
- Header shows "Live data" and "Streaming" side by side; two green-dot pills with similar meaning.
- Times are relative only ("3d ago"). An incident review needs absolute timestamps at least on hover.

## 4. Page by page

### 4.1 Overview

**Works:** KPI row with sparklines; p50/p95/p99 toggle; projects table with a "Most failures" sort; clean empty states.

| Issue | Severity |
|---|---|
| Nothing says what needs attention. 79% of analysed traces are anomalous, 91% of tokens are flagged as waste, 36 findings are open — none of this is on the page. | High |
| No comparison to the previous period on any KPI. | High |
| 4 KPI cards + 6 secondary stats + 7 panels with equal visual weight. Token usage donut and Request volume get the prime positions; failures are below the fold. | Medium |
| "Workflow executions — No workflow executions in this workspace" permanently occupies a panel. | Low |

**Change:** put an "Needs attention" strip directly under the KPIs — top failing workflows, top issue clusters, top waste findings, each a link. Add delta vs previous period to every KPI. Demote token donut and latency histogram. Hide panels that have no data source.

### 4.2 Projects and project detail

**Works:** health filter tabs with counts; sortable columns; the table is the right shape.

| Issue | Severity |
|---|---|
| Five of the six projects on the Overview table read "Failing" in the same red, including ones at 50% error rate and one at 100% — when nearly everything is red, red carries no information. Health appears to flip on any failure. | Medium |
| Raw identifiers (`wf_cross_border_fx_settlement`) as the primary label while display names exist for some rows. | Low |
| Project detail is a KPI row and a run table: no trend chart, no "why is it failing" (the cluster for this workflow), no waste findings. | Medium |
| Both runs in a project share the same name; only the hash distinguishes them. | Low |

**Change:** grade health by error rate and recency; show a small error-rate trend per row. On project detail add an error-rate/latency chart and "Top issues in this workflow" linking to the cluster and token findings.

### 4.3 Trace explorer

**Works:** dense, sortable, mono IDs, count and range in the subtitle.

| Issue | Severity |
|---|---|
| Status column says "Error" on 13 of the first 15 rows and nothing says which error. The user must open each trace to learn more. | High |
| Model is "—" for most rows. | Medium |
| Latency is amber on most rows with no legend or threshold. | Low |
| Filters are status, model and text only. No duration, token, error type, workflow, or score filters. | Medium |
| No evaluation score, cluster, or waste columns although the product computes all three. | Medium |

**Change:** add an "Error" column with the first error message or cluster name; add workflow, score and issue columns; add filters for duration, tokens, workflow and issue.

### 4.4 Trace detail drawer — the highest-value fix

**Works:** span colours by kind; selected span shows attributes; trace id copy; URL carries the trace id.

| Issue | Severity |
|---|---|
| **Hierarchy is inverted.** The root span is the last row and children appear above their parents, newest first. A waterfall reads top-down, root first. | High |
| **Prompts and responses are an escaped JSON string** under the attribute key `gen_ai.input.messages`. Reading what the model was told and what it said — the most common action — requires parsing `\"role\": \"system\"` by eye. | High |
| **The error is not shown.** The header says "Status: Error" and the next block is the timeline. Which span failed and with what message is not surfaced. | High |
| The first call to action is "Run judge suite", ahead of the facts of the trace. | Medium |
| Span names truncate at ~240px; `agent_securitypatchadvisoryagent_g…` and three siblings are indistinguishable. Duration is visible only on hover. | Medium |
| A side drawer is too narrow for a 17-span trace with long messages; there is no full-page view. | Medium |
| No link from the trace to its cluster, its token findings, or Auto-Fix. | High |

**Change:**
- Full-page trace view (keep the drawer as a quick peek), two panes: span tree left, selected span right.
- Tree ordered root-first with expand/collapse; Tree / Timeline toggle; duration and tokens always visible on each row; failed spans marked and auto-selected on open.
- Right pane tabs: **Input / Output** (rendered as chat messages, tool calls as cards) · **Attributes** (the current JSON) · **Evaluations** · **Issues** (cluster + waste findings, with "Fix this").
- Error banner at top: failing span name + message.

### 4.5 Clusters (Anomalies)

**Works:** this is the best list in the product — plain-language cluster name, one-sentence cause, category chips, count bar, expand to traces with an Auto-fix action.

| Issue | Severity |
|---|---|
| Expanded rows list trace hashes only; no trace name, workflow or time. | Medium |
| Six tabs. Map (force graph with overlapping labels and a "How to read this map" helper) and Pipeline are explanations of the machinery, not answers. A chart that needs a reading guide is not doing its job. | Medium |
| "Updated 16h ago" with a manual re-run; no indication of which time window the 29 traces came from. | Medium |
| No severity or trend per cluster (new? growing? how many workflows affected?). | Medium |

**Change:** keep Clusters, Unique errors, Breakdown. Move Map and Pipeline behind an "How detection works" link. Add first seen / last seen / affected workflows per cluster. Show names in expanded rows.

### 4.6 Token Economics

**Works:** the strongest page. Clear headline (useful vs wasted), ranked table, findings filterable by detector, plain-language subtitle, honest footnote about pricing.

Issues are the trust problems in §3.5, plus: finding titles pack three numbers into one line ("Redundant / Duplicate Calls in generate_carrier_consignment (96 duplicates, 312,900 tokens wasted)") — split into title + metrics.

### 4.7 Auto-Fix Studio

| Issue | Severity |
|---|---|
| Before any scan the page is a configuration form: sample size, status, two text filters, four package buttons, a customise link. The user must make ~6 decisions before seeing value. | Medium |
| Two primary buttons for the same action ("Run Auto-Fix Scan", "Start Evaluation Scan"). | Low |
| The GitOps target (a repository and branch that will receive commits) is a small pill in the header with no confirmation of what will be written there. | Medium |
| Entry is detached from the problem: users arrive from the nav and scan a random sample, rather than arriving from a cluster or finding with the scope already set. | Medium |

**Change:** make the default entry contextual ("Fix this" from a cluster, finding or trace). On the standalone page, one button with defaults and an "Options" disclosure. State plainly what the scan will and will not change before it starts.

### 4.8 Judges, Datasets, Campaigns

- **Judges:** each card shows provider, type, model, up to five class labels and a rubric excerpt — too much for a list. Three filter rows precede the first card. Detectors and LLM judges share one grid though only judges are configurable. **Change:** a table (name, type, provider, model, last run, pass rate) with details on open.
- **Datasets / Campaigns:** fine as empty states; fix the subtitle (§3.6); remove filter controls that do nothing (§3.2); add Campaigns to the nav.

### 4.9 Live feed and Logs

- **Live feed** shows the same 47 items as Traces, keyed by `evt_…` and `corr_…` identifiers, with "Running" on events from 9 days ago and "Msgs 0" on most rows. It is labelled live while the newest row is 3 days old. **Change:** remove as a page; make "live tail" a toggle on Trace explorer.
- **Logs** reads "No logs returned by the backend." If there is no log source, hide the page until there is.

## 5. Priorities

### P0 — fix before adding features

1. Trace detail: root-first tree, chat-rendered input/output, error banner, links to cluster / findings / Auto-Fix (§4.4).
2. Filters in the URL; empty-window hint (§3.1).
3. One filter model across pages (§3.2).
4. Stop showing impossible or contradictory numbers (§3.5).
5. Glossary applied to nav, titles and statuses (§3.3).

### P1

6. Overview: "Needs attention" strip and period deltas (§4.1).
7. Regroup nav into Monitor / Diagnose / Improve; add Campaigns; resolve Live feed and Logs (§3.4, §4.9).
8. Trace table: error column, more filters, score and issue columns (§4.3).
9. Project detail: trend chart and top issues (§4.2).

### P2

10. Clusters: trim tabs, add first/last seen (§4.5).
11. Auto-Fix: contextual entry, simplified start (§4.7).
12. Judges as a table (§4.8).
13. Copy and casing pass (§3.6).

### What not to add to the UI

| Do not add | Reason |
|---|---|
| More chart types on Overview | The page already has more panels than it has questions to answer; C2 says fewer, symptom-first |
| More graph visualisations (force, radial, sunburst) | The existing ones need legends and guides to read; a ranked list already answers the question |
| A custom dashboard builder | Costly, and a curated Overview plus alerts covers the need first (see feature file §4) |
| Separate pages per data shape (events, logs, traces) | One explorer with a view toggle is what Datadog and Braintrust do; separate pages caused the duplication in §4.9 |

## 6. Open questions

These change the recommendations above; nothing here has been assumed in the P0 list.

1. **Primary user.** Engineer debugging one run, or lead watching the fleet? P0 assumes the engineer, because that is where the differentiators (clusters, waste, Auto-Fix) pay off.
2. **"Project" vs "Workflow".** Is "every workflow is a project" a deliberate product term or a leftover? The glossary in §3.3 depends on it.
3. **Target codebase.** This critique covers `frontend-3`. `frontend_v3` is untracked in the repo and `AGENTS.md` cites it as the visual reference — should changes land in `frontend-3`?
4. **Live feed and Logs.** Is there a planned real-time source and a log source? If not, the recommendation is to remove both pages.
5. **Cost.** Is "tokens only, no pricing" firm? It affects Overview KPIs and Token Economics.
