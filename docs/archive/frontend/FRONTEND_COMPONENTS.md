# Frontend Component Map

A page-by-page inventory of the frontend in [`frontend/`](../../frontend/), written as the starting point for the refactor. It reflects the code on branch `himanshu-v2` as of 2026-10-05.

**How to read it**

- Sections 1–3 cover what every page shares: the stack, the app shell, and the shared building blocks.
- Section 4 is the page-by-page map. Each page lists its file, what it shows, the components inside it, the data it loads, and what to watch for when refactoring.
- Section 5 lists the data layer (API client and hooks).
- Section 6 collects the refactor findings in one place.

**Terms used**

| Term | Meaning |
|---|---|
| Route file | A file in `src/routes/`. Each one is a page. The file name is the URL. |
| Local component | A component defined inside a route file and not exported. Nothing else can reuse it. |
| Shared component | A component in `src/components/` that pages import. |
| Query hook | A `use…` function in `src/api/queries.ts` that loads or changes backend data through React Query. |

---

## 1. At a glance

### Stack

| Area | What is used |
|---|---|
| Framework | React 19 + TypeScript, TanStack Start (server-side rendering through Nitro), Vite 8 |
| Routing | TanStack Router, file-based. `src/routeTree.gen.ts` is generated; do not edit it by hand |
| Server data | TanStack React Query v5 |
| Styling | Tailwind CSS v4, design tokens as CSS variables in `src/styles.css` |
| Charts | Recharts, plus hand-written SVG with `d3-hierarchy` and `d3-shape` on the Clusters page |
| Animation | `motion` (Framer Motion) |
| Icons | `lucide-react` |
| Component kit | shadcn/ui files in `src/components/ui/` (see the finding in section 3.4) |
| Backend URL | `VITE_API_URL` in `frontend/.env` |

Scripts: `npm run dev`, `build`, `preview`, `lint`, `format`. There is no test script and there are no test files.

### Folder layout

```
frontend/src/
├── routes/                 12 route files — one per page (11,900 lines in total)
├── components/
│   ├── layout/             AppShell (sidebar + top bar) and PageHeader
│   ├── shared/             primitives.tsx — the small reusable building blocks
│   ├── autofix/            2 components used by the Auto-Fix page
│   ├── clusters/           4 chart components used by the Clusters page
│   ├── traces/             WaterfallTimeline, TranscriptView
│   ├── workflows/          5 workflow components
│   └── ui/                 46 shadcn/ui files
├── api/
│   ├── client.ts           fetch wrapper, every endpoint, every response type (1,840 lines)
│   └── queries.ts          React Query hooks (703 lines)
├── context/                filter-context.tsx — global top-bar filters
├── hooks/                  use-stream.ts, use-mobile.tsx
├── lib/                    utils.ts (cn), detector-colors.ts, error handling helpers
├── mocks/                  observability.ts — mock data (874 lines)
├── types/                  observability.ts — older UI types (201 lines)
├── styles.css              theme tokens, light and dark
├── router.tsx              creates the router and the QueryClient
├── server.ts, start.ts     SSR entry and error middleware
└── routeTree.gen.ts        generated
```

### Pages and sizes

| URL | Sidebar label | Route file | Lines | Data |
|---|---|---|---:|---|
| `/` | Overview | `routes/index.tsx` | 961 | Real, except the judge heatmap (mock) |
| `/traces` | Traces | `routes/traces.tsx` | 561 | Real |
| `/clusters` | Clusters | `routes/clusters.tsx` | 1,562 | Real |
| `/tokens` | Token Economics | `routes/tokens.tsx` | 1,604 | Real |
| `/evaluations` | Auto-Fix | `routes/evaluations.tsx` | 3,395 | Real |
| `/judges` | Judges | `routes/judges.tsx` | 1,484 | Real |
| `/datasets` | Datasets | `routes/datasets.tsx` | 1,256 | Real |
| `/workflows` | Workflows | `routes/workflows.index.tsx` | 255 | Real |
| `/workflows/$executionId` | (opened from a workflow) | `routes/workflows.$executionId.tsx` | 595 | Real |
| `/campaigns` | Campaigns (beta) | `routes/campaigns.tsx` | 753 | Real |
| `/live-feed` | Live Feed (beta) | `routes/live-feed.tsx` | 437 | Real list, mock detail |
| `/logs` | Logs (beta) | `routes/logs.tsx` | 96 | Real |

`routes/workflows.tsx` (4 lines) is only a layout wrapper that renders the two workflow pages.

---

## 2. App shell (wraps every page)

### How a page gets on screen

```
router.tsx            creates QueryClient + router
  └─ routes/__root.tsx
       RootShell          <html>, fonts, theme script (reads localStorage.theme before paint)
       RootComponent
         QueryClientProvider
           FilterProvider         global filters
             AppShell             sidebar + top bar
               <Outlet />         the current page
```

`__root.tsx` also defines the 404 page (`NotFoundComponent`) and the error page (`ErrorComponent`).

### AppShell — [`components/layout/AppShell.tsx`](../../frontend/src/components/layout/AppShell.tsx) (428 lines)

| Part | What it does |
|---|---|
| `NAV` constant | The sidebar menu: 4 groups (Monitor, Evaluate, Automate, Work in Progress). Add or remove a page from the sidebar here |
| Sidebar | Collapsible (212px / 62px). Collapsed state is local and is not remembered after reload |
| Top bar | Search box, environment select, model select, streaming toggle, time-range pills, theme toggle |
| `CustomDatePicker` | Local component: the popover for the "custom" time range |
| Theme toggle | Adds or removes the `dark` class on `<html>` and saves `localStorage.theme` |
| `PageHeader` | Exported from the same file. Title, description, and a right-hand slot. Every page uses it except Clusters, which builds its own header |

**The top bar is hidden on four pages:** `/tokens`, `/evaluations`, `/judges`, `/clusters` (the `hiddenTopBarRoutes` list). Because the theme toggle lives in the top bar, the theme cannot be changed from those pages.

### Global filters — [`context/filter-context.tsx`](../../frontend/src/context/filter-context.tsx)

`useFilters()` returns `{ filters, setFilters, hours }`. State lives in memory only; it resets on reload and is not in the URL.

| Filter | Set by | Pages that read it |
|---|---|---|
| `search` | Top-bar search box | Overview, Traces, Logs, Live Feed, Workflows list, Datasets, Judges |
| `model` | Top-bar model select | Overview, Traces, Live Feed |
| `range`, `customFrom`, `customTo` → `hours` | Time-range pills | Overview (sent to the API), Traces and Workflows list (filtered in the browser) |
| `streaming` | Streaming toggle | Overview, Traces, Logs, Live Feed, Workflows list (turns polling on or off) |
| `env` | Environment select | Overview reads it. It is not sent to any API call |

Things to know:

- Judges reads `filters.search`, but the top bar is hidden on `/judges`, so a search typed on another page silently filters the Judges list.
- The model list and the environment list in the top bar are hard-coded.

### Theme — [`styles.css`](../../frontend/src/styles.css) (271 lines)

- Surfaces: `--shell` (page), `--panel`, `--elevated` (cards).
- Accent colors: `--pop-cyan`, `--pop-violet`, `--pop-lime`, `--pop-amber`, `--pop-pink`, `--pop-slate`, plus `--primary`. In code these are reached through `popVar` from `primitives.tsx`.
- `:root` holds light-mode values, `.dark` holds dark-mode values.
- Custom utilities: `glow-*`, `panel-surface`, `text-glow`, `animate-live-pulse`, `animate-row-flash`.
- Fonts: Inter (text) and JetBrains Mono (IDs, numbers), loaded in `__root.tsx`.

---

## 3. Shared building blocks

### 3.1 Primitives — [`components/shared/primitives.tsx`](../../frontend/src/components/shared/primitives.tsx) (516 lines)

One file holding all small reusable pieces.

| Export | What it is | Used by |
|---|---|---|
| `popVar`, `Pop` | Map from accent name to CSS variable | Almost every file |
| `PanelCard` | Bordered card with optional title bar | Every page except Clusters, Live Feed, and Logs |
| `StatusPill` | Colored status label; knows workflow statuses | Overview, Traces, Tokens, Campaigns, Live Feed, both Workflow pages |
| `LiveDot` | Pulsing dot | AppShell, Overview, Auto-Fix, Judges, Campaigns, Live Feed, Logs |
| `DetailDrawer` | Right-side slide-in panel | Traces, Tokens, Live Feed |
| `CopyId` | Shortened ID with a copy button | Traces, Tokens, Live Feed |
| `JsonInspector` | Collapsible JSON viewer | Traces, Logs, Live Feed, Workflow detail |
| `KpiCard` | Big number with sparkline | Overview |
| `CountUp` | Animated number | Overview |
| `TokenDonut` | Input/output token donut | Overview, Live Feed |
| `ScoreGauge` | Judge score gauge | Live Feed |
| `FilterBar`, `FilterChip` | Row of filter chips | Live Feed |
| `Sparkline` | Small line chart | Only inside `KpiCard` |
| `relTime`, `fmtMs` | "5m ago" and "1.20s" formatters | Many files |

### 3.2 Feature components

| Component | File | Lines | Used by | Notes |
|---|---|---:|---|---|
| `VerificationPanel` | `components/autofix/VerificationPanel.tsx` | 451 | Auto-Fix | Shows verification steps, test scenarios, terminal log. Exports the `GitOpsCardState` type. Defines its own inline `Button` |
| `MasterCardFileGroup` | `components/autofix/MasterCardFileGroup.tsx` | 648 | Auto-Fix | One card for several fixes that touch the same file. Takes 19 props, including two formatter functions passed down from the page |
| `ClusterCharts` | `components/clusters/ClusterCharts.tsx` | 1,594 | Clusters | Contains 7 local components: `SunburstFailureChart`, `InfraTriageBreakdown`, `RulesDetailModal`, `MLDetailModal`, `FullScreenModal`, `ChartCard`, and the category color system |
| `TopologicalForceGraph` | `components/clusters/TopologicalForceGraph.tsx` | 675 | Clusters | Radial SVG graph of clusters, traces, and components. Exports `GraphNodeData`, `GraphLinkData` |
| `SpatialScatterPlot` | `components/clusters/SpatialScatterPlot.tsx` | 685 | Clusters | Scatter map of traces. Exports `ClusterPointData` |
| `ClusterScatterPlot` | `components/clusters/ClusterScatterPlot.tsx` | 396 | **Nothing** | Older Recharts scatter; not imported anywhere |
| `WaterfallTimeline` | `components/traces/WaterfallTimeline.tsx` | 98 | Traces | Span bars on a time axis |
| `TranscriptView` | `components/traces/TranscriptView.tsx` | 48 | Live Feed | Chat bubbles by role |
| `AgentFlowGraph` | `components/workflows/AgentFlowGraph.tsx` | 149 | Workflow detail | Agent hand-off graph. Also exports `gradeColor` |
| `AgentSwimlane` | `components/workflows/AgentSwimlane.tsx` | 67 | Workflow detail | One lane per agent on a time axis |
| `GradeBadge` | `components/workflows/AgentHealthPanel.tsx` | 141 | Workflows list | The file's main export, `AgentHealthPanel`, is **not used**; only `GradeBadge` is |
| `ExecutionScrubber` | `components/workflows/ExecutionScrubber.tsx` | 77 | **Nothing** | Not imported anywhere |
| `HeartbeatCard` | `components/workflows/HeartbeatCard.tsx` | 41 | **Nothing** | Not imported anywhere |

### 3.3 Hooks and helpers

| Item | File | Used by | Notes |
|---|---|---|---|
| `useEventStream` | `hooks/use-stream.ts` | Live Feed | Polls `api.searchEvents`; falls back to mock events if the backend is unreachable |
| `useLogStream` | `hooks/use-stream.ts` | **Nothing** | Mock-only log stream |
| `useIsMobile` | `hooks/use-mobile.tsx` | Only `ui/sidebar.tsx` | |
| `cn` | `lib/utils.ts` | Many files | Joins class names |
| `detectorColor`, `detectorBadgeStyle` | `lib/detector-colors.ts` | Auto-Fix, Judges | Badge colors for token detectors |
| Error helpers | `lib/error-capture.ts`, `lib/error-page.ts`, `lib/lovable-error-reporting.ts` | `server.ts`, `start.ts`, `__root.tsx` | SSR error page and error reporting |

### 3.4 shadcn/ui kit — `components/ui/` (46 files)

**No page or feature component imports anything from `components/ui/`.** The only imports of these files come from other files in the same folder (for example `sidebar.tsx` imports `button`, `sheet`, `tooltip`). The app builds its buttons, inputs, modals, tabs, and drawers by hand with Tailwind classes instead.

This is the first decision for the refactor: either adopt the kit (replace the hand-built modals, tabs, and buttons with it) or delete the folder along with the dependencies only it needs.

### 3.5 Mock data and older types

| File | Still used for |
|---|---|
| `mocks/observability.ts` | `judgeHeatmap` and `MODEL_COLOR` (Overview); `MODELS`, `MODEL_COLOR`, `eventDetail` (Live Feed); fallback events (`use-stream.ts`); `AgentGrade` type (`AgentHealthPanel`). The rest of the file (judges, datasets, campaigns, traces, executions, workers, schedules, deployments) is unused |
| `types/observability.ts` | `Span`, `AgentNode`, `AgentEdge`, `TranscriptMessage`, `ChatCompletionEvent`, `Worker`, `WorkflowEvent` — the prop types of the shared trace and workflow components. Pages convert API types into these (for example `toSpan` in `traces.tsx`) |

---

## 4. Page by page

Each page follows the same layout: **Shows** (what the user sees), **Inside the file** (local components), **Shared components**, **Data**, **Refactor notes**.

### 4.1 Overview — `/`

File: [`routes/index.tsx`](../../frontend/src/routes/index.tsx) (961 lines)

**Shows:** the dashboard. From top to bottom: 4 KPI cards, a searchable strip of workflow cards, request volume by model, token usage, latency distribution, judge pass-rate heatmap, active workflow executions, and a live ticker of recent traces.

**Inside the file**

| Local component | Role |
|---|---|
| `Overview` | The page. Holds the latency percentile toggle (`p50`/`p95`/`p99`) |
| `OverviewLanding` | Full-page loading screen shown while the first load is running |
| `WorkflowCardsSection` | Workflow cards with search, sort (latest / volume), and scroll buttons |
| `ActiveWorkflowStrip`, `MiniWorkflowStatus` | Row of running executions; click opens the workflow detail page |
| `LiveTicker` | Scrolling strip of recent traces; click goes to `/traces` |
| `SkeletonCard`, `SkeletonPanel` | Loading placeholders |

**Shared components:** `PageHeader`, `KpiCard`, `CountUp`, `PanelCard`, `StatusPill`, `TokenDonut`, `LiveDot`; Recharts `AreaChart` and `BarChart`.

**Data:** `useOverview` (refetches every 90s while streaming), `useWorkflowList` (called twice, in two local components), `useTraceList`. Reads every global filter.

**Refactor notes**

- The judge heatmap still renders mock data (`judgeHeatmap`); a code comment marks it as not yet wired.
- Model colors come from the mock file (`MODEL_COLOR`).
- The page prints the backend URL with a fallback of port `8000`, while `api/client.ts` falls back to port `8001`.

### 4.2 Traces — `/traces`

File: [`routes/traces.tsx`](../../frontend/src/routes/traces.tsx) (561 lines)

**Shows:** a list of recent traces and, for the selected trace, either a span waterfall or a span table. Clicking a span opens a drawer with its attributes. A scoreboard card runs the judge suite against the selected trace.

**Inside the file**

| Local component | Role |
|---|---|
| `Traces` | The page. State: view mode (`waterfall` / `table`), selected trace, selected span |
| `TraceSuiteEvaluatorCard` | "Trace Evaluation Scoreboard": runs all judges on a trace and shows the verdicts |
| `FormattedMarkdownText`, `formatInlineMarkdown` | Small markdown renderer for judge reasoning |
| `SkeletonRow`, `SkeletonWaterfall` | Loading placeholders |
| `toSpan`, `formatSpanAttributes`, `ATTR_LABELS` | Convert API spans to the UI `Span` type and label their attributes |

**Shared components:** `PageHeader`, `PanelCard`, `DetailDrawer`, `CopyId`, `JsonInspector`, `StatusPill`, `WaterfallTimeline`.

**Data:** `useTraceList` (50 traces, refetch 60s while streaming), `useTraceSpans`, `useEvaluateTraceSuite`. Search, model, and time range are filtered in the browser over those 50 traces.

**Refactor notes:** `FormattedMarkdownText` and `formatInlineMarkdown` are duplicated in the workflow detail page.

### 4.3 Clusters — `/clusters`

File: [`routes/clusters.tsx`](../../frontend/src/routes/clusters.tsx) (1,562 lines)

**Shows:** groups of similar failing traces. A header with a pipeline stepper (6 stages) and a refresh button, an error-density heatmap strip, a KPI row, then five tabs:

| Tab | Content |
|---|---|
| Clusters | `ClusterCharts` (sunburst + infra breakdown), then cluster cards that expand to show member traces |
| Visual graph | Switch between `TopologicalForceGraph` and `SpatialScatterPlot`, with full-screen mode and a legend |
| Unique errors | List of one-off errors that did not fit a cluster |
| Traces | Filterable trace table (all / errors only, plus search) |
| Pipeline | Pipeline run status and model/operation distributions |

A slide-out drawer shows a trace's detail, its failure facet, a span waterfall, and a "send to Auto-Fix" button.

**Inside the file:** one component, `ClustersV2Page`, holding all of the above with about 25 `useState` values. The page's response types (`ClusterStatus`, `ClusterSummary`, `TraceSummary`, `TraceDetail`, `SpanDetail`, `ClusterStats`, and others) are declared in this file.

**Shared components:** `ClusterCharts`, `TopologicalForceGraph`, `SpatialScatterPlot`, `popVar`. It does not use `PageHeader`, `PanelCard`, `DetailDrawer`, or `WaterfallTimeline`; it builds its own versions of each.

**Data:** this is the only page that does not use React Query. It calls `apiFetch` directly and keeps results in `useState`, with its own `setInterval` polling:

`/api/clusters/status`, `/api/clusters`, `/api/clusters/unique-errors`, `/api/clusters/stats`, `/api/clusters/traces`, `/api/clusters/points`, `/api/clusters/graph`, `/api/clusters/refresh` (POST), `/api/clusters/traces/:id`, `/api/clusters/traces/:id/spans`, `/api/clusters/:id/traces`, and `bridgeClusterToAutoFix` (`/api/clusters/auto-fix`).

**Leaves the page:** "send to Auto-Fix" writes `sessionStorage["cluster_autofix_bridge"]` and navigates to `/evaluations?trace_id=…&source=cluster_anomaly` (see section 4.5).

**Refactor notes**

- Split by tab: each of the five tabs and the trace drawer is a natural component.
- Move data loading to query hooks and the types to `api/client.ts`, matching every other page.
- The drawer and the span waterfall duplicate `DetailDrawer` and `WaterfallTimeline`.
- The cluster chart files contain many hard-coded hex colors (54 in `ClusterCharts.tsx`, 27 in `SpatialScatterPlot.tsx`, 24 in `TopologicalForceGraph.tsx`, 12 in the route) instead of theme variables, so they do not follow light mode.

### 4.4 Token Economics — `/tokens`

File: [`routes/tokens.tsx`](../../frontend/src/routes/tokens.tsx) (1,604 lines)

**Shows:** where tokens are wasted. From top to bottom: 5 KPI cards (tokens analyzed, avoidable waste, efficiency score, cache hit rate, active anomalies), three breakdown panels (token allocation, detector anomalies, model distribution), top affected workflows, a trace lookup with a span execution tree, and a catalog of all detected anomalies with filters.

**Inside the file**

| Local component | Role |
|---|---|
| `TokenEfficiencyPage` | The page. State: time window, detector type filter, severity filter, search, active trace, selected span |
| `WorkflowRow` | One row in "top affected workflows" |
| `FindingCard` | One anomaly card, with the "send to Auto-Fix" button |
| `TraceInspectorPanel` | Span tree on the left, root causes on the right, for one trace |
| `SpanTreeNodeRow`, `SpanDetailBody` | A row in the span tree, and the drawer body for a span |
| `WorkflowBulkDiagnosisModal` | Whole-workflow diagnosis: summary, execution path, pinpointed issues, fix blueprint |
| `SeverityChip`, `getDetectorBadge`, `getSeverityClass`, `formatTokens`, `flattenTreeNodes` | Small helpers |

**Shared components:** `PageHeader`, `PanelCard`, `DetailDrawer`, `CopyId`, `StatusPill`.

**Data:** `useTokenBreakdown`, `useTokenFindings`, `useTraceTokenFindings`, `useWorkflowBulkDiagnosis`, `useBridgeTokenFindingToAutoFix`.

**Leaves the page:** two hand-offs to Auto-Fix (see section 4.5):

- One finding: writes `sessionStorage["token_autofix_bridge"]`, navigates with `source=token_efficiency`.
- Bulk diagnosis: writes `sessionStorage["token_autofix_bulk_bridge"]`, navigates with `source=token_efficiency_bulk`.

**Refactor notes**

- `getDetectorBadge` duplicates the job of `lib/detector-colors.ts`, which Auto-Fix and Judges already use.
- The file splits cleanly into: KPI row, breakdown panels, workflows table, trace inspector, findings catalog, bulk diagnosis modal.

### 4.5 Auto-Fix — `/evaluations`

File: [`routes/evaluations.tsx`](../../frontend/src/routes/evaluations.tsx) (3,395 lines — the largest file in the frontend)

**Shows:** the fix pipeline. The user scans traces with judges and detectors, gets "remediation cards" for each problem, and walks each card through the stages below.

```
Propose fix  →  Verify (live streamed log)  →  Approve & apply  →  Generate PR
```

Page sections, top to bottom:

| Section | Content |
|---|---|
| Header | Title ("Auto-Fix Studio"), fix agent status, GitOps target |
| Remediation context strip | Shown when the user arrived from Tokens or Clusters; says where the findings came from |
| Scan configuration | Trace count, service filter, status filter, target trace ID, evaluator package picker |
| KPI bar | 4 summary cards for the last scan |
| Sequential runner console | Live progress when "run all one by one" is active |
| Fix cards | Either `MasterCardFileGroup` cards (batch mode) or single cards. Each single card has a stage progress bar, a diagnosis summary, three tabs (code diff, verification, logs), and one "next step" button |
| Session history | Saved fix attempts, loaded from the backend |
| Past executions | Collapsible list of scanned traces with judge badges |
| Modals | Evaluator selection, judge evaluation breakdown, agent inspection |

**Inside the file**

| Local component | Role |
|---|---|
| `AutoFixPage` | Lines 187–3,088. One component containing everything above |
| `EvaluatorsSelectionModal` | Checklist of judges and detectors with presets |
| `ExpandableText` | "Show more" text |
| `humanizeCategory`, `toDisplayText` | Formatters, also passed as props into `MasterCardFileGroup` |

**Shared components:** `PageHeader`, `PanelCard`, `LiveDot`, `VerificationPanel`, `MasterCardFileGroup`, `detectorBadgeStyle`.

**Data:** 16 query hooks (`useBatchEvaluation`, `useAgentsList`, `useGitOpsStatus`, `useGitOpsAgentStatus`, `useProposeGitOpsFix`, `useVerifyGitOpsFix`, `useApplyGitOpsFix`, `useGenerateGitOpsPr`, `useBulkApplyGitOpsFix`, `useUpdateAgent`, the four `…AutoFixHistory` hooks, `useJudgesList`, `useDetectorsList`), plus direct calls to `api.proposeGitOpsFix`, `api.batchProposeGitOpsFix`, and `verifyGitOpsFixStream` (a streamed response read chunk by chunk).

**State:** about 40 `useState` values in `AutoFixPage`. The two that drive the pipeline:

- `gitopsCardStates` — one entry per card, tracking `proposing → proposal → verifying → verification → applying → result → pr_result`.
- `fileGroupMap` — groups cards that fix the same file so they can be verified together.

**Arrives from other pages:** the route accepts `?trace_id=` and `?source=`. On load it reads and then deletes three `sessionStorage` keys:

| Key | Written by | Carries |
|---|---|---|
| `token_autofix_bridge` | Tokens (single finding) | trace ID, proposal, failing component, the finding |
| `token_autofix_bulk_bridge` | Tokens (bulk diagnosis) | trace ID, list of issues |
| `cluster_autofix_bridge` | Clusters | trace ID, proposal, failing component, cluster context |

**Refactor notes**

- This is the highest-value file to split. Natural pieces: scan configuration, KPI bar, single fix card (with its three tabs and next-step button), session history, past executions, the two inline modals.
- The pipeline state (`gitopsCardStates`, `fileGroupMap`, and the `handle…` functions) is a good candidate for one custom hook or reducer, so the cards become plain display components.
- The `sessionStorage` hand-off has no shared type: writers and reader agree on the shape only by convention, and the navigations use `as any` / `as never` to get past the route's search type.
- 69 uses of `any` in this file, 16 more in the two `autofix/` components.
- The URL is `/evaluations` but the sidebar and page title say "Auto-Fix".

### 4.6 Judges — `/judges`

File: [`routes/judges.tsx`](../../frontend/src/routes/judges.tsx) (1,484 lines)

**Shows:** two grids — LLM judges and token-efficiency detectors — with a filter toolbar (suite, provider, output type, detector kind). Judges can be created, test-run, and deleted.

**Inside the file**

| Local component | Role |
|---|---|
| `Judges` | The page. State: suite switcher, type filter, provider filter, detector filter |
| `TokenDetectorCard` | One detector card: trigger condition, spend model, links to Tokens and Auto-Fix |
| `EvalModal` | Test-run a judge on a prompt and response, with optional API key override |
| `CreateJudgeModal` | Lines 871–1,484. Provider pick, credential save and test, name, model, output type, score range, instructions |
| `SkeletonCard`, `getProviderStyle`, `getProviderDisplayName`, `PROVIDER_COLORS` | Helpers |

**Shared components:** `PageHeader`, `PanelCard`, `LiveDot`, `detectorBadgeStyle`.

**Data:** `useJudgesList`, `useJudgeProviders`, `useDetectorsList`, `useCreateJudge`, `useEvalJudge`, `useDeleteJudge`, `useSaveCredentials`, `useTestProviderCredentials`.

**Refactor notes**

- `CreateJudgeModal` is 600+ lines with about 20 `useState` values; it is a form that would suit `react-hook-form` + `zod`, both already installed and not used by any page.
- Provider colors are hard-coded hex values (19 in this file).
- Reads the global search filter while the top bar is hidden (see section 2).

### 4.7 Datasets — `/datasets`

File: [`routes/datasets.tsx`](../../frontend/src/routes/datasets.tsx) (1,256 lines)

**Shows:** a grid of dataset cards with search. A dataset opens a drawer listing its records; a record opens a modal with three tabs (conversation, properties, raw JSON). Datasets can be created, exported as JSONL, and deleted; records can be added.

**Inside the file**

| Local component | Role |
|---|---|
| `Datasets` | The page |
| `DatasetCard` | One card with export and delete |
| `RecordsDrawer` | Record list for one dataset |
| `RecordDetailsModal` | Record viewer with the three tabs |
| `AddRecordModal`, `CreateDatasetModal` | Forms |
| `ExpandableText`, `SkeletonCard`, `formatDate`, `extractRecordInfo` | Helpers |

**Shared components:** `PageHeader`, `PanelCard`.

**Data:** `useDatasetsList`, `useDatasetRecords`, `useCreateDataset`, `useDeleteDataset`, `useCreateRecord`, `useExportDataset`.

**Refactor notes:** builds its own drawer and modals. `RecordDetailsModal`'s conversation view overlaps with `TranscriptView`.

### 4.8 Workflows list — `/workflows`

File: [`routes/workflows.index.tsx`](../../frontend/src/routes/workflows.index.tsx) (255 lines)

**Shows:** executions grouped by workflow name. Each group is a card with a health grade and its executions, each linking to the detail page.

**Inside the file:** `WorkflowsList` (the page), `SkeletonWorkflowCard`, `gradeFor` (turns an error count into good / average / bad), `WorkflowGroup` type.

**Shared components:** `PageHeader`, `PanelCard`, `StatusPill`, `GradeBadge`.

**Data:** `useWorkflowList` (refetch 60s while streaming). Search and time range are filtered in the browser.

### 4.9 Workflow detail — `/workflows/$executionId`

File: [`routes/workflows.$executionId.tsx`](../../frontend/src/routes/workflows.$executionId.tsx) (595 lines)

**Shows:** one execution. Left column: agent hand-off graph, activity timeline, event history. Right column: execution info, failure cause (when failed), span inspector, workflow output, and a card to evaluate the execution with a judge.

**Inside the file**

| Local component | Role |
|---|---|
| `WorkflowDetail` | The page |
| `FailureCauseInspector` | Error message and stack trace with copy button |
| `WorkflowEvaluatorCard` | Pick a judge, run it, show the result |
| `FormattedMarkdownText`, `formatInlineMarkdown` | Same code as in `traces.tsx` |
| `SkeletonGraph`, `SkeletonTimeline`, `SkeletonEvents` | Loading placeholders |

**Shared components:** `PageHeader`, `PanelCard`, `StatusPill`, `JsonInspector`, `AgentFlowGraph`, `AgentSwimlane`.

**Data:** `useWorkflowDetail`, `useJudgesList`, `useEvaluateWorkflowExecution`.

**Refactor notes:** `WorkflowEvaluatorCard` here and `TraceSuiteEvaluatorCard` in `traces.tsx` do nearly the same job and share the duplicated markdown renderer.

### 4.10 Campaigns — `/campaigns` (beta)

File: [`routes/campaigns.tsx`](../../frontend/src/routes/campaigns.tsx) (753 lines)

**Shows:** evaluation campaign cards with status filter tabs, a progress bar per campaign, a create form, and a drawer of a campaign's events.

**Inside the file:** `Campaigns` (the page), `CampaignCard`, `ProgressBar`, `EventsDrawer`, `CreateCampaignModal`, `SkeletonCard`, `progressPct`, `formatDate`.

**Shared components:** `PageHeader`, `PanelCard`, `StatusPill`, `LiveDot`.

**Data:** `useCampaignsList`, `useCampaignEvents`, `useCreateCampaign`, `useDeleteCampaign`, `useJudgesList`.

### 4.11 Live Feed — `/live-feed` (beta)

File: [`routes/live-feed.tsx`](../../frontend/src/routes/live-feed.tsx) (437 lines)

**Shows:** a table of chat completion events that updates every 2.2 seconds, with filter chips. Clicking a row opens a drawer with the transcript, token donut, extra fields, and a "run judge" action.

**Inside the file:** `LiveFeed` (the page), `EventDrawer`.

**Shared components:** `PageHeader`, `DetailDrawer`, `FilterBar`, `CopyId`, `JsonInspector`, `LiveDot`, `ScoreGauge`, `StatusPill`, `TokenDonut`, `TranscriptView`.

**Data:** `useEventStream` (real events, mock fallback), `useJudgesList`, `useEvalJudge`.

**Refactor notes:** the drawer's transcript comes from the mock function `eventDetail`, not from the backend, even though `api.eventDetail` exists. `useEventsSearch` in `queries.ts` does the same polling as `useEventStream` and is unused.

### 4.12 Logs — `/logs` (beta)

File: [`routes/logs.tsx`](../../frontend/src/routes/logs.tsx) (96 lines)

**Shows:** a terminal-style log list with a severity filter; clicking a line expands its JSON.

**Inside the file:** `Logs` (the page), `SEV` color map.

**Shared components:** `PageHeader`, `JsonInspector`, `LiveDot`.

**Data:** `useLogList` (refetch 10s while streaming).

---

## 5. Data layer

### [`api/client.ts`](../../frontend/src/api/client.ts) (1,840 lines)

| Part | Content |
|---|---|
| `apiFetch` | The single fetch wrapper. Adds the base URL and turns error responses into `Error` |
| `api` object | About 50 endpoint methods (lines 261–677) |
| Standalone functions | A second set of exported functions further down the file. Several repeat methods already on `api` (`evaluateTraceSuite`, `runBatchEvaluation`, `fetchAgentsList`, `fetchAgentConfig`, `updateAgentConfig`, and the GitOps functions) |
| `verifyGitOpsFixStream` | The only streamed call; calls `fetch` directly and reads the response chunk by chunk |
| Types | About 100 `Api…` response and request interfaces |

Endpoint groups: `/api/health`, `/api/overview`, `/api/traces`, `/api/workflows`, `/api/logs`, `/api/events`, `/api/judges`, `/api/campaigns`, `/api/datasets`, `/api/evaluations`, `/api/agents`, `/api/gitops`, `/api/tokens`, `/api/clusters/auto-fix`, `/api/autofix/history`. The other `/api/clusters/*` endpoints are called from `routes/clusters.tsx`, not from this file.

### [`api/queries.ts`](../../frontend/src/api/queries.ts) (703 lines)

About 60 hooks. Query keys come from a `queryKeys` object for the older hooks and are written inline (`["tokens", …]`, `["gitops", …]`, `["agents", …]`, `["autofix-history", …]`) for the newer ones.

| Group | Hooks | Polling |
|---|---|---|
| Overview | `useOverview` | 90s while streaming |
| Traces | `useTraceList`, `useTraceSpans`, `useEvaluateTraceSuite` | 60s while streaming |
| Workflows | `useWorkflowList`, `useWorkflowDetail`, `useEvaluateWorkflowExecution` | 60s while streaming |
| Logs | `useLogList` | 10s while streaming |
| Judges | `useJudgesList`, `useJudgeProviders`, `useDetectorsList`, `useCreateJudge`, `useEvalJudge`, `useDeleteJudge`, `useSaveCredentials`, `useTestProviderCredentials` | 60s always |
| Campaigns | `useCampaignsList`, `useCampaignEvents`, `useCreateCampaign`, `useDeleteCampaign` | 60s always |
| Datasets | `useDatasetsList`, `useDatasetRecords`, `useCreateDataset`, `useDeleteDataset`, `useCreateRecord`, `useExportDataset` | 60s always |
| Auto-Fix | `useBatchEvaluation`, `useAgentsList`, `useUpdateAgent`, `useGitOpsStatus`, `useGitOpsAgentStatus`, `useProposeGitOpsFix`, `useVerifyGitOpsFix`, `useApplyGitOpsFix`, `useGenerateGitOpsPr`, `useBulkApplyGitOpsFix` | none |
| Auto-Fix history | `useAutoFixHistory`, `useCreateAutoFixHistory`, `useUpdateAutoFixHistory`, `useDeleteAutoFixHistory` | 15s always |
| Tokens | `useTokenBreakdown`, `useTokenFindings`, `useTraceTokenFindings`, `useWorkflowBulkDiagnosis`, `useBridgeTokenFindingToAutoFix` | none |

Hooks that no page uses: `useHealth`, `useWorkflowMetrics`, `useTraceDetail`, `useCampaignDetail`, `useCampaignStatus`, `useDatasetDetail`, `useJudgeDetail`, `useEventsSearch`, `useAgentDetail`, `useTokenFindingDetail`.

`useGitOpsStatus` and `useGitOpsAgentStatus` call the same endpoint (`/api/gitops/agent-status`) under two different cache keys, so Auto-Fix fetches it twice.

---

## 6. Refactor findings

### Biggest files

| File | Lines | Why it is large |
|---|---:|---|
| `routes/evaluations.tsx` | 3,395 | One 2,900-line component with about 40 state values |
| `api/client.ts` | 1,840 | Every endpoint and every type in one file |
| `routes/tokens.tsx` | 1,604 | Page plus 7 local components |
| `components/clusters/ClusterCharts.tsx` | 1,594 | 7 local components and a color system |
| `routes/clusters.tsx` | 1,562 | One component, 5 tabs, a drawer, own data fetching |
| `routes/judges.tsx` | 1,484 | Includes a 600-line create form |
| `routes/datasets.tsx` | 1,256 | Page plus drawer and 3 modals |

### Duplicated code

| What | Where |
|---|---|
| `FormattedMarkdownText` + `formatInlineMarkdown` | `traces.tsx`, `workflows.$executionId.tsx` |
| Judge evaluator card | `TraceSuiteEvaluatorCard` (`traces.tsx`), `WorkflowEvaluatorCard` (`workflows.$executionId.tsx`) |
| `ExpandableText` | `evaluations.tsx`, `datasets.tsx` |
| `SkeletonCard` | `index.tsx`, `judges.tsx`, `datasets.tsx`, `campaigns.tsx` |
| `formatDate` | `datasets.tsx`, `campaigns.tsx` |
| Hand-built modal (backdrop + box + header + footer) | `judges.tsx` ×2, `datasets.tsx` ×3, `campaigns.tsx`, `tokens.tsx`, `evaluations.tsx` ×3, `ClusterCharts.tsx` ×3 |
| Hand-built drawer instead of `DetailDrawer` | `clusters.tsx`, `datasets.tsx`, `campaigns.tsx` |
| Hand-built span waterfall instead of `WaterfallTimeline` | `clusters.tsx` |
| Detector badge colors | `getDetectorBadge` in `tokens.tsx` vs `lib/detector-colors.ts` |
| API functions | `api.x` methods and standalone copies in `client.ts` |

### Unused code

| What | Where |
|---|---|
| The whole shadcn/ui kit as far as the app is concerned | `components/ui/` (46 files) |
| `ClusterScatterPlot` | `components/clusters/` |
| `ExecutionScrubber`, `HeartbeatCard`, `AgentHealthPanel` (the component, not `GradeBadge`) | `components/workflows/` |
| `useLogStream` | `hooks/use-stream.ts` |
| 10 query hooks | listed in section 5 |
| Most of the mock data | `mocks/observability.ts` |
| Installed but not imported by app code: `@hookform/resolvers`, `zod`, `date-fns`, `d3-force`, `@tanstack/react-virtual`; and used only inside `components/ui/`: `react-hook-form`, `sonner`, `vaul`, `cmdk`, `embla-carousel-react`, `react-day-picker`, `react-resizable-panels`, `input-otp`, and the Radix packages | `package.json` |

### Inconsistencies

| Topic | Detail |
|---|---|
| Data fetching | Clusters uses `apiFetch` + `useState` + `setInterval`; every other page uses React Query hooks |
| Type location | Clusters declares its API types in the route file; every other page takes them from `api/client.ts` |
| Page chrome | Clusters does not use `PageHeader` or `PanelCard` |
| Colors | Cluster components and Judges use hard-coded hex values; the rest use theme variables |
| Cross-page hand-off | Three untyped `sessionStorage` keys plus URL params cast with `as any` |
| Global filters | Hidden on 4 pages; Judges still reads the hidden search value; `env` does nothing |
| Backend port default | `8001` in `api/client.ts`, `8000` in the text shown on Overview |
| Naming | `/evaluations` is the Auto-Fix page; the Tokens page component is `TokenEfficiencyPage` while the sidebar says "Token Economics" |
| Query keys | Half from the `queryKeys` object, half written inline |
| Lock files | Both `bun.lock` and `package-lock.json` are committed |
| Type safety | 69 `any` in `evaluations.tsx`, 10 in `MasterCardFileGroup.tsx`, 7 in `tokens.tsx`, 6 in `VerificationPanel.tsx` |
| Docs | `docs/frontend/FRONTEND_ARCHITECTURE.md` is the original build prompt and describes pages and tabs that do not exist (workers, schedules, deployments, workflow sub-tabs) |
| Tests | None |

### Suggested order of work

1. **Decide on `components/ui/`**: adopt it or delete it. Every modal, drawer, tab, and button decision after this depends on the answer.
2. **Extract the shared pieces that are duplicated today**: one `Modal`, the markdown renderer, `ExpandableText`, `SkeletonCard`, `formatDate`, one judge evaluator card. This shrinks every page before any page is split.
3. **Delete unused code**: the unused components, hooks, mock data, and dependencies listed above.
4. **Split `api/client.ts`** by domain (traces, workflows, judges, datasets, campaigns, tokens, gitops, clusters, autofix-history), remove the duplicate functions, and move the Clusters calls and types into it with query hooks.
5. **Split the large pages**, in order of size: Auto-Fix, Tokens, Clusters, Judges, Datasets. For Auto-Fix, move the pipeline state into a hook first, then cut the JSX.
6. **Type the Auto-Fix hand-off**: one shared type and one helper for writing and reading the three `sessionStorage` keys, and proper search-param types on the route.
7. **Tidy the shell**: resolve the hidden top bar, the unused `env` filter, and the port mismatch.
