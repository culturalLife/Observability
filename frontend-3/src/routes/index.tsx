/**
 * routes/index.tsx
 * -----------------
 * Overview: the health of all traffic at a glance.
 *
 * Layout:
 *   1. Golden signals — traffic, latency, tokens, errors — with a strip of secondary counts
 *   2. Two independent columns, so panels of different heights never leave gaps:
 *        main  — request volume, latency + runs by project side by side, projects
 *        rail  — token usage, recent traces, workflow executions
 */

import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useMemo, useState, type ReactNode } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { PageHeader } from "@/components/layout/AppShell";
import { cn } from "@/lib/utils";
import {
  CountUp,
  KpiCard,
  PanelCard,
  Segmented,
  StatusPill,
  TokenDonut,
  axisProps,
  fmtMs,
  RelTime,
  tooltipProps,
} from "@/components/shared/primitives";
import { WorkflowRiskMap } from "@/components/projects/ProjectCharts";
import { OutcomeTrend, ProjectHealth } from "@/components/projects/ProjectHealth";
import { HEALTH_SEVERITY, workflowHealth, workflowLabel } from "@/lib/projects";
import { modelColor } from "@/lib/model-colors";
import { useOverview, useProjects, useWorkflowList, useTraceList } from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import type {
  ApiLatencyBucket,
  ApiLatencyPoint,
  ApiProject,
  ApiProjectsSummary,
  ApiTokenByModel,
  ApiTrace,
  ApiVolumeEntry,
} from "@/api/client";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Overview — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Live KPIs, request volume, token spend, latency distribution and judge health for Mistral AI traffic.",
      },
      { property: "og:title", content: "Overview — Mistral Observability Workflow Reliability" },
      { property: "og:description", content: "Mission-control dashboard for Mistral LLM traffic." },
    ],
  }),
  component: Overview,
});

// ── Small shared pieces ───────────────────────────────────────────────────────

const RANGE_LABEL: Record<string, string> = {
  "1h": "Last hour",
  "24h": "Last 24 hours",
  "7d": "Last 7 days",
  "30d": "Last 30 days",
  custom: "Custom range",
};

const BAND_COLOR: Record<ApiLatencyBucket["band"], string> = {
  p50: "var(--chart-1)",
  p95: "var(--warning)",
  p99: "var(--destructive)",
};

const LATENCY_SERIES = [
  { key: "p50_ms", label: "p50", color: "var(--chart-2)" },
  { key: "p95_ms", label: "p95", color: "var(--chart-1)" },
] as const;

const RUN_SERIES = [
  { key: "completed_traces", label: "Success", color: "var(--success)" },
  { key: "failed_traces", label: "Failed", color: "var(--destructive)" },
  { key: "running_traces", label: "Running", color: "var(--info)" },
] as const;

function compact(n: number) {
  return Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

function Skeleton({ height }: { height: number }) {
  return <div className="animate-pulse rounded-md bg-muted" style={{ height }} />;
}

function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="flex flex-wrap justify-end gap-x-3 gap-y-1 text-xs text-muted-foreground">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5 whitespace-nowrap">
          <span className="size-2 rounded-sm" style={{ background: i.color }} />
          {i.label}
        </span>
      ))}
    </div>
  );
}

function PanelLink({ to, children }: { to: "/projects" | "/traces"; children: ReactNode }) {
  return (
    <Link to={to} className="shrink-0 text-xs text-accent-foreground hover:underline">
      {children}
    </Link>
  );
}

function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-xs text-muted-foreground">{children}</p>;
}

// ── Overview ──────────────────────────────────────────────────────────────────

function Overview() {
  const { filters, hours, environment } = useFilters();
  const [pct, setPct] = useState<"p50" | "p95" | "p99">("p95");
  const selectedModel = filters.model === "all" ? undefined : filters.model;

  const overviewQueryParams: {
    hours: number;
    model?: string;
    environment: string | undefined;
    streaming: boolean;
  } = {
    hours,
    environment,
    streaming: filters.streaming,
  };
  if (selectedModel) overviewQueryParams.model = selectedModel;
  const { data: overview, isLoading, isError } = useOverview(overviewQueryParams);
  const { data: projectsData, isLoading: projectsLoading } = useProjects({
    hours,
    environment,
    streaming: filters.streaming,
  });
  const { data: tracesData } = useTraceList({ page_size: 15, environment });

  const kpis = overview?.kpis;
  const summary = projectsData?.summary;

  // Latency for the selected percentile, in seconds. The API sends null for a range with no traces.
  const latencySec = useMemo(() => {
    if (!kpis) return 0;
    if (pct === "p50") return (kpis.p50_duration_sec ?? kpis.avg_duration_sec) || 0;
    if (pct === "p99") return (kpis.p99_duration_sec ?? kpis.p95_duration_sec) || 0;
    return kpis.p95_duration_sec || 0;
  }, [kpis, pct]);

  // Models present in the volume series (dynamic — use what the API returns)
  const modelsInData = useMemo<string[]>(() => {
    if (!overview?.volume_series?.length) return [];
    const reserved = new Set(["label", "t", "bucket_ts"]);
    return Object.keys(overview.volume_series[0]!).filter((k) => !reserved.has(k));
  }, [overview]);

  // When a specific model is selected, only show that series in the chart
  const visibleModels = useMemo(() => {
    if (filters.model === "all") return modelsInData;
    return modelsInData.filter((m) => m === filters.model);
  }, [modelsInData, filters.model]);

  // Search filter applied to the recent traces list
  const recentTraces = useMemo(() => {
    const traces = tracesData?.traces ?? [];
    const q = filters.search.toLowerCase().trim();
    if (!q) return traces;
    return traces.filter(
      (t) => t.trace_id.toLowerCase().includes(q) || t.root.toLowerCase().includes(q),
    );
  }, [tracesData, filters.search]);

  const rangeLabel =
    filters.range === "custom" && filters.customFrom && filters.customTo
      ? `${new Date(filters.customFrom).toLocaleDateString()} – ${new Date(filters.customTo).toLocaleDateString()}`
      : (RANGE_LABEL[filters.range] ?? "Last 24 hours");
  const envLabel =
    filters.env === "all"
      ? "all environments"
      : filters.env === "unset"
        ? "no environment"
        : filters.env;

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Overview"
        description={`${rangeLabel} · ${envLabel}${selectedModel ? ` · ${selectedModel}` : ""}${filters.streaming ? "" : " · paused"}`}
      />

      {isError && (
        <div className="mb-3 rounded-lg border bg-card p-4 text-xs text-destructive">
          Backend unavailable — check that the FastAPI server is running on{" "}
          {import.meta.env["VITE_API_URL"] ?? "http://localhost:8001"}
        </div>
      )}

      {/* ── Golden signals ──────────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {isLoading ? (
          Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-[92px] animate-pulse rounded-lg border bg-card" />
          ))
        ) : (
          <>
            <KpiCard
              label="Traces"
              hint="in the selected range"
              value={kpis?.total_traces || 0}
              glow="primary"
              data={overview?.sparklines?.traces ?? []}
              compact
            />
            <KpiCard
              label="Latency"
              hint={`${pct} trace duration`}
              value={latencySec}
              unit="s"
              decimals={2}
              glow="cyan"
              data={overview?.sparklines?.latency ?? []}
              actions={
                <div className="flex gap-0.5">
                  {(["p50", "p95", "p99"] as const).map((p) => (
                    <button
                      key={p}
                      onClick={() => setPct(p)}
                      className={cn(
                        "rounded px-1.5 py-0.5 text-xs text-muted-foreground",
                        pct === p && "bg-accent font-medium text-accent-foreground",
                      )}
                    >
                      {p}
                    </button>
                  ))}
                </div>
              }
            />
            <KpiCard
              label="Tokens"
              hint="input + output"
              value={kpis?.total_tokens || 0}
              glow="violet"
              data={overview?.sparklines?.tokens ?? []}
              compact
            />
            <KpiCard
              label="Span error rate"
              hint={
                kpis?.total_spans
                  ? `${(kpis.total_errors ?? 0).toLocaleString()} of ${kpis.total_spans.toLocaleString()} spans failed`
                  : undefined
              }
              value={kpis?.error_rate_pct || 0}
              unit="%"
              decimals={2}
              glow="pink"
              data={overview?.sparklines?.error_rate ?? []}
            />
          </>
        )}
      </div>

      <SecondaryStats
        summary={summary}
        spans={kpis?.total_spans}
        llmCalls={kpis?.total_llm_calls}
        toolCalls={kpis?.total_tool_calls}
      />

      {/* ── Main column + rail ──────────────────────────────────────────────
          Failures first: failing workflows and recent traces sit above the
          fold; volume, latency and token charts follow as supporting detail. */}
      <div className="mt-3 grid items-start gap-3 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="min-w-0 space-y-3">
          <ProjectsPanel projects={projectsData?.projects ?? []} loading={projectsLoading} />

          <WorkflowRiskMap projects={projectsData?.projects ?? []} loading={projectsLoading} />

          <div className="grid gap-3 lg:grid-cols-2">
            <RunsByProject projects={projectsData?.projects ?? []} loading={projectsLoading} />

            <PanelCard
              title="Request volume"
              subtitle="Requests per model over the selected range"
              right={
                <Legend
                  items={visibleModels.map((m) => ({
                    label: m.replace("-latest", ""),
                    color: modelColor(m),
                  }))}
                />
              }
            >
              {isLoading ? (
                <Skeleton height={220} />
              ) : (overview?.volume_series?.length ?? 0) === 0 ? (
                <EmptyNote>No requests in this range.</EmptyNote>
              ) : (
                <VolumeChart
                  series={overview?.volume_series ?? []}
                  models={visibleModels}
                  byDay={hours > 24}
                />
              )}
            </PanelCard>
          </div>

          <PanelCard
            title="Latency over time"
            subtitle="p50 and p95 trace duration across the selected range"
            right={<Legend items={[...LATENCY_SERIES]} />}
          >
            {isLoading ? (
              <Skeleton height={240} />
            ) : (overview?.latency_series?.length ?? 0) === 0 ? (
              <EmptyNote>No latency data in this range.</EmptyNote>
            ) : (
              <LatencyChart series={overview?.latency_series ?? []} byDay={hours > 24} />
            )}
          </PanelCard>

          <div className="grid gap-3 lg:grid-cols-2">
            <PanelCard
              title="Latency distribution"
              subtitle={
                kpis?.total_traces
                  ? `p50 ${fmtMs((kpis.p50_duration_sec ?? kpis.avg_duration_sec) * 1000)} · p95 ${fmtMs(kpis.p95_duration_sec * 1000)}${
                      kpis.p99_duration_sec != null
                        ? ` · p99 ${fmtMs(kpis.p99_duration_sec * 1000)}`
                        : ""
                    }`
                  : "Traces per latency bucket"
              }
              right={
                <Legend
                  items={[
                    { label: "≤ p50", color: BAND_COLOR.p50 },
                    { label: "≤ p95", color: BAND_COLOR.p95 },
                    { label: "> p95", color: BAND_COLOR.p99 },
                  ]}
                />
              }
            >
              {isLoading ? (
                <Skeleton height={220} />
              ) : (overview?.latency_buckets?.length ?? 0) === 0 ? (
                <EmptyNote>No latency data in this range.</EmptyNote>
              ) : (
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={(overview?.latency_buckets as ApiLatencyBucket[]) ?? []}>
                    <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                    <XAxis
                      dataKey="ms"
                      {...axisProps}
                      interval="preserveStartEnd"
                      minTickGap={28}
                      tickFormatter={(v: number) => fmtMs(v)}
                    />
                    <YAxis {...axisProps} width={28} allowDecimals={false} />
                    <Tooltip {...tooltipProps} labelFormatter={(v) => `from ${fmtMs(Number(v))}`} />
                    <Bar dataKey="count" name="Traces" radius={[2, 2, 0, 0]}>
                      {((overview?.latency_buckets as ApiLatencyBucket[]) ?? []).map((b, i) => (
                        <Cell key={i} fill={BAND_COLOR[b.band]} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              )}
            </PanelCard>

            <PanelCard title="Token usage" subtitle="Input and output tokens by model">
              {isLoading ? (
                <Skeleton height={220} />
              ) : (
                <TokenUsage
                  input={kpis?.total_input_tokens ?? 0}
                  output={kpis?.total_output_tokens ?? 0}
                  byModel={overview?.token_by_model ?? []}
                />
              )}
            </PanelCard>
          </div>
        </div>

        <aside className="grid gap-3 md:grid-cols-2 xl:grid-cols-1">
          <RecentTraces traces={recentTraces} />

          <WorkflowExecutions />
        </aside>
      </div>
    </div>
  );
}

// ── Secondary counts ──────────────────────────────────────────────────────────

function SecondaryStats({
  summary,
  spans,
  llmCalls,
  toolCalls,
}: {
  summary: ApiProjectsSummary | undefined;
  spans: number | undefined;
  llmCalls: number | undefined;
  toolCalls: number | undefined;
}) {
  const num = (n: number | undefined) => (n == null ? "—" : n.toLocaleString());
  const stats: { label: string; value: ReactNode; sub?: string | undefined }[] = [
    {
      label: "Workflows",
      value: num(summary?.total_projects),
      sub: summary ? `${summary.active_projects} active` : undefined,
    },
    { label: "Running now", value: num(summary?.running_traces) },
    {
      label: "Trace success rate",
      value: summary?.total_traces ? `${summary.success_rate_pct}%` : "—",
      sub: summary?.total_traces
        ? `${summary.failed_traces} of ${summary.total_traces} traces failed`
        : undefined,
    },
    {
      label: "Avg trace latency",
      value: summary?.avg_duration_ms ? fmtMs(summary.avg_duration_ms) : "—",
      sub: summary?.p95_duration_ms ? `p95 ${fmtMs(summary.p95_duration_ms)}` : undefined,
    },
    {
      label: "LLM calls",
      value: num(llmCalls),
      sub: spans != null ? `${spans.toLocaleString()} spans` : undefined,
    },
    { label: "Tool calls", value: num(toolCalls) },
  ];
  return (
    <div className="mt-3 overflow-hidden rounded-lg border bg-card">
      <dl className="grid grid-cols-2 gap-px bg-border sm:grid-cols-3 lg:grid-cols-6">
        {stats.map((s) => (
          <div key={s.label} className="bg-card px-4 py-2.5">
            <dt className="text-xs text-muted-foreground">{s.label}</dt>
            <dd className="mt-0.5 flex items-baseline gap-2">
              <span className="tnum text-[15px] font-medium">{s.value}</span>
              {s.sub && <span className="tnum truncate text-xs text-subtle">{s.sub}</span>}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// ── Request volume ────────────────────────────────────────────────────────────

function VolumeChart({
  series,
  models,
  byDay,
}: {
  series: ApiVolumeEntry[];
  models: string[];
  byDay: boolean;
}) {
  // Buckets are placed on a real time axis, so gaps with no traffic keep their true width.
  // Ranges longer than a day span several dates, so label them by date rather than hour.
  const tickLabel = (sec: number) => {
    const d = new Date(sec * 1000);
    return byDay
      ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
      : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  };
  return (
    <ResponsiveContainer width="100%" height={220}>
      <AreaChart data={series}>
        <defs>
          {models.map((m) => (
            <linearGradient key={m} id={`g-${m}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={modelColor(m)} stopOpacity={0.5} />
              <stop offset="100%" stopColor={modelColor(m)} stopOpacity={0.03} />
            </linearGradient>
          ))}
        </defs>
        <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
        <XAxis
          dataKey="bucket_ts"
          type="number"
          scale="time"
          domain={["dataMin", "dataMax"]}
          {...axisProps}
          minTickGap={48}
          tickFormatter={tickLabel}
        />
        <YAxis {...axisProps} width={32} allowDecimals={false} />
        <Tooltip
          {...tooltipProps}
          cursor={{ stroke: "var(--border)" }}
          labelFormatter={(sec) => new Date(Number(sec) * 1000).toLocaleString()}
        />
        {models.map((m) => (
          <Area
            key={m}
            type="linear"
            dataKey={m}
            name={m.replace("-latest", "")}
            stackId="1"
            stroke={modelColor(m)}
            strokeWidth={1.4}
            fill={`url(#g-${m})`}
            dot={{ r: 2, strokeWidth: 0, fill: modelColor(m) }}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}

// ── Latency over time ─────────────────────────────────────────────────────────

function LatencyChart({ series, byDay }: { series: ApiLatencyPoint[]; byDay: boolean }) {
  const tickLabel = (sec: number) => {
    const d = new Date(sec * 1000);
    return byDay
      ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
      : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  };
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={series}>
        <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
        <XAxis
          dataKey="bucket_ts"
          type="number"
          scale="time"
          domain={["dataMin", "dataMax"]}
          {...axisProps}
          minTickGap={48}
          tickFormatter={tickLabel}
        />
        <YAxis {...axisProps} width={48} tickFormatter={(v: number) => fmtMs(v)} />
        <Tooltip
          {...tooltipProps}
          cursor={{ stroke: "var(--border)" }}
          labelFormatter={(sec) => new Date(Number(sec) * 1000).toLocaleString()}
          formatter={(v) => fmtMs(Number(v))}
        />
        {LATENCY_SERIES.map((s) => (
          <Line
            key={s.key}
            type="linear"
            dataKey={s.key}
            name={s.label}
            stroke={s.color}
            strokeWidth={1.75}
            dot={{ r: 2, strokeWidth: 0, fill: s.color }}
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

// ── Runs by project ───────────────────────────────────────────────────────────

function RunsByProject({ projects, loading }: { projects: ApiProject[]; loading: boolean }) {
  // Busiest projects in range
  const rows = useMemo(
    () =>
      projects
        .filter((p) => p.total_traces > 0)
        .sort((a, b) => b.total_traces - a.total_traces)
        .slice(0, 7)
        .map((p) => ({ ...p, label: workflowLabel(p).label })),
    [projects],
  );
  return (
    <PanelCard
      title="Traces by workflow"
      subtitle="Busiest workflows, split by outcome"
      right={<Legend items={RUN_SERIES.map((s) => ({ label: s.label, color: s.color }))} />}
    >
      {loading ? (
        <Skeleton height={220} />
      ) : rows.length === 0 ? (
        <EmptyNote>No traces in this range.</EmptyNote>
      ) : (
        <ResponsiveContainer width="100%" height={220}>
          <BarChart data={rows} layout="vertical" margin={{ left: 0, right: 8 }}>
            <XAxis type="number" allowDecimals={false} {...axisProps} />
            <YAxis
              type="category"
              dataKey="label"
              width={150}
              {...axisProps}
              tickFormatter={(v: string) => (v.length > 22 ? `${v.slice(0, 21)}…` : v)}
            />
            <Tooltip {...tooltipProps} />
            {RUN_SERIES.map((s) => (
              <Bar
                key={s.key}
                dataKey={s.key}
                name={s.label}
                stackId="s"
                fill={s.color}
                barSize={12}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      )}
    </PanelCard>
  );
}

// ── Projects ──────────────────────────────────────────────────────────────────

const PROJECT_ROWS = 6;

function ProjectsPanel({ projects, loading }: { projects: ApiProject[]; loading: boolean }) {
  const navigate = useNavigate();
  // Failures first: this panel leads the page.
  const [sortMode, setSortMode] = useState<"latest" | "failing" | "volume">("failing");

  const rows = useMemo(() => {
    // The API returns most-recently-active first.
    const items = [...projects];
    if (sortMode === "volume") items.sort((a, b) => b.total_traces - a.total_traces);
    if (sortMode === "failing")
      items.sort(
        (a, b) =>
          HEALTH_SEVERITY[workflowHealth(b)] - HEALTH_SEVERITY[workflowHealth(a)] ||
          b.failed_traces - a.failed_traces ||
          b.error_rate_pct - a.error_rate_pct,
      );
    return items.slice(0, PROJECT_ROWS);
  }, [projects, sortMode]);

  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 pt-4 pb-3">
        <div>
          <h2 className="text-[15px] font-medium">
            Workflows{" "}
            <span className="tnum text-xs font-normal text-subtle">{projects.length}</span>
          </h2>
          <p className="mt-0.5 text-xs text-subtle">
            Top {Math.min(PROJECT_ROWS, projects.length)} of {projects.length} workflows
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Segmented
            value={sortMode}
            onChange={setSortMode}
            options={[
              { value: "failing", label: "Most failures" },
              { value: "latest", label: "Latest" },
              { value: "volume", label: "Most traces" },
            ]}
          />
          <PanelLink to="/projects">All workflows →</PanelLink>
        </div>
      </div>
      {loading ? (
        <div className="space-y-2 border-t px-4 py-4">
          {[1, 2, 3].map((i) => (
            <Skeleton key={i} height={28} />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <div className="border-t">
          <EmptyNote>No workflows found in this workspace.</EmptyNote>
        </div>
      ) : (
        <div className="overflow-x-auto border-t">
          <table className="w-full text-[13px]">
            <thead className="border-b text-xs text-subtle">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Workflow</th>
                <th className="px-3 py-2 text-left font-medium">Health</th>
                <th className="px-3 py-2 text-left font-medium">Trend</th>
                <th className="px-3 py-2 text-left font-medium">Last trace</th>
                <th className="px-3 py-2 text-right font-medium">Traces</th>
                <th className="px-3 py-2 text-right font-medium">Error rate</th>
                <th className="px-4 py-2 text-right font-medium">Avg latency</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((p) => {
                const idle = p.total_traces === 0;
                return (
                  <tr
                    key={p.id}
                    onClick={() =>
                      navigate({ to: "/projects/$projectName", params: { projectName: p.name } })
                    }
                    className="cursor-pointer hover:bg-muted/50"
                  >
                    <td className="max-w-[300px] truncate px-4 py-2">
                      <Link
                        to="/projects/$projectName"
                        params={{ projectName: p.name }}
                        onClick={(e) => e.stopPropagation()}
                        className="hover:underline"
                      >
                        {workflowLabel(p).label}
                      </Link>
                    </td>
                    <td className="px-3 py-2">
                      <ProjectHealth project={p} />
                    </td>
                    <td className="px-3 py-2">
                      <OutcomeTrend outcomes={p.recent_outcomes} />
                    </td>
                    <td className="px-3 py-2">
                      {p.last_trace_at ? (
                        <span className="flex items-center gap-2 whitespace-nowrap">
                          {p.last_status && <StatusPill status={p.last_status} />}
                          <span className="text-xs text-subtle" suppressHydrationWarning>
                            <RelTime iso={p.last_trace_at} />
                          </span>
                        </span>
                      ) : (
                        <span className="text-subtle">—</span>
                      )}
                    </td>
                    <td className="tnum px-3 py-2 text-right">
                      {idle ? <span className="text-subtle">—</span> : p.total_traces}
                    </td>
                    <td
                      className={cn(
                        "tnum px-3 py-2 text-right",
                        p.failed_traces > 0 && "text-destructive",
                      )}
                    >
                      {idle ? <span className="text-subtle">—</span> : `${p.error_rate_pct}%`}
                    </td>
                    <td className="tnum px-4 py-2 text-right">
                      {p.avg_duration_ms > 0 ? (
                        fmtMs(p.avg_duration_ms)
                      ) : (
                        <span className="text-subtle">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ── Token usage ───────────────────────────────────────────────────────────────

function TokenUsage({
  input,
  output,
  byModel,
}: {
  input: number;
  output: number;
  byModel: ApiTokenByModel[];
}) {
  const rows = [...byModel].sort((a, b) => b.input + b.output - (a.input + a.output));
  const max = Math.max(...rows.map((r) => r.input + r.output), 1);
  return (
    // Totals beside the per-model bars when the card is wide; stacked in the narrow rail.
    <div className="@container">
      <div className="grid gap-4 @lg:grid-cols-[auto_minmax(0,1fr)] @lg:items-center @lg:gap-8">
        <div className="flex items-center gap-5">
          <TokenDonut input={input} output={output} size={112} thickness={12} />
          <dl className="space-y-2 text-xs">
            {[
              { label: "Input", value: input, color: "var(--chart-1)" },
              { label: "Output", value: output, color: "var(--chart-2)" },
            ].map((s) => (
              <div key={s.label} className="flex items-center gap-2">
                <span className="size-2 rounded-sm" style={{ background: s.color }} />
                <dt className="w-12">{s.label}</dt>
                <dd className="tnum text-muted-foreground">{compact(s.value)}</dd>
              </div>
            ))}
          </dl>
        </div>
        {rows.length > 0 && (
          <div className="space-y-2.5 border-t pt-4 @lg:border-t-0 @lg:border-l @lg:pt-0 @lg:pl-8">
            {rows.map((r) => {
              const total = r.input + r.output;
              return (
                <div key={r.model}>
                  <div className="flex items-baseline justify-between gap-3 text-xs">
                    <span className="truncate" title={r.model}>
                      {r.model.replace("-latest", "")}
                    </span>
                    <span className="tnum shrink-0 text-muted-foreground">{compact(total)}</span>
                  </div>
                  <div
                    className="mt-1 flex h-1.5 overflow-hidden rounded-full bg-muted"
                    title={`${r.input.toLocaleString()} input · ${r.output.toLocaleString()} output`}
                  >
                    <div
                      style={{ width: `${(r.input / max) * 100}%`, background: "var(--chart-1)" }}
                    />
                    <div
                      style={{ width: `${(r.output / max) * 100}%`, background: "var(--chart-2)" }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

// ── Recent traces ─────────────────────────────────────────────────────────────

function RecentTraces({ traces }: { traces: ApiTrace[] }) {
  const navigate = useNavigate();
  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <div className="flex items-center justify-between gap-3 px-4 pt-4 pb-3">
        <h2 className="text-[15px] font-medium">Recent traces</h2>
        <PanelLink to="/traces">All traces →</PanelLink>
      </div>
      {traces.length === 0 ? (
        <div className="border-t">
          <EmptyNote>No recent traces.</EmptyNote>
        </div>
      ) : (
        <div className="divide-y border-t">
          {traces.slice(0, 8).map((t) => {
            const tokens = (t.input_tokens || 0) + (t.output_tokens || 0);
            return (
              <button
                key={t.trace_id}
                onClick={() => navigate({ to: "/traces", search: { trace: t.trace_id } })}
                className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-muted/50"
              >
                <span
                  className={cn(
                    "size-1.5 shrink-0 rounded-full",
                    t.status === "error" ? "bg-destructive" : "bg-success",
                  )}
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs" title={t.root}>
                    {t.root}
                  </span>
                  <span className="tnum block truncate text-[11px] text-subtle">
                    {[
                      t.models_used?.[0]?.replace("-latest", ""),
                      tokens > 0 ? `${compact(tokens)} tok` : null,
                    ]
                      .filter(Boolean)
                      .join(" · ") || "—"}
                  </span>
                </span>
                <span className="shrink-0 text-right">
                  <span className="tnum block text-xs">{fmtMs(t.duration_ms)}</span>
                  <span className="block text-[11px] text-subtle" suppressHydrationWarning>
                    <RelTime iso={t.started_at} />
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}

// ── Workflow executions ───────────────────────────────────────────────────────

const ACTIVE_STATUSES = ["RUNNING", "RETRYING_AFTER_ERROR", "CONTINUED_AS_NEW"];

function WorkflowExecutions() {
  const navigate = useNavigate();
  const { data: wfData } = useWorkflowList();
  const executions = wfData?.executions ?? [];
  const activeRuns = executions.filter((e) => ACTIVE_STATUSES.includes(e.status));
  // Show what is running; when nothing is, fall back to the latest executions.
  const displayRuns = (activeRuns.length > 0 ? activeRuns : executions).slice(0, 4);

  // Nothing to show: leave the space to the panels that have data.
  if (displayRuns.length === 0) return null;

  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <div className="flex items-center justify-between gap-3 px-4 pt-4 pb-3">
        <div>
          <h2 className="text-[15px] font-medium">Running traces</h2>
          <p className="mt-0.5 text-xs text-subtle">
            {activeRuns.length > 0 ? (
              <>
                <CountUp value={activeRuns.length} /> running now
              </>
            ) : (
              "None running — latest shown"
            )}
          </p>
        </div>
        <PanelLink to="/projects">Workflows →</PanelLink>
      </div>
      {displayRuns.length === 0 ? (
        <div className="border-t">
          <EmptyNote>No workflow traces in this workspace.</EmptyNote>
        </div>
      ) : (
        <div className="divide-y border-t">
          {displayRuns.map((ex) => (
            <button
              key={ex.execution_id}
              onClick={() =>
                void navigate({
                  to: "/workflows/$executionId",
                  params: { executionId: ex.execution_id },
                })
              }
              className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-muted/50"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs">
                  {ex.workflow_name || ex.execution_id}
                </span>
                <span className="tnum block truncate text-[11px] text-subtle">
                  {ex.nb_activities} {ex.nb_activities === 1 ? "activity" : "activities"} ·{" "}
                  {fmtMs(ex.duration_ms)}
                </span>
              </span>
              <StatusPill status={ex.status} />
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
