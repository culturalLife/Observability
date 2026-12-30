/**
 * AgentInstructionEvalCard.tsx
 * ----------------------------
 * Auto-Fix Studio card for a Mistral agent (Route A, recommendation-only).
 *
 * Flow: generate candidates (A surgical, B rewrite) → run the metric matrix or DSPy →
 * inspect the matrix and tested recommendation, then copy the recommended instructions
 * into your agent code or configuration (live API uploads are disabled).
 */

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleSlash,
  Copy,
  Crown,
  Edit3,
  FlaskConical,
  Grid3x3,
  Info,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import {
  evaluateAgentFixStream,
  fetchAgentFix,
  fetchAgentFixes,
  type AgentFixMode,
  type AgentFixStreamEvent,
  type ApiAgentFixCatalog,
  type ApiAgentFixDecision,
  type ApiAgentFixMatrix,
  type ApiAgentFixRecord,
  type ApiAgentFixVariant,
  type ApiJudgeEvaluationVerdict,
  type ApiRemediationCard,
} from "@/api/client";
import { useAgentFixCatalog, useProposeAgentFix } from "@/api/queries";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Can, useCan } from "@/context/auth-context";
import { FixReview } from "@/components/annotations/FixReview";

export interface AgentInstructionEvalCardProps {
  card: ApiRemediationCard;
  evalSummary: ApiJudgeEvaluationVerdict[];
  /** Fix record created elsewhere (token / cluster bridge) to resume from */
  initialFixId?: string | undefined;
  onRecordChange?: ((record: ApiAgentFixRecord) => void) | undefined;
}

const GROUP_LABELS: Record<string, string> = {
  quality: "Quality",
  agentic: "Agentic",
  robustness: "Robustness",
  efficiency: "Efficiency",
  safety: "Safety",
};

const SOURCE_TAG: Record<string, string> = {
  failing: "bg-destructive/15 text-destructive border-destructive/30",
  historical: "bg-info/15 text-info border-info/30",
  synthetic: "bg-muted text-muted-foreground border-border",
};

function scoreClass(score: number | null | undefined): string {
  if (score === null || score === undefined) return "text-muted-foreground";
  if (score >= 0.8) return "bg-success/15 text-success";
  if (score >= 0.5) return "bg-warning/15 text-warning";
  return "bg-destructive/15 text-destructive";
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function fmt(score: number | null | undefined): string {
  return score === null || score === undefined ? "—" : score.toFixed(2);
}

/** "i" icon beside the metric groups; hovering shows every group's metrics, weights and gates */
function MetricGroupsInfo({
  catalog,
  selected,
}: {
  catalog: ApiAgentFixCatalog | undefined;
  selected: string[];
}) {
  const groups = catalog?.groups ?? Object.keys(GROUP_LABELS);
  const coreGates = (catalog?.gates ?? []).filter((g) => g.group === "core");
  return (
    <TooltipProvider delayDuration={0}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label="What each metric group measures"
            className="inline-flex cursor-help items-center text-muted-foreground hover:text-foreground"
          >
            <Info className="size-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent
          side="bottom"
          align="start"
          className="max-h-[70vh] w-[420px] max-w-[90vw] overflow-y-auto border border-border bg-popover/80 p-3 text-popover-foreground shadow-lg backdrop-blur-md"
        >
          {!catalog ? (
            <p className="text-muted-foreground">Loading metrics…</p>
          ) : (
            <div className="space-y-3">
              {coreGates.length > 0 && (
                <div>
                  <p className="font-semibold">Always checked (gates)</p>
                  <ul className="mt-1 space-y-0.5">
                    {coreGates.map((g) => (
                      <li key={g.key}>
                        <span className="font-medium">{g.label}</span>
                        <span className="text-muted-foreground"> — {g.description}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {groups.map((group) => {
                const metrics = catalog.metrics.filter((m) => m.group === group);
                const gates = catalog.gates.filter((g) => g.group === group);
                return (
                  <div key={group}>
                    <p className="font-semibold">
                      {GROUP_LABELS[group] ?? group}
                      <span className="ml-1.5 font-normal text-muted-foreground">
                        {selected.includes(group) ? "on" : "off"}
                      </span>
                    </p>
                    <ul className="mt-1 space-y-0.5">
                      {metrics.map((m) => (
                        <li key={m.key}>
                          <span className="font-medium">{m.label}</span>
                          <span className="text-muted-foreground">
                            {` (${m.source === "llm" ? "LLM" : "code"}, weight ${Math.round(m.weight * 100)}%) — ${m.description}`}
                          </span>
                        </li>
                      ))}
                      {gates.map((g) => (
                        <li key={g.key}>
                          <span className="font-medium">{g.label}</span>
                          <span className="text-muted-foreground"> (gate) — {g.description}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          )}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

function DiffView({ diff }: { diff: string }) {
  if (!diff.trim()) return <p className="text-muted-foreground italic">No changes.</p>;
  return (
    <pre className="max-h-72 overflow-auto rounded-lg border border-border bg-background p-3 text-[11px] font-mono leading-relaxed">
      {diff.split("\n").map((line, i) => {
        const cls = line.startsWith("+") && !line.startsWith("+++")
          ? "text-success bg-success/10"
          : line.startsWith("-") && !line.startsWith("---")
          ? "text-destructive bg-destructive/10"
          : line.startsWith("@@")
          ? "text-info"
          : "text-muted-foreground";
        return (
          <div key={i} className={`whitespace-pre-wrap ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

function GateIcon({ passed }: { passed: boolean | null | undefined }) {
  if (passed === true) return <CheckCircle2 className="size-3.5 text-success" />;
  if (passed === false) return <XCircle className="size-3.5 text-destructive" />;
  return <CircleSlash className="size-3.5 text-muted-foreground" />;
}

function DecisionBanner({
  decision,
  record,
  matrix,
  variants,
}: {
  decision: ApiAgentFixDecision;
  record: ApiAgentFixRecord | null;
  matrix: ApiAgentFixMatrix;
  variants: ApiAgentFixVariant[];
}) {
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const labelOf = (id: string) => matrix.variants.find((v) => v.id === id)?.label ?? id;
  const applied = record?.status === "applied" ? record.applied : null;

  const copyInstructions = async (variantId: string) => {
    const target =
      (record?.recommendation?.variant_id === variantId ? record.recommendation.instructions : null) ??
      variants.find((v) => v.id === variantId)?.instructions ??
      "";
    if (!target) return;
    try {
      await navigator.clipboard.writeText(target);
      setCopiedId(variantId);
      setTimeout(() => setCopiedId((prev) => (prev === variantId ? null : prev)), 2000);
    } catch {
      /* clipboard permission blocked */
    }
  };

  if (applied) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-success/40 bg-success/10 p-3.5 text-success">
        <ShieldCheck className="mt-0.5 size-4 shrink-0" />
        <div>
          <div className="font-bold">
            Legacy apply recorded for {labelOf(applied.variant_id)} (v{applied.applied_version ?? "?"})
          </div>
          <div className="text-success/90">Live API instruction updates are disabled for new runs; apply instructions in your codebase or prompt config.</div>
        </div>
      </div>
    );
  }

  if (record?.status === "rolled_back") {
    return (
      <div className="flex items-center gap-2 rounded-lg border border-border bg-muted/40 p-3.5 text-muted-foreground">
        <RotateCcw className="size-4" />
        Historical record was rolled back to v{record.rolled_back?.to_version ?? "?"}.
      </div>
    );
  }

  if (decision.decision === "KEEP_ORIGINAL") {
    return (
      <div className="rounded-lg border border-border bg-muted/40 p-3.5">
        <div className="font-bold text-foreground">Original kept: no candidate is better on this evidence</div>
        <ul className="mt-1 list-disc pl-5 text-muted-foreground">
          {decision.reasons.map((r, i) => <li key={i}>{r}</li>)}
        </ul>
      </div>
    );
  }

  const eligible = matrix.ranking.filter((id) => id !== "original");
  const isStrongRec = decision.decision === "RECOMMENDED" || decision.decision === "AUTO_APPLY";
  const bannerClasses = isStrongRec
    ? "border-success/40 bg-success/10 text-success"
    : "border-warning/40 bg-warning/10 text-warning";
  const recommendedVariant =
    variants.find((v) => v.id === decision.winner) ??
    (eligible[0] ? variants.find((v) => v.id === eligible[0]) : undefined);

  return (
    <div className={`space-y-2.5 rounded-lg border p-3.5 ${bannerClasses}`}>
      <div className="flex items-center gap-2 font-bold">
        {isStrongRec ? <ShieldCheck className="size-4" /> : <AlertTriangle className="size-4" />}
        {isStrongRec ? "Recommended" : "Needs review"}: {labelOf(decision.winner)} wins (
        {fmt(decision.winner_score)} vs original {fmt(decision.baseline_score)},{" "}
        {(decision.improvement * 100).toFixed(0)}%)
      </div>
      <ul className="list-disc pl-5 opacity-90">
        {decision.reasons.map((r, i) => <li key={i}>{r}</li>)}
      </ul>
      {recommendedVariant && (
        <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded border border-border bg-background p-2.5 font-mono text-[11px] text-foreground">
          {recommendedVariant.instructions}
        </pre>
      )}
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {eligible.map((id) => (
          <button
            key={id}
            type="button"
            onClick={() => copyInstructions(id)}
            className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 font-bold ${
              id === decision.winner ? "bg-primary text-primary-foreground" : "border border-border bg-secondary text-foreground"
            }`}
          >
            {copiedId === id ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
            {copiedId === id ? `Copied ${labelOf(id)}` : `Copy ${labelOf(id)} instructions`}
          </button>
        ))}
        <span className="text-[11px] text-muted-foreground">
          Recommendation only — update the instructions in your agent definition or config.
        </span>
      </div>
    </div>
  );
}

export function AgentInstructionEvalCard({ card, evalSummary, initialFixId, onRecordChange }: AgentInstructionEvalCardProps) {
  const canRunFix = useCan("autofix:run");
  const agentId = card.target_agent_id || "";
  const { data: catalog } = useAgentFixCatalog();
  const proposeMutation = useProposeAgentFix();

  const [record, setRecord] = useState<ApiAgentFixRecord | null>(null);
  const [mode, setMode] = useState<AgentFixMode>("matrix");
  const [groups, setGroups] = useState<string[]>(["quality"]);
  const [activeVariant, setActiveVariant] = useState<string>("A");
  const [editing, setEditing] = useState(false);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [running, setRunning] = useState(false);
  const [log, setLog] = useState<string[]>([]);
  const [showLog, setShowLog] = useState(false);
  const [progress, setProgress] = useState<{ completed: number; total: number } | null>(null);
  const [liveMatrix, setLiveMatrix] = useState<ApiAgentFixMatrix | null>(null);
  const [liveDecision, setLiveDecision] = useState<ApiAgentFixDecision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedCell, setSelectedCell] = useState<{ variantId: string; metric: string } | null>(null);

  useEffect(() => {
    if (catalog?.default_groups?.length) setGroups(catalog.default_groups);
  }, [catalog]);

  // Resume a saved fix: the one a bridge created, else the latest for this agent and trace.
  // This keeps Apply / Rollback available after a page reload.
  const resumeTriedRef = useRef(false);
  useEffect(() => {
    if (record || resumeTriedRef.current) return;
    resumeTriedRef.current = true;
    if (initialFixId) {
      fetchAgentFix(initialFixId).then(setRecord).catch((e: unknown) => setError(errMsg(e)));
    } else if (agentId && card.trace_id) {
      fetchAgentFixes({ agent_id: agentId, trace_id: card.trace_id, limit: 1 })
        .then((recs) => {
          const latest = recs[0];
          if (latest) setRecord(latest);
        })
        .catch(() => {
          /* nothing saved yet: the card starts at "Generate candidates" */
        });
    }
  }, [initialFixId, record, agentId, card.trace_id]);

  // Report record changes to the page (stage bar) without re-firing when the callback identity changes
  const onRecordChangeRef = useRef(onRecordChange);
  onRecordChangeRef.current = onRecordChange;
  useEffect(() => {
    if (record) onRecordChangeRef.current?.(record);
  }, [record]);

  const evaluation = record?.evaluation ?? null;
  const matrix = liveMatrix ?? evaluation?.matrix ?? null;
  const decision = liveDecision ?? evaluation?.decision ?? null;
  const variants: ApiAgentFixVariant[] = evaluation?.variants ?? record?.variants ?? [];
  const current = variants.find((v) => v.id === activeVariant) ?? variants[0];
  const busy = running;

  const pushLog = (line: string) => setLog((prev) => [...prev.slice(-300), line]);

  const handlePropose = () => {
    setError(null);
    proposeMutation.mutate(
      {
        trace_id: card.trace_id,
        agent_id: agentId,
        failing_component: card.failing_component,
        anomaly_category: card.anomaly_category,
        eval_summary: evalSummary,
        prerequisites: {
          failing_span_id: card.failing_span_id,
          diagnosis: card.diagnosis?.root_cause || card.diagnosis?.summary || "",
        },
      },
      {
        onSuccess: (rec) => {
          setRecord(rec);
          setActiveVariant(rec.variants.find((v) => v.id !== "original")?.id ?? "original");
        },
        onError: (e: unknown) => setError(errMsg(e)),
      }
    );
  };

  const handleEvent = (ev: AgentFixStreamEvent) => {
    switch (ev.type) {
      case "step":
        pushLog(`▸ ${ev.detail}`);
        break;
      case "cases":
        pushLog(`  ${ev.cases.length} test cases: ${ev.cases.map((c) => `${c.case_id}${c.runs > 1 ? `×${c.runs}` : ""}`).join(", ")}`);
        break;
      case "variants":
        pushLog(`  Variants: ${ev.variants.map((v) => v.label + (v.edited ? " (edited)" : "")).join(", ")}`);
        break;
      case "run":
        setProgress({ completed: ev.completed, total: ev.total });
        if (ev.run.error) pushLog(`  ✗ ${ev.run.variant_id}/${ev.run.case_id}#${ev.run.run_index}: ${ev.run.error}`);
        break;
      case "dspy_progress":
        pushLog(`  DSPy: ${ev.metric_calls} agent runs, best ${ev.best_score.toFixed(2)}`);
        break;
      case "matrix":
        setLiveMatrix(ev.matrix);
        break;
      case "decision":
        setLiveDecision(ev.decision);
        pushLog(`▸ Decision: ${ev.decision.decision} (${ev.decision.winner})`);
        break;
      case "recommended":
        pushLog(`▸ Recommended: ${ev.recommendation.label} (${ev.recommendation.decision})`);
        break;
      case "applied":
        pushLog(`▸ Uploaded as v${ev.applied?.applied_version ?? "?"}`);
        break;
      case "error":
        pushLog(`✗ ${ev.error}`);
        break;
      default:
        break;
    }
  };

  const handleRun = async () => {
    if (!record) return;
    setRunning(true);
    setError(null);
    setLiveMatrix(null);
    setLiveDecision(null);
    setProgress(null);
    setSelectedCell(null);
    setLog([`▸ Starting ${mode === "dspy" ? "DSPy optimization + matrix" : "metric matrix"} (${groups.join(", ")})`]);
    try {
      const overrides = Object.fromEntries(
        Object.entries(edits).filter(([id, text]) => {
          const v = record.variants.find((x) => x.id === id);
          return v && text.trim() && text.trim() !== v.instructions.trim();
        })
      );
      const rec = await evaluateAgentFixStream(
        record.id,
        { mode, metric_groups: groups, ...(Object.keys(overrides).length ? { variant_overrides: overrides } : {}) },
        handleEvent
      );
      setRecord(rec);
      setEdits({});
      setEditing(false);
      setLiveMatrix(null);
      setLiveDecision(null);
    } catch (e: unknown) {
      setError(errMsg(e));
    } finally {
      setRunning(false);
    }
  };

  const toggleGroup = (g: string) => {
    if (g === "quality") return;
    setGroups((prev) => (prev.includes(g) ? prev.filter((x) => x !== g) : [...prev, g]));
  };

  const editedText = current ? edits[current.id] ?? current.instructions : "";
  const isEdited = Boolean(current && edits[current.id] !== undefined && edits[current.id]!.trim() !== current.instructions.trim());
  const drillRuns = selectedCell && evaluation
    ? evaluation.runs.filter((r) => r.variant_id === selectedCell.variantId)
    : [];
  const caseById = Object.fromEntries((evaluation?.cases ?? []).map((c) => [c.case_id, c]));
  const winnerId = decision && decision.decision !== "KEEP_ORIGINAL" ? decision.winner : null;

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card text-xs shadow-sm">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card/60 p-4">
        <div className="flex items-center gap-3">
          <div className="flex size-8 items-center justify-center rounded-lg border border-primary/20 bg-primary/10 text-primary">
            <Bot className="size-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold text-foreground">{record?.agent_name || card.target_agent_name || card.failing_component}</span>
              <code className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">{agentId}</code>
            </div>
            <div className="mt-0.5 flex items-center gap-2 text-muted-foreground">
              {record?.agent_model && <span>Model <strong className="font-mono text-foreground">{record.agent_model}</strong></span>}
              {record?.base_version != null && <span>• Live v{record.base_version}</span>}
              {evaluation?.inciting_judge && <span>• Flagged by {evaluation.inciting_judge}</span>}
            </div>
          </div>
        </div>
        {record && (
          <span className="rounded-full border border-border bg-background px-2.5 py-1 font-semibold capitalize text-muted-foreground">
            {record.status.replace("_", " ")}
          </span>
        )}
      </div>

      <div className="space-y-4 p-4">
        {/* Diagnosis */}
        <div className="space-y-1 rounded-lg border border-border bg-background p-3">
          <div className="flex items-center gap-1.5 font-semibold text-destructive">
            <AlertTriangle className="size-3.5" />
            {card.anomaly_category}
          </div>
          <p className="leading-relaxed text-muted-foreground">
            {record?.root_cause || card.diagnosis?.root_cause || "Instruction defect detected during evaluation."}
          </p>
        </div>

        {error && (
          <div className="flex items-center justify-between rounded-lg border border-destructive/30 bg-destructive/15 p-3 text-destructive">
            <span className="font-semibold">{error}</span>
            <button type="button" onClick={() => setError(null)} className="cursor-pointer hover:underline">Dismiss</button>
          </div>
        )}

        {!record ? (
          <Can permission="autofix:run">
            <button
              type="button"
              onClick={handlePropose}
              disabled={proposeMutation.isPending || !agentId}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-primary px-4 py-2 font-bold text-primary-foreground shadow disabled:opacity-50"
            >
              {proposeMutation.isPending ? <RefreshCw className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
              Generate candidate instructions
            </button>
          </Can>
        ) : (
          <>
            {/* Variants */}
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {variants.map((v) => (
                  <button
                    key={v.id}
                    type="button"
                    onClick={() => { setActiveVariant(v.id); setEditing(false); }}
                    className={`cursor-pointer rounded px-2.5 py-1 font-semibold ${
                      current?.id === v.id ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {v.label}
                    {winnerId === v.id && <Crown className="ml-1 inline size-3" />}
                    {(v.edited || edits[v.id] !== undefined) && <Edit3 className="ml-1 inline size-3" />}
                  </button>
                ))}
              </div>
              {current && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-muted-foreground">
                    <span>
                      <strong className="text-foreground">{current.strategy}</strong>
                      {current.rationale && <> — {current.rationale}</>}
                    </span>
                    {current.id !== "original" && current.id !== "D" && (
                      <button
                        type="button"
                        onClick={() => setEditing((e) => !e)}
                        className="inline-flex cursor-pointer items-center gap-1 rounded border border-border px-2 py-0.5 hover:text-foreground"
                      >
                        <Edit3 className="size-3" /> {editing ? "Show diff" : "Edit"}
                      </button>
                    )}
                  </div>
                  {current.checks.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {current.checks.map((c) => (
                        <span
                          key={c.name}
                          title={c.detail}
                          className={`rounded border px-1.5 py-0.5 ${c.status === "pass" ? "border-success/30 text-success" : "border-warning/40 text-warning"}`}
                        >
                          {c.name.replace(/_/g, " ")}: {c.detail}
                        </span>
                      ))}
                    </div>
                  )}
                  {editing ? (
                    <div className="space-y-1">
                      <textarea
                        value={editedText}
                        onChange={(e) => setEdits((prev) => ({ ...prev, [current.id]: e.target.value }))}
                        rows={10}
                        className="w-full rounded-lg border border-border bg-background p-3 font-mono text-[11px] leading-relaxed text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      />
                      {isEdited && <span className="font-semibold text-warning">Edited: this text is re-scored on the next run before it can be recommended.</span>}
                    </div>
                  ) : current.id === "original" ? (
                    <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-background p-3 font-mono text-[11px] text-muted-foreground">
                      {current.instructions || "(empty)"}
                    </pre>
                  ) : (
                    <DiffView diff={current.diff} />
                  )}
                </div>
              )}
            </div>

            {/* Run controls */}
            {record.status !== "applied" && (
              <div className="space-y-3 rounded-lg border border-border bg-background p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-foreground">Test with</span>
                  {(["matrix", "dspy"] as const).map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setMode(m)}
                      disabled={running}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded px-2.5 py-1 font-semibold ${
                        mode === m ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      {m === "matrix" ? <Grid3x3 className="size-3" /> : <FlaskConical className="size-3" />}
                      {m === "matrix" ? "Metric matrix" : "DSPy optimization"}
                    </button>
                  ))}
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <span className="inline-flex items-center gap-1 font-semibold text-foreground">
                    Metrics
                    <MetricGroupsInfo catalog={catalog} selected={groups} />
                  </span>
                  {(catalog?.groups ?? Object.keys(GROUP_LABELS)).map((g) => (
                    <label
                      key={g}
                      className={`inline-flex items-center gap-1 ${g === "quality" ? "text-foreground" : "cursor-pointer text-muted-foreground"}`}
                    >
                      <input
                        type="checkbox"
                        checked={groups.includes(g)}
                        disabled={g === "quality" || running}
                        onChange={() => toggleGroup(g)}
                      />
                      {GROUP_LABELS[g] ?? g}
                    </label>
                  ))}
                </div>
                <p className="text-muted-foreground">
                  {mode === "dspy"
                    ? "DSPy (GEPA) searches for better instructions by running the real agent, then its best result joins the matrix as variant D. Takes several minutes."
                    : "Runs every variant on the failing input (3×), past successful inputs and synthetic variations, then scores each run."}{" "}
                  The winner is recommended with full evidence only if it beats the original by {Math.round((catalog?.auto_apply_margin ?? 0.1) * 100)}% and passes every gate (live API edits are disabled).
                </p>
                <Can permission="autofix:run">
                  <button
                    type="button"
                    onClick={handleRun}
                    disabled={running}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-primary px-4 py-2 font-bold text-primary-foreground shadow disabled:opacity-50"
                  >
                    {running ? <RefreshCw className="size-3.5 animate-spin" /> : <FlaskConical className="size-3.5" />}
                    {running ? "Evaluating…" : evaluation ? "Re-run evaluation" : "Run evaluation"}
                  </button>
                </Can>
                {running && progress && (
                  <div className="space-y-1">
                    <div className="h-1.5 overflow-hidden rounded bg-muted">
                      <div className="h-full bg-primary transition-all" style={{ width: `${(progress.completed / Math.max(1, progress.total)) * 100}%` }} />
                    </div>
                    <span className="text-muted-foreground">{progress.completed}/{progress.total} runs scored</span>
                  </div>
                )}
              </div>
            )}

            {/* Matrix */}
            {matrix && (
              <div className="space-y-2">
                <div className="flex items-center gap-1.5 font-semibold text-foreground">
                  <Grid3x3 className="size-3.5 text-primary" /> Metric matrix
                  {evaluation && <span className="font-normal text-muted-foreground">· {evaluation.cases.length} cases · {(evaluation.duration_ms / 1000).toFixed(0)}s · click a score for runs</span>}
                </div>
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full border-collapse text-[11px]">
                    <thead>
                      <tr className="bg-muted/40">
                        <th className="p-2 text-left font-semibold text-muted-foreground">Metric</th>
                        {matrix.variants.map((v) => (
                          <th key={v.id} className="p-2 text-center font-semibold text-foreground">
                            {v.label}
                            {winnerId === v.id && <Crown className="ml-1 inline size-3 text-warning" />}
                            {!v.eligible && <div className="font-normal text-destructive">ineligible</div>}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {matrix.gates.map((g) => (
                        <tr key={g.key} className="border-t border-border">
                          <td className="p-2 text-muted-foreground" title={g.description}>
                            <span className="mr-1 rounded bg-secondary px-1 text-[10px] uppercase">gate</span>{g.label}
                          </td>
                          {matrix.variants.map((v) => {
                            const res = v.gates[g.key];
                            return (
                              <td key={v.id} className="p-2 text-center" title={res?.detail}>
                                <span className="inline-flex justify-center"><GateIcon passed={res?.passed} /></span>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                      {matrix.metrics.map((m) => (
                        <tr key={m.key} className="border-t border-border">
                          <td className="p-2 text-foreground" title={m.description}>
                            {m.label}
                            <span className="ml-1 text-muted-foreground">({GROUP_LABELS[m.group] ?? m.group}, {Math.round(m.weight * 100)}%)</span>
                          </td>
                          {matrix.variants.map((v) => {
                            const s = v.scores[m.key];
                            const selected = selectedCell?.variantId === v.id && selectedCell.metric === m.key;
                            return (
                              <td key={v.id} className="p-1 text-center">
                                <button
                                  type="button"
                                  disabled={!evaluation}
                                  onClick={() => setSelectedCell(selected ? null : { variantId: v.id, metric: m.key })}
                                  className={`w-full cursor-pointer rounded px-1.5 py-1 font-mono font-semibold ${scoreClass(s)} ${selected ? "ring-1 ring-primary" : ""}`}
                                >
                                  {fmt(s)}
                                </button>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                      <tr className="border-t-2 border-border bg-muted/30 font-bold">
                        <td className="p-2 text-foreground">Weighted score</td>
                        {matrix.variants.map((v) => (
                          <td key={v.id} className={`p-2 text-center font-mono ${scoreClass(v.weighted_score)}`}>{fmt(v.weighted_score)}</td>
                        ))}
                      </tr>
                      <tr className="border-t border-border">
                        <td className="p-2 text-muted-foreground">Metrics won</td>
                        {matrix.variants.map((v) => (
                          <td key={v.id} className="p-2 text-center font-mono text-foreground">{v.metrics_won}/{matrix.metrics.length}</td>
                        ))}
                      </tr>
                      <tr className="border-t border-border">
                        <td className="p-2 text-muted-foreground">Avg tokens · latency</td>
                        {matrix.variants.map((v) => (
                          <td key={v.id} className="p-2 text-center font-mono text-muted-foreground">
                            {Math.round(v.avg_tokens)} · {(v.avg_latency_ms / 1000).toFixed(1)}s
                            {v.error_count > 0 && <div className="text-destructive">{v.error_count} failed runs</div>}
                          </td>
                        ))}
                      </tr>
                    </tbody>
                  </table>
                </div>
                {matrix.not_applicable && matrix.not_applicable.length > 0 && (
                  <p className="text-muted-foreground">Not applicable to this agent: {matrix.not_applicable.join(", ")}.</p>
                )}
              </div>
            )}

            {/* Drill-down */}
            {selectedCell && drillRuns.length > 0 && (
              <div className="space-y-2 rounded-lg border border-border bg-background p-3">
                <div className="font-semibold text-foreground">
                  {matrix?.variants.find((v) => v.id === selectedCell.variantId)?.label} · {matrix?.metrics.find((m) => m.key === selectedCell.metric)?.label}
                </div>
                <div className="max-h-80 space-y-2 overflow-y-auto">
                  {drillRuns.map((r) => {
                    const c = caseById[r.case_id];
                    const item = r.scores[selectedCell.metric];
                    return (
                      <div key={`${r.case_id}-${r.run_index}`} className="space-y-1 rounded border border-border p-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${SOURCE_TAG[c?.source ?? "synthetic"]}`}>{c?.source}</span>
                          <span className="font-mono text-muted-foreground">{r.case_id}#{r.run_index + 1}</span>
                          {item && <span className={`rounded px-1.5 font-mono ${scoreClass(item.score)}`}>{fmt(item.score)}</span>}
                          {r.defect_resolved !== null && (
                            <span className={r.defect_resolved ? "text-success" : "text-destructive"}>
                              defect {r.defect_resolved ? "resolved" : "still present"}
                            </span>
                          )}
                          {r.stopped_at_tool_call && <span className="text-muted-foreground">stopped at tool call</span>}
                        </div>
                        {c && <div className="text-muted-foreground"><strong>Input:</strong> {c.message.slice(0, 300)}</div>}
                        <div className="text-foreground"><strong>Output:</strong> {r.error ? <span className="text-destructive">{r.error}</span> : (r.text || "(no text)").slice(0, 500)}</div>
                        {r.tool_calls.length > 0 && (
                          <div className="font-mono text-muted-foreground">
                            Tools: {r.tool_calls.map((t) => t.name + (t.error ? ` ✗ ${t.error}` : "")).join(" → ")}
                          </div>
                        )}
                        {item?.analysis && <div className="italic text-muted-foreground">{item.analysis}</div>}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Decision */}
            {decision && matrix && (
              <DecisionBanner
                decision={decision}
                record={running ? null : record}
                matrix={matrix}
                variants={variants}
              />
            )}

            {evaluation?.dspy?.rationale && <p className="text-muted-foreground">DSPy: {evaluation.dspy.rationale}</p>}

            {/* Log */}
            {log.length > 0 && (
              <div className="overflow-hidden rounded-lg border border-border">
                <button
                  type="button"
                  onClick={() => setShowLog((s) => !s)}
                  className="flex w-full cursor-pointer items-center justify-between bg-muted/30 px-3 py-2 text-muted-foreground hover:bg-muted/50"
                >
                  <span className="flex items-center gap-1.5 font-semibold text-foreground">
                    <Terminal className="size-3.5 text-primary" /> Evaluation log
                  </span>
                  {showLog || running ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                </button>
                {(showLog || running) && (
                  <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap bg-background p-3 font-mono text-[11px] leading-relaxed text-muted-foreground">
                    {log.join("\n")}
                  </pre>
                )}
              </div>
            )}
          </>
        )}

        {/* Reviewer's rating and note: the candidate writers read the note on the next proposal */}
        <FixReview
          traceId={card.trace_id}
          component={card.failing_component}
          category={card.anomaly_category}
          context={{
            diagnosis: record?.root_cause || card.diagnosis?.root_cause || card.diagnosis?.summary || undefined,
            target: agentId ? `agent:${agentId}` : undefined,
          }}
          hasProposal={Boolean(record)}
          onRepropose={record && record.status !== "applied" && !busy && canRunFix ? handlePropose : undefined}
          reproposing={proposeMutation.isPending}
        />
      </div>
    </div>
  );
}
