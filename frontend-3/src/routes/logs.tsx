import { createFileRoute } from "@tanstack/react-router";
import { Fragment, useMemo, useState } from "react";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis } from "recharts";
import { ChevronDown, ChevronLeft, ChevronRight, ScrollText } from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import {
  JsonInspector,
  PageLoader,
  PanelCard,
  StatusPill,
  axisProps,
  btnGhost,
  inputCls,
  sentenceCase,
  tooltipProps,
} from "@/components/shared/primitives";
import { useLogList } from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import { cn } from "@/lib/utils";

const LEVELS = ["all", "error", "warn", "info", "debug"] as const;
type Level = (typeof LEVELS)[number];

export const Route = createFileRoute("/logs")({
  validateSearch: (s: Record<string, unknown>) => ({
    level: (LEVELS as readonly string[]).includes(s["level"] as string) ? (s["level"] as Level) : "all",
  }),
  head: () => ({
    meta: [
      { title: "Logs — Mistral Observability Workflow Reliability" },
      { name: "description", content: "Search and filter structured logs by severity and service." },
      { property: "og:title", content: "Logs — Mistral Observability Workflow Reliability" },
      { property: "og:description", content: "Search and filter structured logs by severity and service." },
    ],
  }),
  component: Logs,
});

const PAGE = 25;
// StatusPill has no "warn"/"info"/"debug" entries; map severities onto statuses it colours.
const PILL: Record<string, string> = { error: "error", warn: "warning", info: "running", debug: "scheduled" };

function Logs() {
  const { filters, setFilters } = useFilters();
  const { level } = Route.useSearch();
  const nav = Route.useNavigate();
  const [service, setService] = useState("all");
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<string | null>(null);

  const tail = filters.streaming;

  // GET /api/logs — severity is filtered by the backend, service and search on the returned page.
  const logParams: { page_size: number; severity?: string; streaming: boolean } = { page_size: 200, streaming: tail };
  if (level !== "all") logParams.severity = level;
  const { data, isLoading, isError, error } = useLogList(logParams);
  const logs = useMemo(() => data?.logs ?? [], [data]);

  const services = useMemo(() => [...new Set(logs.map((l) => l.service).filter(Boolean))].sort(), [logs]);

  const rows = useMemo(() => {
    const q = filters.search.toLowerCase().trim();
    return logs.filter(
      (l) =>
        (service === "all" || l.service === service) &&
        (!q || l.message.toLowerCase().includes(q) || l.service.toLowerCase().includes(q)),
    );
  }, [logs, service, filters.search]);

  // Lines per 10 minutes by severity, oldest first.
  const buckets = useMemo(() => {
    const b: Record<string, { t: string; error: number; warn: number; other: number }> = {};
    for (const l of rows) {
      const t = `${l.ts.slice(11, 15)}0`;
      const row = (b[t] ??= { t, error: 0, warn: 0, other: 0 });
      if (l.severity === "error") row.error++;
      else if (l.severity === "warn") row.warn++;
      else row.other++;
    }
    return Object.values(b).sort((x, y) => x.t.localeCompare(y.t));
  }, [rows]);

  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const current = Math.min(page, pages - 1);
  const view = rows.slice(current * PAGE, (current + 1) * PAGE);

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Logs"
        description={`${rows.length.toLocaleString()} log lines · structured gateway and worker logs`}
        right={
          <button onClick={() => setFilters({ streaming: !tail })} aria-pressed={tail} className={btnGhost}>
            <span className={cn("size-1.5 rounded-full", tail ? "animate-pulse bg-success" : "bg-subtle")} />
            {tail ? "Live tail" : "Paused"}
          </button>
        }
      />

      <PanelCard className="mb-4" title="Volume" subtitle="Lines per 10 minutes by severity">
        <div className="h-28">
          {buckets.length === 0 ? (
            <div className="grid h-full place-items-center text-[13px] text-subtle">No log volume to chart.</div>
          ) : (
            <ResponsiveContainer>
              <BarChart data={buckets}>
                <XAxis dataKey="t" {...axisProps} />
                <Tooltip {...tooltipProps} />
                <Bar dataKey="other" name="Info/debug" stackId="a" fill="var(--chart-1)" fillOpacity={0.45} />
                <Bar dataKey="warn" name="Warn" stackId="a" fill="var(--warning)" />
                <Bar dataKey="error" name="Error" stackId="a" fill="var(--destructive)" radius={[2, 2, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </PanelCard>

      <div className="mb-3 flex flex-wrap gap-2">
        <select
          aria-label="Level"
          value={level}
          onChange={(e) => {
            setPage(0);
            void nav({ search: { level: e.target.value as Level }, replace: true });
          }}
          className={inputCls}
        >
          {LEVELS.map((l) => (
            <option key={l} value={l}>
              {l === "all" ? "All levels" : l}
            </option>
          ))}
        </select>
        <select
          aria-label="Service"
          value={service}
          onChange={(e) => {
            setService(e.target.value);
            setPage(0);
          }}
          className={inputCls}
        >
          <option value="all">All services</option>
          {services.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </div>

      <div className="overflow-x-auto rounded-lg border bg-card">
        {isLoading ? (
          <PageLoader icon={ScrollText} title="Loading logs" hint="Fetching log lines for the selected time range." />
        ) : (
        <>
        <table className="w-full text-[13px]">
          <thead className="border-b text-xs text-subtle">
            <tr>
              {["", "Time", "Level", "Service", "Message"].map((h) => (
                <th key={h} className="px-3 py-2 text-left font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y font-mono text-xs">
            {view.map((l) => (
              <Fragment key={l.log_id}>
                <tr
                  onClick={() => setOpen(open === l.log_id ? null : l.log_id)}
                  className={cn("cursor-pointer hover:bg-muted/50", open === l.log_id && "bg-accent/30")}
                >
                  <td className="w-6 px-3">
                    <ChevronDown className={cn("size-3.5 text-subtle transition-transform", open !== l.log_id && "-rotate-90")} />
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-subtle">{l.ts.slice(11, 23)}</td>
                  <td className="px-3">
                    <StatusPill status={PILL[l.severity] ?? "scheduled"} label={sentenceCase(l.severity)} className="font-sans" />
                  </td>
                  <td className="px-3 text-muted-foreground">{l.service}</td>
                  <td className="px-3 font-sans text-[13px]">{l.message}</td>
                </tr>
                {open === l.log_id && (
                  <tr>
                    <td colSpan={5} className="bg-background px-10 py-3">
                      <JsonInspector data={l.payload ?? {}} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            {view.length === 0 && (
              <tr>
                <td colSpan={5} className={cn("py-12 text-center font-sans text-[13px]", isError ? "text-destructive" : "text-muted-foreground")}>
                  {isError
                      ? `Could not load logs: ${(error as Error | null)?.message ?? "backend unavailable"}`
                      : logs.length === 0
                        ? "No logs returned by the backend."
                        : "No logs match these filters."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <div className="flex items-center justify-between border-t px-3 py-2 text-xs text-subtle">
          <span className="tnum">
            Page {current + 1} of {pages}
          </span>
          <div className="flex gap-1">
            <button
              disabled={current === 0}
              onClick={() => setPage(current - 1)}
              aria-label="Previous page"
              className="grid size-7 place-items-center rounded border disabled:opacity-40"
            >
              <ChevronLeft className="size-3.5" />
            </button>
            <button
              disabled={current >= pages - 1}
              onClick={() => setPage(current + 1)}
              aria-label="Next page"
              className="grid size-7 place-items-center rounded border disabled:opacity-40"
            >
              <ChevronRight className="size-3.5" />
            </button>
          </div>
        </div>
        </>
        )}
      </div>
    </div>
  );
}
