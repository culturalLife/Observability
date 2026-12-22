import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronRight, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { PageHeader } from "@/components/layout/AppShell";
import {
  CountUp,
  PanelCard,
  Segmented,
  StatCard,
  StatusPill,
  fmtMs,
  inputCls,
  RelTime,
} from "@/components/shared/primitives";
import { RunTimeCharts } from "@/components/projects/ProjectCharts";
import { OutcomeBar, ProjectHealth } from "@/components/projects/ProjectHealth";
import { useProjectDetail } from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import { modelColor } from "@/lib/model-colors";
import { cn } from "@/lib/utils";
import { workflowLabel } from "@/lib/projects";
import type { ApiProjectTrace } from "@/api/client";

export const Route = createFileRoute("/projects/$projectName")({
  head: ({ params }) => ({
    meta: [
      { title: `${params.projectName} — Workflow — Mistral Observability Workflow Reliability` },
      { name: "description", content: `Traces of workflow ${params.projectName}` },
    ],
  }),
  component: ProjectDetail,
});

const FAILED = ["FAILED", "TERMINATED", "TIMED_OUT"];
const RUNNING = ["RUNNING", "RETRYING_AFTER_ERROR", "CONTINUED_AS_NEW"];

const STATUS_TABS = [
  { id: "all", label: "All", match: (_: ApiProjectTrace) => true },
  { id: "running", label: "Running", match: (t: ApiProjectTrace) => RUNNING.includes(t.status) },
  { id: "completed", label: "Success", match: (t: ApiProjectTrace) => t.status === "COMPLETED" },
  { id: "failed", label: "Failed", match: (t: ApiProjectTrace) => FAILED.includes(t.status) },
] as const;

type StatusTab = (typeof STATUS_TABS)[number]["id"];

// The run history only earns its space once there are enough runs to show a pattern.
const HISTORY_MIN_RUNS = 5;

function runBarClass(status: string) {
  if (FAILED.includes(status)) return "bg-destructive/70 hover:bg-destructive";
  if (RUNNING.includes(status)) return "bg-info/70 hover:bg-info";
  return "bg-success/70 hover:bg-success";
}

function ProjectDetail() {
  const { projectName } = Route.useParams();
  const navigate = useNavigate();
  const { filters, setFilters, hours, environment } = useFilters();
  const { data, isLoading, isError, error } = useProjectDetail(projectName, {
    hours,
    environment,
    streaming: filters.streaming,
  });
  const [tab, setTab] = useState<StatusTab>("all");

  const project = data?.project;
  const allTraces = useMemo(() => data?.traces ?? [], [data]);

  const traces = useMemo(() => {
    const match = STATUS_TABS.find((t) => t.id === tab)!.match;
    const q = filters.search.toLowerCase().trim();
    return allTraces.filter(
      (t) =>
        match(t) &&
        (!q || t.trace_id.toLowerCase().includes(q) || t.name.toLowerCase().includes(q)),
    );
  }, [allTraces, tab, filters.search]);

  // Oldest first, so the history reads left to right.
  const history = useMemo(
    () =>
      [...allTraces].sort(
        (a, b) =>
          (a.started_at ? Date.parse(a.started_at) : 0) -
          (b.started_at ? Date.parse(b.started_at) : 0),
      ),
    [allTraces],
  );
  const maxDuration = Math.max(...allTraces.map((t) => t.duration_ms), 1);

  /** A telemetry trace opens its span waterfall; a platform execution opens its execution detail. */
  const openRun = (t: ApiProjectTrace) =>
    t.execution_id
      ? navigate({ to: "/workflows/$executionId", params: { executionId: t.execution_id } })
      : navigate({ to: "/traces", search: { trace: t.trace_id } });

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <nav className="mb-3 flex items-center gap-1.5 text-xs text-subtle">
        <Link to="/projects" className="hover:text-foreground">
          Workflows
        </Link>
        <ChevronRight className="size-3" />
        <span className="truncate text-muted-foreground">
          {project ? workflowLabel(project).label : projectName}
        </span>
      </nav>

      {isError && (
        <div className="mb-3 rounded-lg border bg-card p-4 text-xs text-destructive">
          Failed to load workflow — {(error as Error).message}
        </div>
      )}

      {isLoading ? (
        <>
          <PageHeader title={projectName} description="Loading…" />
          <div className="h-40 animate-pulse rounded-lg border bg-card" />
        </>
      ) : project ? (
        <>
          <PageHeader
            title={workflowLabel(project).label}
            description={
              [workflowLabel(project).id, project.description].filter(Boolean).join(" · ") ||
              "Traces of this workflow in the selected time range."
            }
            right={
              <div className="flex items-center gap-3">
                {project.archived && (
                  <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                    Archived
                  </span>
                )}
                <ProjectHealth project={project} />
              </div>
            }
          />

          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
            <StatCard
              label="Traces"
              value={<CountUp value={project.total_traces} />}
              sub={
                <OutcomeBar
                  completed={project.completed_traces}
                  failed={project.failed_traces}
                  running={project.running_traces}
                  className="mt-2"
                />
              }
            />
            <StatCard
              label="Success rate"
              value={project.total_traces > 0 ? `${project.success_rate_pct}%` : "—"}
              sub={`${project.completed_traces} success · ${project.running_traces} running`}
            />
            <StatCard
              label="Error rate"
              value={project.total_traces > 0 ? `${project.error_rate_pct}%` : "—"}
              sub={`${project.failed_traces} failed`}
            />
            <StatCard
              label="Avg latency"
              value={project.avg_duration_ms > 0 ? fmtMs(project.avg_duration_ms) : "—"}
              sub={
                project.p95_duration_ms > 0 ? `p95 ${fmtMs(project.p95_duration_ms)}` : undefined
              }
            />
            <StatCard
              label="Tokens"
              value={
                project.total_tokens > 0 ? <CountUp value={project.total_tokens} compact /> : "—"
              }
              sub="across all traces"
            />
          </div>

          {history.length >= HISTORY_MIN_RUNS && (
            <PanelCard
              className="mt-4"
              title="Trace history"
              subtitle="One bar per trace, oldest first. Height is duration; colour is the outcome."
            >
              <div className="flex h-16 items-end gap-[3px]">
                {history.map((t) => (
                  <button
                    key={`${t.source}-${t.trace_id}`}
                    onClick={() => openRun(t)}
                    aria-label={`${t.name}, ${t.status.toLowerCase()}, ${fmtMs(t.duration_ms)}`}
                    title={`${t.name} · ${t.status.toLowerCase().replace(/_/g, " ")} · ${fmtMs(t.duration_ms)}`}
                    className={cn("max-w-4 min-w-1 flex-1 rounded-sm", runBarClass(t.status))}
                    style={{ height: `${Math.max(8, (t.duration_ms / maxDuration) * 100)}%` }}
                  />
                ))}
              </div>
            </PanelCard>
          )}

          {/* A single run has no trend to show. */}
          {allTraces.length >= 2 && <RunTimeCharts runs={allTraces} onOpenRun={openRun} />}

          <div className="mt-4 mb-3 flex flex-wrap items-center gap-2">
            <div className="relative w-72">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
              <input
                value={filters.search}
                onChange={(e) => setFilters({ search: e.target.value })}
                placeholder="Search trace name or id…"
                aria-label="Search traces"
                className={cn(inputCls, "w-full pl-8")}
              />
            </div>
            <Segmented
              value={tab}
              onChange={setTab}
              options={STATUS_TABS.map((t) => ({
                value: t.id,
                label: `${t.label} ${allTraces.filter(t.match).length}`,
              }))}
            />
          </div>

          <div className="overflow-x-auto rounded-lg border bg-card">
            <table className="w-full text-[13px]">
              <thead className="border-b text-xs text-subtle">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Trace</th>
                  <th className="px-3 py-2 text-left font-medium">Status</th>
                  <th className="px-3 py-2 text-left font-medium">Model</th>
                  <th className="px-3 py-2 text-right font-medium">Duration</th>
                  <th className="px-3 py-2 text-right font-medium">Spans</th>
                  <th className="px-3 py-2 text-right font-medium">Tokens</th>
                  <th className="px-3 py-2 text-right font-medium">Errors</th>
                  <th className="px-3 py-2 text-right font-medium">Started</th>
                  <th className="w-8 px-2 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {traces.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-3 py-14 text-center text-muted-foreground">
                      {allTraces.length === 0
                        ? "No traces for this workflow in the selected time range."
                        : "No traces match these filters."}
                    </td>
                  </tr>
                ) : (
                  traces.map((t) => (
                    <tr
                      key={`${t.source}-${t.trace_id}`}
                      onClick={() => openRun(t)}
                      className="cursor-pointer hover:bg-muted/50"
                    >
                      <td className="max-w-[420px] px-3 py-2">
                        <div className="truncate" title={t.name}>
                          {t.name}
                        </div>
                        <div className="truncate font-mono text-[11px] text-subtle">
                          {t.trace_id}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <StatusPill status={t.status} />
                      </td>
                      <td className="px-3 py-2">
                        {t.models_used.length === 0 ? (
                          <span className="text-subtle">—</span>
                        ) : (
                          <span
                            className="inline-flex items-center gap-1.5 whitespace-nowrap"
                            title={t.models_used.join(", ")}
                          >
                            <span
                              className="size-2 rounded-sm"
                              style={{ background: modelColor(t.models_used[0]) }}
                            />
                            {t.models_used[0]}
                            {t.models_used.length > 1 && (
                              <span className="text-subtle">+{t.models_used.length - 1}</span>
                            )}
                          </span>
                        )}
                      </td>
                      <td className="tnum px-3 py-2 text-right">{fmtMs(t.duration_ms)}</td>
                      <td className="tnum px-3 py-2 text-right text-muted-foreground">
                        {t.nb_spans ?? "—"}
                      </td>
                      <td className="tnum px-3 py-2 text-right text-muted-foreground">
                        {t.total_tokens > 0 ? t.total_tokens.toLocaleString() : "—"}
                      </td>
                      <td
                        className={cn(
                          "tnum px-3 py-2 text-right",
                          t.error_count > 0 ? "text-destructive" : "text-subtle",
                        )}
                      >
                        {t.error_count}
                      </td>
                      <td
                        className="tnum px-3 py-2 text-right whitespace-nowrap text-subtle"
                        suppressHydrationWarning
                      >
                        {t.started_at ? <RelTime iso={t.started_at} /> : "—"}
                      </td>
                      <td className="px-2 py-2 text-subtle">
                        <ChevronRight className="size-4" />
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
            {data && data.total > allTraces.length && (
              <div className="border-t px-3 py-2 text-xs text-subtle">
                Showing the {allTraces.length} most recent of {data.total} runs.
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
