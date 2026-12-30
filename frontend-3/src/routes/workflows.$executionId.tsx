import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowLeft, AlertTriangle, Copy, Check, ChevronDown, ChevronRight, Sparkles, Play, Loader2, Award } from "lucide-react";
import { useState } from "react";
import { Can } from "@/context/auth-context";
import { PageHeader } from "@/components/layout/AppShell";
import { PanelCard, StatusPill, fmtMs, popVar, RelTime, JsonInspector } from "@/components/shared/primitives";
import { AgentFlowGraph } from "@/components/workflows/AgentFlowGraph";
import { AgentSwimlane } from "@/components/workflows/AgentSwimlane";
import { useWorkflowDetail, useJudgesList, useEvaluateWorkflowExecution } from "@/api/queries";
import type { AgentNode, AgentEdge } from "@/types/observability";


export const Route = createFileRoute("/workflows/$executionId")({
  head: ({ params }) => ({
    meta: [
      { title: `${params.executionId} — Trace — Mistral Observability Workflow Reliability` },
      { name: "description", content: `Observability for workflow execution ${params.executionId}` },
    ],
  }),
  component: WorkflowDetail,
});

// ── Skeletons ────────────────────────────────────────────────────────────────

function SkeletonGraph() {
  return (
    <div className="flex h-[300px] items-center justify-center">
      <div className="h-32 w-64 animate-pulse rounded-lg bg-elevated" />
    </div>
  );
}

function SkeletonTimeline() {
  return (
    <div className="space-y-2 p-3">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="h-7 animate-pulse rounded bg-elevated" style={{ width: `${50 + i * 12}%` }} />
      ))}
    </div>
  );
}

function SkeletonEvents() {
  return (
    <div className="space-y-1 p-3">
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="h-5 animate-pulse rounded bg-elevated" />
      ))}
    </div>
  );
}

// ── Failure Cause & StackTrace Component ─────────────────────────────────────

function FailureCauseInspector({ failure }: { failure: NonNullable<import("@/api/client").ApiWorkflowDetailResponse["failure"]> }) {
  const [copied, setCopied] = useState(false);
  const [showStack, setShowStack] = useState(true);

  const handleCopy = () => {
    if (!failure.stack_trace) return;
    navigator.clipboard.writeText(failure.stack_trace);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="overflow-hidden rounded-lg border border-[color-mix(in_oklab,var(--pop-pink)_50%,transparent)] bg-[color-mix(in_oklab,var(--pop-pink)_5%,var(--panel))] p-3.5 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex size-7 items-center justify-center rounded-lg bg-[color-mix(in_oklab,var(--pop-pink)_20%,transparent)] text-destructive">
            <AlertTriangle className="size-4" />
          </div>
          <div>
            <div className="flex items-center gap-2 tnum text-xs font-semibold text-destructive">
              <span>{failure.message || "Activity failure"}</span>
              {failure.application_failure_type && (
                <span className="rounded bg-[color-mix(in_oklab,var(--pop-pink)_20%,transparent)] px-1.5 py-0.5 text-xs">
                  {failure.application_failure_type}
                </span>
              )}
            </div>
            {failure.failing_activity && (
              <div className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                Failing activity: <code className="rounded bg-elevated px-1 py-0.2 text-warning">{failure.failing_activity}</code>
              </div>
            )}
          </div>
        </div>
      </div>

      {failure.cause_message && (
        <div className="rounded-lg border border-border/50 bg-elevated p-2.5 tnum text-xs text-foreground leading-relaxed">
          {failure.cause_message}
        </div>
      )}

      {failure.stack_trace && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between tnum text-xs">
            <button
              onClick={() => setShowStack(!showStack)}
              className="flex items-center gap-1 text-muted-foreground hover:text-foreground"
            >
              {showStack ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
              <span>Python stack trace</span>
            </button>
            <button
              onClick={handleCopy}
              className="flex items-center gap-1 rounded bg-elevated px-2 py-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              {copied ? <Check className="size-3 text-success" /> : <Copy className="size-3" />}
              <span>{copied ? "Copied" : "Copy trace"}</span>
            </button>
          </div>

          {showStack && (
            <pre className="max-h-[260px] overflow-x-auto overflow-y-auto rounded-lg border border-border bg-background/60 p-3 font-mono text-[11px] text-[color-mix(in_oklab,var(--pop-pink)_80%,white)] leading-relaxed">
              <code>{failure.stack_trace}</code>
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

// ── Workflow Judge Evaluator Component ──────────────────────────────────────

function WorkflowEvaluatorCard({ executionId }: { executionId: string }) {
  const { data: judgesData, isLoading: isJudgesLoading } = useJudgesList();
  const evalMutation = useEvaluateWorkflowExecution();
  const [selectedJudgeId, setSelectedJudgeId] = useState<string>("");
  const [result, setResult] = useState<import("@/api/client").ApiEvaluateWorkflowResponse | null>(null);

  const judges = judgesData?.judges ?? [];

  // Default to Workflow Goal Attainment if present
  const activeJudgeId = selectedJudgeId || (judges.find((j) => j.name.includes("Goal"))?.id ?? judges[0]?.id ?? "");

  const handleEvaluate = () => {
    if (!activeJudgeId) return;
    evalMutation.mutate(
      { executionId, judgeId: activeJudgeId },
      {
        onSuccess: (data) => setResult(data as import("@/api/client").ApiEvaluateWorkflowResponse),
      }
    );
  };

  const output = result?.evaluation?.output;
  const evalDict = (result?.evaluation ?? {}) as Record<string, unknown>;
  const activeJudge = judges.find((j) => j.id === activeJudgeId);

  const rawValue = output?.label ?? output?.value ?? output?.score ?? evalDict["answer"] ?? evalDict["label"] ?? evalDict["score"];
  const explanation =
    output?.explanation ??
    output?.reasoning ??
    (typeof evalDict["analysis"] === "string" ? evalDict["analysis"] : undefined) ??
    (typeof evalDict["explanation"] === "string" ? evalDict["explanation"] : undefined);

  // Extract score string or fallback to score match inside explanation
  let highlightScore = rawValue !== undefined && rawValue !== null ? String(rawValue) : "";
  if (!highlightScore || highlightScore === "undefined") {
    const scoreMatch = explanation?.match(/(?:\*\*Score\*\*|Score):\s*([0-9\.]+(?:\s*\([^)]+\))?)/i);
    if (scoreMatch && scoreMatch[1]) {
      highlightScore = scoreMatch[1];
    } else {
      highlightScore = "EVALUATED";
    }
  }


  return (
    <PanelCard
      title="Evaluate trace with judge"
      right={
        <div className="flex items-center gap-1 tnum text-xs text-info">
          <Sparkles className="size-3" />
          <span>LLM-as-a-Judge</span>
        </div>
      }
    >
      <div className="space-y-3 tnum text-xs">
        {/* Judge Picker Dropdown */}
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">Select evaluation judge</label>
          <select
            value={activeJudgeId}
            onChange={(e) => setSelectedJudgeId(e.target.value)}
            disabled={isJudgesLoading || evalMutation.isPending}
            className="w-full rounded-lg border border-border bg-elevated px-2.5 py-1.5 tnum text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-[var(--primary)] disabled:opacity-50"
          >
            {isJudgesLoading ? (
              <option>Loading judges…</option>
            ) : judges.length === 0 ? (
              <option>No registered judges found</option>
            ) : (
              judges.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.name} ({j.output?.type || "JUDGE"})
                </option>
              ))
            )}
          </select>
        </div>

        {/* Run Button */}
        <Can permission="evaluations:run">
          <button
            onClick={handleEvaluate}
            disabled={!activeJudgeId || evalMutation.isPending}
            className="w-full flex items-center justify-center gap-2 rounded-lg bg-primary px-3 py-2 tnum text-xs font-semibold text-primary-foreground shadow-sm hover:opacity-90 active:scale-[0.99] disabled:opacity-50 transition-all"
          >
            {evalMutation.isPending ? (
              <>
                <Loader2 className="size-3.5 animate-spin" />
                <span>Running LLM evaluation…</span>
              </>
            ) : (
              <>
                <Play className="size-3.5 fill-current" />
                <span>Run judge evaluation</span>
              </>
            )}
          </button>
        </Can>

        {/* Error message */}
        {evalMutation.isError && (
          <div className="rounded-lg border border-[color-mix(in_oklab,var(--pop-pink)_40%,transparent)] bg-[color-mix(in_oklab,var(--pop-pink)_10%,transparent)] p-2 text-xs text-destructive">
            ⚠ Evaluation failed: {(evalMutation.error as Error).message}
          </div>
        )}

        {/* Verdict Card Output — Highlighted Score First, Verdict Details Below */}
        {result && (
          <div className="mt-3 overflow-hidden rounded-lg border border-primary/40 bg-elevated/90 p-3.5 space-y-3 shadow-md">
            {/* 1. SCORE HIGHLIGHTED FIRST */}
            <div className="flex items-center justify-between rounded-lg border border-border/50 bg-background/60 p-2.5">
              <div className="flex items-center gap-2">
                <Award className="size-5 text-info" />
                <div>
                  <div className="text-xs font-bold text-muted-foreground">Evaluation score</div>
                  <div className="text-xs font-semibold text-foreground truncate max-w-[170px]" title={activeJudge?.name}>
                    {activeJudge?.name ?? "LLM Judge"}
                  </div>
                </div>
              </div>

              <div
                className={`rounded-lg px-3 py-1 tnum text-xs font-extrabold shadow-sm ${
                  highlightScore.includes("1.0") || highlightScore.includes("ACHIEVED") || highlightScore.includes("CORRECT")
                    ? "bg-[color-mix(in_oklab,var(--pop-lime)_20%,transparent)] text-success border border-success/40"
                    : highlightScore.includes("FAILED") || highlightScore.startsWith("0.") || highlightScore.includes("0.0")
                    ? "bg-[color-mix(in_oklab,var(--pop-pink)_20%,transparent)] text-destructive border border-destructive/40"
                    : "bg-[color-mix(in_oklab,var(--pop-amber)_20%,transparent)] text-warning border border-warning/40"
                }`}
              >
                {highlightScore}
              </div>
            </div>

            {/* 2. JUDGE VERDICT & ANALYSIS BELOW */}
            {explanation && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-muted-foreground font-semibold">
                  <span>Judge verdict & rationale</span>
                  <span>{activeJudge?.model_name || "mistral-large"}</span>
                </div>
                <div className="max-h-[340px] overflow-y-auto rounded-lg border border-border/50 bg-background/40 p-3">
                  <FormattedMarkdownText content={explanation} />
                </div>
              </div>
            )}

          </div>
        )}
      </div>
    </PanelCard>
  );
}


// ── Formatted Markdown Text Component ──────────────────────────────────────

function FormattedMarkdownText({ content }: { content: string }) {
  if (!content) return null;

  const lines = content.split("\n");

  return (
    <div className="space-y-1.5 tnum text-xs leading-relaxed">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={idx} className="h-0.5" />;

        // Header 1/2/3: ###
        if (trimmed.startsWith("### ") || trimmed.startsWith("## ") || trimmed.startsWith("# ")) {
          const text = trimmed.replace(/^#+\s+/, "");
          return (
            <h3 key={idx} className="mt-2.5 font-bold text-xs text-info border-b border-border/40 pb-0.5">
              {formatInlineMarkdown(text)}
            </h3>
          );
        }

        // Header 4: ####
        if (trimmed.startsWith("#### ")) {
          const text = trimmed.replace(/^####\s+/, "");
          return (
            <h4 key={idx} className="mt-2 font-bold text-xs text-foreground">
              {formatInlineMarkdown(text)}
            </h4>
          );
        }

        // List item: - or *
        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          const listText = trimmed.replace(/^[-*]\s+/, "");
          return (
            <div key={idx} className="flex items-start gap-1.5 pl-1.5 text-foreground/90 my-0.5">
              <span className="text-warning select-none">•</span>
              <div>{formatInlineMarkdown(listText)}</div>
            </div>
          );
        }

        // Highlight score lines if present
        if (trimmed.toLowerCase().includes("score:")) {
          return (
            <div key={idx} className="my-2 rounded-lg border border-success/40 bg-[color-mix(in_oklab,var(--pop-lime)_12%,transparent)] p-2 font-bold text-success">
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

// ── Main ─────────────────────────────────────────────────────────────────────



function WorkflowDetail() {
  const { executionId } = Route.useParams();
  const { data: detail, isLoading, isError } = useWorkflowDetail(executionId);
  const [selectedSpanId, setSelectedSpanId] = useState<string | null>(null);

  // Map API nodes → AgentNode type
  const agentNodes: AgentNode[] = (detail?.agent_nodes ?? []).map((n) => ({
    id: n.id,
    label: n.label,
    model: "mistral-large-latest" as const,
    color: (n.color as AgentNode["color"]) ?? "cyan",
    x: n.x,
    y: n.y,
    tokens: 0,
    elapsed_ms: n.elapsed_ms,
    status: (n.status === "error" ? "error" : "done") as AgentNode["status"],
    span_id: n.span_id,
  }));

  const agentEdges: AgentEdge[] = (detail?.agent_edges ?? []).map((e) => ({
    from: e.from,
    to: e.to,
    at_ms: e.at_ms,
    kind: (e.kind as AgentEdge["kind"]) ?? "handoff",
  }));

  const agents = agentNodes.filter((n) => n.id !== "state");
  const total = Math.max(detail?.duration_ms ?? 0, 100);

  // Reconstruct activities list directly from API spans or agentNodes
  const activities = (detail?.spans ?? []).length > 0
    ? detail!.spans.map((sp) => ({
        agent: sp.name,
        name: sp.name.replace(/_/g, " ").replace(/\b\w/g, (l) => l.toUpperCase()),
        start_ms: sp.start_ms,
        duration_ms: Math.max(100, sp.duration_ms),
        status: (sp.status === "ok" ? "ok" : "error") as "ok" | "error",
      }))
    : agents.map((a) => ({
        agent: a.id,
        name: a.label,
        start_ms: Math.max(0, total - a.elapsed_ms - 200),
        duration_ms: Math.max(100, a.elapsed_ms),
        status: (a.status === "error" ? "error" : "ok") as "ok" | "error",
      }));

  // Build grades from node status
  const grades: Record<string, "good" | "average" | "bad"> = {};
  for (const n of agentNodes) {
    grades[n.id] = n.status === "error" ? "bad" : "good";
  }

  const selectedSpan = (detail?.spans ?? []).find((s) => s.span_id === selectedSpanId);

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-4 px-6 py-6">
      {detail?.workflow_name ? (
        <Link
          to="/projects/$projectName"
          params={{ projectName: detail.workflow_name }}
          className="inline-flex items-center gap-1.5 tnum text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" /> {detail.workflow_name} traces
        </Link>
      ) : (
        <Link to="/projects" className="inline-flex items-center gap-1.5 tnum text-xs text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-3.5" /> all projects
        </Link>
      )}

      {isError && (
        <div className="rounded-lg border border-border bg-card p-4 tnum text-xs text-destructive">
          ⚠ Failed to load execution detail — execution may not exist or backend is unreachable.
        </div>
      )}

      {isLoading ? (
        <>
          <PageHeader
            title="Loading…"
            description={`${executionId}`}
          />
          <div className="grid gap-3 xl:grid-cols-[1fr_380px]">
            <div className="space-y-3">
              <PanelCard title="Agent hand-off graph"><SkeletonGraph /></PanelCard>
              <PanelCard title="Agent timeline"><SkeletonTimeline /></PanelCard>
              <PanelCard title="Event history"><SkeletonEvents /></PanelCard>
            </div>
            <div className="space-y-3">
              <PanelCard title="Trace info">
                <div className="h-24 animate-pulse rounded bg-elevated" />
              </PanelCard>
            </div>
          </div>
        </>
      ) : detail ? (
        <>
          <PageHeader
            title={detail.workflow_name}
            description={
              <>
                {detail.execution_id} · started <RelTime iso={detail.started_at} /> · {detail.nb_activities} activities
              </>
            }
            right={
              <div className="flex items-center gap-3">
                <span className="tnum text-xs">{fmtMs(detail.duration_ms)}</span>
                <StatusPill status={detail.status} />
              </div>
            }
          />

          <div className="grid gap-3 xl:grid-cols-[1fr_400px]">
            {/* Left Main Column: Graph, Timeline, Events */}
            <div className="space-y-3">
              {/* Failure Inspector at top of left column if workflow failed */}
              {detail.failure && <FailureCauseInspector failure={detail.failure} />}

              <PanelCard title="Agent hand-off graph">
                {agentNodes.length > 0 ? (
                  <AgentFlowGraph nodes={agentNodes} edges={agentEdges} timeMs={total} grades={grades} />
                ) : (
                  <div className="p-4 tnum text-xs text-muted-foreground">
                    No activity graph available for this execution.
                  </div>
                )}
              </PanelCard>

              <PanelCard title="Activity timeline waterfall">
                {activities.length > 0 ? (
                  <AgentSwimlane agents={agents} activities={activities} total={total} />
                ) : (
                  <div className="p-4 tnum text-xs text-muted-foreground">
                    No activities to display.
                  </div>
                )}
              </PanelCard>

              <PanelCard title="Trace events">
                <div className="max-h-[340px] space-y-1 overflow-y-auto tnum text-xs">
                  {(detail.events ?? []).length === 0 ? (
                    <div className="p-2 text-muted-foreground">No events recorded.</div>
                  ) : (
                    detail.events.map((e) => (
                      <div key={e.event_id} className="grid grid-cols-[64px_1fr] gap-2 rounded px-2 py-1.5 transition-colors hover:bg-accent/30">
                        <span className="text-muted-foreground">{fmtMs(e.ts_ms)}</span>
                        <span
                          style={{
                            color:
                              e.type === "error" || e.type === "workflow_failed"
                                ? popVar.pink
                                : e.type === "retry" || e.type === "activity_scheduled"
                                ? popVar.amber
                                : popVar.cyan,
                          }}
                        >
                          {e.message}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              </PanelCard>
            </div>

            {/* Right Sidebar: Info, Inspector, Result */}
            <div className="space-y-3">
              <PanelCard title="Trace info">
                <div className="space-y-2.5 tnum text-xs">
                  <div className="flex justify-between items-center">
                    <span className="text-muted-foreground">Status</span>
                    <StatusPill status={detail.status} />
                  </div>
                  <div className="flex justify-between items-center">
                    <span className="text-muted-foreground">Total duration</span>
                    <span>{fmtMs(detail.duration_ms)}</span>
                  </div>
                  <div className="flex justify-between items-center">
                    <span className="text-muted-foreground">Activities count</span>
                    <span className="rounded bg-elevated px-2 py-0.5 text-foreground">{detail.nb_activities}</span>
                  </div>
                  <div className="flex justify-between items-center">
                    <span className="text-muted-foreground">Started</span>
                    <span><RelTime iso={detail.started_at} /></span>
                  </div>
                  <div className="pt-1 border-t border-border/40 flex justify-between items-center">
                    <span className="text-muted-foreground">Execution ID</span>
                    <span className="max-w-[200px] truncate rounded bg-elevated px-1.5 py-0.5 text-xs" title={detail.execution_id}>
                      {detail.execution_id}
                    </span>
                  </div>
                </div>
              </PanelCard>

              {/* One-Click Judge Evaluation Card */}
              <WorkflowEvaluatorCard executionId={detail.execution_id} />


              {/* Activity Spans Picker & Inspector */}
              {(detail.spans ?? []).length > 0 && (
                <PanelCard title="Activity spans inspector">
                  <div className="space-y-2 tnum text-xs">
                    <div className="space-y-1">
                      {detail.spans.map((sp) => (
                        <button
                          key={sp.span_id}
                          onClick={() => setSelectedSpanId(selectedSpanId === sp.span_id ? null : sp.span_id)}
                          className={`w-full flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                            selectedSpanId === sp.span_id
                              ? "border-primary bg-accent/40"
                              : "border-border/60 hover:bg-accent/20"
                          }`}
                        >
                          <div className="flex items-center gap-2 truncate">
                            <span className={`size-2 rounded-full ${sp.status === "ok" ? "bg-success" : "bg-destructive"}`} />
                            <span className="truncate">{sp.name}</span>
                          </div>
                          <span className="text-xs text-muted-foreground">{fmtMs(sp.duration_ms)}</span>
                        </button>
                      ))}
                    </div>

                    {selectedSpan && (
                      <div className="mt-2 space-y-2 rounded-lg border border-border/50 bg-elevated p-2.5">
                        <div className="flex justify-between text-xs text-muted-foreground">
                          <span>Span: {selectedSpan.name}</span>
                          <span>Status: {selectedSpan.status}</span>
                        </div>
                        {Object.keys(selectedSpan.attributes).length > 0 && (
                          <JsonInspector data={selectedSpan.attributes as Record<string, unknown>} />
                        )}
                      </div>
                    )}
                  </div>
                </PanelCard>
              )}

              {detail.result != null && (
                <PanelCard title="Workflow output / result">
                  <JsonInspector data={detail.result as Record<string, unknown>} />
                </PanelCard>
              )}
            </div>
          </div>
        </>
      ) : null}
    </div>
  );
}