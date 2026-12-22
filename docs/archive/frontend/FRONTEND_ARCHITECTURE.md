# Mistral Watch

Here's the complete, ready-to-paste prompt — everything between the line and the end:

Build Obsidian Console, a dark-mode, data-dense observability platform for monitoring, debugging, and evaluating LLM traffic running on the Mistral AI API. This is an internal tool for AI/ML engineers, so prioritize information density, fast scanning, and graphical representations of data over marketing polish — think Datadog / Grafana / Honeycomb, but themed around Mistral's product surface (chat completions, traces/spans, judges, datasets, campaigns, workflows).

1. Visual Design System

Theme: Darkest mode, not a soft dark gray — near-black with pop-color accents that read like a mission control screen.

Base background: #08090C (app shell) → #0F1117 (panels) → #161822 (cards) — three-layer elevation system, each layer barely lighter than the one below it.

Borders: #1F2230 hairlines, 1px, low-contrast — let the glow of data do the work, not chrome.

Primary accent (brand/actions/links): electric amber-orange #FF7000 (Mistral's signature color) — use for primary buttons, active nav state, and key metric highlights.

Secondary pop palette for data visualization, each mapped to a consistent semantic meaning used everywhere in the app:

Latency / performance → cyan #22D3EE

Token usage / cost → violet #A78BFA

Success / passed judge / healthy → lime #A3E635

Warnings / degraded → amber #FBBF24

Errors / failed judge / anomalies → hot pink-red #FB4570

Neutral/secondary series → slate #64748B

Typography: a technical sans (Inter or Geist) for UI text, and a monospace (JetBrains Mono or IBM Plex Mono) for all IDs, token counts, model names, JSON payloads, and timestamps — this mono/sans contrast is core to the "observability tool" feel.

Glow, not gradients-for-decoration: give key numbers and active states a soft box-shadow glow in their accent color (e.g., a live-streaming badge pulses cyan). Avoid heavy skeuomorphism — glassmorphism cards with subtle backdrop-blur and 4–8% white borders are fine, gratuitous drop shadows are not.

Charts should never use default library colors — every chart, sparkline, and heatmap must pull from the accent palette above so the whole app feels like one coherent instrument panel.

Motion: numbers count up on load, sparklines draw themselves in, live feed rows slide in from the top with a brief highlight flash — the app should feel alive, since it's visualizing a live API surface.

2. Information Architecture (left rail navigation)

A collapsible left sidebar with icon + label nav, grouped into three sections, mirroring Mistral's Observability API surface:

Monitor

Overview (dashboard)

Live Feed (Chat Completion Events)

Traces

Logs

Evaluate

Judges

Campaigns

Datasets

Automate

Workflows

Top bar: global search (search by event/trace/correlation ID), environment/workspace switcher, model filter chip, live "streaming" toggle with a pulsing dot, and a date-range picker (Last 1h / 24h / 7d / 30d / custom).

3. Page-by-Page Spec

A. Overview Dashboard

The graphical showcase page — this is what should look best in a screenshot.

Top row of 4 glowing KPI cards with animated count-up + mini sparkline: Total Requests, Avg Latency (p50/p95/p99 toggle), Total Tokens (input/output stacked), Judge Pass Rate.

Large request volume over time area chart (stacked by model: mistral-large, mistral-small, mistral-medium, etc.), each model a distinct pop color, with a brush/zoom control underneath.

Token usage breakdown — a radial/donut chart split input vs. output tokens, next to a horizontal bar chart of top models by token consumption.

Latency distribution — a histogram or ridgeline chart showing p50/p95/p99 bands, color-coded cyan → amber → pink as latency worsens.

Live event ticker — a compact auto-scrolling strip along the bottom showing the newest chat completion events streaming in (model, tokens, latency, status dot), clicking one deep-links to the event detail drawer.

Judge score heatmap — a grid (judges × time buckets) showing pass-rate intensity, hot pink for failing clusters, lime for healthy.

Active multi-agent workflows strip — a row of live mini agent-graph thumbnails (small force-directed previews, animated pulse on active nodes) for currently-running workflow executions, each clickable straight into the full Agent Graph view described in section H.

B. Live Feed (/v1/observability/chat-completion-events/search)

A filterable, virtualized table/feed of chat completion events. Each row: event_id (mono, truncated + copy button), model, correlation_id, nb_messages, nb_input_tokens, nb_output_tokens, enabled_tools chips, created_at (relative time), and a colored status pill.

Filter bar built around the API's FilterPayload search params: filter by model, date range, token count ranges, correlation_id.

A "search-ids" fast mode toggle for bulk ID-only export.

Clicking a row opens a right-side detail drawer (not a full navigation) showing:

Full request_messages / response_messages transcript rendered as a chat bubble UI (system/user/assistant/tool roles color-coded)

chat_transcription_events if audio is involved (waveform icon + audio_url playback)

Token usage donut (input vs output) for that single event

extra_fields as a key-value inspector panel

A "Find Similar Events" button (/similar-events) that shows a small cluster/scatter graphic of nearby events

A "Run Live Judge" action that lets the user pick a saved judge or define one ad hoc, then streams back analysis (reasoning text) and answer (score/classification) into an animated result card

C. Traces & Spans

A waterfall/flame-graph visualization (like Jaeger/Honeycomb) showing nested spans within a trace — horizontal bars, width = duration, color = span type, with a timeline ruler on top.

Clicking a span opens a side panel with span metadata, inputs/outputs, and linked chat-completion event.

A traces table view as an alternate mode (trace id, root span, duration, span count, status) with sort/filter.

D. Logs

A dense, monospace, terminal-style log stream with severity color-coding (info=slate, warn=amber, error=pink), collapsible JSON payloads, and a live-tail toggle with the pulsing-dot indicator used elsewhere in the app.

E. Judges (/v1/observability/judges)

Grid of judge cards: name, description, model_name badge, output type (Classification/Regression) shown as a small icon, pass-rate sparkline.

Judge Builder panel (create/update): name, description, instructions (textarea), model_name selector, output type toggle (Classification → chip list of labeled options; Regression → min/max range), tools multiselect.

Live Judging playground: paste/select a conversation, run the judge, animate in the analysis text (typewriter effect) and the answer as a big colored score badge or gauge chart.

Delete/update actions with confirm dialogs.

F. Campaigns

Card-based list of evaluation campaigns showing progress bars, judge(s) attached, dataset attached, pass/fail donut per campaign, and a status badge (running/completed/scheduled) with the pulsing-dot for "running."

G. Datasets & Records

Dataset list as cards (record count, created date, linked campaigns).

Drilling into a dataset shows a spreadsheet-like virtualized table of records with inline expand for full message content, tagging, and a "send to campaign" bulk action bar.

H. Workflows — Multi-Agent Observability (flagship page)

Mistral Workflows are the durable orchestration layer for multi-agent pipelines with hand-offs and shared state, and every workflow execution automatically emits OpenTelemetry traces (spans, timings, attributes) plus a chronological event log. This should be the most visually ambitious page in the app — the "wow" screen.

Sub-tabs: Runs, Executions, Agent Graph, Schedules, Workers, Metrics, Events, Deployments.

Executions list

Table of executions: execution_id (mono, copyable), workflow name, status pill (RUNNING pulsing cyan / COMPLETED lime / FAILED pink / CANCELED slate / TERMINATED amber / TIMED_OUT amber / RETRYING_AFTER_ERROR amber-pulsing / CONTINUED_AS_NEW violet), start time, duration, activity count, error count.

Filters for status, workflow name, date range — reuse the global <FilterBar> primitive.

Each execution also shows its runs as a small nested indicator (most executions = 1 run; if reset occurred, expand to show run history as a sub-timeline).

Agent Graph — the flagship visualization Clicking into an execution opens a full-screen live agent orchestration graph:

A force-directed / DAG node graph where every agent and activity in the workflow is a node, and hand-offs between agents are directed, animated edges (a pulse of light travels along the edge in the direction of the hand-off, in that agent's assigned pop-color).

Each agent node is a glowing card-in-graph showing: agent name, current status (idle/running/waiting/done/error — shown via node border color + pulsing ring while active), model used, token count so far, and a mini elapsed-time counter.

Shared state is visualized as a small central "state store" node that agents read from / write to — edges into and out of it animate on read/write events, and clicking it opens a JSON inspector of current shared state at that point in time.

A scrubber/timeline control below the graph lets you replay the execution step-by-step (like a video scrubber) — dragging it highlights which agent was active, what hand-offs fired, and what state changed at that timestamp, sourced from the workflow's event history.

Side panel on node click: that agent/activity's OTel span detail — duration, attributes, retries, linked chat-completion event_id (deep-links back to the Live Feed detail drawer), and any errors with stack traces.

A collapsed "swimlane" alternate view: one horizontal lane per agent, activities as colored blocks along a shared time axis (Gantt-style), useful for spotting bottlenecks and idle gaps between hand-offs.

Events tab

Chronological, filterable event log per execution (include_internal_events toggle to hide/show system/Temporal-internal events), rendered as a vertical timeline with icons per event type (agent started, hand-off, activity completed, retry, error, state updated) — visually consistent with the Agent Graph's color coding so users can cross-reference instantly.

Metrics tab

Line/area charts for throughput, error rate, retry rate, and duration percentiles per workflow — same accent-color language as the Overview page.

A per-agent performance breakdown: horizontal bar chart ranking agents by avg duration, token usage, and error rate, so users can spot which agent in a multi-agent chain is the bottleneck.

Runs

List of run attempts within an execution (relevant when a workflow was reset) with a small branch-diagram showing where history diverged.

Workers

Grid of worker "heartbeat" cards, green pulse if alive, pink if stalled, with current agent/activity assignment shown on each card.

Schedules

Calendar/cron-style list with next-run countdown chips and a toggle for one-shot vs recurring.

Deployments

List of deployed workflow versions with status, rollout progress bar, and quick rollback action.

4. Components to build as reusable primitives

<KpiCard glow="cyan|violet|amber|pink|lime"> — animated stat with sparkline

<StatusPill status="success|warning|error|running"> with pulsing-dot variant for "running/live"

<Sparkline data seriesColor>

<TokenDonut input output>

<WaterfallTimeline spans>

<TranscriptView messages> — chat bubble renderer with role-based coloring

<JsonInspector data> — collapsible mono key-value viewer

<FilterBar> — pill-based filter chips matching the API's FilterPayload shape (field, op, value)

<DetailDrawer> — slide-in right panel used across Feed/Traces/Judges

<ScoreGauge value min max> — for judge regression outputs

<LiveDot> — the reusable pulsing status indicator

<AgentFlowGraph nodes edges sharedState activeAgentId> — force-directed multi-agent DAG with animated hand-off edges, pulsing active-node rings, and a clickable shared-state node

<AgentSwimlane agents activities> — Gantt-style per-agent lane view, alternate mode for the Agent Graph

<ExecutionScrubber events onScrub> — timeline scrubber that replays an execution's event history and drives <AgentFlowGraph> state

<HeartbeatCard worker status assignment> — worker health card with alive/stalled pulse

5. Data layer

Mock realistic data shaped exactly like these Mistral Observability API responses so the UI can later be wired to the real API with no restructuring:

POST /v1/observability/chat-completion-events/search → completion_events (event_id, model, correlation_id, nb_messages, nb_input_tokens, nb_output_tokens, created_at, enabled_tools, extra_fields)

GET /v1/observability/chat-completion-events/{event_id} → full transcript (request_messages, response_messages, chat_transcription_events)

GET /v1/observability/chat-completion-events/{event_id}/similar-events

POST /v1/observability/chat-completion-events/{event_id}/live-judging → { analysis, answer }

GET /v1/observability/judges, POST/PUT/DELETE /v1/observability/judges/{judge_id} (name, description, instructions, model_name, output: classification|regression, tools)

POST /v1/observability/judges/{judge_id}/live-judging

Observability Campaigns, Datasets, Datasets Records, Logs, Spans, Traces

Workflows: Runs, Executions (execution_id, status: RUNNING/COMPLETED/FAILED/CANCELED/TERMINATED/TIMED_OUT/RETRYING_AFTER_ERROR/CONTINUED_AS_NEW), Schedules, Workers, Metrics, Events, Deployments

Workflow execution OpenTelemetry trace data: raw trace (spans, timings, attributes) via get_workflow_execution_trace_otel, high-level get_workflow_execution_trace_summary (duration, activity count, errors), and chronological get_workflow_execution_trace_events (with include_internal_events toggle) — model each span/event with an agent_name or activity_name, parent_span_id (to build the hand-off graph), status, duration, token usage if it wraps a chat completion, and linkage to the underlying chat-completion event_id

Mock at least one realistic multi-agent execution (e.g., a "researcher → writer → critic" hand-off chain with a shared-state read/write in between) so the Agent Graph page has a genuinely interesting live example instead of a trivial single-node case

Use a typed mock data generator (TypeScript interfaces matching the above shapes) with realistic streaming behavior — new mock events should append every few seconds on the Live Feed and Overview ticker to sell the "real-time observability" feeling.

6. Tech

React + TypeScript + Tailwind, shadcn/ui components restyled to the dark palette above, Recharts (or visx) for all charts, framer-motion for the count-up/slide-in/pulse animations. Fully responsive but optimized for wide desktop monitors first, since this is a monitoring tool.

The file is also saved at /mnt/user-data/outputs/mistral-observability-lovable-prompt.md if you'd rather download and copy from there.

This project was built with [Lovable](https://lovable.dev).

## Build with Lovable

Continue developing this project in the [Lovable editor](https://lovable.dev/projects/779fb036-bbc5-440f-9ac0-dad77af38676).

- **Ship faster**: describe what you want to build and Lovable handles the code.
- **Stay in sync**: every change made in Lovable is committed straight to this repository.
- **Full ownership**: this code is yours. Push to `main` on GitHub and your changes sync back into Lovable, ready for your next prompt.

## Development

Prefer working locally? You need Node.js and npm — [install with nvm](https://github.com/nvm-sh/nvm#installing-and-updating).

```sh
git clone <this-repository-url>
cd <repository-name>
npm i
npm run dev
```
