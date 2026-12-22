import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ArrowUpDown, ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { PageHeader } from "@/components/layout/AppShell";
import {
  CountUp,
  Segmented,
  StatCard,
  StatusPill,
  btnGhost,
  fmtMs,
  inputCls,
  RelTime,
} from "@/components/shared/primitives";
import { TraceOutcomeChart } from "@/components/projects/ProjectCharts";
import { OutcomeTrend, ProjectHealth } from "@/components/projects/ProjectHealth";
import { useProjects } from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import { HEALTH_SEVERITY, workflowHealth, workflowLabel } from "@/lib/projects";
import { cn } from "@/lib/utils";
import type { ApiProject } from "@/api/client";

export const Route = createFileRoute("/projects/")({
  head: () => ({
    meta: [
      { title: "Workflows — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content: "Every workflow, with its trace volume, error rate and latency.",
      },
      { property: "og:title", content: "Workflows — Mistral Observability Workflow Reliability" },
      { property: "og:description", content: "Every workflow and its traces." },
    ],
  }),
  component: ProjectsList,
});

const PAGE_SIZE = 10;

type HealthFilter = "all" | "failing" | "healthy" | "idle";
type SortKey = "name" | "health" | "last" | "traces" | "error" | "avg" | "tokens";

const HEALTH_MATCH: Record<HealthFilter, (p: ApiProject) => boolean> = {
  all: () => true,
  failing: (p) => ["degraded", "failing"].includes(workflowHealth(p)),
  healthy: (p) => ["healthy", "recovering"].includes(workflowHealth(p)),
  idle: (p) => p.total_traces === 0,
};

const SORT_VALUE: Record<Exclude<SortKey, "name">, (p: ApiProject) => number> = {
  health: (p) => HEALTH_SEVERITY[workflowHealth(p)],
  last: (p) => (p.last_trace_at ? new Date(p.last_trace_at).getTime() || 0 : 0),
  traces: (p) => p.total_traces,
  error: (p) => p.error_rate_pct,
  avg: (p) => p.avg_duration_ms,
  tokens: (p) => p.total_tokens,
};

function ProjectsList() {
  const navigate = useNavigate();
  const { filters, setFilters, hours, environment } = useFilters();
  const { data, isLoading, isError } = useProjects({
    hours,
    environment,
    streaming: filters.streaming,
  });
  const [health, setHealth] = useState<HealthFilter>("all");
  // Default: the workflows that need attention come first.
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "health", dir: -1 });
  const summary = data?.summary;

  const all = useMemo(() => data?.projects ?? [], [data]);

  const projects = useMemo(() => {
    const q = filters.search.toLowerCase().trim();
    const compare = (a: ApiProject, b: ApiProject) => {
      // Projects with no runs in range have nothing to rank by, so they always sit last.
      const idle = Number(a.total_traces === 0) - Number(b.total_traces === 0);
      if (idle !== 0) return idle;
      if (sort.key === "name")
        return workflowLabel(a).label.localeCompare(workflowLabel(b).label) * sort.dir;
      const value = SORT_VALUE[sort.key];
      return (
        (value(a) - value(b)) * sort.dir ||
        b.error_rate_pct - a.error_rate_pct ||
        b.total_traces - a.total_traces
      );
    };
    return all
      .filter(
        (p) =>
          HEALTH_MATCH[health](p) &&
          (!q ||
            workflowLabel(p).label.toLowerCase().includes(q) ||
            p.display_name.toLowerCase().includes(q) ||
            p.name.toLowerCase().includes(q)),
      )
      .sort(compare);
  }, [all, filters.search, health, sort]);

  const [page, setPage] = useState(0);
  // A new search, filter or sort starts again from the first page.
  useEffect(() => setPage(0), [filters.search, health, sort]);
  const pageCount = Math.max(1, Math.ceil(projects.length / PAGE_SIZE));
  const current = Math.min(page, pageCount - 1);
  const visible = projects.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE);

  const toggleSort = (key: SortKey) =>
    setSort((p) => ({ key, dir: p.key === key ? (-p.dir as 1 | -1) : key === "name" ? 1 : -1 }));

  const Th = ({ k, children, right }: { k?: SortKey; children?: string; right?: boolean }) => (
    <th
      className={cn("px-3 py-2 font-medium whitespace-nowrap", right ? "text-right" : "text-left")}
    >
      {k ? (
        <button
          onClick={() => toggleSort(k)}
          className={cn(
            "inline-flex items-center gap-1 hover:text-foreground",
            sort.key === k && "text-foreground",
          )}
        >
          {children}
          <ArrowUpDown className="size-3" />
        </button>
      ) : (
        children
      )}
    </th>
  );

  const hasFilters = !!filters.search || health !== "all";

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Workflows"
        description="Every workflow, with the health of its traces in the selected time range."
      />

      {isError && (
        <div className="mb-3 rounded-lg border bg-card p-4 text-xs text-destructive">
          Failed to load workflows — check the backend is running and MISTRAL_API_KEY is set.
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-2">
        <TraceOutcomeChart
          total={summary?.total_traces ?? 0}
          failed={summary?.failed_traces ?? 0}
          running={summary?.running_traces ?? 0}
          loading={isLoading}
        />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-1">
          <StatCard
            label="Workflows"
            value={<CountUp value={summary?.total_projects ?? 0} />}
            sub={`${summary?.active_projects ?? 0} with traces in range`}
          />
          <StatCard
            label="Avg latency"
            value={summary?.avg_duration_ms ? fmtMs(summary.avg_duration_ms) : "—"}
            sub={summary?.p95_duration_ms ? `p95 ${fmtMs(summary.p95_duration_ms)}` : undefined}
          />
        </div>
      </div>

      <div className="mt-4 mb-3 flex flex-wrap items-center gap-2">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
          <input
            value={filters.search}
            onChange={(e) => setFilters({ search: e.target.value })}
            placeholder="Search workflows…"
            aria-label="Search workflows"
            className={cn(inputCls, "w-full pl-8")}
          />
        </div>
        <Segmented
          value={health}
          onChange={setHealth}
          options={[
            { value: "all", label: `All ${all.length}` },
            {
              value: "failing",
              label: `Needs attention ${all.filter(HEALTH_MATCH.failing).length}`,
            },
            { value: "healthy", label: `Healthy ${all.filter(HEALTH_MATCH.healthy).length}` },
            { value: "idle", label: `No traces ${all.filter(HEALTH_MATCH.idle).length}` },
          ]}
        />
        {data?.truncated && (
          <span className="text-xs text-subtle">
            Most recent traces only — counts are a lower bound for this range.
          </span>
        )}
      </div>

      <div className="overflow-hidden rounded-lg border bg-card">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[920px] table-fixed text-[13px]">
            {/* Widths follow what each column holds: names get the most room, numbers only what they need. */}
            <colgroup>
              <col className="w-[27%]" />
              <col className="w-[12%]" />
              <col className="w-[10%]" />
              <col className="w-[17%]" />
              <col className="w-[8%]" />
              <col className="w-[9%]" />
              <col className="w-[10%]" />
              <col className="w-[7%]" />
              <col className="w-8" />
            </colgroup>
            <thead className="border-b text-xs text-subtle">
              <tr>
                <Th k="name">Workflow</Th>
                <Th k="health">Health</Th>
                <Th>Trend</Th>
                <Th k="last">Last trace</Th>
                <Th k="traces" right>
                  Traces
                </Th>
                <Th k="error" right>
                  Error rate
                </Th>
                <Th k="avg" right>
                  Avg latency
                </Th>
                <Th k="tokens" right>
                  Tokens
                </Th>
                <th className="w-8 px-2 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {isLoading ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <tr key={i}>
                    {Array.from({ length: 9 }).map((__, j) => (
                      <td key={j} className="px-3 py-3.5">
                        <div className="h-3 animate-pulse rounded-sm bg-muted" />
                      </td>
                    ))}
                  </tr>
                ))
              ) : projects.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-3 py-14 text-center text-muted-foreground">
                    {hasFilters
                      ? "No workflow matches these filters."
                      : "No workflows exist for this API key. Create a workflow in the Mistral console and it will appear here."}
                  </td>
                </tr>
              ) : (
                visible.map((p) => {
                  const idle = p.total_traces === 0;
                  const { label, id } = workflowLabel(p);
                  return (
                    <tr
                      key={p.id}
                      onClick={() =>
                        navigate({ to: "/projects/$projectName", params: { projectName: p.name } })
                      }
                      className="cursor-pointer hover:bg-muted/50"
                    >
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-2">
                          <Link
                            to="/projects/$projectName"
                            params={{ projectName: p.name }}
                            onClick={(e) => e.stopPropagation()}
                            className={cn(
                              "truncate font-medium hover:underline",
                              idle && "text-muted-foreground",
                            )}
                          >
                            {label}
                          </Link>
                          {p.archived && (
                            <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                              Archived
                            </span>
                          )}
                        </div>
                        {(id || p.description) && (
                          <div
                            className="truncate text-xs text-subtle"
                            title={p.description ?? undefined}
                          >
                            {id ? (
                              <span className="font-mono text-[11px]">{id}</span>
                            ) : (
                              p.description
                            )}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <ProjectHealth project={p} />
                      </td>
                      <td className="px-3 py-2.5">
                        <OutcomeTrend outcomes={p.recent_outcomes} />
                      </td>
                      <td className="px-3 py-2.5">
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
                      <td className="tnum px-3 py-2.5 text-right">
                        {idle ? <span className="text-subtle">—</span> : p.total_traces}
                      </td>
                      <td
                        className={cn(
                          "tnum px-3 py-2.5 text-right",
                          p.failed_traces > 0 && "text-destructive",
                        )}
                      >
                        {idle ? <span className="text-subtle">—</span> : `${p.error_rate_pct}%`}
                      </td>
                      <td className="tnum px-3 py-2.5 text-right">
                        {p.avg_duration_ms > 0 ? (
                          fmtMs(p.avg_duration_ms)
                        ) : (
                          <span className="text-subtle">—</span>
                        )}
                      </td>
                      <td className="tnum px-3 py-2.5 text-right text-muted-foreground">
                        {p.total_tokens > 0 ? (
                          <CountUp value={p.total_tokens} compact />
                        ) : (
                          <span className="text-subtle">—</span>
                        )}
                      </td>
                      <td className="px-2 py-2.5 text-subtle">
                        <ChevronRight className="size-4" />
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
        {projects.length > PAGE_SIZE && (
          <div className="flex items-center justify-between gap-3 border-t px-3 py-2 text-xs text-subtle">
            <span className="tnum">
              {current * PAGE_SIZE + 1}–{current * PAGE_SIZE + visible.length} of {projects.length}
            </span>
            <div className="flex items-center gap-2">
              <button
                className={btnGhost}
                disabled={current === 0}
                onClick={() => setPage(current - 1)}
              >
                <ChevronLeft className="size-4" />
                Previous
              </button>
              <span className="tnum">
                Page {current + 1} of {pageCount}
              </span>
              <button
                className={btnGhost}
                disabled={current >= pageCount - 1}
                onClick={() => setPage(current + 1)}
              >
                Next
                <ChevronRight className="size-4" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
