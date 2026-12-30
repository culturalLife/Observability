/**
 * routes/tokens.tsx
 * ------------------
 * Token Economics: where tokens are wasted and how to fix it.
 *
 * Layout:
 *   1. Summary band — headline numbers joined to the useful-vs-wasted bar
 *   2. Two columns — the work lists (workflows, findings) on the left,
 *      reference breakdowns (detectors, models, trace lookup) in a narrow rail
 *   3. Execution inspector — a wide drawer with the span tree beside the
 *      root causes, opened from any workflow row or trace link
 */

import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  Clipboard,
  ClipboardCheck,
  Flame,
  Layers,
  Loader2,
  RefreshCw,
  Repeat,
  Scale,
  Search,
  Sparkles,
  TrendingDown,
  X,
  XCircle,
  Zap,
  type LucideIcon,
} from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import {
  CopyId,
  DetailDrawer,
  PanelCard,
  StatusPill,
  btnGhost,
  btnPrimary,
  fmtMs,
  inputCls,
} from "@/components/shared/primitives";
import {
  useTokenBreakdown,
  useTokenFindings,
  useTraceTokenFindings,
  useBridgeTokenFindingToAutoFix,
  useWorkflowBulkDiagnosis,
} from "@/api/queries";
import type {
  ApiPinpointedIssueDetail,
  ApiTokenFinding,
  ApiTokenSpanTreeNode,
  ApiTraceTokenDeepDiveResponse,
  ApiWorkflowHolisticDiagnosis,
  ApiWorkflowSummary,
} from "@/api/client";
import { Can } from "@/context/auth-context";
import { cn } from "@/lib/utils";
import { RANGE_LABEL, useFilters } from "@/context/filter-context";
import { workflowLabel } from "@/lib/projects";

export const Route = createFileRoute("/tokens")({
  head: () => ({
    meta: [
      { title: "Token economics — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Autonomous Token Efficiency Agent: deterministic token waste diagnostics and GitOps Auto-Fix remediation.",
      },
    ],
  }),
  component: TokenEconomicsPage,
});

// ── Formatting and lookups ────────────────────────────────────────────────────

function formatTokens(num: number | undefined | null): string {
  if (num == null || isNaN(num)) return "0";
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return num.toLocaleString();
}

const DETECTORS: Record<string, { icon: LucideIcon; label: string; code: string }> = {
  OVER_PROVISIONED_MODEL: { icon: Scale, label: "Model tier", code: "D1" },
  REDUNDANT_CALLS: { icon: Zap, label: "Duplicate calls", code: "D2" },
  RUNAWAY_RETRIES: { icon: Repeat, label: "Runaway retries", code: "D3" },
  EXPENSIVE_PROMPT: { icon: Layers, label: "Context bloat", code: "D4" },
  FAILED_EXECUTIONS: { icon: XCircle, label: "Failed executions", code: "D5" },
  CONTEXT_GROWTH_LEAK: { icon: TrendingDown, label: "Context growth", code: "D6" },
  TOOL_CALL_AMPLIFICATION: { icon: Flame, label: "Tool amplification", code: "D7" },
  CACHE_COLLAPSE: { icon: AlertTriangle, label: "Cache collapse", code: "D8" },
};

/** Bucket the backend uses for tokens on spans that record no model. */
const NO_MODEL = "unknown-model";

/**
 * Splits a backend finding title such as
 *   "Redundant / Duplicate Calls in X (96 duplicates, 312,900 tokens wasted)"
 * into the facts in the brackets, minus the plain token total shown on the right.
 */
function findingMetrics(title: string): string[] {
  const inner = title.match(/\(([^()]*)\)\s*$/)?.[1];
  if (!inner) return [];
  return inner
    .split(/,\s+(?=[^\d])|,\s+(?=\d[\d,]*\s)/)
    .map((part) => part.trim())
    .filter((part) => part && !/^[\d,]+\s+(excess\s+)?tokens(\s+wasted)?$/i.test(part))
    .map((part) => part.charAt(0).toLowerCase() + part.slice(1));
}

function detectorOf(type: string) {
  return DETECTORS[type] ?? { icon: Zap, label: type.toLowerCase().replace(/_/g, " "), code: "" };
}

const SEVERITY_CLASS: Record<string, string> = {
  CRITICAL: "bg-destructive/15 text-destructive",
  HIGH: "bg-warning/15 text-warning",
  MEDIUM: "bg-info/15 text-info",
  LOW: "bg-muted text-muted-foreground",
};

function SeverityPill({ severity }: { severity: string }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 rounded px-1.5 py-0.5 text-[11px] leading-none font-medium capitalize",
        SEVERITY_CLASS[severity] ?? SEVERITY_CLASS["LOW"],
      )}
    >
      {severity.toLowerCase()}
    </span>
  );
}

type AutoFixState = { loading?: boolean; proposal?: unknown; error?: string };

function AutoFixButton({
  state,
  disabled,
  onClick,
  className,
}: {
  state: AutoFixState;
  disabled?: boolean;
  onClick: () => void;
  className?: string;
}) {
  return (
    <Can permission="autofix:run">
      <button
        disabled={state.loading || disabled}
        onClick={onClick}
        className={cn(
          btnGhost,
          "h-7 px-2 text-xs whitespace-nowrap",
          state.proposal ? "text-success" : "",
          className,
        )}
      >
        {state.loading ? (
          <>
            <Loader2 className="size-3 animate-spin" /> Preparing…
          </>
        ) : state.proposal ? (
          <>
            <CheckCircle2 className="size-3" /> Patch ready
          </>
        ) : (
          <>
            <Sparkles className="size-3" /> Propose Auto-Fix
          </>
        )}
      </button>
    </Can>
  );
}

// ── Page ──────────────────────────────────────────────────────────────────────

function TokenEconomicsPage() {
  const navigate = useNavigate();
  // The window follows the global time range in the header.
  const { filters, hours } = useFilters();
  const selectedWindow = `${hours}h`;
  const [selectedType, setSelectedType] = useState<string>("ALL");
  const [selectedSeverity, setSelectedSeverity] = useState<string>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [expandedFindingId, setExpandedFindingId] = useState<string | null>(null);
  // Trace open in the execution inspector; empty when the inspector is closed.
  const [activeTraceId, setActiveTraceId] = useState<string>("");
  const [traceInput, setTraceInput] = useState<string>("");
  const [selectedSpan, setSelectedSpan] = useState<ApiTokenSpanTreeNode | null>(null);
  const [collapsedNodes, setCollapsedNodes] = useState<Record<string, boolean>>({});
  const [autofixState, setAutofixState] = useState<Record<string, AutoFixState>>({});
  const [showBulkDiagnosisModal, setShowBulkDiagnosisModal] = useState<boolean>(false);
  const [bulkDiagnosisEnabled, setBulkDiagnosisEnabled] = useState<boolean>(false);

  const {
    data: breakdown,
    isLoading: isBreakdownLoading,
    isFetching: isBreakdownFetching,
    refetch: refetchBreakdown,
  } = useTokenBreakdown(selectedWindow);

  const findingsParams = useMemo(() => {
    const p: { window?: string; type?: string; severity?: string } = { window: selectedWindow };
    if (selectedType !== "ALL") p.type = selectedType;
    if (selectedSeverity !== "ALL") p.severity = selectedSeverity;
    return p;
  }, [selectedWindow, selectedType, selectedSeverity]);

  const {
    data: findingsData,
    isLoading: isFindingsLoading,
    refetch: refetchFindings,
  } = useTokenFindings(findingsParams);
  const { data: traceFindingsData, isLoading: isTraceFindingsLoading } =
    useTraceTokenFindings(activeTraceId);
  const { data: bulkDiagnosisData, isLoading: isBulkDiagnosisLoading } = useWorkflowBulkDiagnosis(
    activeTraceId,
    bulkDiagnosisEnabled,
  );
  const bridgeAutoFixMutation = useBridgeTokenFindingToAutoFix();

  const handleRefresh = () => {
    refetchBreakdown();
    refetchFindings();
  };

  const inspectTrace = (traceId: string) => {
    const id = traceId.trim();
    if (!id) return;
    setActiveTraceId(id);
    setTraceInput(id);
    setSelectedSpan(null);
    setCollapsedNodes({});
    setBulkDiagnosisEnabled(false);
  };

  const closeInspector = () => {
    setActiveTraceId("");
    setSelectedSpan(null);
    setShowBulkDiagnosisModal(false);
    setBulkDiagnosisEnabled(false);
  };

  const handleManualSearch = (e: FormEvent) => {
    e.preventDefault();
    inspectTrace(traceInput);
  };

  const handleTriggerAutoFix = (f: ApiTokenFinding, traceId?: string) => {
    const evidenceTraceIds = f.evidence["trace_ids"] as string[] | undefined;
    const targetTrace = traceId || activeTraceId || (evidenceTraceIds && evidenceTraceIds[0]);
    if (!targetTrace) return;
    setAutofixState((prev) => ({ ...prev, [f.finding_id]: { loading: true } }));
    bridgeAutoFixMutation.mutate(
      {
        trace_id: targetTrace,
        finding_id: f.finding_id,
        failing_component: f.affected_component,
        anomaly_category: f.finding_type,
      },
      {
        onSuccess: (res) => {
          setAutofixState((prev) => ({
            ...prev,
            [f.finding_id]: { loading: false, proposal: res.proposal },
          }));
          // Persist the bridge response so Auto-Fix Studio can consume it on arrival
          try {
            sessionStorage.setItem(
              "token_autofix_bridge",
              JSON.stringify({
                trace_id: res.trace_id,
                proposal: res.proposal,
                failing_component: res.failing_component,
                finding: f,
              }),
            );
          } catch (_) {
            /* storage full — non-fatal */
          }
          // Navigate to Auto-Fix Studio with the trace pre-selected
          navigate({
            to: "/evaluations",
            search: { trace_id: res.trace_id, source: "token_efficiency" } as never,
          });
        },
        onError: (err: unknown) => {
          const message = err instanceof Error ? err.message : "Failed";
          setAutofixState((prev) => ({
            ...prev,
            [f.finding_id]: { loading: false, error: message },
          }));
        },
      },
    );
  };

  const findings = useMemo(() => {
    const raw = findingsData?.findings ?? [];
    if (!searchQuery.trim()) return raw;
    const q = searchQuery.toLowerCase();
    return raw.filter(
      (f) =>
        f.title.toLowerCase().includes(q) ||
        f.affected_component.toLowerCase().includes(q) ||
        f.remediation_hint.toLowerCase().includes(q),
    );
  }, [findingsData, searchQuery]);

  const windowLabel = RANGE_LABEL[filters.range];
  const topWorkflows = breakdown?.top_workflows_by_waste ?? [];
  const totalTokens = breakdown?.total_tokens_analyzed ?? 0;
  const wastedTokens = breakdown?.total_wasted_tokens ?? 0;
  const usefulTokens = Math.max(0, totalTokens - wastedTokens);
  const wastePct = totalTokens ? (wastedTokens / totalTokens) * 100 : 0;
  const usefulPct = totalTokens ? (usefulTokens / totalTokens) * 100 : 100;
  const hasSubagents = Boolean(breakdown?.subagent_tokens && breakdown.subagent_tokens > 0);
  const hasCache = breakdown?.cache_hit_rate_pct != null;

  const estimatedWaste = breakdown?.estimated_wasted_tokens ?? wastedTokens;
  // The detectors overlap; the backend counts each token once, so the net figure can be lower.
  const wasteCapped = estimatedWaste > wastedTokens;

  const detectorCounts = Object.entries(breakdown?.findings_summary ?? {}).sort(
    (a, b) => b[1] - a[1],
  );
  const maxDetectorCount = Math.max(...detectorCounts.map(([, n]) => n), 1);
  const modelTokens = Object.entries(breakdown?.tokens_by_model ?? {}).sort((a, b) => b[1] - a[1]);
  const severityCount = (sev: string) => findings.filter((f) => f.severity === sev).length;
  const hasFindingFilters = selectedType !== "ALL" || selectedSeverity !== "ALL" || !!searchQuery;

  const summary: { label: string; value: ReactNode; sub: ReactNode }[] = [
    {
      label: "Tokens analysed",
      value: formatTokens(totalTokens),
      sub: `${(breakdown?.total_spans_analyzed ?? 0).toLocaleString()} spans${
        breakdown?.avg_tokens_per_turn
          ? ` · ~${formatTokens(breakdown.avg_tokens_per_turn)} per turn`
          : ""
      }`,
    },
    {
      label: "Avoidable tokens",
      value: <span className="text-destructive">{formatTokens(wastedTokens)}</span>,
      sub: wasteCapped ? (
        <span title={`The detectors' separate estimates add up to ${formatTokens(estimatedWaste)}. Tokens flagged by more than one detector are counted once.`}>
          {wastePct.toFixed(1)}% of tokens recoverable · overlaps removed
        </span>
      ) : (
        `${wastePct.toFixed(1)}% of tokens recoverable`
      ),
    },
    {
      label: "Efficiency",
      value: `${breakdown?.efficiency_score_pct ?? 100}%`,
      sub: "tokens doing useful work",
    },
    {
      label: "Cache hit rate",
      value: hasCache ? `${breakdown?.cache_hit_rate_pct}%` : "—",
      sub: hasCache
        ? `${formatTokens(breakdown?.cache_read_tokens)} read · ${formatTokens(breakdown?.cache_creation_tokens)} written`
        : "no prompt-cache activity",
    },
    {
      label: "Findings",
      value: isFindingsLoading ? "—" : (findingsData?.total_findings ?? 0),
      sub: isFindingsLoading
        ? ""
        : `${severityCount("CRITICAL")} critical · ${severityCount("HIGH")} high · ${severityCount("MEDIUM")} medium`,
    },
  ];

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Token economics"
        description="Where tokens are wasted across workflows, and what to change to get them back."
        right={
          <button onClick={handleRefresh} className={btnGhost}>
            <RefreshCw className={cn("size-3.5", isBreakdownFetching && "animate-spin")} />
            Refresh
          </button>
        }
      />

      {/* ── Summary band ────────────────────────────────────────────────────── */}
      <section className="overflow-hidden rounded-lg border bg-card">
        <div className="grid grid-cols-2 gap-px bg-border md:grid-cols-3 xl:grid-cols-5">
          {summary.map((s) => (
            <div key={s.label} className="bg-card p-4">
              <div className="text-xs text-muted-foreground">{s.label}</div>
              <div className="tnum mt-1.5 text-[22px] font-semibold tracking-tight">
                {isBreakdownLoading ? (
                  <div className="h-7 w-20 animate-pulse rounded bg-muted" />
                ) : (
                  s.value
                )}
              </div>
              {/* No sub-text while loading: it would state a result ("0.0% of tokens") before there is one. */}
              <div className="mt-0.5 text-xs text-subtle">
                {isBreakdownLoading ? <div className="mt-1.5 h-3 w-28 animate-pulse rounded bg-muted" /> : s.sub}
              </div>
            </div>
          ))}
        </div>
        <div className="border-t px-4 py-3.5">
          <div className="flex h-2 overflow-hidden rounded-full bg-muted">
            {!isBreakdownLoading && (
              <>
                <div className="bg-success/80" style={{ width: `${Math.min(100, usefulPct)}%` }} />
                <div className="bg-destructive/80" style={{ width: `${Math.min(100, wastePct)}%` }} />
              </>
            )}
          </div>
          <div
            className={cn(
              "mt-2 flex flex-wrap items-center gap-x-6 gap-y-1 text-xs",
              isBreakdownLoading && "invisible",
            )}
          >
            <span className="inline-flex items-center gap-1.5">
              <span className="size-2 rounded-sm bg-success" />
              Useful work
              <span className="tnum text-muted-foreground">
                {formatTokens(usefulTokens)} · {usefulPct.toFixed(1)}%
              </span>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="size-2 rounded-sm bg-destructive" />
              Avoidable tokens
              <span className="tnum text-muted-foreground">
                {formatTokens(wastedTokens)} · {wastePct.toFixed(1)}%
              </span>
            </span>
            {hasSubagents && (
              <span className="tnum text-subtle sm:ml-auto">
                Orchestrator {formatTokens(breakdown?.orchestrator_tokens)} · Subagents{" "}
                {formatTokens(breakdown?.subagent_tokens)} ({breakdown?.subagent_token_ratio_pct}%)
              </span>
            )}
          </div>
        </div>
      </section>

      {/* ── Work lists + reference rail ─────────────────────────────────────── */}
      <div className="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-4">
          {/* Workflows */}
          <section className="overflow-hidden rounded-lg border bg-card">
            <div className="px-4 pt-4 pb-3">
              <h2 className="text-[15px] font-medium">Workflows by waste</h2>
              <p className="mt-0.5 text-xs text-subtle">
                Ranked by wasted tokens in the {windowLabel}. Select a workflow to inspect a
                sample trace.
              </p>
            </div>
            {isBreakdownLoading ? (
              <div className="space-y-2 px-4 pb-4">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="h-9 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : topWorkflows.length === 0 ? (
              <p className="border-t px-4 py-10 text-center text-xs text-muted-foreground">
                No workflow activity in the {windowLabel}. Widen the time range or refresh.
              </p>
            ) : (
              <div className="overflow-x-auto border-t">
                <table className="w-full text-[13px]">
                  <thead className="border-b text-xs text-subtle">
                    <tr>
                      <th className="px-4 py-2 text-left font-medium">Workflow</th>
                      <th className="px-3 py-2 text-right font-medium">Tokens</th>
                      <th className="px-3 py-2 text-right font-medium">Wasted</th>
                      <th className="px-3 py-2 text-left font-medium">Waste share</th>
                      <th className="px-3 py-2 text-right font-medium">Traces</th>
                      <th className="px-3 py-2 text-right font-medium">Findings</th>
                      <th className="w-8 px-2 py-2" />
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {topWorkflows.map((wf) => (
                      <WorkflowRow
                        key={wf.workflow_name}
                        wf={wf}
                        isActive={!!activeTraceId && wf.sample_trace_id === activeTraceId}
                        onInspect={inspectTrace}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Findings */}
          <section className="overflow-hidden rounded-lg border bg-card">
            <div className="flex flex-wrap items-end justify-between gap-3 px-4 pt-4 pb-3">
              <div>
                <h2 className="text-[15px] font-medium">
                  Findings{" "}
                  {!isFindingsLoading && (
                    <span className="tnum text-xs font-normal text-subtle">{findings.length}</span>
                  )}
                </h2>
                <p className="mt-0.5 text-xs text-subtle">
                  Inefficiencies detected across traces, largest first.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={selectedType}
                  onChange={(e) => setSelectedType(e.target.value)}
                  aria-label="Detector"
                  className={inputCls}
                >
                  <option value="ALL">All detectors</option>
                  {Object.entries(DETECTORS).map(([id, d]) => (
                    <option key={id} value={id}>
                      {d.label}
                    </option>
                  ))}
                </select>
                <select
                  value={selectedSeverity}
                  onChange={(e) => setSelectedSeverity(e.target.value)}
                  aria-label="Severity"
                  className={inputCls}
                >
                  <option value="ALL">All severities</option>
                  <option value="CRITICAL">Critical</option>
                  <option value="HIGH">High</option>
                  <option value="MEDIUM">Medium</option>
                  <option value="LOW">Low</option>
                </select>
                <div className="relative w-52">
                  <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
                  <input
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Filter findings…"
                    aria-label="Filter findings"
                    className={cn(inputCls, "w-full pl-8")}
                  />
                </div>
                {hasFindingFilters && (
                  <button
                    onClick={() => {
                      setSelectedType("ALL");
                      setSelectedSeverity("ALL");
                      setSearchQuery("");
                    }}
                    className="text-xs text-accent-foreground hover:underline"
                  >
                    Clear
                  </button>
                )}
              </div>
            </div>

            {isFindingsLoading ? (
              <div className="space-y-2 border-t px-4 py-4">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="h-10 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : findings.length === 0 ? (
              <p className="border-t px-4 py-10 text-center text-xs text-muted-foreground">
                {hasFindingFilters
                  ? "No findings match these filters."
                  : `No inefficiencies detected in the ${windowLabel}.`}
              </p>
            ) : (
              <div className="divide-y border-t">
                {findings.map((f) => (
                  <FindingRow
                    key={f.finding_id}
                    finding={f}
                    expanded={expandedFindingId === f.finding_id}
                    onToggle={() =>
                      setExpandedFindingId((id) => (id === f.finding_id ? null : f.finding_id))
                    }
                    autofixState={autofixState[f.finding_id] ?? {}}
                    activeTraceId={activeTraceId}
                    onInspect={inspectTrace}
                    onTriggerAutoFix={handleTriggerAutoFix}
                  />
                ))}
              </div>
            )}
          </section>
        </div>

        {/* Reference rail */}
        <aside className="space-y-4">
          <PanelCard title="Findings by detector" subtitle="Select one to filter the findings list">
            {isBreakdownLoading ? (
              <div className="space-y-2">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="h-6 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : detectorCounts.length === 0 ? (
              <p className="text-xs text-muted-foreground">No waste detected in the {windowLabel}.</p>
            ) : (
              <div className="-mx-2 space-y-0.5">
                {detectorCounts.map(([type, count]) => {
                  const det = detectorOf(type);
                  const active = selectedType === type;
                  return (
                    <button
                      key={type}
                      onClick={() => setSelectedType(active ? "ALL" : type)}
                      aria-pressed={active}
                      className={cn(
                        "block w-full rounded-md px-2 py-1.5 text-left hover:bg-muted/60",
                        active && "bg-accent/50",
                      )}
                    >
                      <div className="flex items-baseline justify-between gap-3 text-xs">
                        <span className="truncate">
                          {det.label}
                          {det.code && <span className="ml-1.5 text-subtle">{det.code}</span>}
                        </span>
                        <span className="tnum shrink-0 text-muted-foreground">{count}</span>
                      </div>
                      <div className="mt-1 h-1 rounded-full bg-muted">
                        <div
                          className="h-full rounded-full bg-warning/80"
                          style={{ width: `${(count / maxDetectorCount) * 100}%` }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </PanelCard>

          <PanelCard title="Tokens by model">
            {isBreakdownLoading ? (
              <div className="space-y-2">
                {[1, 2].map((i) => (
                  <div key={i} className="h-6 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : modelTokens.length === 0 ? (
              <p className="text-xs text-muted-foreground">No model telemetry in the {windowLabel}.</p>
            ) : (
              <div className="space-y-2.5">
                {modelTokens.map(([model, tok]) => {
                  const pct = (tok / (totalTokens || 1)) * 100;
                  return (
                    <div key={model}>
                      <div className="flex items-baseline justify-between gap-3 text-xs">
                        {model === NO_MODEL ? (
                          <span
                            className="truncate text-muted-foreground"
                            title="Tokens reported on agent or tool spans that record no model. Only LLM spans carry a model name."
                          >
                            Model not recorded
                          </span>
                        ) : (
                          <span className="truncate" title={model}>
                            {model}
                          </span>
                        )}
                        <span className="tnum shrink-0 text-muted-foreground">
                          {formatTokens(tok)} · {pct.toFixed(1)}%
                        </span>
                      </div>
                      <div className="mt-1 h-1 rounded-full bg-muted">
                        <div
                          className={cn("h-full rounded-full", model === NO_MODEL ? "bg-subtle" : "bg-primary/70")}
                          style={{ width: `${Math.min(100, pct)}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </PanelCard>

          <PanelCard
            title="Inspect a trace"
            subtitle="Open the trace inspector for any trace ID"
          >
            <form onSubmit={handleManualSearch} className="flex gap-2">
              <input
                value={traceInput}
                onChange={(e) => setTraceInput(e.target.value)}
                placeholder="Trace ID"
                aria-label="Trace ID"
                className={cn(inputCls, "min-w-0 flex-1 font-mono text-xs")}
              />
              <button type="submit" disabled={!traceInput.trim()} className={btnPrimary}>
                Inspect
              </button>
            </form>
          </PanelCard>

          <p className="px-1 text-[11px] leading-relaxed text-subtle">
            Token counts come from Mistral OpenTelemetry traces (
            <code className="font-mono">gen_ai.usage.*</code>). No pricing assumptions are applied.
          </p>
        </aside>
      </div>

      {/* ── Execution inspector ─────────────────────────────────────────────── */}
      <DetailDrawer
        open={Boolean(activeTraceId)}
        onClose={closeInspector}
        title={traceFindingsData?.workflow_name ?? "Trace inspector"}
        subtitle={activeTraceId ? <CopyId value={activeTraceId} chars={40} /> : null}
        width={1120}
      >
        {isTraceFindingsLoading ? (
          <div className="flex flex-col items-center justify-center gap-2 py-24 text-xs text-muted-foreground">
            <Loader2 className="size-5 animate-spin" />
            Rebuilding the span tree and running the detectors…
          </div>
        ) : traceFindingsData ? (
          <TraceInspector
            data={traceFindingsData}
            collapsedNodes={collapsedNodes}
            onToggleCollapse={(id) => setCollapsedNodes((prev) => ({ ...prev, [id]: !prev[id] }))}
            selectedSpan={selectedSpan}
            onSelectSpan={setSelectedSpan}
            autofixState={autofixState}
            onTriggerAutoFix={handleTriggerAutoFix}
            onOpenBulkDiagnosis={() => {
              setBulkDiagnosisEnabled(true);
              setShowBulkDiagnosisModal(true);
            }}
            isBulkDiagnosisLoading={isBulkDiagnosisLoading}
          />
        ) : (
          <p className="py-16 text-center text-xs text-destructive">
            This trace could not be loaded, or it has no telemetry spans.
          </p>
        )}
      </DetailDrawer>

      {showBulkDiagnosisModal && traceFindingsData && (
        <WorkflowBulkDiagnosisModal
          data={bulkDiagnosisData ?? null}
          isLoading={isBulkDiagnosisLoading}
          onClose={() => setShowBulkDiagnosisModal(false)}
          onLocateSpan={setSelectedSpan}
          treeNodes={traceFindingsData.tree}
          traceId={traceFindingsData.resolved_trace_id}
          onSendToAutoFix={(issues) => {
            try {
              sessionStorage.setItem(
                "token_autofix_bulk_bridge",
                JSON.stringify({ trace_id: traceFindingsData.resolved_trace_id, issues }),
              );
            } catch (_) {
              /* storage full — non-fatal */
            }
            setShowBulkDiagnosisModal(false);
          }}
        />
      )}
    </div>
  );
}

// ── Workflow row ──────────────────────────────────────────────────────────────

function WorkflowRow({
  wf,
  isActive,
  onInspect,
}: {
  wf: ApiWorkflowSummary;
  isActive: boolean;
  onInspect: (t: string) => void;
}) {
  const hasWaste = wf.wasted_tokens > 0;
  const traceId = wf.sample_trace_id;
  return (
    <tr
      onClick={traceId ? () => onInspect(traceId) : undefined}
      title={traceId ? "Inspect a sample trace" : "No sample trace available"}
      className={cn(traceId && "cursor-pointer hover:bg-muted/50", isActive && "bg-accent/40")}
    >
      <td className="max-w-[280px] truncate px-4 py-2.5" title={wf.workflow_name}>
        {workflowLabel({ name: wf.workflow_name, display_name: wf.workflow_name }).label}
      </td>
      <td className="tnum px-3 py-2.5 text-right text-muted-foreground">
        {formatTokens(wf.total_tokens)}
      </td>
      <td
        className={cn("tnum px-3 py-2.5 text-right", hasWaste ? "text-destructive" : "text-subtle")}
      >
        {hasWaste ? formatTokens(wf.wasted_tokens) : "—"}
      </td>
      <td className="px-3 py-2.5">
        <div className="flex items-center gap-2">
          <div className="h-1 w-20 shrink-0 rounded-full bg-muted">
            <div
              className={cn(
                "h-full rounded-full",
                wf.waste_pct > 20 ? "bg-destructive/80" : "bg-warning/80",
              )}
              style={{ width: `${Math.min(100, Math.max(0, wf.waste_pct))}%` }}
            />
          </div>
          <span className="tnum text-xs text-muted-foreground">
            {hasWaste ? `${Math.min(100, wf.waste_pct)}%` : "0%"}
          </span>
          {wf.waste_capped && (
            <span
              className="rounded bg-warning/15 px-1 py-0.5 text-[10px] leading-none text-warning"
              title={`The detectors estimate ${formatTokens(wf.estimated_wasted_tokens)} wasted, more than the ${formatTokens(wf.total_tokens)} tokens this workflow used. Estimates from different detectors overlap, so the figure is capped at 100%.`}
            >
              capped
            </span>
          )}
        </div>
      </td>
      <td className="tnum px-3 py-2.5 text-right text-muted-foreground">{wf.execution_count}</td>
      <td className="tnum px-3 py-2.5 text-right">
        {wf.finding_count > 0 ? wf.finding_count : <span className="text-subtle">0</span>}
      </td>
      <td className="px-2 py-2.5 text-subtle">{traceId && <ChevronRight className="size-4" />}</td>
    </tr>
  );
}

// ── Finding row ───────────────────────────────────────────────────────────────

function FindingRow({
  finding: f,
  expanded,
  onToggle,
  autofixState: autoState,
  activeTraceId,
  onInspect,
  onTriggerAutoFix,
}: {
  finding: ApiTokenFinding;
  expanded: boolean;
  onToggle: () => void;
  autofixState: AutoFixState;
  activeTraceId: string;
  onInspect: (t: string) => void;
  onTriggerAutoFix: (f: ApiTokenFinding, t?: string) => void;
}) {
  const det = detectorOf(f.finding_type);
  const Icon = det.icon;
  const hasWasted = f.wasted_tokens > 0;
  const evidenceTraceIds = (f.evidence["trace_ids"] as string[] | undefined) ?? [];
  const primaryTrace = evidenceTraceIds[0];
  const metrics = findingMetrics(f.title);

  return (
    <div>
      <button
        onClick={onToggle}
        aria-expanded={expanded}
        className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-muted/50"
      >
        <ChevronRight
          className={cn(
            "mt-0.5 size-4 shrink-0 text-subtle transition-transform",
            expanded && "rotate-90",
          )}
        />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <SeverityPill severity={f.severity} />
            <span className="inline-flex shrink-0 items-center gap-1.5 text-[13px] font-medium">
              <Icon className="size-3.5 text-muted-foreground" />
              {det.label}
            </span>
            <span
              className={cn("min-w-0 text-[13px] text-muted-foreground", !expanded && "truncate")}
              title={f.title}
            >
              {f.affected_component}
            </span>
          </div>
          {(metrics.length > 0 || f.subtype === "OBSERVATION") && (
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              {metrics.map((m) => (
                <span
                  key={m}
                  className="tnum rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground"
                >
                  {m}
                </span>
              ))}
              {f.subtype === "OBSERVATION" && (
                <span className="text-[11px] text-subtle">Observation</span>
              )}
            </div>
          )}
        </div>
        <div className="shrink-0 text-right">
          <div className={cn("tnum text-[13px] font-medium", hasWasted && "text-destructive")}>
            {formatTokens(hasWasted ? f.wasted_tokens : f.total_tokens_consumed)}
          </div>
          <div className="text-[11px] text-subtle">{hasWasted ? "wasted" : "tokens used"}</div>
        </div>
      </button>

      {expanded && (
        <div className="space-y-3 border-t bg-background/40 py-3 pr-4 pl-11 text-xs">
          <div>
            <div className="text-subtle">Recommended fix</div>
            <p className="mt-1 leading-relaxed">{f.remediation_hint}</p>
          </div>
          <div className="tnum text-muted-foreground">
            {(f.confidence * 100).toFixed(0)}% confidence · {f.affected_spans} spans affected
          </div>
          {evidenceTraceIds.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-subtle">Seen in</span>
              {evidenceTraceIds.slice(0, 4).map((tid) => (
                <button
                  key={tid}
                  onClick={() => onInspect(tid)}
                  title={`Inspect ${tid}`}
                  className={cn(
                    "rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] hover:text-accent-foreground",
                    tid === activeTraceId && "text-accent-foreground",
                  )}
                >
                  {tid.slice(0, 8)}…
                </button>
              ))}
              {evidenceTraceIds.length > 4 && (
                <span className="text-subtle">+{evidenceTraceIds.length - 4} more</span>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <AutoFixButton
              state={autoState}
              disabled={!primaryTrace}
              onClick={() => onTriggerAutoFix(f, primaryTrace)}
            />
            {Boolean(autoState.proposal) && (
              <Link
                to="/evaluations"
                search={{ trace_id: undefined, source: undefined }}
                className="inline-flex items-center gap-1 text-accent-foreground hover:underline"
              >
                Open Auto-Fix Studio <ArrowRight className="size-3" />
              </Link>
            )}
            {autoState.error && <span className="text-destructive">{autoState.error}</span>}
          </div>
        </div>
      )}
    </div>
  );
}

// ── Execution inspector (drawer body) ─────────────────────────────────────────

function TraceInspector({
  data,
  collapsedNodes,
  onToggleCollapse,
  selectedSpan,
  onSelectSpan,
  autofixState,
  onTriggerAutoFix,
  onOpenBulkDiagnosis,
  isBulkDiagnosisLoading,
}: {
  data: ApiTraceTokenDeepDiveResponse;
  collapsedNodes: Record<string, boolean>;
  onToggleCollapse: (id: string) => void;
  selectedSpan: ApiTokenSpanTreeNode | null;
  onSelectSpan: (n: ApiTokenSpanTreeNode | null) => void;
  autofixState: Record<string, AutoFixState>;
  onTriggerAutoFix: (f: ApiTokenFinding, t?: string) => void;
  onOpenBulkDiagnosis: () => void;
  isBulkDiagnosisLoading: boolean;
}) {
  const facts: [string, ReactNode][] = [
    ["Status", <StatusPill status={data.status} />],
    ["Spans", data.total_spans],
    ["Duration", fmtMs(data.total_duration_ms)],
    ["Tokens", formatTokens(data.total_tokens)],
    ["Wasted", <span className="text-destructive">{formatTokens(data.wasted_tokens)}</span>],
    ["Efficiency", `${data.efficiency_score_pct}%`],
  ];

  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-3 gap-3 text-xs lg:grid-cols-6">
        {facts.map(([k, v]) => (
          <div key={k} className="min-w-0 rounded-md border bg-card p-2.5">
            <dt className="text-subtle">{k}</dt>
            <dd className="tnum mt-1 truncate text-[13px]">{v}</dd>
          </div>
        ))}
      </dl>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        {/* Span tree */}
        <div className="min-w-0 rounded-md border bg-card p-3">
          <div className="mb-2 flex items-center justify-between text-xs text-subtle">
            <span>Span tree</span>
            <span>Select a span to see its details</span>
          </div>
          <div className="max-h-[62vh] overflow-y-auto">
            {data.tree.map((node: ApiTokenSpanTreeNode) => (
              <SpanTreeNodeRow
                key={node.span_id}
                node={node}
                collapsedNodes={collapsedNodes}
                onToggleCollapse={onToggleCollapse}
                onSelectSpan={onSelectSpan}
                selectedSpanId={selectedSpan?.span_id}
              />
            ))}
          </div>
        </div>

        {/* Side pane: the selected span, otherwise this run's root causes */}
        {selectedSpan ? (
          <div className="rounded-md border bg-card p-3">
            <button
              onClick={() => onSelectSpan(null)}
              className="mb-3 inline-flex items-center gap-1 text-xs text-accent-foreground hover:underline"
            >
              <ArrowLeft className="size-3" /> Root causes
            </button>
            <SpanDetailBody span={selectedSpan} />
          </div>
        ) : (
          <div className="rounded-md border bg-card p-3">
            <div className="mb-3 flex items-center justify-between gap-2 text-xs text-subtle">
              <span>Root causes</span>
              <span className="tnum">{data.findings.length}</span>
            </div>
            {data.findings.length === 0 ? (
              data.llm_root_cause ? (
                <div className="space-y-2 text-xs">
                  <p className="leading-relaxed whitespace-pre-wrap">{data.llm_root_cause}</p>
                  <p className="text-subtle">
                    No token-efficiency findings in this run; this analysis is based on its error
                    spans.
                  </p>
                </div>
              ) : (
                <p className="py-6 text-center text-xs text-muted-foreground">
                  No inefficiencies detected in this run.
                </p>
              )
            ) : (
              <div className="space-y-3">
                <button
                  id="bulk-diagnose-btn"
                  onClick={onOpenBulkDiagnosis}
                  disabled={isBulkDiagnosisLoading}
                  className={cn(btnPrimary, "w-full justify-center")}
                >
                  {isBulkDiagnosisLoading ? (
                    <>
                      <Loader2 className="size-3.5 animate-spin" /> Diagnosing…
                    </>
                  ) : (
                    <>
                      <Sparkles className="size-3.5" /> Diagnose all {data.findings.length} issues
                    </>
                  )}
                </button>
                <div className="divide-y">
                  {data.findings.map((f: ApiTokenFinding) => {
                    const autoState = autofixState[f.finding_id] ?? {};
                    return (
                      <div
                        key={f.finding_id}
                        className="space-y-1.5 py-3 text-xs first:pt-0 last:pb-0"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <SeverityPill severity={f.severity} />
                          <span
                            className={cn(
                              "tnum",
                              f.wasted_tokens > 0 ? "text-destructive" : "text-subtle",
                            )}
                          >
                            {f.wasted_tokens > 0
                              ? `${formatTokens(f.wasted_tokens)} wasted`
                              : "Observation"}
                          </span>
                        </div>
                        <div className="font-medium">{f.title}</div>
                        <p className="leading-relaxed text-muted-foreground">
                          {f.remediation_hint}
                        </p>
                        <div className="flex flex-wrap items-center gap-3 pt-0.5">
                          <AutoFixButton
                            state={autoState}
                            onClick={() => onTriggerAutoFix(f, data.resolved_trace_id)}
                          />
                          {Boolean(autoState.proposal) && (
                            <Link
                              to="/evaluations"
                              search={{ trace_id: undefined, source: undefined }}
                              className="inline-flex items-center gap-1 text-accent-foreground hover:underline"
                            >
                              Open in Auto-Fix Studio <ArrowRight className="size-3" />
                            </Link>
                          )}
                          {autoState.error && (
                            <span className="text-destructive">{autoState.error}</span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function SpanTreeNodeRow({
  node,
  collapsedNodes,
  onToggleCollapse,
  onSelectSpan,
  selectedSpanId,
  depth = 0,
}: {
  node: ApiTokenSpanTreeNode;
  collapsedNodes: Record<string, boolean>;
  onToggleCollapse: (id: string) => void;
  onSelectSpan: (n: ApiTokenSpanTreeNode) => void;
  selectedSpanId?: string | undefined;
  depth?: number;
}) {
  const isCollapsed = collapsedNodes[node.span_id];
  const hasChildren = node.children && node.children.length > 0;
  const isSelected = selectedSpanId === node.span_id;
  const hasFindings = node.finding_types && node.finding_types.length > 0;
  const tokens = (node.input_tokens || 0) + (node.output_tokens || 0);

  return (
    <div>
      <div
        onClick={() => onSelectSpan(node)}
        style={{ paddingLeft: depth * 16 + 4 }}
        className={cn(
          "flex cursor-pointer items-center justify-between gap-3 rounded py-1.5 pr-2 text-xs hover:bg-muted/50",
          isSelected && "bg-accent/50 hover:bg-accent/50",
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          {hasChildren ? (
            <button
              onClick={(e) => {
                e.stopPropagation();
                onToggleCollapse(node.span_id);
              }}
              aria-label={isCollapsed ? "Expand" : "Collapse"}
              className="shrink-0 text-subtle hover:text-foreground"
            >
              <ChevronRight
                className={cn("size-3.5 transition-transform", !isCollapsed && "rotate-90")}
              />
            </button>
          ) : (
            <span className="w-3.5 shrink-0" />
          )}
          <span
            className={cn(
              "size-1.5 shrink-0 rounded-full",
              node.status === "error" ? "bg-destructive" : "bg-success",
            )}
          />
          <span className="w-12 shrink-0 text-[11px] text-subtle">{node.kind}</span>
          <span className="truncate" title={node.name}>
            {node.name}
          </span>
          {node.model && (
            <span className="hidden shrink-0 text-subtle sm:inline">{node.model}</span>
          )}
          {hasFindings && (
            <span
              className="shrink-0 rounded bg-destructive/15 px-1.5 py-0.5 text-[11px] leading-none text-destructive"
              title={node.finding_types.map((t) => detectorOf(t).label).join(", ")}
            >
              {detectorOf(node.finding_types[0] ?? "").label}
              {node.finding_types.length > 1 && ` +${node.finding_types.length - 1}`}
            </span>
          )}
        </div>
        <div className="tnum flex shrink-0 items-center gap-3">
          {tokens > 0 && <span>{formatTokens(tokens)} tok</span>}
          <span className="w-14 text-right text-muted-foreground">{fmtMs(node.duration_ms)}</span>
        </div>
      </div>
      {hasChildren &&
        !isCollapsed &&
        node.children.map((child) => (
          <SpanTreeNodeRow
            key={child.span_id}
            node={child}
            collapsedNodes={collapsedNodes}
            onToggleCollapse={onToggleCollapse}
            onSelectSpan={onSelectSpan}
            selectedSpanId={selectedSpanId}
            depth={depth + 1}
          />
        ))}
    </div>
  );
}

function SpanDetailBody({ span }: { span: ApiTokenSpanTreeNode }) {
  const facts: [string, ReactNode][] = [
    ["Kind", span.kind],
    ["Status", <StatusPill status={span.status} />],
    ["Duration", fmtMs(span.duration_ms)],
    ["Input tokens", formatTokens(span.input_tokens)],
    ["Output tokens", formatTokens(span.output_tokens)],
    ["Total tokens", formatTokens((span.input_tokens || 0) + (span.output_tokens || 0))],
  ];
  return (
    <div className="space-y-4 text-xs">
      <div>
        <div className="text-[13px] font-medium break-words">{span.name}</div>
        <CopyId value={span.span_id} chars={24} />
        {span.model && <div className="mt-1 text-muted-foreground">{span.model}</div>}
      </div>

      <dl className="grid grid-cols-3 gap-2">
        {facts.map(([k, v]) => (
          <div key={k} className="min-w-0 rounded-md border p-2">
            <dt className="truncate text-subtle">{k}</dt>
            <dd className="tnum mt-1 truncate">{v}</dd>
          </div>
        ))}
      </dl>

      {span.finding_types.length > 0 && (
        <div>
          <div className="mb-1 text-subtle">Flagged for</div>
          <div className="flex flex-wrap gap-1.5">
            {span.finding_types.map((ft) => (
              <span
                key={ft}
                className="rounded bg-warning/15 px-1.5 py-0.5 text-[11px] text-warning"
              >
                {detectorOf(ft).label}
              </span>
            ))}
          </div>
        </div>
      )}

      {span.error_message && (
        <div>
          <div className="mb-1 text-subtle">Error message</div>
          <pre className="rounded bg-destructive/10 p-2.5 font-mono whitespace-pre-wrap text-destructive">
            {span.error_message}
          </pre>
        </div>
      )}

      {span.prompt_snippet && (
        <div>
          <div className="mb-1 text-subtle">Input prompt preview</div>
          <pre className="max-h-56 overflow-y-auto rounded-md border bg-background p-2.5 font-mono whitespace-pre-wrap text-muted-foreground">
            {span.prompt_snippet}
          </pre>
        </div>
      )}
    </div>
  );
}

function SeverityChip({ severity }: { severity: string }) {
  const cls: Record<string, string> = {
    CRITICAL: "border-destructive/60 bg-destructive/20 text-destructive",
    HIGH: "border-warning/60 bg-warning/20 text-warning",
    MEDIUM: "border-warning/60 bg-warning/20 text-warning",
    LOW: "border-muted bg-muted/40 text-muted-foreground",
  };
  return (
    <span
      className={`rounded-full border px-2 py-0.5 tnum text-xs font-bold ${cls[severity] ?? cls["LOW"]}`}
    >
      {severity}
    </span>
  );
}

function flattenTreeNodes(tree: ApiTokenSpanTreeNode[]): ApiTokenSpanTreeNode[] {
  const result: ApiTokenSpanTreeNode[] = [];
  const stack = [...tree];
  while (stack.length) {
    const node = stack.shift()!;
    result.push(node);
    if (node.children?.length) stack.unshift(...node.children);
  }
  return result;
}

function WorkflowBulkDiagnosisModal({
  data,
  isLoading,
  onClose,
  onLocateSpan,
  treeNodes,
  traceId: _traceId,
  onSendToAutoFix,
}: {
  data: ApiWorkflowHolisticDiagnosis | null;
  isLoading: boolean;
  onClose: () => void;
  onLocateSpan: (n: ApiTokenSpanTreeNode) => void;
  treeNodes: ApiTokenSpanTreeNode[];
  traceId?: string;
  onSendToAutoFix?: (issues: ApiPinpointedIssueDetail[]) => void;
}) {
  const [copied, setCopied] = useState(false);
  const navigate = useNavigate();

  const handleCopy = () => {
    if (!data?.markdown_report) return;
    navigator.clipboard.writeText(data.markdown_report).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const handleLocateSpan = (spanId: string | null | undefined) => {
    if (!spanId) return;
    const flat = flattenTreeNodes(treeNodes);
    const found = flat.find((n) => n.span_id === spanId);
    if (found) {
      onLocateSpan(found);
      onClose();
    }
  };

  const severityOrder: Record<string, number> = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 };

  return (
    <div
      id="bulk-diagnosis-modal"
      className="fixed inset-0 z-[60] flex items-start justify-center bg-background/60 backdrop-blur-sm p-4 sm:p-6 overflow-y-auto"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="relative w-full max-w-3xl rounded-xl border border-primary/40 bg-card shadow-2xl ring-1 ring-inset ring-white/5 my-4">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-border/60 p-5">
          <div className="space-y-1 min-w-0">
            <div className="flex items-center gap-2">
              <div className="rounded-lg bg-primary/15 border border-primary/30 p-1.5">
                <Sparkles className="size-4 text-accent-foreground" />
              </div>
              <h2 className="tnum text-sm font-bold text-foreground truncate">
                Holistic Diagnosis — {data?.workflow_name ?? "Loading…"}
              </h2>
            </div>
            {data && (
              <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-muted-foreground pl-8">
                <span>
                  Trace: <code className="text-foreground">{data.trace_id.slice(0, 12)}…</code>
                </span>
                <span className="text-destructive font-semibold">
                  {data.total_wasted_tokens.toLocaleString()} tokens wasted
                </span>
                <span className="text-info">{data.efficiency_score_pct.toFixed(1)}% efficient</span>
                <span>
                  {data.issue_count} issue{data.issue_count !== 1 ? "s" : ""}
                </span>
              </div>
            )}
          </div>
          <button
            onClick={onClose}
            className="shrink-0 rounded-lg p-1.5 text-muted-foreground hover:text-foreground hover:bg-background transition-colors"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-5 max-h-[80vh] overflow-y-auto">
          {isLoading && (
            <div className="flex flex-col items-center justify-center py-20 space-y-3 tnum">
              <Loader2 className="size-8 animate-spin text-accent-foreground" />
              <p className="text-sm font-semibold text-foreground">Diagnosing all issues…</p>
              <p className="text-xs text-muted-foreground">
                Correlating findings to exact spans. Mistral is drafting the summary.
              </p>
            </div>
          )}

          {!isLoading && !data && (
            <div className="text-center py-16 tnum text-sm text-muted-foreground">
              Failed to load diagnosis. Please try again.
            </div>
          )}

          {!isLoading && data && (
            <>
              {/* Executive Summary */}
              <section className="rounded-lg border border-primary/30 bg-primary/5 p-4 space-y-2">
                <div className="flex items-center gap-1.5 tnum text-xs font-bold text-accent-foreground">
                  <Zap className="size-3.5" /> Executive summary
                </div>
                <p className="tnum text-[12px] text-foreground leading-relaxed">
                  {data.executive_summary}
                </p>
              </section>

              {/* Execution Path */}
              <section className="space-y-2">
                <h3 className="tnum text-xs font-bold text-muted-foreground flex items-center gap-1.5">
                  <Layers className="size-3.5" /> Execution path narrative
                </h3>
                <pre className="rounded-lg border border-border bg-background p-3 font-mono text-[11px] text-muted-foreground whitespace-pre-wrap leading-relaxed">
                  {data.path_narrative}
                </pre>
              </section>

              {/* Pinpointed Issues */}
              <section className="space-y-3">
                <h3 className="tnum text-xs font-bold text-foreground flex items-center gap-1.5">
                  <AlertTriangle className="size-3.5 text-destructive" /> Pinpointed Issues &amp;
                  Verbal fixes
                </h3>
                {[...data.pinpointed_issues]
                  .sort(
                    (a, b) => (severityOrder[a.severity] ?? 9) - (severityOrder[b.severity] ?? 9),
                  )
                  .map((issue: ApiPinpointedIssueDetail) => (
                    <div
                      key={issue.finding_id}
                      className="rounded-lg border border-border bg-background overflow-hidden"
                    >
                      {/* Issue header */}
                      <div className="flex items-center justify-between gap-2 px-4 py-2.5 border-b border-border/60 bg-card">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="tnum text-xs text-muted-foreground shrink-0">
                            Step {issue.step_index}
                          </span>
                          <SeverityChip severity={issue.severity} />
                          <span className="tnum text-xs font-bold text-destructive border border-destructive/30 bg-destructive/10 rounded px-1.5 py-0.5 shrink-0">
                            {issue.finding_type}
                          </span>
                          <span className="tnum text-xs font-semibold text-foreground truncate">
                            {issue.title}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className="tnum text-xs font-bold text-destructive">
                            {issue.wasted_tokens > 0
                              ? `${issue.wasted_tokens.toLocaleString()} wasted`
                              : "Observation"}
                          </span>
                          {issue.span_id && (
                            <button
                              onClick={() => handleLocateSpan(issue.span_id)}
                              className="inline-flex items-center gap-1 tnum text-xs text-accent-foreground hover:underline font-semibold shrink-0"
                              title="Locate in span tree"
                            >
                              <Search className="size-3" /> Locate in tree
                            </button>
                          )}
                        </div>
                      </div>

                      <div className="p-4 space-y-3">
                        {/* Location grid */}
                        <div className="grid grid-cols-2 gap-2 tnum text-xs sm:grid-cols-3">
                          {issue.affected_component && (
                            <div className="rounded border border-border/60 bg-card p-2">
                              <div className="text-xs text-muted-foreground">Component</div>
                              <div className="font-semibold text-foreground truncate">
                                {issue.affected_component}
                              </div>
                            </div>
                          )}
                          {issue.span_id && (
                            <div className="rounded border border-border/60 bg-card p-2">
                              <div className="text-xs text-muted-foreground">Span ID</div>
                              <div className="font-semibold text-foreground truncate">
                                {issue.span_id.slice(0, 14)}…
                              </div>
                            </div>
                          )}
                          {issue.agent_name && (
                            <div className="rounded border border-border/60 bg-card p-2">
                              <div className="text-xs text-muted-foreground">Agent</div>
                              <div className="font-semibold text-foreground truncate">
                                {issue.agent_name}
                              </div>
                            </div>
                          )}
                          {issue.offset_ms != null && (
                            <div className="rounded border border-border/60 bg-card p-2">
                              <div className="text-xs text-muted-foreground">Offset</div>
                              <div className="font-semibold text-foreground">
                                +{issue.offset_ms}ms
                              </div>
                            </div>
                          )}
                          {issue.duration_ms != null && (
                            <div className="rounded border border-border/60 bg-card p-2">
                              <div className="text-xs text-muted-foreground">Duration</div>
                              <div className="font-semibold text-foreground">
                                {issue.duration_ms}ms
                              </div>
                            </div>
                          )}
                        </div>

                        {/* Verbal diagnosis */}
                        <div className="space-y-1">
                          <div className="tnum text-xs font-bold text-warning flex items-center gap-1">
                            <AlertTriangle className="size-3" /> What happened
                          </div>
                          <p className="tnum text-xs text-muted-foreground leading-relaxed">
                            {issue.verbal_diagnosis}
                          </p>
                        </div>

                        {/* Verbal fix */}
                        <div className="rounded-lg border border-success/30 bg-success/5 p-3 space-y-1">
                          <div className="tnum text-xs font-bold text-success flex items-center gap-1">
                            <CheckCircle2 className="size-3" /> How to fix it
                          </div>
                          <p className="font-mono text-[11px] text-success/80 leading-relaxed whitespace-pre-wrap">
                            {issue.verbal_fix}
                          </p>
                        </div>

                        {/* Evidence summary */}
                        {Object.keys(issue.evidence_summary).length > 0 && (
                          <details className="group">
                            <summary className="cursor-pointer tnum text-xs text-muted-foreground hover:text-foreground transition-colors list-none flex items-center gap-1">
                              <ChevronRight className="size-3 group-open:rotate-90 transition-transform" />
                              Evidence Details ({Object.keys(issue.evidence_summary).length} fields)
                            </summary>
                            <div className="mt-2 rounded-lg border border-border bg-card p-3 tnum text-xs text-muted-foreground space-y-1">
                              {Object.entries(issue.evidence_summary).map(([k, v]) => (
                                <div key={k} className="flex items-start gap-2">
                                  <span className="text-accent-foreground shrink-0">{k}:</span>
                                  <span className="break-all">{JSON.stringify(v)}</span>
                                </div>
                              ))}
                            </div>
                          </details>
                        )}
                      </div>
                    </div>
                  ))}
              </section>

              {/* Unified Remediation Blueprint */}
              <section className="rounded-lg border border-primary/30 bg-primary/5 p-4 space-y-2">
                <h3 className="tnum text-xs font-bold text-primary flex items-center gap-1.5">
                  <Sparkles className="size-3.5" /> Unified remediation blueprint
                </h3>
                <pre className="font-mono text-[11px] text-primary/80 whitespace-pre-wrap leading-relaxed">
                  {data.unified_verbal_fix}
                </pre>
              </section>
            </>
          )}
        </div>

        {/* Footer */}
        {data && (
          <div className="flex items-center justify-between gap-3 border-t border-border/60 px-5 py-3">
            <span className="tnum text-xs text-muted-foreground">
              {data.issue_count} issue{data.issue_count !== 1 ? "s" : ""} diagnosed ·{" "}
              {data.total_spans} spans analyzed
            </span>
            <div className="flex items-center gap-2">
              {onSendToAutoFix && data.pinpointed_issues.length > 0 && (
                <Can permission="autofix:run">
                  <button
                    id="send-bulk-to-autofix-btn"
                    onClick={() => {
                      onSendToAutoFix(data.pinpointed_issues);
                      navigate({
                        to: "/evaluations",
                        search: {
                          trace_id: data.trace_id || _traceId,
                          source: "token_efficiency_bulk",
                        } as never,
                      });
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-primary hover:bg-primary/90 text-primary-foreground px-3.5 py-1.5 tnum text-xs font-semibold shadow-sm transition-all hover:shadow-[0_0_12px_rgba(255,112,0,0.35)]"
                  >
                    <Sparkles className="size-3.5" />
                    Send All to Auto Fix Studio ({data.pinpointed_issues.length})
                  </button>
                </Can>
              )}
              <button
                id="copy-diagnosis-btn"
                onClick={handleCopy}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 tnum text-xs font-semibold transition-colors ${
                  copied
                    ? "border-success/50 bg-success/15 text-success"
                    : "border-border bg-background text-muted-foreground hover:text-foreground hover:border-primary"
                }`}
              >
                {copied ? (
                  <ClipboardCheck className="size-3.5" />
                ) : (
                  <Clipboard className="size-3.5" />
                )}
                {copied ? "Copied!" : "Copy full dev spec"}
              </button>
              <button
                onClick={onClose}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 tnum text-xs text-muted-foreground hover:text-foreground transition-colors"
              >
                <X className="size-3.5" /> Close
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
