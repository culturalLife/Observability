# UI task tracker — frontend-3

Source of the tasks: [UI_UX_CRITIQUE.md](UI_UX_CRITIQUE.md). Updated as work lands.

Legend: `[x]` done · `[~]` in progress · `[ ]` pending · `[-]` dropped (with reason)

## 1. Global (all pages) — done 2026-10-08

- [x] Filters in the URL (`?range=&env=&model=&q=`), kept across reloads and navigation
- [x] One filter model — header shows only the controls a page uses
- [x] Token economics follows the header time range (own range toggle removed; backend accepts `<n>h` / `<n>d`)
- [x] Empty-window hint ("No traces in the last 24 hours. Latest activity was 3d ago. Show last 7 days")
- [x] One vocabulary — Workflow (was Project), Trace (was Run / Execution), statuses Success / Failed / Running
- [x] Sentence case on labels, buttons, headings and badges
- [x] Absolute timestamp on hover for every relative time
- [x] Consistent tab title: "<Page> — Mistral Observability"
- [-] Missing data shows "—" instead of 0 — excluded by request
- [ ] Clusters follows the header time range — needs a time parameter on the clusters backend
- [ ] Cluster category names in sentence case — they arrive from the backend as data

## 2. Sidebar and header — done 2026-10-08

- [x] Regroup the sidebar: Monitor (Overview, Workflows, Traces) · Diagnose (Anomalies, Token economics) · Improve (Auto-Fix Studio, Judges, Datasets). The Live group (Live feed, Logs) is unchanged
- [x] Rename "Clusters" to "Anomalies" in the nav so it matches the page heading and tab title (URL stays `/clusters`)
- [x] Merge the "Live data" and "Streaming" pills into one control: Live / Paused (click to toggle) on pages that auto-refresh, Connected elsewhere, Backend offline when the backend is down
- [x] Remove the header search on pages that have their own search box (Workflows, Workflow detail, Traces, Datasets)
- [-] Add Campaigns to the nav — dropped: Campaigns is deprecated by Mistral
- [ ] Logs still has its own Live tail button next to the header control — to remove with that page
- [x] Second model select removed from Traces; Live feed page is gone

## 3. Pages — pending

Items already covered by the global and header work (wording, casing, timestamps, header search, API paths in subtitles) are not repeated here.

### 3.1 Overview — partly done 2026-10-08

- [ ] Add a "Needs attention" strip under the KPIs: top failing workflows, top anomaly clusters, top token-waste findings, each a link
- [ ] Add "vs previous period" to every KPI
- [x] Label the denominators: "Span error rate — 45 of 354 spans failed" and "Trace success rate — 19 of 47 traces failed"
- [x] Failures above the fold: the workflows table (worst first) and recent traces lead; latency distribution and token usage moved to the bottom row
- [x] Hide the "Running traces" panel while it has no data

### 3.2 Workflows (list) — done 2026-10-08

- [x] Grade health by error rate and recency: Healthy / Recovering / Degraded / Failing, sortable, worst first by default
- [x] Trend column: one bar per recent trace (up to 12, oldest first), from a new `recent_outcomes` field on the workflows API
- [x] Readable name as the primary label, identifier underneath (also on Overview and Workflow detail)

### 3.3 Workflow detail

- [ ] Add an error-rate and latency trend chart
- [ ] Add "Top anomalies in this workflow", linking to its cluster and token findings
- [ ] Keep workflow context when opening a trace (breadcrumb and nav highlight currently jump to Traces)
- [ ] Distinguish traces that share the same name (only the hash differs today)

### 3.4 Traces (list) — partly done 2026-10-08

- [ ] Add an "Error" column with the first error message or the cluster name
- [ ] Add workflow, score and anomaly columns
- [ ] Add filters for duration, tokens, workflow and anomaly
- [x] Model column: not a backend bug — 19 of 47 traces have no LLM span, so Mistral reports no model. Those rows now read "Not recorded" with an explanation on hover
- [x] Amber latency explained: legend "Latency over 3.00s" above the table and a hover note on each amber value
- [x] Remove the second model select (the header already has one)
- [x] "Live tail" toggle on Traces (checks every 10s, bypasses the backend trace cache, highlights new rows); Live feed removed from the nav and `/live-feed` redirects here

### 3.5 Trace detail

- [ ] Make it a full page with two panes: span tree on the left, selected span on the right; keep the drawer as a quick peek
- [ ] Order the tree root first, with expand/collapse and a tree / timeline toggle
- [ ] Render prompts and responses as chat messages, with tool calls as cards
- [ ] Add an error banner naming the failing span and its message; auto-select that span on open
- [ ] Add tabs on the right pane: Input/Output, Attributes, Evaluations, Anomalies
- [ ] Add "Fix this" from the Anomalies tab into Auto-Fix
- [ ] Add "Add to dataset"
- [ ] Always show duration and tokens on each span row, not only on hover
- [ ] Stop truncating span names at 240px
- [ ] Move "Run judge suite" below the facts of the trace

### 3.6 Anomalies (clusters) — done 2026-10-08

- [x] Trace name, workflow and time in expanded cluster rows, unique errors, the Traces tab and the trace drawer
- [x] First seen, last seen and affected workflows on every cluster
- [x] Lists and counts follow the header time range (new `hours` option on the clusters API); a line under the title states what the last pipeline run covered
- [x] Pipeline moved behind a "How detection works" link; Map stays as a tab (restored on request)
- [x] Durations reconciled: the pipeline summed every span (parent and children counted twice); now wall-clock, and all 29 analysed traces match the Traces page
- [ ] Map and Pipeline (and the Breakdown category chart) still cover the whole pipeline run, not the selected range

### 3.7 Token economics — done 2026-10-08

- [x] No impossible values: waste is capped per workflow at the tokens it used and flagged "capped"; headline waste went from 91% to 47.4% (45.1% after the detector fix below)
- [x] "unknown-model" explained and relabelled "Model not recorded" (agent and tool spans report tokens without a model); the backend now also reads the model from span metadata, which recovered one trace
- [x] No conclusions shown while loading (summary sub-text, bar, detector and model panels, findings count)
- [x] Finding rows split into detector, component and metric chips
- [x] Detectors fixed (2026-10-08): spans with no recorded prompt are no longer treated as duplicates of each other (this was the false 312.9K finding); duplicate-call findings are per workflow and independent of span order; a span's tokens are counted as waste by one finding only; waste is attributed to workflows span by span. Headline waste is now 45.1%, identical across restarts, with no workflow above 100%

### 3.8 Auto-Fix Studio — done 2026-10-08 (scan and fix steps not exercised)

- [x] One "Run scan" button with a one-sentence summary of what it will scan; sample size, status, workflow, trace ID and evaluators are behind "Options"
- [x] Duplicate start buttons removed (header and empty state); one remains
- [x] A note under the scan bar says what is and is not written, names the repository, and calls out the one step that applies immediately (agent configuration fixes)
- [x] Empty state points to the contextual entries that already exist (Auto-fix from an anomaly cluster or a token finding)
- [ ] "Fix this" from a trace — comes with the trace detail work (3.5)
- [x] Subtitle rewritten in plain language
- [x] Misplaced tip removed
- [ ] The result cards and the fix pipeline below the scan bar (propose, verify, commit, PR) have not been redesigned or reviewed with a real scan

### 3.9 Judges — done 2026-10-08

- [x] Cards kept and redesigned (table dropped on request): name, one meta line (provider · model · scoring), two-line description, first three labels, one action; labels, rubric, scale and ID behind "Details"
- [x] Judges and built-in detectors are separate tabs, never mixed
- [x] Three filter rows replaced by one row: tabs on the left, provider and type on the right
- [x] Subtitle rewritten
- [x] Score judges fixed (2026-10-08): both now use a 1–5 scale with a matching rubric in the Mistral workspace; the create-judge bug that turned a minimum of 0 into 1 is fixed
- [ ] The seed scripts (`backend/scripts/create_all_workspace_judges.py` and two others) still define these judges on a 0–1 scale, while the evaluation engine flags scores below 2.5 — re-seeding would recreate a mismatch
- [ ] "Last run" and "pass rate" per judge are not shown: the API does not record them

### 3.10 Datasets

- [ ] No page-specific items left; revisit once "Add to dataset" from a trace exists (3.5)

### 3.11 Live feed — done 2026-10-08

- [x] Removed as a page; replaced by the live-tail toggle in 3.4. The old page code is in git history
- [ ] Decide whether to delete the now-unused chat-event code (`use-stream.ts`, `TranscriptView.tsx`, the events API client)

### 3.12 Logs

- [ ] Hide until there is a log source (it reads "No logs returned by the backend")
- [ ] If it stays: remove its own Live tail button (the header has one)

### 3.13 Workflow execution detail

- [ ] Review the page with real data (the workspace has no executions, so it has only been read in source)

## Open decisions

- `backend/.env` sets `OVERVIEW_CACHE_TTL_S=6000` (100 minutes; the example file says 60). Every page except the live tail shows trace data up to 100 minutes old. Intended?

- Campaigns is deprecated: remove the `/campaigns` page and its API client, or leave it unreachable?
- Campaign status reads "Success" for completed campaigns (one status set). Moot if the page is removed.
