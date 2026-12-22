/**
 * components/projects/ProjectCharts.tsx
 * --------------------------------------
 * Charts built from data the workflow pages already load:
 *   WorkflowRiskMap  — every workflow by p95 latency and error rate (overview)
 *   RunTimeCharts    — runs, duration and tokens over time for one workflow
 */

import { useNavigate } from "@tanstack/react-router";
import { useMemo, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { PanelCard, axisProps, fmtMs, tooltipProps } from "@/components/shared/primitives";
import { workflowHealth, workflowLabel, type WorkflowHealth } from "@/lib/projects";
import type { ApiProject, ApiProjectTrace } from "@/api/client";

// ── Small shared pieces ───────────────────────────────────────────────────────

const CHART_HEIGHT = 200;

/** Nearest-rank percentile of a list of numbers; 0 for an empty list. */
function percentile(values: number[], p: number) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.ceil((p / 100) * sorted.length) - 1)]!;
}

const PERCENTILE_LINES = [
  { p: 50, label: "p50", color: "var(--chart-2)" },
  { p: 95, label: "p95", color: "var(--chart-1)" },
] as const;

function compact(n: number) {
  return Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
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

function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-xs text-muted-foreground">{children}</p>;
}

/** Tooltip body for scatter points, where the default tooltip only lists raw axis values. */
function PointTip({ title, rows }: { title: string; rows: [label: string, value: string][] }) {
  return (
    <div style={tooltipProps.contentStyle} className="max-w-[280px] px-2.5 py-2">
      <div className="truncate font-medium">{title}</div>
      <dl className="mt-1 space-y-0.5">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="tnum">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

type PointTipProps<T> = { active?: boolean; payload?: { payload: T }[] };

// ── Workflow risk map ─────────────────────────────────────────────────────────

const HEALTH_SERIES: { health: Exclude<WorkflowHealth, "idle">; label: string; color: string }[] = [
  { health: "healthy", label: "Healthy", color: "var(--success)" },
  { health: "recovering", label: "Recovering", color: "var(--info)" },
  { health: "degraded", label: "Degraded", color: "var(--warning)" },
  { health: "failing", label: "Failing", color: "var(--destructive)" },
];

// Round latencies for the logarithmic axis, 10ms to 1h.
const LATENCY_TICKS = [
  10, 30, 100, 300, 1_000, 3_000, 10_000, 30_000, 60_000, 180_000, 600_000, 1_800_000, 3_600_000,
];

type RiskPoint = ApiProject & { label: string; health: WorkflowHealth };

function RiskTip({ active, payload }: PointTipProps<RiskPoint>) {
  const p = payload?.[0]?.payload;
  if (!active || !p) return null;
  return (
    <PointTip
      title={p.label}
      rows={[
        ["Traces", p.total_traces.toLocaleString()],
        ["Error rate", `${p.error_rate_pct}%`],
        ["p95 latency", fmtMs(p.p95_duration_ms)],
        ["Avg latency", fmtMs(p.avg_duration_ms)],
      ]}
    />
  );
}

/** One bubble per workflow: slow ones sit to the right, failing ones at the top. */
export function WorkflowRiskMap({
  projects,
  loading,
}: {
  projects: ApiProject[];
  loading: boolean;
}) {
  const navigate = useNavigate();
  const points = useMemo<RiskPoint[]>(
    () =>
      projects
        // The latency axis is logarithmic, so a workflow needs a measured duration to be placed.
        .filter((p) => p.total_traces > 0 && p.p95_duration_ms > 0)
        .map((p) => ({ ...p, label: workflowLabel(p).label, health: workflowHealth(p) })),
    [projects],
  );

  // Axis runs between the round latencies that enclose the data.
  const latencies = points.map((p) => p.p95_duration_ms);
  const lo =
    LATENCY_TICKS.filter((t) => t <= Math.min(...latencies)).pop() ?? Math.min(...latencies);
  const hi = LATENCY_TICKS.find((t) => t >= Math.max(...latencies)) ?? Math.max(...latencies);
  const ticks = LATENCY_TICKS.filter((t) => t >= lo && t <= hi);

  return (
    <PanelCard
      title="Workflow risk map"
      subtitle="p95 latency against error rate. Bubble size is the number of traces."
      right={<Legend items={HEALTH_SERIES} />}
    >
      {loading ? (
        <div className="animate-pulse rounded-md bg-muted" style={{ height: 260 }} />
      ) : points.length === 0 ? (
        <EmptyNote>No traces in this range.</EmptyNote>
      ) : (
        <ResponsiveContainer width="100%" height={260}>
          <ScatterChart margin={{ top: 12, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--chart-grid)" />
            <XAxis
              type="number"
              dataKey="p95_duration_ms"
              name="p95 latency"
              scale="log"
              domain={[lo, hi]}
              ticks={ticks}
              padding={{ left: 16, right: 16 }}
              {...axisProps}
              tickFormatter={(v: number) => fmtMs(v)}
            />
            <YAxis
              type="number"
              dataKey="error_rate_pct"
              name="Error rate"
              domain={[0, (max: number) => Math.max(10, Math.ceil(max / 10) * 10)]}
              width={40}
              padding={{ top: 16, bottom: 16 }}
              {...axisProps}
              tickFormatter={(v: number) => `${v}%`}
            />
            <ZAxis type="number" dataKey="total_traces" range={[50, 320]} />
            <Tooltip content={<RiskTip />} cursor={{ stroke: "var(--border)" }} />
            {HEALTH_SERIES.map((s) => (
              <Scatter
                key={s.health}
                name={s.label}
                data={points.filter((p) => p.health === s.health)}
                fill={s.color}
                fillOpacity={0.75}
                stroke="var(--card)"
                strokeWidth={2}
                className="cursor-pointer"
                onClick={(pt: { payload?: RiskPoint }) =>
                  pt.payload &&
                  void navigate({
                    to: "/projects/$projectName",
                    params: { projectName: pt.payload.name },
                  })
                }
              />
            ))}
          </ScatterChart>
        </ResponsiveContainer>
      )}
    </PanelCard>
  );
}

// ── Runs over time for one workflow ───────────────────────────────────────────

const FAILED = ["FAILED", "TERMINATED", "TIMED_OUT"];
const RUNNING = ["RUNNING", "RETRYING_AFTER_ERROR", "CONTINUED_AS_NEW"];

const OUTCOME_SERIES = [
  { key: "success", label: "Success", color: "var(--success)" },
  { key: "failed", label: "Failed", color: "var(--destructive)" },
  { key: "running", label: "Running", color: "var(--info)" },
] as const;

const TOKEN_SERIES = [
  { key: "input", label: "Input", color: "var(--chart-1)" },
  { key: "output", label: "Output", color: "var(--chart-2)" },
] as const;

type Outcome = (typeof OUTCOME_SERIES)[number]["key"];

/** Donut of every trace in range by outcome, with the total in the middle. */
export function TraceOutcomeChart({
  total,
  failed,
  running,
  loading,
}: {
  total: number;
  failed: number;
  running: number;
  loading: boolean;
}) {
  const counts: Record<Outcome, number> = {
    success: Math.max(0, total - failed - running),
    failed,
    running,
  };
  const data = OUTCOME_SERIES.map((s) => ({ ...s, value: counts[s.key] }));
  const size = 148;

  return (
    <PanelCard title="Traces by outcome" subtitle="All traces in the selected range">
      {loading ? (
        <div className="animate-pulse rounded-md bg-muted" style={{ height: size }} />
      ) : total === 0 ? (
        <EmptyNote>No traces in this range.</EmptyNote>
      ) : (
        <div className="flex flex-wrap items-center gap-x-8 gap-y-4">
          <div className="relative shrink-0" style={{ width: size, height: size }}>
            <PieChart width={size} height={size}>
              <Pie
                data={data}
                dataKey="value"
                nameKey="label"
                innerRadius={size / 2 - 16}
                outerRadius={size / 2}
                startAngle={90}
                endAngle={-270}
                stroke="none"
                isAnimationActive={false}
              >
                {data.map((d) => (
                  <Cell key={d.key} fill={d.color} />
                ))}
              </Pie>
              <Tooltip {...tooltipProps} />
            </PieChart>
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
              <span className="tnum text-[22px] font-semibold tracking-tight">
                {total.toLocaleString()}
              </span>
              <span className="text-xs text-subtle">traces</span>
            </div>
          </div>
          <dl className="min-w-40 flex-1 space-y-2.5 text-[13px]">
            {data.map((d) => (
              <div key={d.key} className="flex items-center gap-2">
                <span className="size-2 rounded-sm" style={{ background: d.color }} />
                <dt className="text-muted-foreground">{d.label}</dt>
                <dd className="tnum ml-auto font-medium">{d.value.toLocaleString()}</dd>
                <dd className="tnum w-12 text-right text-xs text-subtle">
                  {((d.value / total) * 100).toFixed(1).replace(/\.0$/, "")}%
                </dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </PanelCard>
  );
}

function runOutcome(status: string): Outcome {
  if (FAILED.includes(status)) return "failed";
  if (RUNNING.includes(status)) return "running";
  return "success";
}

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
const BUCKET_STEPS = [5, 15, 30, 60, 180, 360, 720].map((m) => m * MINUTE);
const MAX_BUCKETS = 24;

type TimedRun = ApiProjectTrace & { ts: number; outcome: Outcome };
type Bucket = { ts: number; input: number; output: number } & Record<Outcome, number>;

/** Groups runs into equal time buckets, keeping the empty ones so quiet periods stay visible. */
function bucketRuns(runs: TimedRun[]): { buckets: Bucket[]; step: number } {
  if (runs.length === 0) return { buckets: [], step: 0 };
  const min = Math.min(...runs.map((r) => r.ts));
  const max = Math.max(...runs.map((r) => r.ts));
  const span = max - min;
  const step =
    BUCKET_STEPS.find((s) => span / s < MAX_BUCKETS) ??
    Math.max(1, Math.ceil(span / MAX_BUCKETS / DAY)) * DAY;
  // Align bucket edges to local clock time, so daily buckets start at local midnight.
  const offset = new Date(min).getTimezoneOffset() * MINUTE;
  const start = Math.floor((min - offset) / step) * step + offset;
  const buckets: Bucket[] = Array.from(
    { length: Math.floor((max - start) / step) + 1 },
    (_, i) => ({
      ts: start + i * step,
      success: 0,
      failed: 0,
      running: 0,
      input: 0,
      output: 0,
    }),
  );
  for (const r of runs) {
    const b = buckets[Math.floor((r.ts - start) / step)]!;
    b[r.outcome] += 1;
    b.input += r.input_tokens;
    b.output += r.output_tokens;
  }
  return { buckets, step };
}

function RunTip({ active, payload }: PointTipProps<TimedRun>) {
  const r = payload?.[0]?.payload;
  if (!active || !r) return null;
  return (
    <PointTip
      title={r.name}
      rows={[
        ["Status", r.status.toLowerCase().replace(/_/g, " ")],
        ["Duration", fmtMs(r.duration_ms)],
        ["Started", new Date(r.ts).toLocaleString()],
      ]}
    />
  );
}

/** Runs, duration and tokens of one workflow over time, from the runs the page already loaded. */
export function RunTimeCharts({
  runs,
  onOpenRun,
}: {
  runs: ApiProjectTrace[];
  onOpenRun: (run: ApiProjectTrace) => void;
}) {
  const timed = useMemo<TimedRun[]>(
    () =>
      runs
        .map((r) => ({
          ...r,
          ts: r.started_at ? Date.parse(r.started_at) : NaN,
          outcome: runOutcome(r.status),
        }))
        .filter((r) => !Number.isNaN(r.ts)),
    [runs],
  );
  const { buckets, step } = useMemo(() => bucketRuns(timed), [timed]);
  const hasTokens = buckets.some((b) => b.input + b.output > 0);
  const durationLines = PERCENTILE_LINES.map((l) => ({
    ...l,
    value: percentile(
      timed.map((r) => r.duration_ms),
      l.p,
    ),
  }));

  // Runs spread over several days are labelled by date; within a day, by time.
  const first = timed.length ? Math.min(...timed.map((r) => r.ts)) : 0;
  const last = timed.length ? Math.max(...timed.map((r) => r.ts)) : 0;
  const byDay = step >= DAY || last - first > DAY;
  const tickLabel = (ts: number) => {
    const d = new Date(ts);
    return byDay
      ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
      : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  };
  const bucketLabel = (ts: number) =>
    step >= DAY
      ? new Date(ts).toLocaleDateString(undefined, {
          month: "short",
          day: "numeric",
          year: "numeric",
        })
      : `${new Date(ts).toLocaleString()} – ${new Date(ts + step).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;

  if (timed.length === 0) return null;

  return (
    <div className="mt-4 grid gap-3 lg:grid-cols-3">
      <PanelCard
        title="Traces over time"
        subtitle="Traces started per interval, by outcome"
        right={<Legend items={[...OUTCOME_SERIES]} />}
      >
        <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
          <BarChart data={buckets}>
            <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
            <XAxis dataKey="ts" {...axisProps} minTickGap={32} tickFormatter={tickLabel} />
            <YAxis {...axisProps} width={28} allowDecimals={false} />
            <Tooltip {...tooltipProps} labelFormatter={(ts) => bucketLabel(Number(ts))} />
            {OUTCOME_SERIES.map((s) => (
              <Bar
                key={s.key}
                dataKey={s.key}
                name={s.label}
                stackId="s"
                fill={s.color}
                maxBarSize={24}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </PanelCard>

      <PanelCard
        title="Duration over time"
        subtitle="One dot per trace, with this workflow's p50 and p95. Click a dot to open it."
        right={<Legend items={[...OUTCOME_SERIES]} />}
      >
        <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
          <ScatterChart margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
            <XAxis
              type="number"
              dataKey="ts"
              scale="time"
              domain={["dataMin", "dataMax"]}
              padding={{ left: 8, right: 8 }}
              {...axisProps}
              minTickGap={32}
              tickFormatter={tickLabel}
            />
            <YAxis
              type="number"
              dataKey="duration_ms"
              width={52}
              {...axisProps}
              tickFormatter={(v: number) => fmtMs(v)}
            />
            <ZAxis range={[36, 36]} />
            <Tooltip content={<RunTip />} cursor={{ stroke: "var(--border)" }} />
            {durationLines.map((l) => (
              <ReferenceLine
                key={l.label}
                y={l.value}
                stroke={l.color}
                strokeDasharray="4 3"
                ifOverflow="extendDomain"
                label={{
                  value: `${l.label} ${fmtMs(l.value)}`,
                  position: "insideTopRight",
                  fill: l.color,
                  fontSize: 11,
                }}
              />
            ))}
            {OUTCOME_SERIES.map((s) => (
              <Scatter
                key={s.key}
                name={s.label}
                data={timed.filter((r) => r.outcome === s.key)}
                fill={s.color}
                stroke="var(--card)"
                strokeWidth={1}
                className="cursor-pointer"
                onClick={(pt: { payload?: TimedRun }) => pt.payload && onOpenRun(pt.payload)}
              />
            ))}
          </ScatterChart>
        </ResponsiveContainer>
      </PanelCard>

      <PanelCard
        title="Tokens over time"
        subtitle="Input and output tokens per interval"
        right={<Legend items={[...TOKEN_SERIES]} />}
      >
        {hasTokens ? (
          <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
            <BarChart data={buckets}>
              <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
              <XAxis dataKey="ts" {...axisProps} minTickGap={32} tickFormatter={tickLabel} />
              <YAxis {...axisProps} width={36} tickFormatter={(v: number) => compact(v)} />
              <Tooltip
                {...tooltipProps}
                labelFormatter={(ts) => bucketLabel(Number(ts))}
                formatter={(v) => Number(v).toLocaleString()}
              />
              {TOKEN_SERIES.map((s) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  stackId="t"
                  fill={s.color}
                  maxBarSize={24}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        ) : (
          <EmptyNote>No token usage recorded for these traces.</EmptyNote>
        )}
      </PanelCard>
    </div>
  );
}
