import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowUpDown,
  Award,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Play,
  Search,
  Sparkles,
} from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import {
  CopyId,
  DetailDrawer,
  JsonInspector,
  PanelCard,
  StatusDot,
  StatusPill,
  btnGhost,
  fmtMs,
  inputCls,
  RelTime,
} from "@/components/shared/primitives";
import { WaterfallTimeline } from "@/components/traces/WaterfallTimeline";
import {
  useTraceList,
  useTraceSpans,
  useEvaluateTraceSuite,
} from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import { modelColor } from "@/lib/model-colors";
import { Can } from "@/context/auth-context";
import { cn } from "@/lib/utils";
import type {
  ApiTrace,
  ApiSpan,
  ApiEvaluateTraceSuiteResponse,
  ApiTraceEvaluationItem,
} from "@/api/client";
import type { Span } from "@/types/observability";

// ── Attribute display-name map ────────────────────────────────────────────────
// Maps raw backend keys (from span_attributes + injected fields in map_spans)
// to human-readable labels shown in the span detail drawer.
const ATTR_LABELS: Record<string, string> = {
  // GenAI / OpenTelemetry semantic conventions
  "gen_ai.agent.name": "Agent name",
  "gen_ai.system": "AI System",
  "gen_ai.request.model": "Request model",
  "gen_ai.response.model": "Response model",
  "gen_ai.usage.input_tokens": "Input tokens",
  "gen_ai.usage.output_tokens": "Output tokens",
  "gen_ai.operation.name": "Operation",
  // Fields injected by map_spans from top-level span dict
  request_model: "Request model",
  response_model: "Response model",
  temperature: "Temperature",
  tool_name: "Tool name",
  // Common OTel HTTP / RPC fields
  "http.method": "HTTP Method",
  "http.status_code": "HTTP Status",
  "http.url": "URL",
  "rpc.method": "RPC Method",
  "rpc.service": "RPC Service",
  // Mistral-specific
  "mistral.agent.id": "Agent ID",
  "mistral.model": "Model",
  "mistral.workflow.name": "Workflow",
};

function formatSpanAttributes(
  attrs: Record<string, string | number>,
): Record<string, string | number> {
  return Object.fromEntries(Object.entries(attrs).map(([k, v]) => [ATTR_LABELS[k] ?? k, v]));
}

export const Route = createFileRoute("/traces")({
  // ?trace=<id> opens that trace's detail drawer (used by workflow trace links);
  // ?tail=true turns the live tail on (old /live-feed links land here).
  validateSearch: (search: Record<string, unknown>): { trace?: string; tail?: boolean } => ({
    ...(typeof search["trace"] === "string" && search["trace"] ? { trace: search["trace"] } : {}),
    ...(search["tail"] === true || search["tail"] === "true" ? { tail: true } : {}),
  }),
  head: () => ({
    meta: [
      { title: "Traces — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Search, filter and inspect individual traces by status, model, latency and tokens.",
      },
      { property: "og:title", content: "Traces — Mistral Observability Workflow Reliability" },
      {
        property: "og:description",
        content: "Span waterfalls, durations and linked chat completion events.",
      },
    ],
  }),
  component: Traces,
});

// Map ApiSpan → Span (the shape WaterfallTimeline expects)
function toSpan(s: ApiSpan): Span {
  return {
    span_id: s.span_id,
    parent_span_id: s.parent_span_id,
    trace_id: s.trace_id,
    name: s.name,
    kind: s.kind,
    start_ms: s.start_ms,
    duration_ms: s.duration_ms,
    status: s.status,
    agent_name: s.agent_name ?? undefined,
    tokens: s.tokens ?? undefined,
    event_id: s.event_id ?? undefined,
    attributes: s.attributes,
  };
}

// ── Skeleton helpers ──────────────────────────────────────────────────────────
function SkeletonRow() {
  return (
    <tr>
      {Array.from({ length: COLUMNS }).map((_, i) => (
        <td key={i} className="px-3 py-3">
          <div className="h-3 animate-pulse rounded-sm bg-muted" />
        </td>
      ))}
    </tr>
  );
}

function SkeletonWaterfall() {
  return (
    <div className="space-y-2 p-3">
      {Array.from({ length: 5 }).map((_, i) => (
        <div
          key={i}
          className="h-7 animate-pulse rounded bg-muted"
          style={{ width: `${60 + i * 8}%` }}
        />
      ))}
    </div>
  );
}

// ── Formatted Markdown Helper ──────────────────────────────────────────────

function FormattedMarkdownText({ content }: { content: string }) {
  if (!content) return null;
  const lines = content.split("\n");

  return (
    <div className="space-y-1 tnum text-xs leading-relaxed">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={idx} className="h-0.5" />;

        if (trimmed.startsWith("### ") || trimmed.startsWith("## ") || trimmed.startsWith("# ")) {
          const text = trimmed.replace(/^#+\s+/, "");
          return (
            <h3
              key={idx}
              className="mt-2 font-bold text-xs text-info border-b border-border/40 pb-0.5"
            >
              {formatInlineMarkdown(text)}
            </h3>
          );
        }

        if (trimmed.startsWith("#### ")) {
          const text = trimmed.replace(/^####\s+/, "");
          return (
            <h4 key={idx} className="mt-1.5 font-bold text-xs text-foreground">
              {formatInlineMarkdown(text)}
            </h4>
          );
        }

        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          const listText = trimmed.replace(/^[-*]\s+/, "");
          return (
            <div key={idx} className="flex items-start gap-1.5 pl-1.5 text-foreground/90 my-0.5">
              <span className="text-warning select-none">•</span>
              <div>{formatInlineMarkdown(listText)}</div>
            </div>
          );
        }

        if (trimmed.toLowerCase().includes("score:")) {
          return (
            <div
              key={idx}
              className="my-1.5 rounded-lg border border-success/40 bg-[color-mix(in_oklab,var(--pop-lime)_12%,transparent)] p-1.5 font-bold text-success"
            >
              {formatInlineMarkdown(trimmed)}
            </div>
          );
        }

        return (
          <p key={idx} className="text-foreground/90 my-0.5">
            {formatInlineMarkdown(trimmed)}
          </p>
        );
      })}
    </div>
  );
}

function formatInlineMarkdown(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={i} className="font-bold text-foreground">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return part;
  });
}

// ── Trace Suite Evaluator Scoreboard Component ─────────────────────────────

function TraceSuiteEvaluatorCard({ traceId }: { traceId: string }) {
  const evalSuiteMutation = useEvaluateTraceSuite();
  const [suiteResult, setSuiteResult] = useState<ApiEvaluateTraceSuiteResponse | null>(null);

  const handleEvaluateSuite = () => {
    evalSuiteMutation.mutate(
      { traceId },
      {
        onSuccess: (data) => setSuiteResult(data),
      },
    );
  };

  return (
    <PanelCard
      title="Trace evaluation scoreboard"
      right={
        <div className="flex items-center gap-1.5 tnum text-xs text-info">
          <Sparkles className="size-3.5" />
          <span>Full judge suite</span>
        </div>
      }
    >
      <div className="space-y-3 tnum text-xs">
        {/* Trigger Button */}
        <div className="flex items-center justify-between gap-3">
          <div className="text-xs text-muted-foreground">
            Evaluates reconstructed span tree across all 4 core registered judges.
          </div>
          <Can permission="evaluations:run">
            <button
              onClick={handleEvaluateSuite}
              disabled={evalSuiteMutation.isPending}
              className="flex items-center gap-2 shrink-0 rounded-lg bg-primary px-3 py-1.5 tnum text-xs font-semibold text-primary-foreground shadow-sm hover:opacity-90 active:scale-[0.99] disabled:opacity-50 transition-all"
            >
              {evalSuiteMutation.isPending ? (
                <>
                  <Loader2 className="size-3.5 animate-spin" />
                  <span>Evaluating trace suite…</span>
                </>
              ) : (
                <>
                  <Play className="size-3.5 fill-current" />
                  <span>Run judge suite</span>
                </>
              )}
            </button>
          </Can>
        </div>

        {/* Error notification */}
        {evalSuiteMutation.isError && (
          <div className="rounded-lg border border-[color-mix(in_oklab,var(--pop-pink)_40%,transparent)] bg-[color-mix(in_oklab,var(--pop-pink)_10%,transparent)] p-2.5 text-xs text-destructive">
            ⚠ Evaluation suite failed: {(evalSuiteMutation.error as Error).message}
          </div>
        )}

        {/* Evaluation Scoreboard Grid */}
        {suiteResult && (
          <div className="space-y-3 pt-2">
            <div className="flex items-center justify-between border-b border-border/40 pb-2">
              <span className="font-semibold text-foreground">
                Evaluated {suiteResult.total_judges_evaluated} Judges for Trace `
                {traceId.slice(0, 14)}…`
              </span>
              <span className="text-xs text-success font-semibold">✓ Completed</span>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              {suiteResult.evaluations.map((item) => {
                const evalDict = (item.evaluation ?? {}) as Record<string, unknown>;
                const output = item.evaluation?.output;
                const rawValue =
                  output?.label ??
                  output?.value ??
                  output?.score ??
                  evalDict["answer"] ??
                  evalDict["label"] ??
                  evalDict["score"];
                const explanation =
                  output?.explanation ??
                  output?.reasoning ??
                  (typeof evalDict["analysis"] === "string" ? evalDict["analysis"] : undefined) ??
                  (typeof evalDict["explanation"] === "string"
                    ? evalDict["explanation"]
                    : undefined);

                let highlightScore =
                  rawValue !== undefined && rawValue !== null ? String(rawValue) : "";
                if (!highlightScore || highlightScore === "undefined") {
                  const scoreMatch = explanation?.match(
                    /(?:\*\*Score\*\*|Score):\s*([0-9.]+(?:\s*\([^)]+\))?)/i,
                  );
                  if (scoreMatch && scoreMatch[1]) {
                    highlightScore = scoreMatch[1];
                  } else {
                    highlightScore = item.error ? "FAILED" : "EVALUATED";
                  }
                }

                return (
                  <div
                    key={item.judge_id}
                    className="overflow-hidden rounded-lg border border-border/60 bg-elevated/80 p-3 space-y-2 shadow-sm"
                  >
                    {/* Highlighted Score Banner First */}
                    <div className="flex items-center justify-between border-b border-border/40 pb-2">
                      <div className="flex items-center gap-1.5">
                        <Award className="size-4 text-info" />
                        <span
                          className="font-semibold text-foreground text-xs truncate max-w-[160px]"
                          title={item.judge_name}
                        >
                          {item.judge_name}
                        </span>
                      </div>

                      <span
                        className={`rounded-md px-2 py-0.5 text-xs font-bold ${
                          highlightScore.includes("1.0") ||
                          highlightScore.includes("ACHIEVED") ||
                          highlightScore.includes("CORRECT")
                            ? "bg-[color-mix(in_oklab,var(--pop-lime)_20%,transparent)] text-success border border-success/40"
                            : highlightScore.includes("FAILED") ||
                                highlightScore.startsWith("0.") ||
                                highlightScore.includes("0.0")
                              ? "bg-[color-mix(in_oklab,var(--pop-pink)_20%,transparent)] text-destructive border border-destructive/40"
                              : "bg-[color-mix(in_oklab,var(--pop-amber)_20%,transparent)] text-warning border border-warning/40"
                        }`}
                      >
                        {highlightScore}
                      </span>
                    </div>

                    {/* Verdict Rationale Text Below */}
                    {item.error ? (
                      <div className="text-xs text-destructive">{item.error}</div>
                    ) : explanation ? (
                      <div className="max-h-[180px] overflow-y-auto rounded-lg border border-border/40 bg-background/50 p-2">
                        <FormattedMarkdownText content={explanation} />
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </PanelCard>
  );
}

// ── Main component ────────────────────────────────────────────────────────────

type SortKey = "ts" | "latency" | "tokens" | "spans";
type StatusFilter = "all" | ApiTrace["status"];
const PAGE = 15;
const COLUMNS = 7;
/** Latency above this is shown in amber. */
const SLOW_MS = 3000;
/** How often the live tail asks the backend for new traces. */
const TAIL_INTERVAL_MS = 10_000;
/** How long a trace that arrived during the tail stays highlighted. */
const TAIL_HIGHLIGHT_MS = 8000;

const sortValue: Record<SortKey, (t: ApiTrace) => number> = {
  ts: (t) => new Date(t.started_at).getTime() || 0,
  latency: (t) => t.duration_ms,
  tokens: (t) => (t.input_tokens ?? 0) + (t.output_tokens ?? 0),
  spans: (t) => t.nb_spans,
};

function rangeLabel(hours: number) {
  if (hours < 48) return `last ${hours} hour${hours === 1 ? "" : "s"}`;
  return `last ${Math.round(hours / 24)} days`;
}

function Traces() {
  const { filters, setFilters, hours, environment } = useFilters();
  const { trace: selectedId, tail = false } = Route.useSearch();
  const navigate = Route.useNavigate();
  const [status, setStatus] = useState<StatusFilter>("all");
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "ts", dir: -1 });
  const [page, setPage] = useState(0);

  // Live tail: poll often, skip the backend cache, newest first. It stops while the header is paused.
  const tailing = tail && filters.streaming;

  const {
    data: tracesData,
    isLoading: tracesLoading,
    isError: tracesError,
    dataUpdatedAt,
  } = useTraceList({
    page_size: 200,
    environment,
    hours,
    model: filters.model === "all" ? undefined : filters.model,
    q: filters.search.trim() || undefined,
    streaming: filters.streaming,
    ...(tailing ? { fresh: true, refetchMs: TAIL_INTERVAL_MS } : {}),
    ...(status === "all" ? {} : { status }),
  });

  const rawTraces: ApiTrace[] = useMemo(() => tracesData?.traces ?? [], [tracesData]);

  // Apply search, model, status and time range filters, then sort
  const rows = useMemo(() => {
    const q = filters.search.toLowerCase().trim();
    const cutoff = hours ? Date.now() - hours * 3600 * 1000 : null;
    const value = sortValue[sort.key];
    return rawTraces
      .filter((t) => {
        if (q && !t.trace_id.toLowerCase().includes(q) && !t.root.toLowerCase().includes(q))
          return false;
        if (filters.model !== "all" && !t.models_used?.includes(filters.model)) return false;
        if (status !== "all" && t.status !== status) return false;
        if (cutoff && t.started_at) {
          const ts = new Date(t.started_at).getTime();
          if (!isNaN(ts) && ts < cutoff) return false;
        }
        return true;
      })
      .sort((a, b) => (value(a) - value(b)) * sort.dir);
  }, [rawTraces, filters.search, filters.model, status, hours, sort]);

  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const current = Math.min(page, pages - 1);
  const view = rows.slice(current * PAGE, current * PAGE + PAGE);
  const toggleSort = (key: SortKey) => {
    setSort((p) => ({ key, dir: p.key === key ? (-p.dir as 1 | -1) : -1 }));
    setPage(0);
  };
  const selectTrace = (id: string | null) =>
    navigate({ search: { ...(id ? { trace: id } : {}), ...(tail ? { tail: true } : {}) }, replace: true });
  const setTail = (on: boolean) => {
    if (on) {
      // A tail reads newest first from the top of the list.
      setSort({ key: "ts", dir: -1 });
      setPage(0);
      if (!filters.streaming) setFilters({ streaming: true });
    }
    void navigate({
      search: { ...(selectedId ? { trace: selectedId } : {}), ...(on ? { tail: true } : {}) },
      replace: true,
    });
  };

  // Traces that arrive while the tail is on are highlighted for a few seconds.
  const seen = useRef<Set<string> | null>(null);
  const [arrived, setArrived] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (!tailing) {
      seen.current = null;
      return;
    }
    const ids = rawTraces.map((t) => t.trace_id);
    // The first page shown after switching the tail on is the baseline, not news.
    if (seen.current === null) {
      if (tracesData) seen.current = new Set(ids);
      return;
    }
    const fresh = ids.filter((id) => !seen.current!.has(id));
    if (fresh.length === 0) return;
    fresh.forEach((id) => seen.current!.add(id));
    setArrived((prev) => new Set([...prev, ...fresh]));
    const timer = setTimeout(
      () => setArrived((prev) => new Set([...prev].filter((id) => !fresh.includes(id)))),
      TAIL_HIGHLIGHT_MS,
    );
    return () => clearTimeout(timer);
  }, [tailing, rawTraces, tracesData]);
  const hasFilters = !!filters.search || status !== "all" || filters.model !== "all";

  const Th = ({ k, children, right }: { k?: SortKey; children: string; right?: boolean }) => (
    <th className={cn("px-3 py-2 font-medium", right ? "text-right" : "text-left")}>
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

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Traces"
        description={
          <>
            {rows.length} trace{rows.length === 1 ? "" : "s"} match · {rangeLabel(hours)}
            {tail && (
              <>
                {" · "}
                {tailing ? (
                  <>
                    live tail, checked{" "}
                    {dataUpdatedAt ? <RelTime iso={new Date(dataUpdatedAt).toISOString()} /> : "just now"}
                  </>
                ) : (
                  "live tail paused"
                )}
              </>
            )}
          </>
        }
        right={
          <button
            onClick={() => setTail(!tail)}
            aria-pressed={tail}
            title={
              tail
                ? "Live tail is on: new traces appear at the top every 10 seconds. Click to turn off."
                : "Show new traces at the top as they arrive, checking every 10 seconds."
            }
            className={cn(btnGhost, tail && "border-primary/60 text-accent-foreground")}
          >
            <span className={cn("size-1.5 rounded-full", tailing ? "animate-pulse bg-success" : "bg-subtle")} />
            Live tail
          </button>
        }
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
          <input
            value={filters.search}
            onChange={(e) => {
              setFilters({ search: e.target.value });
              setPage(0);
            }}
            placeholder="Search trace id or root span…"
            aria-label="Search traces"
            className={cn(inputCls, "w-full pl-8")}
          />
        </div>
        <select
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as StatusFilter);
            setPage(0);
          }}
          aria-label="Status"
          className={inputCls}
        >
          <option value="all">All statuses</option>
          <option value="ok">Success</option>
          <option value="error">Failed</option>
        </select>
        {hasFilters && (
          <button
            onClick={() => {
              setFilters({ search: "", model: "all" });
              setStatus("all");
              setPage(0);
            }}
            className="text-xs text-accent-foreground hover:underline"
          >
            Clear filters
          </button>
        )}
        <span className="ml-auto flex items-center gap-1.5 text-xs text-subtle">
          <span className="size-2 rounded-sm bg-warning" />
          Latency over {fmtMs(SLOW_MS)}
        </span>
      </div>

      {tracesError && (
        <div className="mb-3 rounded-lg border bg-card p-4 text-xs text-destructive">
          Failed to load traces — confirm the backend is running and MISTRAL_API_KEY is set.
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border bg-card">
        <table className="w-full text-[13px]">
          <thead className="border-b text-xs text-subtle">
            <tr>
              <Th>Trace</Th>
              <Th>Status</Th>
              <Th>Model</Th>
              <Th k="latency" right>
                Latency
              </Th>
              <Th k="tokens" right>
                Tokens in / out
              </Th>
              <Th k="spans" right>
                Spans
              </Th>
              <Th k="ts" right>
                Time
              </Th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {tracesLoading
              ? Array.from({ length: 8 }).map((_, i) => <SkeletonRow key={i} />)
              : view.map((t) => {
                  const models = t.models_used ?? [];
                  return (
                    <tr
                      key={t.trace_id}
                      onClick={() => selectTrace(t.trace_id)}
                      className={cn(
                        "cursor-pointer transition-colors duration-700 hover:bg-muted/50",
                        arrived.has(t.trace_id) && "bg-success/10",
                        selectedId === t.trace_id && "bg-accent/40",
                      )}
                    >
                      <td className="max-w-[420px] px-3 py-2">
                        <div className="truncate" title={t.root}>
                          {t.root}
                        </div>
                        <div className="truncate font-mono text-[11px] text-subtle">
                          {t.trace_id}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <StatusDot status={t.status} />
                      </td>
                      <td className="px-3 py-2">
                        {models.length === 0 ? (
                          <span
                            className="text-xs whitespace-nowrap text-subtle"
                            title="Mistral reports no model for this trace: none of its spans is an LLM call that records one."
                          >
                            Not recorded
                          </span>
                        ) : (
                          <span
                            className="inline-flex items-center gap-1.5 whitespace-nowrap"
                            title={models.join(", ")}
                          >
                            <span
                              className="size-2 rounded-sm"
                              style={{ background: modelColor(models[0]) }}
                            />
                            {models[0]}
                            {models.length > 1 && (
                              <span className="text-subtle">+{models.length - 1}</span>
                            )}
                          </span>
                        )}
                      </td>
                      <td
                        className={cn(
                          "tnum px-3 py-2 text-right",
                          t.duration_ms > SLOW_MS && "text-warning",
                        )}
                        title={t.duration_ms > SLOW_MS ? `Slower than ${fmtMs(SLOW_MS)}` : undefined}
                      >
                        {fmtMs(t.duration_ms)}
                      </td>
                      <td className="tnum px-3 py-2 text-right text-muted-foreground">
                        {(t.input_tokens ?? 0).toLocaleString()} /{" "}
                        {(t.output_tokens ?? 0).toLocaleString()}
                      </td>
                      <td className="tnum px-3 py-2 text-right">{t.nb_spans}</td>
                      <td className="tnum px-3 py-2 text-right whitespace-nowrap text-subtle">
                        {t.started_at ? <RelTime iso={t.started_at} /> : "—"}
                      </td>
                    </tr>
                  );
                })}
            {!tracesLoading && view.length === 0 && (
              <tr>
                <td colSpan={COLUMNS} className="px-3 py-14 text-center text-muted-foreground">
                  {hasFilters ? "No traces match these filters." : "No traces in this time range."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <div className="flex items-center justify-between border-t px-3 py-2 text-xs text-subtle">
          <span className="tnum">
            {rows.length ? current * PAGE + 1 : 0}–{Math.min(rows.length, (current + 1) * PAGE)} of{" "}
            {rows.length}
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
      </div>

      {selectedId && (
        <TraceDrawer
          key={selectedId}
          traceId={selectedId}
          // A linked trace may fall outside the active filters; the drawer then falls back to its spans.
          trace={rawTraces.find((t) => t.trace_id === selectedId) ?? null}
          onClose={() => selectTrace(null)}
        />
      )}
    </div>
  );
}

// ── Trace detail drawer ───────────────────────────────────────────────────────

function TraceDrawer({
  traceId,
  trace,
  onClose,
}: {
  traceId: string;
  trace: ApiTrace | null;
  onClose: () => void;
}) {
  const { data: spansData, isLoading: spansLoading } = useTraceSpans(traceId);
  const [span, setSpan] = useState<Span | null>(null);

  const spans: Span[] = useMemo(() => (spansData?.spans ?? []).map(toSpan), [spansData]);
  const total = trace?.duration_ms || Math.max(0, ...spans.map((s) => s.start_ms + s.duration_ms));
  const status =
    trace?.status ??
    (spans.length ? (spans.some((s) => s.status === "error") ? "error" : "ok") : null);
  const models = trace?.models_used ?? [];

  const facts: [string, ReactNode][] = [
    ["Status", status ? <StatusDot status={status} /> : "—"],
    ["Latency", total ? fmtMs(total) : "—"],
    ["Spans", trace?.nb_spans ?? (spansLoading ? "—" : spans.length)],
    ["Model", models.length ? models.join(", ") : "—"],
    [
      "Tokens in / out",
      trace
        ? `${(trace.input_tokens ?? 0).toLocaleString()} / ${(trace.output_tokens ?? 0).toLocaleString()}`
        : "—",
    ],
    ["Started", trace?.started_at ? <RelTime iso={trace.started_at} /> : "—"],
  ];

  return (
    <DetailDrawer
      open
      onClose={onClose}
      title={trace?.root ?? "Trace"}
      subtitle={<CopyId value={traceId} chars={40} />}
      width={760}
    >
      <div className="space-y-5">
        <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
          {facts.map(([k, v]) => (
            <div key={k} className="min-w-0 rounded-md border bg-card p-2.5">
              <dt className="text-subtle">{k}</dt>
              <dd
                className="tnum mt-1 truncate text-[13px]"
                title={typeof v === "string" ? v : undefined}
              >
                {v}
              </dd>
            </div>
          ))}
        </dl>

        <div className="rounded-md border bg-card p-3">
          <div className="mb-2 text-xs text-subtle">Span timeline</div>
          {spansLoading ? (
            <SkeletonWaterfall />
          ) : spans.length === 0 ? (
            <div className="py-6 text-center text-xs text-muted-foreground">
              No spans found for this trace.
            </div>
          ) : (
            <WaterfallTimeline
              spans={spans}
              total={total || 1}
              onSelect={setSpan}
              selectedId={span?.span_id ?? null}
            />
          )}
        </div>

        {span && (
          <div className="space-y-3 rounded-md border bg-card p-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="truncate text-[13px] font-medium">{span.name}</div>
                <CopyId value={span.span_id} chars={24} />
              </div>
              <button
                onClick={() => setSpan(null)}
                className="shrink-0 text-xs text-accent-foreground hover:underline"
              >
                Hide span
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <StatusPill status={span.status} />
              <span className="tnum">{fmtMs(span.duration_ms)}</span>
              <span className="tnum text-muted-foreground">start +{fmtMs(span.start_ms)}</span>
              <span className="text-muted-foreground">kind {span.kind}</span>
              {span.agent_name && (
                <span className="text-muted-foreground">agent {span.agent_name}</span>
              )}
              {span.tokens != null && (
                <span className="tnum">{span.tokens.toLocaleString()} tokens</span>
              )}
            </div>
            {span.event_id && (
              <div className="text-xs text-muted-foreground">
                Linked chat completion <CopyId value={span.event_id} chars={20} className="ml-1" />
              </div>
            )}
            <div>
              <div className="mb-1 text-xs text-subtle">Attributes</div>
              <JsonInspector data={formatSpanAttributes(span.attributes)} />
            </div>
          </div>
        )}

        {/* Runs the full suite of core judges across the trace tree */}
        <TraceSuiteEvaluatorCard traceId={traceId} />
      </div>
    </DetailDrawer>
  );
}
