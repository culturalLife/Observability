/**
 * routes/clusters.tsx
 * --------------------
 * Anomalies: trace-level, LLM-first error clustering.
 *
 * Layout, top to bottom:
 *   1. Page header — pipeline state and the re-run action
 *   2. Four headline numbers
 *   3. Tabs: Clusters · Unique errors · Traces · Breakdown · Map.
 *      "How detection works" (the pipeline view) sits behind a link beside them.
 *   4. Trace detail drawer, with the hand-off to the Auto-Fix pipeline
 */

import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { apiFetch as _apiFetch, bridgeClusterToAutoFix } from "@/api/client";
import {
  Bot,
  Check,
  ChevronRight,
  Loader2,
  Maximize2,
  Minimize2,
  Network,
  RefreshCw,
  Search,
} from "lucide-react";

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Can } from "@/context/auth-context";
import { cn } from "@/lib/utils";
import { workflowLabel } from "@/lib/projects";
import { RANGE_LABEL, useFilters } from "@/context/filter-context";
import { PageHeader } from "@/components/layout/AppShell";
import {
  CopyId,
  DetailDrawer,
  PanelCard,
  Segmented,
  StatCard,
  StatusPill,
  btnGhost,
  btnPrimary,
  fmtMs,
  inputCls,
  PageLoader,
  RelTime,
} from "@/components/shared/primitives";
import {
  TopologicalForceGraph,
  GraphNodeData,
  GraphLinkData,
} from "@/components/clusters/TopologicalForceGraph";
import { SpatialScatterPlot, ClusterPointData } from "@/components/clusters/SpatialScatterPlot";
import { ClusterCharts } from "@/components/clusters/ClusterCharts";

// ── Route Definition ──────────────────────────────────────────────────────────
export const Route = createFileRoute("/clusters")({
  component: ClustersPage,
  head: () => ({
    meta: [
      { title: "Anomalies — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Trace-level, LLM-first error clustering pipeline: groups anomalous workflow traces by semantic failure facets using autoencoder triage and cosine similarity.",
      },
    ],
  }),
});

// ── Types ─────────────────────────────────────────────────────────────────────

type PipelineStatus = "idle" | "running" | "done" | "error";

interface ClusterStatus {
  status: PipelineStatus;
  stage: string | null;
  started_at: string | null;
  completed_at: string | null;
  total_traces: number | null;
  error_traces: number | null;
  healthy_traces: number | null;
  error_rate_pct: number | null;
  error_clusters_count: number | null;
  unique_errors_count: number | null;
  caught_by_rules: number | null;
  caught_by_autoencoder: number | null;
  error: string | null;
}

interface ClusterSummary {
  cluster_id: string;
  label: string | null;
  description: string | null;
  is_unique_error: boolean;
  size: number;
  dominant_issue_type: string;
  dominant_category: string | null;
  affected_components: string[];
  representative_trace_id: string;
  first_seen?: string | null;
  last_seen?: string | null;
  affected_workflows?: string[];
}

interface UniqueError {
  trace_id: string;
  issue_type: string;
  summary: string;
  component: string;
  root_cause: string;
  category?: string | null;
  name?: string;
  workflow_name?: string;
  start_time?: string;
}

interface TraceSummary {
  trace_id: string;
  span_count: number;
  total_duration_ms: number;
  operations: string[];
  models: string[];
  tools_called: string[];
  is_error: boolean;
  flagged_by: string | null;
  rule_tags: string[];
  start_time: string;
  input_tokens: number;
  output_tokens: number;
  /** root span name, empty when the trace is no longer in the telemetry list */
  name?: string;
  workflow_name?: string;
}

interface TraceDetail extends TraceSummary {
  span_ids: string[];
  error_messages: string[];
  exception_types: string[];
  http_errors: number[];
  finish_reasons: string[];
  ae_recon_error: number | null;
  facet: {
    category?: string;
    issue_type?: string;
    root_cause?: string;
    affected_component?: string;
    summary?: string;
    heuristic_fallback?: boolean;
  } | null;
}

interface SpanDetail {
  span_id: string;
  parent_span_id: string | null;
  operation_name: string;
  service_name: string;
  status: string;
  start_time: string;
  duration_ms: number;
  model: string;
  input_tokens: number;
  output_tokens: number;
  error_message: string;
  kind: string;
}

interface ClusterStats {
  total_traces: number;
  error_traces: number;
  healthy_traces: number;
  error_rate_pct: number;
  caught_by_rules: number;
  caught_by_autoencoder: number;
  error_clusters: number;
  unique_errors: number;
  rule_tag_breakdown: Record<string, number>;
  model_distribution: Record<string, number>;
  operation_distribution: Record<string, number>;
  category_tree: Record<string, { count: number; subcategories: Record<string, number> }>;
  /** start of the earliest and latest trace the last run analysed */
  window_start?: string | null;
  window_end?: string | null;
  analysed_traces?: number;
}

/** Readable workflow name for a `wf_…` identifier. */
function wfName(name: string | undefined) {
  return name ? workflowLabel({ name, display_name: name }).label : "";
}

function shortDate(iso: string) {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Trace name with its workflow, falling back to the id when the name is unknown. */
function TraceName({ trace }: { trace: { trace_id: string; name?: string; workflow_name?: string } }) {
  return (
    <span className="block min-w-0 text-left">
      <span className="block truncate text-accent-foreground">{trace.name || trace.trace_id}</span>
      <span className="block truncate text-[11px] text-subtle">
        {[wfName(trace.workflow_name), trace.name ? trace.trace_id.slice(0, 12) : null].filter(Boolean).join(" · ")}
      </span>
    </span>
  );
}

type TabId = "clusters" | "unique_errors" | "traces" | "breakdown" | "map" | "pipeline";

// Keys are the stage names reported by GET /api/clusters/status, in run order.
const PIPELINE_STEPS = [
  { key: "fetching", label: "Fetch spans" },
  { key: "rolling_up", label: "Roll up traces" },
  { key: "embedding", label: "Embed" },
  { key: "triaging", label: "Triage" },
  { key: "facet_extraction", label: "Extract facets" },
  { key: "clustering", label: "Cluster" },
];

// ── Small shared pieces ───────────────────────────────────────────────────────

function Chip({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center rounded bg-muted px-1.5 py-0.5 text-[11px] whitespace-nowrap text-muted-foreground">
      {children}
    </span>
  );
}

function Health({ anomalous }: { anomalous: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs whitespace-nowrap">
      <span className={cn("size-1.5 rounded-full", anomalous ? "bg-destructive" : "bg-success")} />
      {anomalous ? "Anomaly" : "Healthy"}
    </span>
  );
}

function flaggedByLabel(flaggedBy: string | null) {
  if (!flaggedBy) return null;
  return flaggedBy === "rules" ? "Hard rule" : "Autoencoder";
}

function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-dashed px-6 py-14 text-center">
      <p className="text-[13px] font-medium">{title}</p>
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

function PipelineSteps({ status }: { status: ClusterStatus | null }) {
  const currentIndex =
    status?.status === "running" ? PIPELINE_STEPS.findIndex((s) => s.key === status.stage) : -1;
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-1.5 text-xs">
      {PIPELINE_STEPS.map((step, i) => {
        const done = status?.status === "done" || (currentIndex >= 0 && i < currentIndex);
        const current = i === currentIndex;
        return (
          <li key={step.key} className="flex items-center gap-2">
            <span
              className={cn(
                "inline-flex items-center gap-1.5",
                done
                  ? "text-foreground"
                  : current
                    ? "font-medium text-accent-foreground"
                    : "text-subtle",
              )}
            >
              {done ? (
                <Check className="size-3 text-success" />
              ) : current ? (
                <Loader2 className="size-3 animate-spin" />
              ) : (
                <span className="size-1.5 rounded-full bg-border" />
              )}
              {step.label}
            </span>
            {i < PIPELINE_STEPS.length - 1 && <span className="h-px w-4 bg-border" />}
          </li>
        );
      })}
    </ol>
  );
}

function BarList({ entries, unit }: { entries: [string, number][]; unit: string }) {
  const max = Math.max(...entries.map(([, n]) => n), 1);
  if (entries.length === 0) return <p className="text-xs text-muted-foreground">No data.</p>;
  return (
    <div className="space-y-2.5">
      {entries.map(([name, count]) => (
        <div key={name}>
          <div className="flex items-baseline justify-between gap-3 text-xs">
            <span className="truncate" title={name}>
              {name}
            </span>
            <span className="tnum shrink-0 text-muted-foreground">
              {count.toLocaleString()} {unit}
            </span>
          </div>
          <div className="mt-1 h-1 rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-primary/70"
              style={{ width: `${(count / max) * 100}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

// ── Page ──────────────────────────────────────────────────────────────────────

function ClustersPage() {
  const navigate = useNavigate();
  // The lists and counts follow the header time range.
  const { filters, hours } = useFilters();

  // State
  const [status, setStatus] = useState<ClusterStatus | null>(null);
  const [clusters, setClusters] = useState<ClusterSummary[]>([]);
  const [uniqueErrors, setUniqueErrors] = useState<UniqueError[]>([]);
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [stats, setStats] = useState<ClusterStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  // Sections whose last fetch failed; shown as a banner instead of silently rendering empty.
  const [loadErrors, setLoadErrors] = useState<string[]>([]);

  const [activeTab, setActiveTab] = useState<TabId>("breakdown");

  // Map tab: force graph vs scatter
  const [graphData, setGraphData] = useState<{ nodes: GraphNodeData[]; links: GraphLinkData[] }>({
    nodes: [],
    links: [],
  });
  const [pointsData, setPointsData] = useState<ClusterPointData[]>([]);
  const [activeGraphView, setActiveGraphView] = useState<"force" | "scatter">("force");
  const [graphFullScreen, setGraphFullScreen] = useState(false);

  // Trace filter
  const [traceFilter, setTraceFilter] = useState<"all" | "error_only">("error_only");
  const [searchQuery, setSearchQuery] = useState("");

  // Trace detail drawer
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [selectedTraceDetail, setSelectedTraceDetail] = useState<TraceDetail | null>(null);
  const [loadingTraceDetail, setLoadingTraceDetail] = useState(false);
  const [traceSpans, setTraceSpans] = useState<SpanDetail[]>([]);
  const [loadingSpans, setLoadingSpans] = useState(false);

  // Selected cluster expanded trace list
  const [expandedClusterId, setExpandedClusterId] = useState<string | null>(null);
  const [clusterTraces, setClusterTraces] = useState<TraceSummary[]>([]);
  const [loadingClusterTraces, setLoadingClusterTraces] = useState(false);

  // AutoFix bridge: loading state while cloud agents run (~30-40s)
  const [remediating, setRemediating] = useState(false);
  const [remediatingTraceId, setRemediatingTraceId] = useState<string | null>(null);
  const [bridgeError, setBridgeError] = useState<string | null>(null);

  // ── Data Fetching ───────────────────────────────────────────────────────────
  const fetchDashboardData = useCallback(async () => {
    const failed: string[] = [];
    const orElse =
      <T,>(section: string, fallback: T) =>
      (err: unknown): T => {
        failed.push(`${section}: ${err instanceof Error ? err.message : "request failed"}`);
        return fallback;
      };
    try {
      const [statusRes, clustersRes, uniqueRes, statsRes, tracesRes, pointsRes, graphRes] =
        await Promise.all([
          _apiFetch<ClusterStatus>("/api/clusters/status"),
          _apiFetch<ClusterSummary[]>(`/api/clusters?hours=${hours}`).catch(
            orElse<ClusterSummary[]>("clusters", []),
          ),
          _apiFetch<UniqueError[]>(`/api/clusters/unique-errors?hours=${hours}`).catch(
            orElse<UniqueError[]>("unique errors", []),
          ),
          _apiFetch<ClusterStats>(`/api/clusters/stats?hours=${hours}`).catch(
            orElse<ClusterStats | null>("stats", null),
          ),
          _apiFetch<TraceSummary[]>(`/api/clusters/traces?limit=150&hours=${hours}`).catch(
            orElse<TraceSummary[]>("traces", []),
          ),
          _apiFetch<{ points: ClusterPointData[] }>("/api/clusters/points").catch(
            orElse<{ points: ClusterPointData[] }>("scatter points", { points: [] }),
          ),
          _apiFetch<{ nodes: GraphNodeData[]; links: GraphLinkData[] }>(
            "/api/clusters/graph",
          ).catch(
            orElse<{ nodes: GraphNodeData[]; links: GraphLinkData[] }>("graph", {
              nodes: [],
              links: [],
            }),
          ),
        ]);

      setStatus(statusRes);
      setClusters(clustersRes || []);
      setUniqueErrors(uniqueRes || []);
      setStats(statsRes);
      setTraces(tracesRes || []);
      setPointsData(pointsRes?.points || []);
      setGraphData(graphRes || { nodes: [], links: [] });
      setLoadErrors(failed);
    } catch (err) {
      console.error("[Clusters] Failed to fetch data:", err);
      setLoadErrors([`status: ${err instanceof Error ? err.message : "backend unavailable"}`]);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [hours]);

  useEffect(() => {
    fetchDashboardData();
  }, [fetchDashboardData]);

  // Polling while pipeline runs
  useEffect(() => {
    if (status?.status !== "running") return;
    const interval = setInterval(() => {
      fetchDashboardData();
    }, 2500);
    return () => clearInterval(interval);
  }, [status?.status, fetchDashboardData]);

  // Trigger re-run
  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await _apiFetch("/api/clusters/refresh", { method: "POST" });
      await fetchDashboardData();
    } catch (err) {
      console.error("[Clusters] Refresh failed:", err);
      setRefreshing(false);
    }
  };

  // Inspect single trace detail
  const handleSelectTrace = async (traceId: string) => {
    setSelectedTraceId(traceId);
    setSelectedTraceDetail(null);
    setLoadingTraceDetail(true);
    setLoadingSpans(true);
    setTraceSpans([]);
    try {
      const [detail, spansRes] = await Promise.all([
        _apiFetch<TraceDetail>(`/api/clusters/traces/${traceId}`),
        _apiFetch<{ spans: SpanDetail[] }>(`/api/clusters/traces/${traceId}/spans`).catch(() => ({
          spans: [],
        })),
      ]);
      setSelectedTraceDetail(detail);
      setTraceSpans(spansRes?.spans || []);
    } catch (err) {
      console.error("[Clusters] Trace detail fetch failed:", err);
    } finally {
      setLoadingTraceDetail(false);
      setLoadingSpans(false);
    }
  };

  const closeTrace = () => {
    setSelectedTraceId(null);
    setSelectedTraceDetail(null);
    setTraceSpans([]);
  };

  // Expand cluster member traces; null or the already-open id collapses.
  const handleToggleClusterExpand = async (clusterId: string | null) => {
    if (!clusterId || expandedClusterId === clusterId) {
      setExpandedClusterId(null);
      setClusterTraces([]);
      return;
    }
    setExpandedClusterId(clusterId);
    setClusterTraces([]);
    setLoadingClusterTraces(true);
    try {
      const res = await _apiFetch<TraceSummary[]>(
        `/api/clusters/${clusterId}/traces?limit=50&hours=${hours}`,
      );
      setClusterTraces(res || []);
    } catch (err) {
      console.error("[Clusters] Cluster traces fetch failed:", err);
    } finally {
      setLoadingClusterTraces(false);
    }
  };

  // Dispatch individual trace to Auto-Fix page via the cluster bridge pipeline.
  // Phase 1: Call POST /api/clusters/auto-fix (the remediation agent diagnoses; tests come at verification).
  // Phase 2: Write sessionStorage blob that evaluations.tsx reads to pre-seed card_0.
  // Phase 3: Navigate to /evaluations with trace_id + source=cluster_anomaly.
  // Fallback: if bridge fails, navigate bare (evaluations will run its own evaluation).
  const handleSendTraceToAutoFix = async (targetTraceId: string) => {
    setBridgeError(null);
    setRemediating(true);
    setRemediatingTraceId(targetTraceId);

    // Resolve cluster context for the trace being sent
    const traceDetail =
      selectedTraceDetail?.trace_id === targetTraceId ? selectedTraceDetail : null;
    const traceSummary = traces.find((t) => t.trace_id === targetTraceId);
    const cluster = clusters.find(
      (c) => c.cluster_id === expandedClusterId || c.representative_trace_id === targetTraceId,
    );

    try {
      // Build payload with only defined keys to satisfy exactOptionalPropertyTypes
      const bridgePayload: Parameters<typeof bridgeClusterToAutoFix>[0] = {
        trace_id: targetTraceId,
      };
      const _cat = traceDetail?.facet?.category ?? cluster?.dominant_category;
      const _issue = traceDetail?.facet?.issue_type ?? cluster?.dominant_issue_type;
      const _rc = traceDetail?.facet?.root_cause;
      const _comp = traceDetail?.facet?.affected_component ?? cluster?.affected_components?.[0];
      const _by = traceDetail?.flagged_by ?? traceSummary?.flagged_by;
      const _tags = traceDetail?.rule_tags ?? traceSummary?.rule_tags;
      if (cluster?.cluster_id) bridgePayload.cluster_id = cluster.cluster_id;
      if (_cat) bridgePayload.category = _cat;
      if (_issue) bridgePayload.issue_type = _issue;
      if (_rc) bridgePayload.root_cause = _rc;
      if (_comp) bridgePayload.affected_component = _comp;
      if (_by) bridgePayload.flagged_by = _by;
      if (_tags?.length) bridgePayload.rule_tags = _tags;
      if (cluster?.label) bridgePayload.cluster_label = cluster.label;
      if (cluster?.description) bridgePayload.cluster_description = cluster.description;

      const result = await bridgeClusterToAutoFix(bridgePayload);

      // Write the sessionStorage blob that evaluations.tsx already knows how to read.
      // Shape must match the reader in evaluations.tsx.
      sessionStorage.setItem(
        "cluster_autofix_bridge",
        JSON.stringify({
          trace_id: result.trace_id,
          proposal: result.proposal,
          failing_component: result.failing_component,
          source: "cluster_anomaly",
          cluster_context: {
            cluster_id: cluster?.cluster_id ?? null,
            category: traceDetail?.facet?.category ?? cluster?.dominant_category ?? null,
            issue_type: traceDetail?.facet?.issue_type ?? cluster?.dominant_issue_type ?? "",
            label: cluster?.label ?? null,
          },
        }),
      );

      navigate({
        to: "/evaluations",
        search: { trace_id: result.trace_id, source: "cluster_anomaly" } as never,
      });
    } catch (err) {
      console.error("[Clusters] AutoFix bridge failed:", err);
      setBridgeError(
        err instanceof Error
          ? err.message
          : "Bridge call failed — opening Auto-Fix without proposal",
      );
      // Fallback: go to evaluations anyway; it will run its own batch evaluation
      navigate({
        to: "/evaluations",
        search: { trace_id: targetTraceId } as never,
      });
    } finally {
      setRemediating(false);
      setRemediatingTraceId(null);
    }
  };

  // ── Derived data ────────────────────────────────────────────────────────────

  const anomalousCount = useMemo(() => traces.filter((t) => t.is_error).length, [traces]);
  const sortedClusters = useMemo(() => [...clusters].sort((a, b) => b.size - a.size), [clusters]);

  const filteredTraces = useMemo(() => {
    return traces.filter((t) => {
      if (traceFilter === "error_only" && !t.is_error) return false;
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        const matchesId =
          t.trace_id.toLowerCase().includes(q) ||
          (t.name ?? "").toLowerCase().includes(q) ||
          (t.workflow_name ?? "").toLowerCase().includes(q);
        const matchesOp = t.operations.some((o) => o.toLowerCase().includes(q));
        const matchesModel = t.models.some((m) => m.toLowerCase().includes(q));
        const matchesTool = t.tools_called.some((tc) => tc.toLowerCase().includes(q));
        return matchesId || matchesOp || matchesModel || matchesTool;
      }
      return true;
    });
  }, [traces, traceFilter, searchQuery]);

  // Anomaly timeline: anomalous traces bucketed into 40 equal windows
  const timeline = useMemo(() => {
    const BUCKETS = 40;
    const times = traces
      .filter((t) => t.is_error)
      .map((t) => new Date(t.start_time).getTime())
      .filter((t) => !isNaN(t));
    if (!times.length) return null;

    const min = Math.min(...times);
    const max = Math.max(...times);
    const span = max - min || 1;
    const counts = new Array<number>(BUCKETS).fill(0);
    times.forEach((t) => {
      const idx = Math.min(BUCKETS - 1, Math.floor(((t - min) / span) * BUCKETS));
      counts[idx] = (counts[idx] ?? 0) + 1;
    });
    const peak = Math.max(...counts, 1);
    return { counts, peak, from: min, to: max, total: times.length, windowMs: span / BUCKETS };
  }, [traces]);

  const isRunning = status?.status === "running";
  const totalTraces = stats?.total_traces ?? traces.length;
  const errorTraces = stats?.error_traces ?? anomalousCount;

  const autoFixButton = (traceId: string, label = "Auto-fix") => {
    const busy = remediating && remediatingTraceId === traceId;
    return (
      <button
        onClick={(e) => {
          e.stopPropagation();
          handleSendTraceToAutoFix(traceId);
        }}
        disabled={remediating}
        className={cn(btnGhost, "h-7 shrink-0 px-2 text-xs whitespace-nowrap")}
      >
        {busy ? <Loader2 className="size-3 animate-spin" /> : <Bot className="size-3" />}
        {busy ? "Preparing…" : label}
      </button>
    );
  };

  const tabs: { id: TabId; label: string; count?: number }[] = [
    { id: "breakdown", label: "Breakdown" },
    { id: "clusters", label: "Clusters", count: clusters.length },
    { id: "unique_errors", label: "Unique errors", count: uniqueErrors.length },
    { id: "traces", label: "Traces", count: traces.length },
    { id: "map", label: "Map" },
  ];
  // Pipeline explains how anomalies are detected rather than what to fix.
  const showingHow = activeTab === "pipeline";

  // ── Render ─────────────────────────────────────────────────────────────────

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Anomalies"
        description="Failing traces grouped by root cause, ready to hand off to Auto-Fix."
        right={
          <div className="flex items-center gap-3">
            {isRunning ? (
              <StatusPill status="running" />
            ) : status?.status === "error" ? (
              <StatusPill status="failed" />
            ) : status?.completed_at ? (
              <span className="text-xs text-subtle">Updated <RelTime iso={status.completed_at} /></span>
            ) : null}
            <Can permission="evaluations:run">
              <button onClick={handleRefresh} disabled={refreshing || isRunning} className={btnGhost}>
                <RefreshCw className={cn("size-3.5", (refreshing || isRunning) && "animate-spin")} />
                {refreshing || isRunning ? "Running…" : "Re-run pipeline"}
              </button>
            </Can>
          </div>
        }
      />

      {/* ── Notices ─────────────────────────────────────────────────────────── */}
      {loadErrors.length > 0 && (
        <div role="alert" className="mb-3 rounded-lg border bg-card p-3 text-xs text-destructive">
          Some anomaly data could not be loaded from the backend — {loadErrors.join(" · ")}
        </div>
      )}
      {status?.status === "error" && (
        <div role="alert" className="mb-3 rounded-lg border bg-card p-3 text-xs text-destructive">
          The last pipeline run failed{status.error ? ` — ${status.error}` : "."}
        </div>
      )}
      {bridgeError && (
        <div role="alert" className="mb-3 rounded-lg border bg-card p-3 text-xs text-warning">
          The Auto-Fix hand-off failed, so Auto-Fix was opened without a pre-loaded proposal. You
          can still run the evaluation there.
        </div>
      )}
      {isRunning && (
        <div className="mb-3 rounded-lg border bg-card px-4 py-3">
          <PipelineSteps status={status} />
        </div>
      )}

      {/* ── What the numbers cover ──────────────────────────────────────────── */}
      {!loading && stats?.window_start && stats.window_end && (
        <p className="mb-3 text-xs text-muted-foreground">
          Showing traces started in the {RANGE_LABEL[filters.range]}. The last pipeline run
          {status?.completed_at && (
            <>
              {" "}
              (<RelTime iso={status.completed_at} />)
            </>
          )}{" "}
          analysed {(stats.analysed_traces ?? 0).toLocaleString()} traces from{" "}
          <span className="text-foreground">{shortDate(stats.window_start)}</span> to{" "}
          <span className="text-foreground">{shortDate(stats.window_end)}</span>; traces newer than that
          appear after a re-run.
        </p>
      )}

      {/* ── Headline numbers ────────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard
          label="Traces analysed"
          value={totalTraces.toLocaleString()}
          sub={`started in the ${RANGE_LABEL[filters.range]}`}
        />
        <StatCard
          label="Anomalous traces"
          value={errorTraces.toLocaleString()}
          sub={`${stats?.error_rate_pct ?? 0}% of traces · ${stats?.caught_by_rules ?? 0} by rules, ${stats?.caught_by_autoencoder ?? 0} by autoencoder`}
        />
        <StatCard label="Clusters" value={clusters.length} sub="recurring failure patterns" />
        <StatCard label="Unique errors" value={uniqueErrors.length} sub="one-off failures" />
      </div>

      {/* ── Tabs ────────────────────────────────────────────────────────────── */}
      <div
        role="tablist"
        className="mt-6 mb-4 flex gap-5 overflow-x-auto overflow-y-hidden border-b"
      >
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={activeTab === t.id}
            onClick={() => setActiveTab(t.id)}
            className={cn(
              "flex shrink-0 items-center gap-1.5 border-b-2 pb-2.5 text-[13px]",
              activeTab === t.id
                ? "border-primary font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
            {t.count != null && <span className="tnum text-xs text-subtle">{t.count}</span>}
          </button>
        ))}
        <button
          onClick={() => setActiveTab(showingHow ? "clusters" : "pipeline")}
          aria-pressed={showingHow}
          className={cn(
            "ml-auto shrink-0 pb-2.5 text-xs hover:underline",
            showingHow ? "text-foreground" : "text-accent-foreground",
          )}
        >
          {showingHow ? "← Back to clusters" : "How detection works"}
        </button>
      </div>

      {!loading && (showingHow || activeTab === "map") && (
        <p className="mb-4 text-xs text-subtle">
          Covers every trace in the last pipeline run, not only the selected time range.
        </p>
      )}

      {loading && (
        <PageLoader
          icon={Network}
          title="Loading anomaly clusters"
          hint="Fetching the latest clustering run from the backend."
        />
      )}

      {/* ── Clusters ────────────────────────────────────────────────────────── */}
      {!loading && activeTab === "clusters" && (
        <>
          {sortedClusters.length === 0 ? (
            <EmptyState
              title="No error clusters found"
              hint="Anomalies may all be one-off errors, or the system is running cleanly."
            />
          ) : (
            <div className="overflow-hidden rounded-lg border bg-card">
              <div className="flex items-center gap-3 border-b px-4 py-2 text-xs text-subtle">
                <span className="flex-1">Cluster</span>
                <span className="hidden w-40 shrink-0 md:block">First · last seen</span>
                <span className="w-24 shrink-0 text-right">Traces</span>
              </div>
              <div className="divide-y">
                {sortedClusters.map((c) => {
                  const isExpanded = expandedClusterId === c.cluster_id;
                  const title = c.label || c.dominant_issue_type || "Anomalous cluster";
                  return (
                    <div key={c.cluster_id}>
                      <button
                        onClick={() => handleToggleClusterExpand(c.cluster_id)}
                        aria-expanded={isExpanded}
                        className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-muted/50"
                      >
                        <ChevronRight
                          className={cn(
                            "mt-0.5 size-4 shrink-0 text-subtle transition-transform",
                            isExpanded && "rotate-90",
                          )}
                        />
                        <div className="min-w-0 flex-1">
                          <div className="text-[13px] font-medium">{title}</div>
                          <p
                            className={cn(
                              "mt-0.5 text-xs text-muted-foreground",
                              !isExpanded && "truncate",
                            )}
                          >
                            {c.description || "No description generated."}
                          </p>
                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            {c.dominant_issue_type && c.dominant_issue_type !== title && (
                              <Chip>{c.dominant_issue_type}</Chip>
                            )}
                            {c.affected_components.map((comp) => (
                              <Chip key={comp}>{comp}</Chip>
                            ))}
                            {(c.affected_workflows?.length ?? 0) > 0 && (
                              <span
                                className="text-[11px] text-muted-foreground"
                                title={c.affected_workflows!.map(wfName).join(", ")}
                              >
                                {c.affected_workflows!.length === 1
                                  ? `in ${wfName(c.affected_workflows![0])}`
                                  : `in ${c.affected_workflows!.length} workflows: ${c
                                      .affected_workflows!.slice(0, 2)
                                      .map(wfName)
                                      .join(", ")}${c.affected_workflows!.length > 2 ? "…" : ""}`}
                              </span>
                            )}
                          </div>
                        </div>
                        <div className="hidden w-40 shrink-0 text-xs text-muted-foreground md:block">
                          {c.first_seen && c.last_seen ? (
                            <>
                              <div>
                                <span className="text-subtle">First </span>
                                <RelTime iso={c.first_seen} />
                              </div>
                              <div>
                                <span className="text-subtle">Last </span>
                                <RelTime iso={c.last_seen} />
                              </div>
                            </>
                          ) : (
                            <span className="text-subtle">—</span>
                          )}
                        </div>
                        <div className="w-24 shrink-0 text-right">
                          <div className="tnum text-[13px] font-medium">{c.size}</div>
                          <div className="mt-1.5 h-1 rounded-full bg-muted">
                            <div
                              className="ml-auto h-full rounded-full bg-destructive/70"
                              style={{
                                width: `${(c.size / (sortedClusters[0]?.size || 1)) * 100}%`,
                              }}
                            />
                          </div>
                        </div>
                      </button>

                      {isExpanded && (
                        <div className="border-t bg-background/40 py-2 pr-4 pl-11">
                          {loadingClusterTraces ? (
                            <div className="flex items-center gap-2 py-2 text-xs text-muted-foreground">
                              <Loader2 className="size-3 animate-spin" /> Loading member traces…
                            </div>
                          ) : clusterTraces.length === 0 ? (
                            <div className="flex items-center justify-between gap-3 py-1.5 text-xs">
                              <button
                                onClick={() => handleSelectTrace(c.representative_trace_id)}
                                className="truncate font-mono text-accent-foreground hover:underline"
                              >
                                {c.representative_trace_id}
                              </button>
                              {autoFixButton(c.representative_trace_id)}
                            </div>
                          ) : (
                            <div className="max-h-64 divide-y overflow-y-auto">
                              {clusterTraces.map((ct) => (
                                <div
                                  key={ct.trace_id}
                                  className="flex items-center gap-4 py-1.5 text-xs"
                                >
                                  <button
                                    onClick={() => handleSelectTrace(ct.trace_id)}
                                    title={ct.trace_id}
                                    className="min-w-0 flex-1 hover:underline"
                                  >
                                    <TraceName trace={ct} />
                                  </button>
                                  <span className="w-16 shrink-0 text-right text-muted-foreground">
                                    {ct.start_time ? <RelTime iso={ct.start_time} /> : "—"}
                                  </span>
                                  <span className="tnum w-16 shrink-0 text-right">
                                    {fmtMs(ct.total_duration_ms)}
                                  </span>
                                  <span className="tnum w-16 shrink-0 text-right text-muted-foreground">
                                    {ct.span_count} spans
                                  </span>
                                  {autoFixButton(ct.trace_id)}
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}

      {/* ── Unique errors ───────────────────────────────────────────────────── */}
      {!loading && activeTab === "unique_errors" && (
        <>
          {uniqueErrors.length === 0 ? (
            <EmptyState
              title="No unique errors"
              hint="Every anomalous trace belongs to a cluster."
            />
          ) : (
            <div className="divide-y overflow-hidden rounded-lg border bg-card">
              {uniqueErrors.map((ue) => (
                <div key={ue.trace_id} className="flex items-start justify-between gap-4 px-4 py-3">
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium">{ue.summary || ue.issue_type}</div>
                    {ue.root_cause && (
                      <p className="mt-0.5 text-xs text-muted-foreground">{ue.root_cause}</p>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <button
                        onClick={() => handleSelectTrace(ue.trace_id)}
                        title={ue.trace_id}
                        className="text-[11px] text-accent-foreground hover:underline"
                      >
                        {ue.name || <span className="font-mono">{ue.trace_id}</span>}
                      </button>
                      {ue.workflow_name && (
                        <span className="text-[11px] text-muted-foreground">in {wfName(ue.workflow_name)}</span>
                      )}
                      {ue.start_time && (
                        <span className="text-[11px] text-subtle">
                          <RelTime iso={ue.start_time} />
                        </span>
                      )}
                      {ue.issue_type && <Chip>{ue.issue_type}</Chip>}
                      {ue.component && <Chip>{ue.component}</Chip>}
                    </div>
                  </div>
                  {autoFixButton(ue.trace_id)}
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* ── Traces ──────────────────────────────────────────────────────────── */}
      {!loading && activeTab === "traces" && (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="relative w-72">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search trace, workflow, model or tool…"
                aria-label="Search traces"
                className={cn(inputCls, "w-full pl-8")}
              />
            </div>
            <Segmented
              value={traceFilter}
              onChange={setTraceFilter}
              options={[
                { value: "error_only", label: `Anomalous ${anomalousCount}` },
                { value: "all", label: `All ${traces.length}` },
              ]}
            />
          </div>

          <div className="overflow-x-auto rounded-lg border bg-card">
            <table className="w-full text-[13px]">
              <thead className="border-b text-xs text-subtle">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Trace</th>
                  <th className="px-3 py-2 text-left font-medium">Status</th>
                  <th className="px-3 py-2 text-left font-medium">Flagged by</th>
                  <th className="px-3 py-2 text-left font-medium">Models / tools</th>
                  <th className="px-3 py-2 text-right font-medium">Duration</th>
                  <th className="px-3 py-2 text-right font-medium">Spans</th>
                  <th className="px-3 py-2 text-right font-medium">Tokens</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {filteredTraces.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-3 py-14 text-center text-muted-foreground">
                      No traces match these filters.
                    </td>
                  </tr>
                ) : (
                  filteredTraces.map((t) => (
                    <tr
                      key={t.trace_id}
                      onClick={() => handleSelectTrace(t.trace_id)}
                      className={cn(
                        "cursor-pointer hover:bg-muted/50",
                        selectedTraceId === t.trace_id && "bg-accent/40",
                      )}
                    >
                      <td className="max-w-[280px] px-3 py-2 text-xs" title={t.trace_id}>
                        <TraceName trace={t} />
                      </td>
                      <td className="px-3 py-2">
                        <Health anomalous={t.is_error} />
                      </td>
                      <td className="px-3 py-2 text-xs">
                        {t.flagged_by ? (
                          <span title={t.rule_tags.join(", ")}>
                            {flaggedByLabel(t.flagged_by)}
                            {t.rule_tags.length > 0 && (
                              <span className="text-muted-foreground">
                                {" "}
                                · {t.rule_tags.join(", ")}
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-subtle">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex max-w-[260px] flex-wrap gap-1">
                          {[...t.models, ...t.tools_called].slice(0, 3).map((name) => (
                            <Chip key={name}>{name}</Chip>
                          ))}
                          {t.models.length + t.tools_called.length > 3 && (
                            <span
                              className="text-[11px] text-subtle"
                              title={[...t.models, ...t.tools_called].slice(3).join(", ")}
                            >
                              +{t.models.length + t.tools_called.length - 3}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="tnum px-3 py-2 text-right">{fmtMs(t.total_duration_ms)}</td>
                      <td className="tnum px-3 py-2 text-right">{t.span_count}</td>
                      <td className="tnum px-3 py-2 text-right text-muted-foreground">
                        {(t.input_tokens + t.output_tokens).toLocaleString()}
                      </td>
                      <td className="px-3 py-2 text-right">
                        {t.is_error && autoFixButton(t.trace_id)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* ── Breakdown ───────────────────────────────────────────────────────── */}
      {!loading && activeTab === "breakdown" && (
        <div className="space-y-4">
          <PanelCard
            title="Anomalies over time"
            subtitle={
              timeline
                ? `${timeline.total} anomalous traces · ${new Date(timeline.from).toLocaleString()} – ${new Date(timeline.to).toLocaleString()}`
                : "No anomalous traces in this time range"
            }
          >
            {timeline ? (
              <div className="flex h-16 items-end gap-[3px]">
                {timeline.counts.map((count, i) => (
                  <div
                    key={i}
                    className={cn(
                      "flex-1 rounded-sm",
                      count === 0 ? "bg-muted" : "bg-destructive/70 hover:bg-destructive",
                    )}
                    style={{
                      height: count === 0 ? 3 : `${Math.max(12, (count / timeline.peak) * 100)}%`,
                    }}
                    title={`${new Date(timeline.from + i * timeline.windowMs).toLocaleString()} — ${count} anomalous trace${count === 1 ? "" : "s"}`}
                  />
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">Nothing to plot.</p>
            )}
          </PanelCard>

          <ClusterCharts
            clusters={clusters}
            uniqueErrors={uniqueErrors}
            totalTraces={totalTraces}
            caughtByRules={stats?.caught_by_rules || 0}
            caughtByAutoencoder={stats?.caught_by_autoencoder || 0}
            ruleTagBreakdown={stats?.rule_tag_breakdown ?? {}}
            onSelectCluster={(cid) => {
              if (cid === "unique") {
                setActiveTab("unique_errors");
              } else {
                setActiveTab("clusters");
                if (expandedClusterId !== cid) handleToggleClusterExpand(cid);
              }
            }}
          />
        </div>
      )}

      {/* ── Map ─────────────────────────────────────────────────────────────── */}
      {!loading && activeTab === "map" && (
        <div className="space-y-3">
          <div
            className={
              graphFullScreen ? "fixed inset-0 z-[90] flex flex-col bg-background p-4" : ""
            }
          >
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <Segmented
                value={activeGraphView}
                onChange={setActiveGraphView}
                options={[
                  { value: "force", label: "Force graph" },
                  { value: "scatter", label: "Scatter" },
                ]}
              />
              <div className="flex items-center gap-3 text-xs text-subtle">
                <span className="tnum">
                  {activeGraphView === "force"
                    ? `${graphData.nodes.length} nodes · ${graphData.links.length} links`
                    : `${pointsData.length} traces`}
                </span>
                <button
                  onClick={() => setGraphFullScreen((p) => !p)}
                  aria-label={graphFullScreen ? "Exit full screen" : "Full screen"}
                  title={graphFullScreen ? "Exit full screen" : "Full screen"}
                  className="grid size-7 place-items-center rounded border hover:bg-muted hover:text-foreground"
                >
                  {graphFullScreen ? (
                    <Minimize2 className="size-3.5" />
                  ) : (
                    <Maximize2 className="size-3.5" />
                  )}
                </button>
              </div>
            </div>
            <div className={graphFullScreen ? "min-h-0 flex-1 overflow-auto" : ""}>
              {activeGraphView === "force" ? (
                <TopologicalForceGraph
                  nodes={graphData.nodes}
                  links={graphData.links}
                  onSelectTrace={(tid) => handleSelectTrace(tid)}
                  selectedTraceId={selectedTraceId}
                  activeClusterId={expandedClusterId}
                  onSelectCluster={(cid) => handleToggleClusterExpand(cid)}
                />
              ) : (
                <SpatialScatterPlot
                  points={pointsData}
                  onSelectTrace={(tid) => handleSelectTrace(tid)}
                  selectedTraceId={selectedTraceId}
                  activeClusterId={expandedClusterId}
                />
              )}
            </div>
          </div>

          <details className="rounded-lg border bg-card">
            <summary className="cursor-pointer px-4 py-2.5 text-xs text-muted-foreground hover:text-foreground">
              How to read this map
            </summary>
            <div className="grid gap-x-8 gap-y-4 border-t px-4 py-4 text-xs sm:grid-cols-2">
              {activeGraphView === "force" ? (
                <>
                  <dl className="space-y-1.5">
                    {/* Swatches mirror the colours drawn by TopologicalForceGraph. */}
                    {[
                      { color: "#94a3b8", label: "Cluster", sub: "sized by member count" },
                      { color: "#c25a5a", label: "Anomalous trace", sub: "flagged by triage" },
                      { color: "#4e9b7a", label: "Healthy trace", sub: "baseline" },
                      { color: "#8b74c2", label: "System layer", sub: "model, tool or API" },
                    ].map((item) => (
                      <div key={item.label} className="flex items-center gap-2">
                        <span
                          className="size-2 shrink-0 rounded-full"
                          style={{ background: item.color }}
                        />
                        <dt>{item.label}</dt>
                        <dd className="text-muted-foreground">{item.sub}</dd>
                      </div>
                    ))}
                  </dl>
                  <ul className="space-y-1.5 text-muted-foreground">
                    <li>Traces are pulled toward the cluster they belong to.</li>
                    <li>An edge joins two traces with cosine similarity of 0.80 or more.</li>
                    <li>Drag a node to move it, scroll to zoom, click to inspect.</li>
                  </ul>
                </>
              ) : (
                <>
                  <ul className="space-y-1.5 text-muted-foreground">
                    <li>Each point is a trace, coloured by its cluster.</li>
                    <li>Point size encodes the autoencoder reconstruction error.</li>
                    <li>Click a point to inspect the trace.</li>
                  </ul>
                  <ul className="space-y-1.5 text-muted-foreground">
                    <li>X and Y are the first two principal components of the trace embedding.</li>
                    <li>Z is the third component, in 3D mode only.</li>
                    <li>Telemetry mode plots latency against output tokens instead.</li>
                  </ul>
                </>
              )}
            </div>
          </details>
        </div>
      )}

      {/* ── Pipeline ────────────────────────────────────────────────────────── */}
      {!loading && activeTab === "pipeline" && (
        <div className="space-y-4">
          <PanelCard
            title="Last run"
            subtitle={
              status?.completed_at
                ? `Finished ${new Date(status.completed_at).toLocaleString()}`
                : isRunning
                  ? "In progress"
                  : "Not run yet"
            }
            right={
              status ? (
                <StatusPill status={status.status === "error" ? "failed" : status.status} />
              ) : null
            }
          >
            <PipelineSteps status={status} />
          </PanelCard>

          <div className="grid gap-4 md:grid-cols-2">
            <PanelCard title="Triage" subtitle="Which traces count as anomalous">
              <p className="text-xs leading-relaxed text-muted-foreground">
                Deterministic hard rules catch the obvious failures. An autoencoder trained only on
                traces that pass those rules then flags the rest: any trace whose reconstruction
                error is above the 75th percentile, which catches subtle latency and tool anomalies
                without dropping edge cases.
              </p>
            </PanelCard>
            <PanelCard title="Clustering" subtitle="How anomalous traces are grouped">
              <p className="text-xs leading-relaxed text-muted-foreground">
                Mistral Large extracts a root-cause facet for each anomalous trace before embedding.
                Agglomerative clustering then groups facets directly on cosine distance (threshold
                0.20), so traces are grouped as whole multi-step runs rather than as isolated spans.
              </p>
            </PanelCard>
          </div>

          {stats && (
            <div className="grid gap-4 md:grid-cols-2">
              <PanelCard title="Models" subtitle="Traces per model">
                <BarList
                  entries={Object.entries(stats.model_distribution || {}).sort(
                    (a, b) => b[1] - a[1],
                  )}
                  unit="traces"
                />
              </PanelCard>
              <PanelCard title="Operations" subtitle="Calls per operation">
                <BarList
                  entries={Object.entries(stats.operation_distribution || {}).sort(
                    (a, b) => b[1] - a[1],
                  )}
                  unit="calls"
                />
              </PanelCard>
            </div>
          )}
        </div>
      )}

      {/* ── Trace detail drawer ─────────────────────────────────────────────── */}
      <DetailDrawer
        open={!!selectedTraceId}
        onClose={closeTrace}
        title={selectedTraceDetail?.name || "Trace"}
        subtitle={selectedTraceId ? <CopyId value={selectedTraceId} chars={40} /> : null}
        width={680}
      >
        {loadingTraceDetail ? (
          <div className="flex items-center justify-center gap-2 py-20 text-xs text-muted-foreground">
            <Loader2 className="size-4 animate-spin" /> Loading trace…
          </div>
        ) : selectedTraceDetail ? (
          <TraceDetailBody
            detail={selectedTraceDetail}
            spans={traceSpans}
            loadingSpans={loadingSpans}
            action={
              <Can permission="autofix:run">
                <button
                  onClick={() => handleSendTraceToAutoFix(selectedTraceDetail.trace_id)}
                  disabled={remediating}
                  className={cn(btnPrimary, "h-9 w-full justify-center")}
                >
                  {remediating && remediatingTraceId === selectedTraceDetail.trace_id ? (
                    <>
                      <Loader2 className="size-4 animate-spin" /> Preparing Auto-Fix… (30–40s)
                    </>
                  ) : (
                    <>
                      <Bot className="size-4" /> Remediate in Auto-Fix
                    </>
                  )}
                </button>
              </Can>
            }
          />
        ) : (
          <div className="py-10 text-center text-xs text-muted-foreground">
            Trace details unavailable.
          </div>
        )}
      </DetailDrawer>
    </div>
  );
}

// ── Trace detail drawer body ──────────────────────────────────────────────────

function isSpanError(status: string) {
  return status !== "ok" && status !== "OK" && status !== "STATUS_CODE_OK";
}

function TraceDetailBody({
  detail,
  spans,
  loadingSpans,
  action,
}: {
  detail: TraceDetail;
  spans: SpanDetail[];
  loadingSpans: boolean;
  action: ReactNode;
}) {
  const facts: [string, ReactNode][] = [
    ["Status", <Health anomalous={detail.is_error} />],
    ["Workflow", wfName(detail.workflow_name) || "—"],
    ["Started", detail.start_time ? <RelTime iso={detail.start_time} /> : "—"],
    ["Duration", fmtMs(detail.total_duration_ms)],
    ["Spans", detail.span_count],
    [
      "Tokens in / out",
      `${detail.input_tokens.toLocaleString()} / ${detail.output_tokens.toLocaleString()}`,
    ],
    ["Flagged by", flaggedByLabel(detail.flagged_by) ?? "—"],
    ["Rule tags", detail.rule_tags.length ? detail.rule_tags.join(", ") : "—"],
  ];
  const facet = detail.facet;
  const diagnosis: [string, string | undefined][] = facet
    ? [
        ["Issue type", facet.issue_type],
        ["Component", facet.affected_component],
        ["Root cause", facet.root_cause],
        ["Summary", facet.summary],
      ]
    : [];
  const maxDuration = Math.max(...spans.map((s) => s.duration_ms), 1);

  return (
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

      {diagnosis.some(([, v]) => v) && (
        <div className="rounded-md border bg-card p-3">
          <div className="mb-2 text-xs text-subtle">Diagnosis</div>
          <dl className="space-y-2 text-xs">
            {diagnosis.map(
              ([k, v]) =>
                v && (
                  <div key={k} className="grid grid-cols-[96px_1fr] gap-3">
                    <dt className="text-muted-foreground">{k}</dt>
                    <dd className="leading-relaxed">{v}</dd>
                  </div>
                ),
            )}
          </dl>
        </div>
      )}

      {detail.error_messages.length > 0 && (
        <div className="rounded-md border bg-card p-3">
          <div className="mb-2 text-xs text-subtle">Error messages</div>
          <div className="space-y-1.5">
            {detail.error_messages.map((em, i) => (
              <pre
                key={i}
                className="overflow-x-auto rounded bg-destructive/10 px-2.5 py-2 font-mono text-xs whitespace-pre-wrap text-destructive"
              >
                {em}
              </pre>
            ))}
          </div>
        </div>
      )}

      <div className="rounded-md border bg-card p-3">
        <div className="mb-2 flex items-center justify-between text-xs text-subtle">
          <span>Spans</span>
          <span className="tnum">{spans.length}</span>
        </div>
        {loadingSpans ? (
          <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
            <Loader2 className="size-4 animate-spin" /> Loading spans…
          </div>
        ) : spans.length === 0 ? (
          <div className="py-6 text-center text-xs text-muted-foreground">
            No span data available for this trace.
          </div>
        ) : (
          <div className="max-h-[360px] space-y-2.5 overflow-y-auto pr-1">
            {spans.map((span, idx) => {
              const isError = isSpanError(span.status);
              return (
                <div key={span.span_id || idx}>
                  <div className="flex items-baseline justify-between gap-3 text-xs">
                    <span className="flex min-w-0 items-baseline gap-2">
                      <span className="truncate" title={span.operation_name}>
                        {span.operation_name}
                      </span>
                      {span.model && <span className="shrink-0 text-subtle">{span.model}</span>}
                    </span>
                    <span className={cn("tnum shrink-0", isError && "text-destructive")}>
                      {fmtMs(span.duration_ms)}
                    </span>
                  </div>
                  <div className="mt-1 h-1 rounded-full bg-muted">
                    <div
                      className={cn(
                        "h-full rounded-full",
                        isError ? "bg-destructive" : "bg-primary/70",
                      )}
                      style={{ width: `${Math.max(2, (span.duration_ms / maxDuration) * 100)}%` }}
                    />
                  </div>
                  {(span.input_tokens > 0 ||
                    span.output_tokens > 0 ||
                    span.error_message ||
                    (span.kind && span.kind !== "internal")) && (
                    <div className="mt-1 flex items-center gap-3 text-[11px] text-subtle">
                      {(span.input_tokens > 0 || span.output_tokens > 0) && (
                        <span className="tnum shrink-0">
                          {span.input_tokens.toLocaleString()} →{" "}
                          {span.output_tokens.toLocaleString()} tokens
                        </span>
                      )}
                      {span.kind && span.kind !== "internal" && (
                        <span className="shrink-0">{span.kind}</span>
                      )}
                      {span.error_message && (
                        <span className="truncate text-destructive" title={span.error_message}>
                          {span.error_message}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {action}
    </div>
  );
}
