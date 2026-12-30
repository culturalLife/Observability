import { createFileRoute, Link } from "@tanstack/react-router";

// A Mistral /v2/agents deployment id (hyphenated UUID).
const isCloudAgentId = (value: unknown): boolean =>
  typeof value === "string" &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value.trim());
import React, { useState, useEffect, useMemo, useRef } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Copy,
  Cpu,
  ExternalLink,
  Eye,
  FileCode,
  Filter,
  Gavel,
  GitBranch,
  GitPullRequest,
  Layers,
  Maximize2,
  Minimize2,
  Play,
  RefreshCw,
  ShieldCheck,
  Sliders,
  Sparkles,
  Terminal,
  TestTube,
  Wrench,
  X,
  XCircle,
  ShieldAlert,
  Zap,
  History,
  CheckSquare,
  Square,
  Settings2,
  FileText,
} from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import { PanelCard, btnGhost, btnPrimary, inputCls } from "@/components/shared/primitives";
import { cn } from "@/lib/utils";
import { detectorBadgeStyle } from "@/lib/detector-colors";
import {
  useBatchEvaluation,
  useAgentsList,
  useGitOpsStatus,
  useGitOpsAgentStatus,
  useProposeGitOpsFix,
  useVerifyGitOpsFix,
  useApplyGitOpsFix,
  useGenerateGitOpsPr,
  useBulkApplyGitOpsFix,
  useFixHistory,
  useDismissFix,
  FIX_HISTORY_KEY,
  useJudgesList,
  useDetectorsList,
} from "@/api/queries";
import { useQueryClient } from "@tanstack/react-query";
import {
  api,
  verifyGitOpsFixStream,
  type ApiBatchEvaluationResponse,
  type ApiRemediationCard,
  type ApiBatchTraceReport,
  type ApiAgentConfig,
  type ApiAgentFixRecord,
  type ApiProposeFixResponse,
  type ApiVerifyFixResponse,
  type ApiVerifyFixRequest,
  type FixTarget,
  type ApiVerificationGate,
  type ApiReplaySummary,
  type ApiApplyFixResponse,
  type ApiBulkApplyFixResponse,
  type ApiBatchErrorSpec,
  type VibeStreamEvent,
  type FixSource,
  type ApiJudge,
  type ApiTokenDetector,
} from "@/api/client";
import { ExtraTargets } from "@/components/autofix/ExtraTargets";
import { Can, useCan } from "@/context/auth-context";
import { FixStatusPill } from "@/components/autofix/FixStatusPill";
import { PrCiStatus } from "@/components/autofix/PrCiStatus";
import { latestFixFor } from "@/lib/fix-history";
import { VerificationPanel } from "@/components/autofix/VerificationPanel";
import { MasterCardFileGroup } from "@/components/autofix/MasterCardFileGroup";
import { AgentInstructionEvalCard } from "@/components/autofix/AgentInstructionEvalCard";
import { ReadOnlyNote } from "@/components/auth/ReadOnlyNote";
import { FixReview } from "@/components/annotations/FixReview";
import { VerdictReview } from "@/components/annotations/VerdictReview";
import { isAnnotatableVerdict } from "@/lib/annotations";

const ExpandableText = ({ text }: { text: string }) => {
  const [expanded, setExpanded] = useState(false);
  const isTruncated = text.length > 150;

  if (!isTruncated) {
    return <p className="text-xs font-sans text-muted-foreground leading-relaxed">{text}</p>;
  }

  return (
    <div className="space-y-1">
      <p className={`text-xs font-sans text-muted-foreground leading-relaxed ${!expanded ? "line-clamp-2" : ""}`}>
        {text}
      </p>
      <button 
        onClick={() => setExpanded(!expanded)}
        className="text-xs font-bold text-accent-foreground hover:text-[var(--primary-hover)] flex items-center gap-1"
      >
        {expanded ? "Shrink" : "Expand"} 
        {expanded ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />}
      </button>
    </div>
  );
};

export const Route = createFileRoute("/evaluations")({
  validateSearch: (search: Record<string, unknown>) => ({
    trace_id: typeof search["trace_id"] === "string" ? (search["trace_id"] as string) : undefined,
    source: typeof search["source"] === "string" ? (search["source"] as string) : undefined,
  }),
  head: () => ({
    meta: [
      { title: "Auto-Fix Studio — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Autonomous self-healing engine: 8 Workspace Judges (mistral-medium) + surgical Python code and agent auto-patching.",
      },
      {
        property: "og:title",
        content: "Auto-Fix Studio — Mistral Observability Workflow Reliability",
      },
    ],
  }),
  component: AutoFixPage,
});

/** Formats technical error codes into plain English human-readable categories. */
function humanizeCategory(cat: string): { label: string; tagClass: string } {
  switch (cat) {
    case "NEGATIVE_CONSTRAINT_VIOLATION":
      return { label: "Rule violation: constraint broken", tagClass: "bg-destructive/10 text-destructive border-destructive/30" };
    case "TOOL_INVALID_ARGUMENTS":
    case "TOOL_SELECTION_DEFECT":
      return { label: "Tool call defect: bad arguments", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "AGENT_STATE_OR_HANDOFF_DEFECT":
      return { label: "Handoff error: missing context", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "SCHEMA_OR_GROUNDING_DEFECT":
      return { label: "Schema defect: unverified field", tagClass: "bg-primary/10 text-primary border-primary/30" };
    case "GOAL_FAILED":
      return { label: "Goal unmet: workflow incomplete", tagClass: "bg-destructive/10 text-destructive border-destructive/30" };
    case "SPAN_EXCEPTION_ERROR":
      return { label: "Runtime exception: unhandled crash", tagClass: "bg-destructive/10 text-destructive border-destructive/30" };
    case "REDUNDANT_CALLS":
      return { label: "Token waste: redundant duplicate calls", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "RUNAWAY_RETRIES":
      return { label: "Token waste: runaway retries", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "EXPENSIVE_PROMPT":
      return { label: "Token waste: context bloat", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "OVER_PROVISIONED_MODEL":
      return { label: "Token waste: over-provisioned model", tagClass: "bg-info/10 text-info border-info/30" };
    case "FAILED_EXECUTIONS":
      return { label: "Token waste: failed execution overhead", tagClass: "bg-destructive/10 text-destructive border-destructive/30" };
    case "TOOL_REDUNDANCY":
      return { label: "Token waste: redundant tool calls", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "LOOP_AMPLIFICATION":
      return { label: "Token waste: loop amplification", tagClass: "bg-destructive/10 text-destructive border-destructive/30" };
    case "CONTEXT_BLOAT":
      return { label: "Token waste: context bloat", tagClass: "bg-warning/10 text-warning border-warning/30" };
    case "SCHEMA_BLOAT":
      return { label: "Token waste: schema bloat", tagClass: "bg-primary/10 text-primary border-primary/30" };
    default:
      return { label: cat.replace(/_/g, " "), tagClass: "bg-muted/10 text-foreground border-border/30" };
  }
}

/** Safely extracts plain human-readable text from string, object, or nullish values to prevent React child render crashes. */
function toDisplayText(val: any, fallback = ""): string {
  if (val === null || val === undefined) return fallback;
  if (typeof val === "string") return val;
  if (typeof val === "object") {
    return (
      val.root_cause ||
      val.summary ||
      val.actionable_suggestion ||
      val.verbal_diagnosis ||
      val.verbal_fix ||
      val.description ||
      val.title ||
      fallback
    );
  }
  return String(val);
}

function AutoFixPage() {
  const canScan = useCan("evaluations:run");
  const canRunFix = useCan("autofix:run");
  // ── URL search params (injected by Token Efficiency bridge) ──
  const { trace_id: inboundTraceId, source: inboundSource } = Route.useSearch();

  // Scan Configuration State
  const [traceCount, setTraceCount] = useState<number>(10);
  const [serviceFilter, setServiceFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [targetTraceId, setTargetTraceId] = useState<string>(inboundTraceId ?? "");
  const [fromTokenEfficiency, setFromTokenEfficiency] = useState<boolean>(false);
  const [fromCluster, setFromCluster] = useState<boolean>(false);
  const [bridgeProposal, setBridgeProposal] = useState<Record<string, any> | null>(null);
  const [bridgeFinding, setBridgeFinding] = useState<any | null>(null);
  // Sequential Vibe CLI execution state
  const [isSequentialVibeRunning, setIsSequentialVibeRunning] = useState<boolean>(false);
  const [sequentialVibeIndex, setSequentialVibeIndex] = useState<number | null>(null);
  const [sequentialVibeLogs, setSequentialVibeLogs] = useState<string[]>([]);
  const [showSequentialConsole, setShowSequentialConsole] = useState<boolean>(false);
  // Bulk bridge: array of pinpointed issues from Token Efficiency "Diagnose All"
  const [bulkBridgeIssues, setBulkBridgeIssues] = useState<any[] | null>(null);
  const [bulkBridgeTraceId, setBulkBridgeTraceId] = useState<string | null>(null);
  const [bulkCommitResult, setBulkCommitResult] = useState<ApiBulkApplyFixResponse | null>(null);
  const [bulkCommitting, setBulkCommitting] = useState(false);
  // Master card: which finding chip is active when multiple bulk findings exist
  const [activeBulkFindingIdx, setActiveBulkFindingIdx] = useState<number>(0);

  // File-group map: after batch-propose, errors sharing the same target_file are consolidated.
  // Key = target_file path; value = the consolidated group state for that file.
  const [fileGroupMap, setFileGroupMap] = useState<
    Record<
      string,
      {
        targetFile: string;
        proposals: any[];          // one proposal per error in this file
        cardIndices: number[];     // which card_N indices belong to this group
        groupVerifying?: boolean;
        groupVerifyLogs?: string[];
        groupVerification?: any;
        groupResult?: any;
        groupError?: string | null;
      }
    >
  >({});


  // Batch Result & UI State
  const [batchResult, setBatchResult] = useState<ApiBatchEvaluationResponse | null>(null);
  const [selectedAgentForInspection, setSelectedAgentForInspection] = useState<ApiAgentConfig | null>(null);
  const [selectedJudgeReport, setSelectedJudgeReport] = useState<ApiBatchTraceReport | null>(null);
  // Route A: latest agent instruction fix record per card, reported by AgentInstructionEvalCard
  const [agentFixRecords, setAgentFixRecords] = useState<Record<string, ApiAgentFixRecord>>({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Tab & UI State per Card
  const [showFleetScanner, setShowFleetScanner] = useState<boolean>(false);
  const [cardTabs, setCardTabs] = useState<Record<string, "diff" | "verification" | "logs">>({});

  const isRemediationMode = Boolean(
    fromTokenEfficiency ||
    inboundTraceId ||
    bridgeProposal ||
    (bulkBridgeIssues && bulkBridgeIssues.length > 0)
  );

  // Collapsible History Section (collapsed by default for clean UX)
  const [historyOpen, setHistoryOpen] = useState<boolean>(false);
  const [expandedExecutions, setExpandedExecutions] = useState<Record<string, boolean>>({});
  const [openTerminalLogs, setOpenTerminalLogs] = useState<Record<string, boolean>>({});

  // Evaluator Suite & Detectors Catalog
  const { data: judgesData } = useJudgesList();
  const { data: detectorsData } = useDetectorsList();
  const allJudges: ApiJudge[] = judgesData?.judges ?? [];
  const judgeById = useMemo(
    () => new Map((judgesData?.judges ?? []).map((j) => [j.id, j])),
    [judgesData],
  );
  const allDetectors: ApiTokenDetector[] = detectorsData?.detectors ?? [];

  // Evaluation Package: generic_quality (8 judges), token_efficiency (8 detectors), full_suite (all 16), or custom
  const [evaluationPackage, setEvaluationPackage] = useState<
    "generic_quality" | "token_efficiency" | "full_suite" | "custom"
  >("full_suite");
  const [selectedJudgeIds, setSelectedJudgeIds] = useState<string[]>([]);
  const [selectedDetectorIds, setSelectedDetectorIds] = useState<string[]>([]);
  const [showEvaluatorsModal, setShowEvaluatorsModal] = useState(false);
  // Scan options stay folded: the defaults are enough to start.
  const [showScanOptions, setShowScanOptions] = useState(false);

  const judgesInitializedRef = useRef(false);
  const detectorsInitializedRef = useRef(false);

  // Seed initial selections once when data arrives so Clear and presets can leave a list empty
  useEffect(() => {
    if (!judgesInitializedRef.current && allJudges.length > 0) {
      judgesInitializedRef.current = true;
      setSelectedJudgeIds(allJudges.map((j) => j.id));
    }
  }, [allJudges]);

  useEffect(() => {
    if (!detectorsInitializedRef.current && allDetectors.length > 0) {
      detectorsInitializedRef.current = true;
      setSelectedDetectorIds(allDetectors.map((d) => d.id));
    }
  }, [allDetectors]);

  // Queries & Mutations
  const batchEvalMutation = useBatchEvaluation();
  const { data: agentsData } = useAgentsList(50);
  const { data: gitopsStatus } = useGitOpsStatus();
  const { data: fixAgentStatus } = useGitOpsAgentStatus();
  const proposeGitOpsMutation = useProposeGitOpsFix();
  const verifyGitOpsMutation = useVerifyGitOpsFix();
  const applyGitOpsMutation = useApplyGitOpsFix();
  const generatePrMutation = useGenerateGitOpsPr();
  const bulkApplyMutation = useBulkApplyGitOpsFix();

  // Auto-Fix history: the backend records every step (propose, verify, commit, PR) itself.
  // Cards only read their latest record, so its status survives a reload.
  const { data: fixHistory = [] } = useFixHistory();
  const dismissFixMutation = useDismissFix();
  const queryClient = useQueryClient();
  const refreshFixHistory = () => void queryClient.invalidateQueries({ queryKey: FIX_HISTORY_KEY });
  // Where this session's findings came from; sent with each step and kept on the fix's record.
  const fixSource: FixSource = fromTokenEfficiency ? "token_efficiency" : fromCluster ? "cluster" : "scan";

  // GitOps per-card HITL state: idle -> proposing -> proposal (reviewing) -> verifying -> verification -> applying -> result
  const [gitopsCardStates, setGitopsCardStates] = useState<
    Record<
      string,
      {
        proposing?: boolean;
        proposal?: ApiProposeFixResponse;
        verifying?: boolean;
        verifyStreamLogs?: string[];
        verifyCurrentStep?: { step: number; title: string; detail: string };
        verifyCompletedSteps?: number[];
        /** Per test (pytest node id): result on the unpatched code (calibration) and after the patch */
        verifyTestsLive?: Record<string, {
          role?: string | undefined;
          before?: { passed: boolean; valid?: boolean | undefined; detail?: string | undefined } | undefined;
          after?: { passed: boolean; detail?: string | undefined } | undefined;
        }>;
        /** Gates of the current fix attempt, in order */
        verifyGatesLive?: ApiVerificationGate[];
        verifyReplay?: ApiReplaySummary | undefined;
        verifyAttempt?: number | undefined;
        /** Functions besides the main target the fixer may edit; cleared by a new proposal */
        extraTargets?: FixTarget[];
        /** The person reviewed an unverified_patch diff and allows committing it */
        reviewedUnverified?: boolean;
        verification?: ApiVerifyFixResponse | undefined;
        verifyError?: string | null;
        applying?: boolean;
        result?: ApiApplyFixResponse;
        generating_pr?: boolean;
        pr_result?: any;
        pr_error?: string | null;
        error?: string | null;
      }
    >
  >({});

  // ── Auto-trigger: when arriving from Token Efficiency page ──────────────────
  useEffect(() => {
    let effectiveTraceId = inboundTraceId;
    let isTokenMode = inboundSource === "token_efficiency" || inboundSource === "token_efficiency_bulk";

    // Bulk bridge: multiple fixes from "Diagnose All"
    try {
      const rawBulk = sessionStorage.getItem("token_autofix_bulk_bridge");
      if (rawBulk) {
        const parsed = JSON.parse(rawBulk) as { trace_id: string; issues: any[] };
        isTokenMode = true;
        setFromTokenEfficiency(true);
        setEvaluationPackage("token_efficiency");
        setBulkBridgeIssues(parsed.issues);
        setBulkBridgeTraceId(parsed.trace_id);
        if (!effectiveTraceId && parsed.trace_id) {
          effectiveTraceId = parsed.trace_id;
        }
        sessionStorage.removeItem("token_autofix_bulk_bridge");
      }
    } catch (_) {/* non-fatal */}

    if (inboundSource === "token_efficiency" || inboundSource === "token_efficiency_bulk") {
      isTokenMode = true;
      setFromTokenEfficiency(true);
      setEvaluationPackage("token_efficiency");
    }

    // Pull single bridge payload out of sessionStorage (written by tokens.tsx)
    try {
      const raw = sessionStorage.getItem("token_autofix_bridge");
      if (raw) {
        const parsed = JSON.parse(raw) as { trace_id: string; proposal: Record<string, any>; failing_component: string; finding?: any };
        if (!effectiveTraceId || parsed.trace_id === effectiveTraceId) {
          isTokenMode = true;
          setFromTokenEfficiency(true);
          setEvaluationPackage("token_efficiency");
          setBridgeProposal(parsed.proposal);
          if (parsed.finding) setBridgeFinding(parsed.finding);
          if (!effectiveTraceId && parsed.trace_id) {
            effectiveTraceId = parsed.trace_id;
          }
        }
        sessionStorage.removeItem("token_autofix_bridge");
      }
    } catch (_) {/* non-fatal */}

    // Pull cluster bridge payload out of sessionStorage (written by clusters.tsx)
    try {
      const rawCluster = sessionStorage.getItem("cluster_autofix_bridge");
      if (rawCluster) {
        const parsed = JSON.parse(rawCluster) as {
          trace_id: string;
          proposal: Record<string, any>;
          failing_component: string;
          source: string;
          cluster_context: {
            cluster_id: string;
            category: string | null;
            issue_type: string;
            label: string | null;
          };
        };
        if (!effectiveTraceId || parsed.trace_id === effectiveTraceId) {
          setBridgeProposal(parsed.proposal);
          setFromCluster(true);
          if (!effectiveTraceId && parsed.trace_id) {
            effectiveTraceId = parsed.trace_id;
          }
        }
        sessionStorage.removeItem("cluster_autofix_bridge");
      }
    } catch (_) {/* non-fatal */}

    if (effectiveTraceId) {
      setTargetTraceId(effectiveTraceId);
      if (!canScan) return;
      // Auto-kick the batch evaluation for the incoming trace
      // When arriving from Token Efficiency, ONLY evaluate the token detectors package!
      const evalPackages = isTokenMode ? ["token_efficiency"] : undefined;
      batchEvalMutation.mutate(
        { 
          count: 10, 
          target_trace_id: effectiveTraceId,
          ...(evalPackages ? { evaluation_packages: evalPackages } : {}),
        },
        {
          onSuccess: (data) => setBatchResult(data),
        }
      );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inboundTraceId, inboundSource]);

  // Pre-seed card_0 gitopsState when a bridge proposal arrives so it is visible immediately
  useEffect(() => {
    if (bridgeProposal && !gitopsCardStates["card_0"]?.proposal) {
      setGitopsCardStates((prev) => {
        if (prev["card_0"]?.proposal) return prev;
        return {
          ...prev,
          card_0: {
            proposing: false,
            proposal: bridgeProposal as ApiProposeFixResponse,
            error: null,
          },
        };
      });
    }
  }, [bridgeProposal, gitopsCardStates]);

  /** Phase 1: Propose Fix (Read-only via Mistral Agent) */
  const handleProposeGitOpsFix = async (card: ApiRemediationCard, index: number) => {
    const cardKey = `card_${index}`;
    setGitopsCardStates((prev) => ({
      ...prev,
      [cardKey]: { proposing: true, error: null },
    }));

    const foundReport = reports.find((r) => r.execution_id === card.trace_id);
    const evalSummary = foundReport?.evaluation_summary || [];

    try {
      const proposal = await api.proposeGitOpsFix({
        trace_id: card.trace_id,
        failing_component: card.failing_component,
        anomaly_category: card.anomaly_category,
        eval_summary: evalSummary,
        prerequisites: {
          failing_span_id: card.failing_span_id,
          diagnosis: toDisplayText(card.diagnosis?.root_cause || card.diagnosis?.summary || (card as any).verbal_diagnosis),
          remediation_hint: toDisplayText((card as any).verbal_fix || card.diagnosis?.actionable_suggestion || card.patch_proposal?.summary),
          patch_proposal: card.patch_proposal,
          patch_type: card.patch_type,
          preventative_measures: card.preventative_measures,
        },
        source: fixSource,
      });

      setGitopsCardStates((prev) => ({
        ...prev,
        [cardKey]: { proposing: false, proposal, error: null },
      }));
    } catch (err: any) {
      setGitopsCardStates((prev) => ({
        ...prev,
        [cardKey]: { proposing: false, error: err?.message || String(err) },
      }));
    } finally {
      refreshFixHistory();
    }
  };

  /**
   * Verify with the pytest engine: the test author reproduces the trace's failure with a test,
   * the fixer patches the target function, deterministic gates decide. Never commits.
   * `opts.proposal` passes a proposal made in the same async flow (React state is not
   * updated yet there); `opts.stackOnRunId` verifies on top of an earlier run of the same file.
   */
  const handleVerifyGitOpsFix = async (
    card: ApiRemediationCard,
    index: number,
    opts?: { proposal?: ApiProposeFixResponse; stackOnRunId?: string | null },
  ): Promise<ApiVerifyFixResponse | null> => {
    const cardKey = `card_${index}`;
    const currentProposal = opts?.proposal || gitopsCardStates[cardKey]?.proposal;
    const targetFile = currentProposal?.target_file || (card as any).target_file || (card.patch_proposal as any)?.target_file || "";
    const verbalFix = toDisplayText(
      currentProposal?.verbal_fix || currentProposal?.remediation_recommendation || currentProposal?.code_fix?.description
        || (card as any).verbal_fix || card.patch_proposal?.summary || card.diagnosis?.actionable_suggestion,
      "",
    );
    const verbalDiag = toDisplayText(
      currentProposal?.root_cause || currentProposal?.verbal_diagnosis || (card as any).verbal_diagnosis || card.diagnosis?.root_cause,
      "",
    );

    setGitopsCardStates((prev) => ({
      ...prev,
      [cardKey]: {
        ...prev[cardKey],
        proposing: false,
        proposal: currentProposal || {
          phase: "proposal",
          trace_id: card.trace_id,
          failing_component: card.failing_component,
          anomaly_category: card.anomaly_category,
          target_file: targetFile,
          root_cause: verbalDiag,
          verbal_diagnosis: verbalDiag,
          remediation_recommendation: verbalFix,
          verbal_fix: verbalFix,
          pr_title: `fix(${card.failing_component}): resolve ${card.anomaly_category.toLowerCase().replace(/_/g, " ")}`,
          code_fix: { before: "", after: "", description: verbalFix },
        } as any,
        verifying: true,
        verifyError: null,
        verification: undefined,
        reviewedUnverified: false,
        verifyStreamLogs: [
          `[Auto-Fix] Verifying ${card.failing_component} with the pytest engine${opts?.stackOnRunId ? ` on top of run ${opts.stackOnRunId}` : ""}...`,
        ],
        verifyCurrentStep: {
          step: 1,
          title: "Preparing sandbox and trace replay",
          detail: "Copying the repository and fetching the trace data…",
        },
        verifyCompletedSteps: [],
        verifyTestsLive: {},
        verifyGatesLive: [],
        verifyReplay: undefined,
        verifyAttempt: undefined,
      },
    }));

    try {
      const payload: ApiVerifyFixRequest = {
        target_file: targetFile,
        failing_component: card.failing_component,
        trace_id: card.trace_id,
        root_cause: verbalDiag,
        actionable_fix: verbalFix,
        verbal_diagnosis: verbalDiag,
        anomaly_category: card.anomaly_category,
        patch_type: currentProposal?.patch_type ?? card.patch_type ?? "CODE_LOGIC_FIX",
        callable_metadata: currentProposal?.callable_metadata,
        stack_on_run_id: opts?.stackOnRunId ?? null,
        code_fix: {
          before: currentProposal?.code_fix?.before || "",
          after: currentProposal?.code_fix?.after || "",
          description: currentProposal?.code_fix?.description || verbalFix,
        },
        source: fixSource,
      };
      const extraTargets = gitopsCardStates[cardKey]?.extraTargets ?? [];
      if (extraTargets.length > 0) {
        payload.allow_multi_target = true;
        payload.allowed_targets = extraTargets;
      }

      const res = await verifyGitOpsFixStream(payload, (ev: VibeStreamEvent) => {
        setGitopsCardStates((prev) => {
          const st = prev[cardKey] || {};
          const logs = [...(st.verifyStreamLogs || [])];
          let currentStep = st.verifyCurrentStep;
          const completedSteps = [...(st.verifyCompletedSteps || [])];
          const tests = { ...(st.verifyTestsLive || {}) };
          let gates = [...(st.verifyGatesLive || [])];
          let replay = st.verifyReplay;
          let attempt = st.verifyAttempt;

          if (ev.type === "step" && ev.step) {
            if (currentStep && currentStep.step < ev.step && !completedSteps.includes(currentStep.step)) {
              completedSteps.push(currentStep.step);
            }
            if (ev.status === "completed" && !completedSteps.includes(ev.step)) {
              completedSteps.push(ev.step);
            }
            currentStep = { step: ev.step, title: ev.title || `Step ${ev.step}`, detail: ev.detail || "" };
          }
          if (ev.type === "log" && ev.message) {
            logs.push(ev.message);
          }
          if (ev.type === "replay" && ev.summary) {
            replay = ev.summary;
          }
          if (ev.type === "test_result" && ev.nodeid) {
            const entry = { ...(tests[ev.nodeid] || {}), role: ev.role || tests[ev.nodeid]?.role };
            if (ev.phase === "after") {
              entry.after = { passed: !!ev.passed, detail: ev.detail };
            } else {
              entry.before = { passed: !!ev.passed, valid: ev.valid, detail: ev.detail };
            }
            tests[ev.nodeid] = entry;
          }
          if (ev.type === "code_patch") {
            attempt = ev.attempt ?? attempt;
            gates = [];
            logs.push(`[Auto-Fix] Attempt ${ev.attempt ?? "?"}: patch ready, running the gates…`);
          }
          if (ev.type === "gate" && ev.gate) {
            gates.push({ gate: ev.gate, name: ev.name || ev.gate, passed: !!ev.passed, skipped: ev.skipped, detail: ev.detail });
          }

          return {
            ...prev,
            [cardKey]: {
              ...st,
              verifyStreamLogs: logs,
              ...(currentStep ? { verifyCurrentStep: currentStep } : {}),
              verifyCompletedSteps: completedSteps,
              verifyTestsLive: tests,
              verifyGatesLive: gates,
              verifyReplay: replay,
              verifyAttempt: attempt,
            },
          };
        });
      });

      setGitopsCardStates((prev) => ({
        ...prev,
        [cardKey]: {
          ...prev[cardKey],
          verifying: false,
          verification: res,
          verifyError: null,
          verifyCompletedSteps: [1, 2, 3, 4, 5, 6],
        },
      }));
      return res;
    } catch (err: any) {
      setGitopsCardStates((prev) => ({
        ...prev,
        [cardKey]: {
          ...prev[cardKey],
          verifying: false,
          verifyError: err?.message || String(err),
        },
      }));
      return null;
    } finally {
      refreshFixHistory();
    }
  };

  /** Sequential Vibe Runner: executes Mistral Vibe CLI agents one by one across all cards */
  const handleRunAllVibeOneByOne = async () => {
    if (isSequentialVibeRunning || cards.length === 0) return;
    setIsSequentialVibeRunning(true);
    setShowSequentialConsole(true);
    setSequentialVibeLogs([
      `[Vibe Orchestrator] Initializing sequential Auto-Fix run for ${cards.length} issue(s)...`,
      `[Vibe Orchestrator] Running one by one to guarantee zero Git lock and workspace collisions.`,
    ]);

    try {
      for (let i = 0; i < cards.length; i++) {
        const card = cards[i];
        if (!card) continue;
        const cardKey = `card_${i}`;
        if (isCloudAgentId(card.target_agent_id)) {
          setSequentialVibeLogs((prev) => [
            ...prev,
            `[Vibe Orchestrator] Skipping ${card.failing_component}: it is a Mistral cloud agent, tested on the metric matrix in its card.`,
          ]);
          continue;
        }
        setSequentialVibeIndex(i);
        setSequentialVibeLogs((prev) => [
          ...prev,
          `\n------------------------------------------------------------`,
          `[Vibe Orchestrator] >>> Step ${i + 1}/${cards.length}: Processing ${card.failing_component} [${card.anomaly_category}]`,
        ]);

        // 1. If proposal does not exist yet, generate it first
        let currentProposal = gitopsCardStates[cardKey]?.proposal;
        if (!currentProposal) {
          setSequentialVibeLogs((prev) => [
            ...prev,
            `[Vibe Orchestrator] Proposing code fix with Mistral Agent for ${card.failing_component}...`,
          ]);
          try {
            const foundReport = reports.find((r) => r.execution_id === card.trace_id);
            const evalSummary = foundReport?.evaluation_summary || [];
            const propRes = await proposeGitOpsMutation.mutateAsync({
              trace_id: card.trace_id,
              failing_component: card.failing_component,
              anomaly_category: card.anomaly_category,
              eval_summary: evalSummary,
              prerequisites: {
                failing_span_id: card.failing_span_id,
                diagnosis: toDisplayText(card.diagnosis?.root_cause || card.diagnosis?.summary || (card as any).verbal_diagnosis),
                remediation_hint: toDisplayText((card as any).verbal_fix || card.diagnosis?.actionable_suggestion || card.patch_proposal?.summary),
                patch_proposal: card.patch_proposal,
                patch_type: card.patch_type,
                preventative_measures: card.preventative_measures,
              },
              source: fixSource,
            });
            currentProposal = propRes;
            setGitopsCardStates((prev) => ({
              ...prev,
              [cardKey]: { proposing: false, proposal: propRes, error: null },
            }));
            setSequentialVibeLogs((prev) => [
              ...prev,
              `[Vibe Orchestrator] Fix proposal ready for ${card.failing_component}. Target file: ${propRes?.target_file}`,
            ]);
          } catch (propErr: any) {
            setSequentialVibeLogs((prev) => [
              ...prev,
              `[Vibe Orchestrator] ❌ Propose fix failed for Card ${i + 1}: ${propErr?.message || propErr}`,
            ]);
            continue;
          }
        }

        // 2. Execute Vibe CLI Agent sequentially on this card
        setSequentialVibeLogs((prev) => [
          ...prev,
          `[Vibe Orchestrator] Spawning Mistral Vibe CLI Agent on Card ${i + 1} with verbal fix instructions...`,
        ]);
        try {
          const res = await handleVerifyGitOpsFix(card, i, { proposal: currentProposal });
          setSequentialVibeLogs((prev) => [
            ...prev,
            `[Vibe Orchestrator] ${res?.patch_ready ? "✅" : "⚠️"} Card ${i + 1} (${card.failing_component}): ${res?.verification_label || "no result"}.`,
          ]);
        } catch (vibeErr: any) {
          setSequentialVibeLogs((prev) => [
            ...prev,
            `[Vibe Orchestrator] ⚠️ Vibe CLI Agent execution failed for Card ${i + 1}: ${vibeErr?.message || vibeErr}`,
          ]);
        }
      }
      setSequentialVibeLogs((prev) => [
        ...prev,
        `\n============================================================`,
        `[Vibe Orchestrator] 🏁 Sequential execution finished for all ${cards.length} cards.`,
      ]);
    } catch (orchestratorErr: any) {
      setSequentialVibeLogs((prev) => [
        ...prev,
        `[Vibe Orchestrator] ❌ Orchestrator error: ${orchestratorErr?.message || orchestratorErr}`,
      ]);
    } finally {
      setIsSequentialVibeRunning(false);
      setSequentialVibeIndex(null);
    }
  };

  /** Phase 2: Approve & Apply Fix (Creates branch + commit on dev) */
  const handleApproveAndApplyFix = (card: ApiRemediationCard, index: number) => {
    const cardKey = `card_${index}`;
    const state = gitopsCardStates[cardKey];
    const currentProposal = state?.proposal;
    const currentVerification = state?.verification;
    if (!currentProposal) return;
    if (!currentVerification?.run_id || !currentVerification.patch_ready) {
      setGitopsCardStates((prev) => ({
        ...prev,
        [cardKey]: { ...prev[cardKey], error: "Verify the fix first: only a verified run can be committed." },
      }));
      return;
    }

    setGitopsCardStates((prev) => ({
      ...prev,
      [cardKey]: { ...prev[cardKey], applying: true, error: null },
    }));

    applyGitOpsMutation.mutate(
      {
        trace_id: card.trace_id,
        failing_component: card.failing_component,
        verification_run_id: currentVerification.run_id,
        reviewed_unverified: !!state?.reviewedUnverified,
        proposal: currentProposal,
        anomaly_category: card.anomaly_category,
        source: fixSource,
      },
      {
        onSuccess: (res) => {
          // Keep the proposal and verification on the card: only the commit result is new.
          setGitopsCardStates((prev) => ({
            ...prev,
            [cardKey]: { ...prev[cardKey], applying: false, result: res, error: null },
          }));
        },
        onError: (err: any) => {
          setGitopsCardStates((prev) => ({
            ...prev,
            [cardKey]: { ...prev[cardKey], applying: false, error: err?.message || String(err) },
          }));
        },
      }
    );
  };

  /** Phase 3: Generate PR (dev -> main) */
  const handleGeneratePr = (card: ApiRemediationCard, index: number) => {
    const cardKey = `card_${index}`;
    const component = card.failing_component || "claims_processor";
    const category = card.anomaly_category || "EXECUTION_DEFECT";
    const rootCause = card.diagnosis?.root_cause || card.diagnosis?.summary || "Anomaly detected during telemetry evaluation.";
    const recommendation = card.diagnosis?.actionable_suggestion || "Apply verified constraints to prevent runtime exceptions.";
    const rationale = card.patch_proposal?.rationale || card.patch_proposal?.summary || "Automated patch synthesized and verified in local sandbox.";
    const patchType = card.patch_type || "CODE_PATCH";

    const prTitle = `fix(${component}): resolve ${category.toLowerCase().replace(/_/g, " ")}`;

    const prBodyLines = [
      `## 🤖 Autonomous Auto-Fix Remediation Summary`,
      ``,
      `### 📌 Incident & Telemetry Context`,
      `- **Failing Component / Activity**: \`${component}\``,
      `- **Defect / Tool Error Category**: \`${category}\``,
      `- **Trace ID**: \`${card.trace_id}\``,
      `- **Patch Classification**: \`${patchType}\``,
      ``,
      `---`,
      ``,
      `### 🔍 Root Cause Diagnosis`,
      `${rootCause}`,
      ``,
      `### 🛠️ Remediation Strategy & Fix`,
      `${rationale}`,
      ``,
      `### 💡 Recommendation & Action Items`,
      `${recommendation}`,
      ``,
      card.preventative_measures && card.preventative_measures.length > 0
        ? `### 🛡️ Preventative Measures\n${card.preventative_measures.map((m) => `- ${m}`).join("\n")}\n`
        : ``,
      `---`,
      `*Generated by Mistral Observability Auto-Fix. The fix ships with a regression test under \`tests/autofix/\`; the verification evidence follows.*`,
    ];

    const prBody = prBodyLines.filter(Boolean).join("\n");

    setGitopsCardStates((prev) => ({
      ...prev,
      [cardKey]: { ...prev[cardKey], generating_pr: true, pr_error: null },
    }));

    const runId = gitopsCardStates[cardKey]?.verification?.run_id;
    generatePrMutation.mutate(
      { pr_title: prTitle, pr_body: prBody, verification_run_ids: runId ? [runId] : [] },
      {
        onSuccess: (res) => {
          setGitopsCardStates((prev) => ({
            ...prev,
            [cardKey]: { ...prev[cardKey], generating_pr: false, pr_result: res, pr_error: null },
          }));
        },
        onError: (err: any) => {
          setGitopsCardStates((prev) => ({
            ...prev,
            [cardKey]: { ...prev[cardKey], generating_pr: false, pr_error: err?.message || String(err) },
          }));
        },
      }
    );
  };

  /**
   * Returns the card to idle. `recordDismissal` is false for "Reset" after an error, which
   * clears the card without telling history the fix was dismissed.
   */
  const handleDismissProposal = (index: number, recordDismissal = true) => {
    const cardKey = `card_${index}`;
    setGitopsCardStates((prev) => {
      const copy = { ...prev };
      delete copy[cardKey];
      return copy;
    });

    // Record the dismissal on the fix's history record, if it has one.
    const card = cards[index];
    if (recordDismissal && card && latestFixFor(fixHistory, card.trace_id, card.failing_component, card.anomaly_category)) {
      dismissFixMutation.mutate({
        trace_id: card.trace_id,
        failing_component: card.failing_component,
        anomaly_category: card.anomaly_category,
      });
    }
  };

  /**
   * Bulk Commit All: commits every bulk card that has a usable verified run (in card order, so
   * a fix verified on top of another comes after it), then opens ONE PR with their evidence.
   */
  const handleBulkCommitAll = () => {
    if (!bulkBridgeIssues || bulkBridgeIssues.length === 0) return;
    const fixes = bulkBridgeIssues.flatMap((_issue: any, i: number) => {
      const state = gitopsCardStates[`card_${i}`];
      const verification = state?.verification;
      if (!verification?.run_id || !verification.patch_ready) return [];
      if (verification.needs_review && !state?.reviewedUnverified) return [];
      // Bulk cards come first in `cards`; use the card's identity so history files the
      // commit under the same fix the card proposed and verified.
      const card = cards[i];
      return [{
        trace_id: card?.trace_id || bulkBridgeTraceId || "",
        failing_component: card?.failing_component || _issue.affected_component || `issue_${i}`,
        anomaly_category: card?.anomaly_category,
        verification_run_id: verification.run_id,
        reviewed_unverified: !!state?.reviewedUnverified,
        proposal: (state?.proposal ?? {}) as Record<string, unknown>,
      }];
    });
    if (fixes.length === 0) return;

    setBulkCommitting(true);
    bulkApplyMutation.mutate(
      { fixes, pr_title: `fix: bulk remediation — ${bulkBridgeIssues.length} issues (${bulkBridgeTraceId?.slice(0, 8) ?? ""})` },
      {
        onSuccess: (res) => {
          setBulkCommitResult(res as ApiBulkApplyFixResponse);
          setBulkCommitting(false);
        },
        onError: () => {
          setBulkCommitting(false);
        },
      }
    );
  };

  const handleRunBatch = () => {
    const payload: {
      count?: number;
      service_name?: string;
      status?: string;
      target_trace_id?: string;
      selected_judge_ids?: string[];
      selected_detector_ids?: string[];
      evaluation_packages?: string[];
    } = { count: traceCount };
    if (serviceFilter.trim()) payload.service_name = serviceFilter.trim();
    if (statusFilter !== "all") payload.status = statusFilter;
    if (targetTraceId.trim()) payload.target_trace_id = targetTraceId.trim();

    if (evaluationPackage === "generic_quality") {
      payload.evaluation_packages = ["generic_quality"];
    } else if (evaluationPackage === "token_efficiency") {
      payload.evaluation_packages = ["token_efficiency"];
    } else if (evaluationPackage === "full_suite") {
      payload.evaluation_packages = ["generic_quality", "token_efficiency"];
    } else if (evaluationPackage === "custom") {
      payload.selected_judge_ids = selectedJudgeIds;
      payload.selected_detector_ids = selectedDetectorIds;
    }

    batchEvalMutation.mutate(payload, {
      onSuccess: (data) => {
        setBatchResult(data);
      },
    });
  };

  const handleCopy = (text: string, key: string) => {
    navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2000);
  };


  const reports = batchResult?.batch_trace_reports ?? [];

  // Compute unified cards list: synthesize bulk bridge issues or single bridge proposal alongside judge remediation cards
  const cards = useMemo((): ApiRemediationCard[] => {
    let judgeCards = batchResult?.remediation_cards ?? [];
    const isTokenMode = evaluationPackage === "token_efficiency" || fromTokenEfficiency;

    // In Token Efficiency mode, strictly filter out any generic quality workspace judge cards!
    if (isTokenMode) {
      judgeCards = judgeCards.filter((c: any) => c.is_token_efficiency === true);
    }

    // Synthesize bulk bridge issues (from "Diagnose All") as primary remediation cards
    if (bulkBridgeIssues && bulkBridgeIssues.length > 0) {
      const bulkCards: ApiRemediationCard[] = bulkBridgeIssues.map((issue: any, i: number) => {
        const comp = issue.affected_component || issue.agent_name || `component_${i + 1}`;
        const targetTrace = bulkBridgeTraceId || inboundTraceId || "";
        const wastedTokens = issue.wasted_tokens ?? 0;
        return {
          anomaly_detected: true,
          trace_id: targetTrace,
          failing_component: comp,
          failing_span_id: issue.span_id || targetTrace,
          anomaly_category: issue.finding_type || "TOKEN_EFFICIENCY_HOTSPOT",
          target_agent_name: issue.agent_name || comp,
          diagnosis: {
            summary: issue.title || `Token Inefficiency: ${comp}`,
            root_cause: issue.verbal_diagnosis || "Excessive token consumption detected during execution trace analysis.",
            actionable_suggestion: issue.verbal_fix || "Optimize prompts, cache responses, and prune unnecessary calls.",
          },
          patch_proposal: {
            summary: issue.title || `Remediate ${comp}`,
            rationale: issue.verbal_diagnosis || "Remediate token inefficiency",
            original_snippet: "",
            proposed_snippet: issue.verbal_fix || "",
          },
          patch_type: "CODE_LOGIC_FIX",
          preventative_measures: [
            `Eliminate ${issue.finding_type || "token waste"}`,
            wastedTokens > 0 ? `Target savings: ${wastedTokens.toLocaleString()} tokens` : "Optimize latency and token overhead",
            "Apply response caching & hoist duplicate calls",
          ],
          is_token_efficiency: true,
          verbal_diagnosis: issue.verbal_diagnosis,
          verbal_fix: issue.verbal_fix,
          wasted_tokens: wastedTokens,
        } as any;
      });

      // Deduplicate judge cards against bulk cards using normalized matching
      const isBulkMatch = (judgeCard: any) =>
        bulkCards.some((bc) => {
          const cComp = (judgeCard.failing_component || "").replace(/^(tool|agent)::/i, "").trim().toLowerCase();
          const bComp = (bc.failing_component || "").replace(/^(tool|agent)::/i, "").trim().toLowerCase();
          if (!cComp || !bComp) return false;
          if (cComp === bComp) {
            const cCat = (judgeCard.anomaly_category || "").trim().toLowerCase().replace(/[_\s-]+/g, "_");
            const bCat = (bc.anomaly_category || "").trim().toLowerCase().replace(/[_\s-]+/g, "_");
            return !cCat || !bCat || cCat === bCat || cCat.includes(bCat) || bCat.includes(cCat);
          }
          return false;
        });

      const dedupedJudge = judgeCards.filter((c) => !isBulkMatch(c));
      return isTokenMode ? bulkCards : [...bulkCards, ...dedupedJudge];
    }

    if (!bridgeProposal) return judgeCards;

    const bp = bridgeProposal as any;
    const targetTrace = bp.trace_id || inboundTraceId || "";
    const finding = bp.finding || bridgeFinding;
    const wastedTokens = finding?.wasted_tokens || bp.wasted_tokens || 0;
    const verbalDiag = finding?.verbal_diagnosis || finding?.projection_basis || bp.root_cause || "Redundant LLM calls consuming excess tokens";
    const verbalFix = finding?.verbal_fix || finding?.remediation_hint || bp.code_fix?.description || bp.pr_summary || "Apply response caching or token optimization";

    const rawBridgeComp = bp.failing_component || finding?.affected_component || "token_efficiency_hotspot";
    const cleanBridgeComp = rawBridgeComp.replace(/^(tool|agent)::/i, "").trim();

    const bridgeCard: ApiRemediationCard = {
      anomaly_detected: true,
      trace_id: targetTrace,
      failing_component: cleanBridgeComp,
      failing_span_id: bp.trace_id || targetTrace,
      anomaly_category: bp.anomaly_category || finding?.finding_type || "REDUNDANT_CALLS",
      diagnosis: {
        summary: finding?.title || bp.code_fix?.description || bp.root_cause || "Token inefficiency detected",
        root_cause: verbalDiag,
        actionable_suggestion: verbalFix,
      },
      patch_proposal: {
        summary: bp.pr_title || finding?.title || "Token inefficiency remediation",
        rationale: verbalDiag,
        original_snippet: bp.code_fix?.before || "",
        proposed_snippet: bp.code_fix?.after || "",
      },
      patch_type: bp.patch_type || "CODE_LOGIC_FIX",
      preventative_measures: [
        "Apply response caching & context pruning",
        wastedTokens > 0 ? `Target savings: ${wastedTokens.toLocaleString()} tokens` : "Optimize token overhead",
        "Hoist LLM call outside loop",
      ],
      target_agent_id: bp.target_agent_id ?? null,
      target_agent_name: bp.target_agent_name ? bp.target_agent_name.replace(/^(tool|agent)::/i, "").trim() : cleanBridgeComp,
      is_token_efficiency: true,
      verbal_diagnosis: verbalDiag,
      verbal_fix: verbalFix,
      wasted_tokens: wastedTokens,
    } as any;

    const isMatchingBridgeCard = (c: any) => {
      const cComp = (c.failing_component || "").replace(/^(tool|agent)::/i, "").trim().toLowerCase();
      const bComp = cleanBridgeComp.toLowerCase();
      if (!cComp || !bComp) return false;
      if (cComp === bComp) {
        const cCat = (c.anomaly_category || "").trim().toLowerCase().replace(/[_\s-]+/g, "_");
        const bCat = (bridgeCard.anomaly_category || "").trim().toLowerCase().replace(/[_\s-]+/g, "_");
        return !cCat || !bCat || cCat === bCat || cCat.includes(bCat) || bCat.includes(cCat);
      }
      return false;
    };

    if (isTokenMode) {
      // In token mode, return ONLY the bridge card plus any other unique token detector cards
      const otherTokenCards = judgeCards.filter(
        (c: any) => c.is_token_efficiency && !isMatchingBridgeCard(c)
      );
      return [bridgeCard, ...otherTokenCards];
    }

    // Deduplicate against judge cards for same failing_component and anomaly_category
    const dedupedJudgeCards = judgeCards.filter((c) => !isMatchingBridgeCard(c));

    return [bridgeCard, ...dedupedJudgeCards];
  }, [bulkBridgeIssues, bulkBridgeTraceId, bridgeProposal, bridgeFinding, batchResult, inboundTraceId, evaluationPackage, fromTokenEfficiency]);

  const totalScanned = Math.max(
    batchResult?.total_traces_scanned ?? 0,
    bridgeProposal || (bulkBridgeIssues && bulkBridgeIssues.length > 0) ? 1 : 0
  );
  const anomaliesCount = Math.max(batchResult?.total_anomalies_detected ?? 0, cards.length);

  const isBatchMode = Boolean(bulkBridgeIssues && bulkBridgeIssues.length > 1);

  const effectiveFileGroups = useMemo(() => {
    if (!isBatchMode) return {};
    const hasExisting = Object.keys(fileGroupMap).length > 0;
    if (hasExisting) return fileGroupMap;

    // Synthesize initial groups for each card in the bulk batch
    const initialGroups: Record<
      string,
      {
        targetFile: string;
        proposals: any[];
        cardIndices: number[];
        groupVerifying?: boolean;
        groupVerifyLogs?: string[];
        groupVerification?: any;
        groupResult?: any;
        groupError?: string | null;
      }
    > = {};

    const count = bulkBridgeIssues?.length || 0;
    for (let i = 0; i < count; i++) {
      const card = cards[i];
      if (!card) continue;
      const tf = (card as any).target_file || "main.py";
      if (!initialGroups[tf]) {
        initialGroups[tf] = {
          targetFile: tf,
          proposals: [],
          cardIndices: [],
        };
      }
      initialGroups[tf].cardIndices.push(i);
    }
    return initialGroups;
  }, [isBatchMode, fileGroupMap, bulkBridgeIssues, cards]);

  /**
   * cardFileGroupKey: returns the fileGroupMap key for a given card index if that card
   * belongs to a consolidated file-group (≥ 2 errors in the same file). Returns null for
   * singleton cards that run the individual pipeline.
   */
  const cardFileGroupKey = (cardIdx: number): string | null => {
    for (const [key, grp] of Object.entries(fileGroupMap)) {
      if (grp.cardIndices.length > 1 && grp.cardIndices.includes(cardIdx)) {
        return key;
      }
    }
    return null;
  };

  /** Batch propose code fix for all bulk cards using consolidated /api/gitops/batch-propose */
  const handleProposeAllBulk = async () => {
    if (!bulkBridgeIssues) return;

    // 1. Identify all cards that do not yet have a proposal
    const pendingItems: { card: ApiRemediationCard; idx: number }[] = [];
    cards.slice(0, bulkBridgeIssues.length).forEach((card, idx) => {
      const cardKey = `card_${idx}`;
      if (!gitopsCardStates[cardKey]?.proposal && !gitopsCardStates[cardKey]?.proposing) {
        pendingItems.push({ card, idx });
      }
    });

    if (pendingItems.length === 0) return;

    // 2. Mark all pending cards as proposing: true
    setGitopsCardStates((prev) => {
      const next = { ...prev };
      for (const item of pendingItems) {
        next[`card_${item.idx}`] = { proposing: true, error: null };
      }
      return next;
    });

    // 3. If only 1 card is pending, route through single propose for minimum overhead
    const firstPending = pendingItems[0];
    if (pendingItems.length === 1 && firstPending) {
      await handleProposeGitOpsFix(firstPending.card, firstPending.idx);
      return;
    }

    // 4. Build batch payload for all pending errors
    const batchErrors: ApiBatchErrorSpec[] = pendingItems.map(({ card }) => {
      const foundReport = reports.find((r) => r.execution_id === card.trace_id);
      return {
        trace_id: card.trace_id,
        failing_component: card.failing_component,
        anomaly_category: card.anomaly_category,
        eval_summary: foundReport?.evaluation_summary || [],
        prerequisites: {
          failing_span_id: card.failing_span_id,
          diagnosis: toDisplayText(card.diagnosis?.root_cause || card.diagnosis?.summary || (card as any).verbal_diagnosis),
          remediation_hint: toDisplayText((card as any).verbal_fix || card.diagnosis?.actionable_suggestion || card.patch_proposal?.summary),
          patch_proposal: card.patch_proposal,
          patch_type: card.patch_type,
          preventative_measures: card.preventative_measures,
        },
        custom_file_path: (card as any).target_file || undefined,
        target_agent_id: (card as any).target_agent_id || undefined,
      };
    });

    try {
      // 5. Call consolidated Batch Propose API
      const batchRes = await api.batchProposeGitOpsFix({
        errors: batchErrors,
        source: fixSource,
      });

      const proposals = batchRes.proposals || [];

      // 6. Group returned proposals by target_file.
      //    Same-file errors → consolidated fileGroupMap entry (one Vibe run).
      //    Different-file singletons → individual card state as before.
      const rawGroups: Record<string, { proposals: any[]; indices: number[] }> = {};
      pendingItems.forEach(({ card, idx }, sentIndex) => {
        const proposal = proposals.find((p: any) => p.error_index === sentIndex + 1) || proposals[sentIndex];
        if (!proposal) return;
        const tf = (proposal.target_file as string) || "__unknown__";
        if (!rawGroups[tf]) rawGroups[tf] = { proposals: [], indices: [] };
        rawGroups[tf].proposals.push(proposal);
        rawGroups[tf].indices.push(idx);
      });

      // 7a. Build new fileGroupMap entries for multi-error file groups.
      const newFileGroupMap: typeof fileGroupMap = {};
      // 7b. Build individual card state updates for singletons.
      const cardStateUpdates: Record<string, any> = {};

      for (const [tf, grpData] of Object.entries(rawGroups)) {
        newFileGroupMap[tf] = {
          targetFile: tf,
          proposals: grpData.proposals,
          cardIndices: grpData.indices,
        };
        grpData.indices.forEach((cardIdx, localI) => {
          const cardKey = `card_${cardIdx}`;
          const p = grpData.proposals[localI];
          if (!p) return;
          cardStateUpdates[cardKey] = { proposing: false, proposal: p, error: null };
        });
      }

      // 8. Flush errors that returned no proposal
      pendingItems.forEach(({ idx }, sentIndex) => {
        const proposal = proposals.find((p: any) => p.error_index === sentIndex + 1) || proposals[sentIndex];
        if (!proposal) {
          cardStateUpdates[`card_${idx}`] = { proposing: false, error: "No proposal returned from batch engine" };
        }
      });

      setFileGroupMap((prev) => ({ ...prev, ...newFileGroupMap }));
      setGitopsCardStates((prev) => ({ ...prev, ...cardStateUpdates }));
    } catch (batchErr: any) {
      setGitopsCardStates((prev) => {
        const next = { ...prev };
        for (const item of pendingItems) {
          next[`card_${item.idx}`] = {
            proposing: false,
            error: batchErr?.message || "Batch propose failed",
          };
        }
        return next;
      });
    } finally {
      refreshFixHistory();
    }
  };

  // Auto-propose on mount in batch mode
  const hasAutoProposedRef = React.useRef(false);
  useEffect(() => {
    if (
      isBatchMode &&
      canRunFix &&
      cards.length > 0 &&
      !hasAutoProposedRef.current &&
      cards.slice(0, bulkBridgeIssues?.length || 0).every((_, i) => !gitopsCardStates[`card_${i}`]?.proposal && !gitopsCardStates[`card_${i}`]?.proposing)
    ) {
      hasAutoProposedRef.current = true;
      handleProposeAllBulk();
    }
  }, [isBatchMode, cards.length, bulkBridgeIssues, gitopsCardStates]);

  /**
   * handleVerifyFileGroup: runs Vibe CLI sequentially for all cards in a file-group.
   * Same-file sequential execution is safe — no Vibe write-lock races.
   * Mirrors handleRunAllVibeOneByOne but scoped to a single file's error group.
   */
  const handleVerifyFileGroup = async (groupKey: string) => {
    const grp = fileGroupMap[groupKey] || effectiveFileGroups[groupKey];
    if (!grp || grp.groupVerifying) return;

    setFileGroupMap((prev) => {
      const cur = prev[groupKey] || grp;
      return {
        ...prev,
        [groupKey]: {
          ...cur,
          groupVerifying: true,
          groupError: null,
          groupVerifyLogs: [
            `[Group Vibe] Starting sequential Vibe CLI verification for ${grp.cardIndices.length} errors in ${grp.targetFile}`,
          ],
        },
      };
    });

    let allPassed = true;
    // Fixes to the same file are verified on top of each other, so they can all be applied.
    let previousRunId: string | null = null;
    for (let i = 0; i < grp.cardIndices.length; i++) {
      const cardIdx = grp.cardIndices[i];
      if (cardIdx === undefined) continue;
      const card = cards[cardIdx];
      if (!card) continue;

      setFileGroupMap((prev) => {
        const cur = prev[groupKey] || grp;
        return {
          ...prev,
          [groupKey]: {
            ...cur,
            groupVerifyLogs: [
              ...(cur.groupVerifyLogs || []),
              `[Group Vibe] ── Error ${i + 1}/${grp.cardIndices.length}: ${card.failing_component}`,
            ],
          },
        };
      });

      try {
        const res = await handleVerifyGitOpsFix(card, cardIdx, { stackOnRunId: previousRunId });
        const passed = !!res?.patch_ready;
        if (!passed) allPassed = false;
        if (res?.patch_ready && res.run_id) previousRunId = res.run_id;
        setFileGroupMap((prev) => {
          const cur = prev[groupKey] || grp;
          return {
            ...prev,
            [groupKey]: {
              ...cur,
              groupVerifyLogs: [
                ...(cur.groupVerifyLogs || []),
                `[Group Vibe] ${passed ? "✅" : "⚠️"} ${card.failing_component} — ${res?.verification_label || "failed"}`,
              ],
            },
          };
        });
      } catch (verifyErr: any) {
        allPassed = false;
        setFileGroupMap((prev) => {
          const cur = prev[groupKey] || grp;
          return {
            ...prev,
            [groupKey]: {
              ...cur,
              groupVerifyLogs: [
                ...(cur.groupVerifyLogs || []),
                `[Group Vibe] ❌ ${card.failing_component} — error: ${verifyErr?.message || verifyErr}`,
              ],
            },
          };
        });
      }
    }

    setFileGroupMap((prev) => {
      const cur = prev[groupKey] || grp;
      return {
        ...prev,
        [groupKey]: {
          ...cur,
          groupVerifying: false,
          groupVerification: { overall_passed: allPassed },
          groupVerifyLogs: [
            ...(cur.groupVerifyLogs || []),
            `[Group Vibe] 🏁 Group verification complete — ${allPassed ? "all passed" : "some failed"}.`,
          ],
        },
      };
    });
  };

  const activeBulkCard = cards[activeBulkFindingIdx];
  const renderedFindingCards: { card: ApiRemediationCard; idx: number }[] =
    bulkBridgeIssues && bulkBridgeIssues.length > 1
      ? activeBulkCard
        ? [{ card: activeBulkCard, idx: activeBulkFindingIdx }]
        : []
      : cards.map((card, idx) => ({ card, idx }));

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-5 px-6 py-6">
      {/* ── Page Header ── */}
      <PageHeader
        title="Auto-Fix Studio"
        description="Scans traces with judges and detectors, proposes a code fix for each problem, and opens a pull request once you approve."
      />

      {/* ── Remediation Context Strip ── */}
      {isRemediationMode && !showFleetScanner ? (
        <div className="rounded-lg border border-border bg-card overflow-hidden">
          {/* Source banner: where these findings came from */}
          {fromTokenEfficiency && (
            <div className="flex items-center gap-2 border-b border-warning/20 bg-warning/20 px-4 py-2 tnum text-xs text-warning">
              <Zap className="size-3.5 text-warning shrink-0" />
              <span><span className="font-bold text-warning">Bridged from token efficiency agent</span> — findings pre-loaded, token efficiency detectors auto-selected</span>
            </div>
          )}
          {/* Main context row */}
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            {/* Left: labeled context items */}
            <div className="flex flex-wrap items-center gap-4 tnum text-xs">
              <div className="flex flex-col gap-0.5">
                <span className="text-xs text-muted-foreground/60">Trace under analysis</span>
                <code className="rounded bg-elevated px-2 py-0.5 text-xs font-semibold text-foreground border border-border/60">
                  {(targetTraceId || inboundTraceId || bulkBridgeTraceId || "").slice(0, 20)}&hellip;
                </code>
              </div>
              <div className="flex flex-col gap-0.5">
                <span className="text-xs text-muted-foreground/60">GitOps target</span>
                <span className="flex items-center gap-1 text-primary">
                  <GitBranch className="size-3 text-primary" />
                  <code className="font-semibold">{gitopsStatus?.target_repo || "main"}</code>
                </span>
              </div>
              <div className="flex flex-col gap-0.5">
                <span className="text-xs text-muted-foreground/60">Findings queued</span>
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-warning">
                  <Zap className="size-3" />
                  {cards.length} finding{cards.length !== 1 ? "s" : ""}
                  {bulkBridgeIssues && bulkBridgeIssues.length > 0 && (
                    <span className="text-muted-foreground font-normal ml-1">
                      ({bulkBridgeIssues.filter((_: any, i: number) => !!gitopsCardStates[`card_${i}`]?.result).length}/{bulkBridgeIssues.length} resolved)
                    </span>
                  )}
                </span>
              </div>
            </div>

            {/* Right: primary actions */}
            <div className="flex items-center gap-2 flex-wrap">
              {bulkCommitResult ? (
                <div className="flex items-center gap-2 text-xs tnum text-success bg-success/30 border border-success/30 rounded-lg px-3 py-1.5">
                  <CheckCircle2 className="size-3.5 text-success" />
                  <span className="font-semibold">PR #{bulkCommitResult.pr_number || "Open"} created</span>
                  {bulkCommitResult.pr_url && (
                    <a href={bulkCommitResult.pr_url} target="_blank" rel="noopener noreferrer" className="underline hover:text-foreground flex items-center gap-1">
                      <ExternalLink className="size-3" /> View
                    </a>
                  )}
                  <PrCiStatus prNumber={bulkCommitResult.pr_number} />
                </div>
              ) : bulkBridgeIssues && bulkBridgeIssues.length > 0 && bulkBridgeIssues.every((_: any, i: number) => !!gitopsCardStates[`card_${i}`]?.result) ? (
                <Can permission="autofix:approve">
                  <button
                    id="bulk-commit-all-btn"
                    onClick={handleBulkCommitAll}
                    disabled={bulkCommitting}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-success hover:bg-success text-primary-foreground px-4 py-2 text-xs font-bold shadow transition-all disabled:opacity-60 cursor-pointer"
                  >
                    {bulkCommitting ? <><RefreshCw className="size-3.5 animate-spin" /> Committing&hellip;</> : <><GitPullRequest className="size-3.5" /> Commit all &amp; open PR</>}
                  </button>
                </Can>
              ) : bulkBridgeIssues && bulkBridgeIssues.length > 0 && cards.slice(0, bulkBridgeIssues.length).some((_: any, i: number) => !gitopsCardStates[`card_${i}`]?.proposal && !gitopsCardStates[`card_${i}`]?.proposing) ? (
                <Can permission="autofix:run">
                  <button
                    onClick={handleProposeAllBulk}
                    disabled={cards.slice(0, bulkBridgeIssues.length).some((_: any, i: number) => gitopsCardStates[`card_${i}`]?.proposing)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-primary hover:opacity-90 text-primary-foreground px-4 py-2 text-xs font-bold shadow transition-all cursor-pointer disabled:opacity-50"
                  >
                    {cards.slice(0, bulkBridgeIssues.length).some((_: any, i: number) => gitopsCardStates[`card_${i}`]?.proposing) ? <><RefreshCw className="size-3.5 animate-spin" /> Proposing&hellip;</> : <><Sparkles className="size-3.5" /> Propose fixes for all</>}
                  </button>
                </Can>
              ) : null}
              {cards.length > 1 && !isBatchMode && (
                <Can permission="autofix:run">
                  <button
                    id="run-all-vibe-header-btn"
                    onClick={handleRunAllVibeOneByOne}
                    disabled={isSequentialVibeRunning}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-primary/40 bg-primary/20 hover:bg-primary/30 text-primary px-3 py-2 tnum text-xs font-semibold transition-all disabled:opacity-60 cursor-pointer"
                  >
                    {isSequentialVibeRunning ? <><RefreshCw className="size-3.5 animate-spin text-primary" /> Fixing {((sequentialVibeIndex ?? 0) + 1)}/{cards.length}&hellip;</> : <><Bot className="size-3.5 text-primary" /> Run all Vibe agents</>}
                  </button>
                </Can>
              )}
              <button
                onClick={() => setShowFleetScanner(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated hover:bg-muted text-muted-foreground hover:text-foreground px-3 py-2 tnum text-xs transition-colors cursor-pointer"
              >
                <Sliders className="size-3.5" /> Scan other traces
              </button>
            </div>
          </div>
        </div>
      ) : (
        <>
          {/* Switch back banner if in remediation mode but toggled fleet scanner */}
          {isRemediationMode && showFleetScanner && (
            <div className="flex items-center justify-between rounded-lg border border-border bg-elevated px-4 py-2.5 text-xs tnum">
              <span className="text-muted-foreground">
                Scanning other traces. {cards.length} fix{cards.length === 1 ? "" : "es"} still queued for trace{" "}
                <code className="text-foreground font-semibold">{(targetTraceId || inboundTraceId || "").slice(0, 16)}...</code>
              </span>
              <button
                onClick={() => setShowFleetScanner(false)}
                className="text-accent-foreground hover:underline font-semibold flex items-center gap-1 cursor-pointer"
              >
                Back to the queued fixes <ArrowRight className="size-3" />
              </button>
            </div>
          )}

          {/* ── Scan ──
              One sentence says what will be scanned with the current settings, one
              button starts it, and everything adjustable sits behind "Options". */}
          <section className="rounded-lg border bg-card">
            <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 p-4">
              <p className="min-w-0 flex-1 text-[13px] leading-relaxed text-muted-foreground">
                Scan{" "}
                <span className="text-foreground">
                  {targetTraceId.trim()
                    ? `trace ${targetTraceId.trim().slice(0, 12)}…`
                    : `the ${traceCount} most recent ${
                        statusFilter === "error" ? "failed " : statusFilter === "ok" ? "successful " : ""
                      }traces`}
                </span>
                {!targetTraceId.trim() && serviceFilter.trim() && (
                  <>
                    {" "}
                    of workflows matching <span className="text-foreground">“{serviceFilter.trim()}”</span>
                  </>
                )}{" "}
                with{" "}
                <span className="text-foreground">
                  {evaluationPackage === "full_suite"
                    ? "all 16 evaluators (8 judges, 8 detectors)"
                    : evaluationPackage === "generic_quality"
                      ? "the 8 quality judges"
                      : evaluationPackage === "token_efficiency"
                        ? "the 8 token detectors"
                        : `${selectedJudgeIds.length + selectedDetectorIds.length} selected evaluators`}
                </span>
                .
              </p>
              <div className="flex shrink-0 items-center gap-2">
                <ReadOnlyNote permission="evaluations:run">Your role cannot run a scan.</ReadOnlyNote>
                <button
                  onClick={() => setShowScanOptions((v) => !v)}
                  aria-expanded={showScanOptions}
                  className={btnGhost}
                >
                  <Sliders className="size-3.5" />
                  Options
                  <ChevronDown className={cn("size-3.5 transition-transform", showScanOptions && "rotate-180")} />
                </button>
                <Can permission="evaluations:run">
                  <button onClick={handleRunBatch} disabled={batchEvalMutation.isPending} className={btnPrimary}>
                    {batchEvalMutation.isPending ? (
                      <>
                        <RefreshCw className="size-3.5 animate-spin" /> Scanning…
                      </>
                    ) : (
                      <>
                        <Play className="size-3.5" /> {batchResult ? "Scan again" : "Run scan"}
                      </>
                    )}
                  </button>
                </Can>
              </div>
            </div>

            {showScanOptions && (
              <div className="space-y-4 border-t p-4">
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="block text-xs text-muted-foreground">
                    How many traces
                    <select
                      value={traceCount}
                      onChange={(e) => setTraceCount(Number(e.target.value))}
                      className={cn(inputCls, "mt-1 block w-full")}
                    >
                      <option value={2}>2 (quick test)</option>
                      <option value={5}>5</option>
                      <option value={10}>10 (default)</option>
                      <option value={20}>20</option>
                    </select>
                  </label>
                  <label className="block text-xs text-muted-foreground">
                    Trace status
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className={cn(inputCls, "mt-1 block w-full")}
                    >
                      <option value="all">All traces</option>
                      <option value="error">Failed only</option>
                      <option value="ok">Success only</option>
                    </select>
                  </label>
                  <label className="block text-xs text-muted-foreground">
                    Workflow name contains
                    <input
                      type="text"
                      placeholder="Any workflow"
                      value={serviceFilter}
                      onChange={(e) => setServiceFilter(e.target.value)}
                      className={cn(inputCls, "mt-1 block w-full")}
                    />
                  </label>
                  <label className="block text-xs text-muted-foreground">
                    One specific trace
                    <input
                      type="text"
                      placeholder="Trace ID (optional)"
                      value={targetTraceId}
                      onChange={(e) => setTargetTraceId(e.target.value)}
                      className={cn(inputCls, "mt-1 block w-full font-mono text-xs")}
                    />
                  </label>
                </div>

                <div>
                  <div className="mb-1.5 text-xs text-muted-foreground">Evaluators</div>
                  <div className="flex flex-wrap items-center gap-2">
                    {(
                      [
                        ["full_suite", "All 16"],
                        ["generic_quality", "Quality judges (8)"],
                        ["token_efficiency", "Token detectors (8)"],
                      ] as const
                    ).map(([value, label]) => (
                      <button
                        key={value}
                        type="button"
                        onClick={() => setEvaluationPackage(value)}
                        aria-pressed={evaluationPackage === value}
                        className={cn(
                          btnGhost,
                          "h-7 px-2.5 text-xs",
                          evaluationPackage === value
                            ? "border-primary/60 text-accent-foreground"
                            : "text-muted-foreground",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => {
                        setEvaluationPackage("custom");
                        setShowEvaluatorsModal(true);
                      }}
                      aria-pressed={evaluationPackage === "custom"}
                      className={cn(
                        btnGhost,
                        "h-7 px-2.5 text-xs",
                        evaluationPackage === "custom"
                          ? "border-primary/60 text-accent-foreground"
                          : "text-muted-foreground",
                      )}
                    >
                      <Settings2 className="size-3" />
                      {evaluationPackage === "custom"
                        ? `Custom (${selectedJudgeIds.length + selectedDetectorIds.length})`
                        : "Choose individually…"}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* What a scan does and does not write, before it starts. */}
            <div className="flex items-start gap-2 border-t px-4 py-3 text-xs leading-relaxed text-muted-foreground">
              <GitBranch className="mt-0.5 size-3.5 shrink-0 text-subtle" />
              <p>
                A scan reads traces and runs the evaluators; it writes nothing.{" "}
                {gitopsStatus?.repo_accessible && gitopsStatus.target_repo ? (
                  <>
                    Code is committed to{" "}
                    <span className="font-mono text-[11px] text-foreground">{gitopsStatus.target_repo}</span> only
                    when you click “Approve &amp; commit” on a fix, and a pull request is opened only when you ask
                    for one.
                  </>
                ) : (
                  <>No repository is connected, so fixes can be proposed and reviewed but not committed.</>
                )}{" "}
                A fix for the instructions of a Mistral agent is a recommendation only. The app does not change the
                agent.
                {fixAgentStatus?.agent_name && (
                  <>
                    {" "}
                    Fixes are drafted by <span className="text-foreground">{fixAgentStatus.agent_name}</span>.
                  </>
                )}
              </p>
            </div>
          </section>

          {/* ── KPI Metrics Bar ── */}
          {batchResult && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <PanelCard className="p-4 border-l-4 border-l-[var(--primary)]">
                <div className="text-xs tnum text-muted-foreground">
                  Scanned traces
                </div>
                <div className="mt-1 text-2xl font-bold tnum text-foreground">{totalScanned}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {evaluationPackage === "token_efficiency" || fromTokenEfficiency
                    ? "Evaluated across 8 Token Efficiency Detectors"
                    : evaluationPackage === "generic_quality"
                      ? "Evaluated across 8 workspace judges"
                      : evaluationPackage === "custom"
                        ? `Evaluated across ${selectedJudgeIds.length + selectedDetectorIds.length} custom evaluators`
                        : "Evaluated across 16 evaluators (8 Judges + 8 Detectors)"}
                </div>
              </PanelCard>

              <PanelCard className={`p-4 border-l-4 ${anomaliesCount > 0 ? "border-l-rose-500" : "border-l-emerald-500"}`}>
                <div className="text-xs tnum text-muted-foreground">
                  Issues detected
                </div>
                <div className="mt-1 text-2xl font-bold tnum text-foreground flex items-center gap-2">
                  {anomaliesCount}
                  {anomaliesCount > 0 ? (
                    <AlertTriangle className="size-5 text-destructive" />
                  ) : (
                    <CheckCircle2 className="size-5 text-success" />
                  )}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {anomaliesCount > 0 ? "Triggered surgical fix synthesis" : "All workflow checks passed"}
                </div>
              </PanelCard>

              <PanelCard className="p-4 border-l-4 border-l-indigo-500">
                <div className="text-xs tnum text-muted-foreground">
                  Auto-Fix proposals ready
                </div>
                <div className="mt-1 text-2xl font-bold font-mono text-foreground">{cards.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">Autonomous surgical patches</div>
              </PanelCard>

              <PanelCard className="p-4 border-l-4 border-l-purple-500">
                <div className="text-xs tnum text-muted-foreground">
                  Self-healing engine
                </div>
                <div className="mt-1 text-base font-semibold tnum text-foreground flex items-center gap-1.5">
                  <Bot className="size-4 text-primary" /> Mistral AI active
                </div>
                <div className="mt-1 text-xs text-muted-foreground">1-click agent API &amp; GitHub PRs</div>
              </PanelCard>
            </div>
          )}
        </>
      )}

      {/* ── Error Banner ── */}
      {batchEvalMutation.isError && (
        <PanelCard className="p-4 bg-destructive/20 border border-destructive/40 rounded-lg flex items-center gap-3">
          <AlertTriangle className="size-5 text-destructive shrink-0" />
          <div className="space-y-0.5 tnum text-xs">
            <div className="font-bold text-destructive">Auto-Fix scan failed</div>
            <div className="text-destructive/90">
              {batchEvalMutation.error?.message || "An unexpected error occurred during evaluation."}
            </div>
          </div>
        </PanelCard>
      )}

      {/* ── Empty State ── */}
      {reports.length === 0 && cards.length === 0 && !batchEvalMutation.isPending && (
        <div className="rounded-lg border border-dashed px-6 py-12 text-center">
          <h3 className="text-[13px] font-medium">No scan results yet</h3>
          <p className="mx-auto mt-1 max-w-lg text-xs leading-relaxed text-muted-foreground">
            Run a scan above to check recent traces. Or start from a known problem: open a cluster on{" "}
            <Link to="/clusters" className="text-accent-foreground hover:underline">
              Anomalies
            </Link>{" "}
            or a finding on{" "}
            <Link to="/tokens" className="text-accent-foreground hover:underline">
              Token economics
            </Link>{" "}
            and choose Auto-fix — it opens here with that trace already selected.
          </p>
        </div>
      )}

      {/* Sequential Vibe Runner Live Progress & Console */}
      {(isSequentialVibeRunning || showSequentialConsole) && sequentialVibeLogs.length > 0 && (
        <div className="rounded-lg border border-primary/50 bg-primary/40 p-4 tnum text-xs space-y-2.5 shadow-lg">
          <div className="flex items-center justify-between gap-2 border-b border-primary/40 pb-2">
            <div className="flex items-center gap-2">
              <Bot className="size-4 text-primary" />
              <span className="font-bold text-primary">
                {isSequentialVibeRunning
                  ? `Sequential Vibe Auto-Fix engine: running agent ${((sequentialVibeIndex ?? 0) + 1)} of ${cards.length}`
                  : "Sequential Vibe Auto-Fix engine: finished"}
              </span>
            </div>
            <button
              onClick={() => setShowSequentialConsole(false)}
              className="rounded p-1 text-primary hover:text-primary transition-colors cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          </div>
          <div className="max-h-48 overflow-y-auto rounded-lg bg-background/60 p-3 text-[11px] font-mono text-primary/90 space-y-1 select-text">
            {sequentialVibeLogs.map((logLine, lIdx) => (
              <div key={lIdx} className="leading-relaxed whitespace-pre-wrap">{logLine}</div>
            ))}
          </div>
        </div>
      )}

      {/* ── Actionable Auto-Fix Cards Section ── */}
      {cards.length > 0 && (
        <div className="space-y-5">
          <div className="space-y-1 pb-2 border-b border-border">
            <div className="flex items-center gap-2">
              <Sparkles className="size-5 text-accent-foreground" />
              <h2 className="text-lg font-bold tracking-tight text-foreground tnum">
                {isBatchMode
                  ? `${cards.length} Inefficiencies Consolidated by Target File`
                  : `${cards.length > 1 ? `${cards.length} Issues` : "Issue"} Detected — Autonomous Remediation Ready`}
              </h2>
            </div>
            <p className="font-sans text-[12px] text-muted-foreground pl-7">
              {isBatchMode
                ? "Multiple issues targeting the same file are consolidated into Master Cards with sub-parts of max 3 issues. Follow the unified 3-step pipeline per file."
                : "Follow the 5-step pipeline on each card: Propose a fix, verify it with the Vibe agent, then apply and open a PR."}
            </p>
          </div>

          {/* Master Cards Container (when in Batch Mode) vs Single Fix Grid */}
          {isBatchMode ? (
            <div className="space-y-6">
              {Object.entries(effectiveFileGroups).map(([groupKey, grp]) => (
                <MasterCardFileGroup
                  key={groupKey}
                  groupKey={groupKey}
                  targetFile={grp.targetFile}
                  cardIndices={grp.cardIndices}
                  groupVerifying={grp.groupVerifying}
                  groupVerifyLogs={grp.groupVerifyLogs}
                  groupVerification={grp.groupVerification}
                  groupResult={grp.groupResult}
                  groupError={grp.groupError}
                  cards={cards}
                  gitopsCardStates={gitopsCardStates}
                  onVerifyGroup={handleVerifyFileGroup}
                  onProposeBatch={handleProposeAllBulk}
                  onApplyAll={handleBulkCommitAll}
                  isProposingBatch={cards.slice(0, bulkBridgeIssues?.length || 0).some((_, i) => gitopsCardStates[`card_${i}`]?.proposing)}
                  bulkCommitResult={bulkCommitResult}
                  bulkCommitting={bulkCommitting}
                  humanizeCategory={humanizeCategory}
                  toDisplayText={toDisplayText}
                />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-6">
            {/* When in multi-bulk mode, only render the active finding card */}
            {renderedFindingCards.map(({ card, idx }) => {
              const cardKey = `card_${idx}`;

              const gitopsState = gitopsCardStates[cardKey];
              const gitopsProposing = gitopsState?.proposing ?? false;
              const gitopsProposal = gitopsState?.proposal;
              const gitopsApplying = gitopsState?.applying ?? false;
              const gitopsResult = gitopsState?.result;
              const gitopsError = gitopsState?.error;
              const gitopsGeneratingPr = gitopsState?.generating_pr ?? false;
              const gitopsPrResult = gitopsState?.pr_result;
              const gitopsPrError = gitopsState?.pr_error;
              const currentTab = cardTabs[cardKey] || "diff";
              const catInfo = humanizeCategory(card.anomaly_category);
              const matchingReport = reports.find((r) => r.execution_id === card.trace_id);
              const targetFile = gitopsProposal?.target_file || (card as any).target_file || (card.patch_proposal as any)?.target_file || "";
              const isAgentCard = Boolean(
                isCloudAgentId(card.target_agent_id) ||
                isCloudAgentId(gitopsProposal?.target_agent_id) ||
                (targetFile && String(targetFile).startsWith("agent:"))
              );
              const realDiff = (gitopsCardStates[cardKey]?.verification as any)?.unified_diff || (gitopsCardStates[cardKey]?.verification as any)?.code_patch?.diff || "";
              const hasRealDiff = Boolean(
                realDiff &&
                realDiff.trim() &&
                !realDiff.includes("Code is up-to-date") &&
                !realDiff.includes("no textual changes detected")
              );

              // Stage calculation for progress bar
              const agentFixStatus = agentFixRecords[cardKey]?.status;
              const stage = isAgentCard
                ? agentFixStatus === "evaluated" || agentFixStatus === "applied" || agentFixStatus === "rolled_back"
                  ? 5
                  : agentFixStatus === "evaluating"
                  ? 3
                  : agentFixStatus
                  ? 2
                  : 1
                : gitopsResult
                ? (gitopsCardStates[cardKey]?.pr_result ? 5 : 4)
                : gitopsCardStates[cardKey]?.verification?.overall_passed
                ? 3
                : gitopsCardStates[cardKey]?.verifying
                ? 3
                : gitopsProposal
                ? 2
                : 1;

              const stages = isAgentCard
                ? [
                    { n: 1, label: "Diagnose", sub: "Judge defect", icon: <AlertTriangle className="size-3" /> },
                    { n: 2, label: "Candidates", sub: "Original + A + B", icon: <Sparkles className="size-3" /> },
                    { n: 3, label: "Evaluate", sub: "Metric matrix or DSPy", icon: <Bot className="size-3" /> },
                    { n: 4, label: "Recommend", sub: "Tested instruction ready", icon: <ShieldCheck className="size-3" /> },
                  ]
                : [
                    { n: 1, label: "Diagnose", sub: "What failed & why", icon: <AlertTriangle className="size-3" /> },
                    { n: 2, label: "Propose", sub: "AI reads repo & plans fix", icon: <Sparkles className="size-3" /> },
                    { n: 3, label: "Vibe fix", sub: "Agent patches code & tests", icon: <Terminal className="size-3" /> },
                    { n: 4, label: "Apply", sub: "Commit to dev branch", icon: <ShieldCheck className="size-3" /> },
                    { n: 5, label: "PR", sub: "Open pull request", icon: <GitPullRequest className="size-3" /> },
                  ];

              return (
                <PanelCard
                  key={idx}
                  className="overflow-hidden border border-border bg-elevated rounded-lg shadow-lg"
                >
                  {/* ── Stage Pipeline Progress Bar — shows current step, what's done, what's next ── */}
                  <div className="border-b border-border/60 bg-card/50">
                    <div className="flex items-stretch">
                      {stages.map((s) => {
                        const isActive = stage === s.n;
                        const isDone = stage > s.n;
                        return (
                          <div
                            key={s.n}
                            className={`flex-1 flex flex-col items-center justify-center gap-0.5 py-3 px-2 transition-all border-r last:border-r-0 border-border/40 ${
                              isDone
                                ? "bg-success/20 text-success"
                                : isActive
                                ? "bg-primary/10 text-accent-foreground border-b-2 border-b-[var(--primary)] -mb-px"
                                : "text-muted-foreground/35"
                            }`}
                          >
                            <div className="flex items-center gap-1.5">
                              {isDone ? (
                                <CheckCircle2 className="size-4 text-success" />
                              ) : (
                                <span className={`grid size-5 place-items-center rounded-full text-xs font-bold shrink-0 ${
                                  isActive ? "bg-primary text-primary-foreground" : "bg-muted/60 text-muted-foreground/40"
                                }`}>{s.n}</span>
                              )}
                              <span className={`hidden sm:inline tnum text-xs font-semibold`}>{s.label}</span>
                            </div>
                            <span className={`hidden md:inline font-sans text-xs leading-tight text-center ${
                              isDone ? "text-success" : isActive ? "text-accent-foreground/80" : "text-muted-foreground/30"
                            }`}>{(s as any).sub}</span>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* ── File-Group Consolidated Banner ── */}
                  {(() => {
                    const grpKey = cardFileGroupKey(idx);
                    if (!grpKey) return null;
                    const grp = fileGroupMap[grpKey];
                    if (!grp || grp.cardIndices.length < 2) return null;
                    const shortFile = grpKey.split("/").pop() || grpKey;
                    const groupVerifying = grp.groupVerifying ?? false;
                    const groupDone = grp.cardIndices.every((ci) => !!gitopsCardStates[`card_${ci}`]?.result);
                    const allHaveProposals = grp.cardIndices.every((ci) => !!gitopsCardStates[`card_${ci}`]?.proposal);
                    const anyVerified = grp.cardIndices.some((ci) => !!gitopsCardStates[`card_${ci}`]?.verification);
                    return (
                      <div className="border-b border-primary/40 bg-primary/30 px-5 py-3 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-xs font-mono text-primary font-semibold">
                            <Layers className="size-3.5 text-primary" />
                            <span>File group: <code className="text-primary">{shortFile}</code></span>
                            <span className="rounded-full bg-primary/60 px-2 py-0.5 text-xs text-primary">
                              {grp.cardIndices.length} errors consolidated into one file
                            </span>
                          </div>
                          {/* Group Vibe CTA — only show once proposals exist */}
                          {allHaveProposals && !groupDone && (
                            <Can permission="autofix:run">
                              <button
                                type="button"
                                disabled={groupVerifying}
                                onClick={() => handleVerifyFileGroup(grpKey)}
                                className="inline-flex items-center gap-1.5 rounded-lg border border-primary/40 bg-primary/20 hover:bg-primary/30 text-primary px-3 py-1 text-xs tnum font-semibold transition-colors disabled:opacity-50 cursor-pointer"
                              >
                                {groupVerifying ? (
                                  <><RefreshCw className="size-3 animate-spin" /> Running Vibe for All {grp.cardIndices.length} Errors…</>
                                ) : anyVerified ? (
                                  <><RefreshCw className="size-3" /> Re-Run Vibe for All {grp.cardIndices.length} Errors</>
                                ) : (
                                  <><Terminal className="size-3" /> Run Vibe Agent for All {grp.cardIndices.length} Errors in File</>
                                )}
                              </button>
                            </Can>
                          )}
                          {groupDone && (
                            <span className="inline-flex items-center gap-1 text-xs tnum text-success">
                              <CheckCircle2 className="size-3.5 text-success" /> All errors in file verified &amp; applied
                            </span>
                          )}
                        </div>
                        {/* Sibling error pills */}
                        <div className="flex flex-wrap gap-1.5">
                          {grp.cardIndices.map((ci) => {
                            const sibCard = cards[ci];
                            if (!sibCard) return null;
                            const sibState = gitopsCardStates[`card_${ci}`];
                            const sibActive = ci === idx;
                            const sibDone = Boolean(sibState?.result);
                            const sibVerified = Boolean(sibState?.verification);
                            return (
                              <button
                                key={ci}
                                type="button"
                                onClick={() => setActiveBulkFindingIdx(ci)}
                                className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs tnum font-semibold border transition-all cursor-pointer ${
                                  sibActive
                                    ? "bg-primary/15 border-primary/60 text-accent-foreground"
                                    : sibDone
                                    ? "bg-success/30 border-success/40 text-success"
                                    : sibVerified
                                    ? "bg-info/30 border-info/40 text-info"
                                    : "bg-primary/30 border-primary/40 text-primary hover:border-primary"
                                }`}
                              >
                                {sibDone ? <CheckCircle2 className="size-2.5" />
                                  : sibVerified ? <ShieldCheck className="size-2.5" />
                                  : <span className="size-2.5 inline-flex items-center justify-center rounded-full bg-primary text-xs">{ci + 1}</span>}
                                <span className="truncate max-w-[100px]">{sibCard.failing_component}</span>
                              </button>
                            );
                          })}
                        </div>
                        {/* Live group vibe log tail */}
                        {groupVerifying && grp.groupVerifyLogs && grp.groupVerifyLogs.length > 0 && (
                          <div className="rounded bg-background/40 p-2 max-h-24 overflow-y-auto text-xs tnum text-primary/80 space-y-0.5">
                            {grp.groupVerifyLogs.slice(-6).map((l, li) => (
                              <div key={li} className="leading-snug">{l}</div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })()}

                  {isAgentCard ? (
                    <div className="p-5">
                      <AgentInstructionEvalCard
                        card={{ ...card, target_agent_id: card.target_agent_id || gitopsProposal?.target_agent_id || null }}
                        evalSummary={matchingReport?.evaluation_summary ?? []}
                        initialFixId={gitopsProposal?.agent_fix_id}
                        onRecordChange={(rec) =>
                          setAgentFixRecords((prev) => (prev[cardKey] === rec ? prev : { ...prev, [cardKey]: rec }))
                        }
                      />
                    </div>
                  ) : (
                    <div className="p-5 space-y-4">
                  {/* 1. Header: Component, Issue Category, File & Wasted Tokens */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className={`rounded-md px-2.5 py-0.5 tnum text-xs font-bold border ${catInfo.tagClass}`}>
                          {catInfo.label}
                        </span>
                        <span className="font-mono text-xs text-muted-foreground">
                          Trace: <code className="text-foreground">{card.trace_id.slice(0, 16)}...</code>
                        </span>
                        {(card as any).is_token_efficiency && (card as any).wasted_tokens > 0 && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs tnum font-bold bg-warning/15 text-warning border border-warning/30">
                            🪙 {(card as any).wasted_tokens.toLocaleString()} tokens wasted
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2 text-sm font-bold text-foreground tnum">
                        <Cpu className="size-4 text-accent-foreground" />
                        <span>Component: <span className="text-accent-foreground">{card.failing_component}</span></span>
                        {targetFile && (
                          <span className="text-xs font-normal text-muted-foreground flex items-center gap-1 ml-1">
                            <FileCode className="size-3 text-accent-foreground" />
                            <code>{targetFile}</code>
                          </span>
                        )}
                      </div>
                    </div>
                    {/* Saved status from Auto-Fix history: survives a reload, unlike the card's own state */}
                    {(() => {
                      const cardFix = latestFixFor(fixHistory, card.trace_id, card.failing_component, card.anomaly_category);
                      if (!cardFix) return null;
                      return (
                        <Link
                          to="/autofix-history"
                          search={{ status: undefined, record: cardFix.id }}
                          title="Open this fix's history"
                          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-2 py-1 text-xs text-muted-foreground hover:text-foreground"
                        >
                          <History className="size-3" /> History
                          <FixStatusPill status={cardFix.status} />
                          {cardFix.attempts > 1 && <span className="tnum">· attempt {cardFix.attempts}</span>}
                        </Link>
                      );
                    })()}
                  </div>

                  {/* 2. Top Summary Box: Verbal Diagnosis vs Actionable Fix */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-0 rounded-lg overflow-hidden border border-border/60 text-xs">
                    <div className="p-3.5 space-y-1.5 bg-destructive/20 border-r border-border/60">
                      <div className="flex items-center gap-1.5 tnum font-bold text-xs" style={{color: "#f87171"}}>
                        <AlertTriangle className="size-3.5" /> ⚠ Diagnosis (What Failed)
                      </div>
                      <p className="text-destructive/80 font-sans text-xs leading-relaxed">
                        {toDisplayText((card as any).verbal_diagnosis || card.diagnosis?.root_cause || card.diagnosis?.summary, "Anomaly detected during trace execution.")}
                      </p>
                    </div>
                    <div className="p-3.5 space-y-1.5 bg-success/20">
                      <div className="flex items-center gap-1.5 tnum font-bold text-xs" style={{color: "#34d399"}}>
                        <CheckCircle2 className="size-3.5" /> ✦ Proposed Remediation Strategy
                      </div>
                      <p className="text-success/80 font-sans text-xs leading-relaxed">
                        {toDisplayText((card as any).verbal_fix || card.diagnosis?.actionable_suggestion || card.patch_proposal?.summary, "Apply surgical patch to optimize execution.")}
                      </p>
                    </div>
                  </div>

                  {/* 3. Progressive Tabs */}
                  <div className="space-y-3">
                    <div className="flex items-center justify-between border-b border-border/80 pb-0">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setCardTabs((prev) => ({ ...prev, [cardKey]: "diff" }))}
                          className={`flex items-center gap-1.5 px-3 py-2 font-mono text-xs font-semibold border-b-2 -mb-[1px] transition-colors cursor-pointer ${
                            currentTab === "diff"
                              ? "border-primary text-accent-foreground"
                              : "border-transparent text-muted-foreground hover:text-foreground"
                          }`}
                        >
                          {hasRealDiff ? (
                            <>
                              <Code2 className="size-3.5 text-success" />
                              <span>Real Git diff (Vibe workspace)</span>
                              <span className="text-xs rounded-full bg-success/80 text-success border border-success/60 px-1.5 py-0.2 ml-0.5">
                                Patched
                              </span>
                            </>
                          ) : (
                            <>
                              <FileText className="size-3.5 text-accent-foreground" />
                              <span>Remediation directive</span>
                            </>
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => setCardTabs((prev) => ({ ...prev, [cardKey]: "verification" }))}
                          className={`flex items-center gap-1.5 px-3 py-2 tnum text-xs font-semibold border-b-2 -mb-[1px] transition-colors cursor-pointer ${
                            currentTab === "verification"
                              ? "border-primary text-accent-foreground"
                              : "border-transparent text-muted-foreground hover:text-foreground"
                          }`}
                        >
                          <TestTube className="size-3.5" /> Tests &amp; verification
                          {gitopsCardStates[cardKey]?.verification?.overall_passed && (
                            <CheckCircle2 className="size-3 text-success ml-0.5" />
                          )}
                          {gitopsCardStates[cardKey]?.verifying && (
                            <RefreshCw className="size-3 animate-spin text-accent-foreground ml-0.5" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => setCardTabs((prev) => ({ ...prev, [cardKey]: "logs" }))}
                          className={`flex items-center gap-1.5 px-3 py-2 font-mono text-xs font-semibold border-b-2 -mb-[1px] transition-colors cursor-pointer ${
                            currentTab === "logs"
                              ? "border-primary text-primary"
                              : "border-transparent text-muted-foreground hover:text-foreground"
                          }`}
                        >
                          <Terminal className="size-3.5" /> Execution logs
                          {(gitopsCardStates[cardKey]?.verifyStreamLogs?.length || 0) > 0 && (
                            <span className="text-xs rounded-full bg-primary/60 px-1.5 text-primary">
                              {gitopsCardStates[cardKey]?.verifyStreamLogs?.length}
                            </span>
                          )}
                        </button>
                      </div>

                      {matchingReport && (
                        <button
                          type="button"
                          onClick={() => setSelectedJudgeReport(matchingReport)}
                          className="text-xs tnum text-muted-foreground hover:text-foreground flex items-center gap-1 py-1 px-2 cursor-pointer"
                        >
                          <Gavel className="size-3 text-warning" /> View detectors details
                        </button>
                      )}
                    </div>

                    {/* Tab 1: Code Diff & Remediation Directive */}
                    {currentTab === "diff" && (
                      <div className="space-y-3 font-mono text-xs pt-1">
                        {hasRealDiff ? (
                          <>
                            {/* Real Unified Git Diff generated by Vibe CLI in Workspace */}
                            <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg bg-background/40 border border-success/40">
                              <div className="flex items-center gap-2 text-xs flex-wrap">
                                <span className="text-muted-foreground">Target file:</span>
                                <code className="text-accent-foreground font-bold bg-primary/15 px-1.5 py-0.5 rounded border border-primary/30">
                                  {targetFile || gitopsProposal?.target_file || "src/examples/ecommerce_claims/activities.py"}
                                </code>
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-mono font-semibold bg-success/15 text-success border border-success/30">
                                  <CheckCircle2 className="size-3 text-success" /> Real Git diff generated by Vibe workspace agent
                                </span>
                              </div>
                              <button
                                onClick={() => handleCopy(realDiff, `diff_${cardKey}`)}
                                className="flex items-center gap-1 text-xs text-foreground hover:text-foreground px-2.5 py-1 rounded bg-muted/80 border border-border transition-colors cursor-pointer"
                              >
                                {copiedKey === `diff_${cardKey}` ? <Check className="size-3 text-success" /> : <Copy className="size-3" />}
                                {copiedKey === `diff_${cardKey}` ? "Copied diff" : "Copy Git diff"}
                              </button>
                            </div>

                            {/* Unified Diff Viewer */}
                            <div className="rounded-lg border border-border bg-background overflow-hidden shadow-inner">
                              <div className="flex items-center justify-between px-3 py-1.5 bg-card/80 border-b border-border text-xs text-muted-foreground">
                                <div className="flex items-center gap-1.5">
                                  <Code2 className="size-3.5 text-success" />
                                  <span className="font-semibold text-foreground">Unified Git diff</span>
                                  <span className="text-subtle">({realDiff.split("\n").length} lines)</span>
                                </div>
                                <span className="text-xs text-muted-foreground font-sans">
                                  Applied autonomously by Mistral Vibe agent
                                </span>
                              </div>
                              <pre className="p-3 text-[11px] overflow-x-auto max-h-80 whitespace-pre font-mono leading-relaxed select-text">
                                {realDiff.split("\n").map((line: string, lineIdx: number) => {
                                  let lineStyle = "text-foreground";
                                  if (line.startsWith("+") && !line.startsWith("+++")) {
                                    lineStyle = "text-success bg-success/40 block px-1 -mx-1 rounded-sm";
                                  } else if (line.startsWith("-") && !line.startsWith("---")) {
                                    lineStyle = "text-destructive bg-destructive/40 block px-1 -mx-1 rounded-sm";
                                  } else if (line.startsWith("@@")) {
                                    lineStyle = "text-accent-foreground font-semibold block px-1 -mx-1 bg-primary/15";
                                  } else if (
                                    line.startsWith("diff ") ||
                                    line.startsWith("index ") ||
                                    line.startsWith("---") ||
                                    line.startsWith("+++")
                                  ) {
                                    lineStyle = "text-muted-foreground font-bold";
                                  }
                                  return (
                                    <span key={lineIdx} className={lineStyle}>
                                      {line}
                                      {"\n"}
                                    </span>
                                  );
                                })}
                              </pre>
                            </div>
                          </>
                        ) : (
                          <>
                            {/* ── Stage 1: No Proposal yet — Action-oriented CTA (no duplicated text) ── */}
                            {!gitopsProposal && !gitopsProposing && (
                              <div className="space-y-3">
                                {/* Agent pipeline preview — what will happen when Propose is clicked */}
                                <div className="rounded-lg border border-border/80 bg-background overflow-hidden">
                                  <div className="px-4 py-2.5 border-b border-border/60 flex items-center gap-2 text-xs tnum text-muted-foreground">
                                    <Bot className="size-3.5 text-accent-foreground" />
                                    <span className="font-semibold text-foreground">Agent pipeline — click "Propose fix" to execute</span>
                                  </div>
                                  <div className="divide-y divide-border/60">
                                    <div className="flex items-start gap-3 p-3.5">
                                      <div className="size-6 rounded-full bg-primary/10 border border-primary/30 flex items-center justify-center shrink-0 mt-0.5">
                                        <span className="text-xs font-bold text-accent-foreground">1</span>
                                      </div>
                                      <div>
                                        <div className="text-xs font-semibold text-foreground mb-0.5">Remediation agent <span className="font-mono text-accent-foreground">(REMEDIATION_AGENT_ID)</span></div>
                                        <div className="text-xs text-subtle leading-relaxed">Diagnoses the failure from the trace and judge results and describes the fix in words. The trace's recorded inputs, LLM calls and exception are collected for the test.</div>
                                      </div>
                                    </div>
                                    <div className="flex items-start gap-3 p-3.5">
                                      <div className="size-6 rounded-full bg-primary/15 border border-primary/30 flex items-center justify-center shrink-0 mt-0.5">
                                        <span className="text-xs font-bold text-accent-foreground">2</span>
                                      </div>
                                      <div>
                                        <div className="text-xs font-semibold text-foreground mb-0.5">Test author (Vibe)</div>
                                        <div className="text-xs text-subtle leading-relaxed">Writes a pytest test that fails on the current code the same way production failed. It runs in a sandbox copy of the repository.</div>
                                      </div>
                                    </div>
                                    <div className="flex items-start gap-3 p-3.5 opacity-50">
                                      <div className="size-6 rounded-full bg-primary/20 border border-primary/30 flex items-center justify-center shrink-0 mt-0.5">
                                        <span className="text-xs font-bold text-primary">3</span>
                                      </div>
                                      <div>
                                        <div className="text-xs font-semibold text-foreground mb-0.5">Fixer (Vibe) and gates</div>
                                        <div className="text-xs text-subtle leading-relaxed">Patches only the target function until the locked test passes, without breaking the repository's tests or earlier Auto-Fix tests. Nothing is committed until you approve.</div>
                                      </div>
                                    </div>
                                  </div>
                                </div>

                                {/* Target file hint */}
                                {(card as any).target_file && (
                                  <div className="flex items-center gap-2 text-[11px] font-mono text-subtle px-1">
                                    <FileCode className="size-3 text-accent-foreground shrink-0" />
                                    <span>Resolved target file:</span>
                                    <code className="text-accent-foreground bg-primary/15 px-1.5 py-0.5 rounded border border-primary/30 truncate max-w-xs">{(card as any).target_file}</code>
                                  </div>
                                )}
                              </div>
                            )}


                            {/* ── Stage 1 loading: proposing ── */}
                            {gitopsProposing && (
                              <div className="flex flex-col items-center justify-center gap-4 py-10 rounded-lg border border-primary/20 bg-primary/5">
                                <div className="relative">
                                  <div className="size-12 rounded-full border-2 border-primary/30 border-t-[var(--primary)] animate-spin" />
                                  <Sparkles className="size-5 text-accent-foreground absolute inset-0 m-auto" />
                                </div>
                                <div className="text-center space-y-1">
                                  <div className="text-sm font-bold text-accent-foreground">Remediation agent running</div>
                                  <div className="text-xs text-muted-foreground">Resolving the target function · diagnosing · collecting the trace replay data…</div>
                                </div>
                                <button
                                  type="button"
                                  onClick={() => setGitopsCardStates((prev) => ({ ...prev, [cardKey]: { proposing: false, error: null } }))}
                                  className="mt-2 inline-flex items-center gap-1 text-xs tnum text-muted-foreground hover:text-foreground underline cursor-pointer"
                                >
                                  <RefreshCw className="size-3" /> Reset / retry card
                                </button>
                              </div>
                            )}

                            {/* ── Stage 2+: Proposal ready — full directive + Vibe button ── */}
                            {gitopsProposal && !gitopsProposing && (
                              <div className="space-y-3">
                                {/* Target file bar */}
                                <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg bg-background/40 border border-border/60">
                                  <div className="flex items-center gap-2 text-xs flex-wrap">
                                    <span className="text-muted-foreground">Target file:</span>
                                    <code className="text-accent-foreground font-bold bg-primary/15 px-1.5 py-0.5 rounded border border-primary/30">
                                      {gitopsProposal.target_file || targetFile || card.failing_component}
                                    </code>
                                    {gitopsProposal.pr_title && (
                                      <>
                                        <span className="text-muted-foreground">•</span>
                                        <span className="text-foreground truncate max-w-md font-sans text-xs">{gitopsProposal.pr_title}</span>
                                      </>
                                    )}
                                  </div>
                                  <div className="flex items-center gap-1 text-xs text-success bg-success/30 border border-success/40 px-2 py-0.5 rounded">
                                    <CheckCircle2 className="size-3" /> Proposal ready
                                  </div>
                                </div>

                                {/* Directive box */}
                                <div className="p-4 rounded-lg bg-background border border-border/80 space-y-3">
                                  <div className="space-y-1.5">
                                    <div className="flex items-center gap-1.5 text-destructive font-bold text-xs">
                                      <AlertTriangle className="size-3.5" /> Verbal diagnosis (root cause)
                                    </div>
                                    <div className="p-3 rounded-lg bg-background/40 border border-destructive/50 text-destructive/90 font-sans text-xs leading-relaxed">
                                      {toDisplayText((gitopsProposal as any).verbal_diagnosis || (gitopsProposal as any).root_cause || (card as any).verbal_diagnosis || card.diagnosis?.root_cause, "Anomaly detected.")}
                                    </div>
                                  </div>
                                  <div className="space-y-1.5">
                                    <div className="flex items-center gap-1.5 text-success font-bold text-xs">
                                      <CheckCircle2 className="size-3.5" /> Actionable verbal directive (remediation instructions)
                                    </div>
                                    <div className="p-3 rounded-lg bg-background/40 border border-success/50 text-success/90 font-sans text-xs leading-relaxed">
                                      {toDisplayText((gitopsProposal as any).verbal_fix || (gitopsProposal as any).remediation_recommendation || (gitopsProposal as any).code_fix?.description || (card as any).verbal_fix, "Apply surgical patch to remediate execution defect.")}
                                    </div>
                                  </div>

                                  {/* Trace replay data the reproduction test is built from */}
                                  {(() => {
                                    const replay = gitopsProposal.replay_summary;
                                    if (!replay) return null;
                                    const rows: Array<[string, React.ReactNode]> = [];
                                    if (replay.failing_span) rows.push(["Failing span", <span className="font-mono">{replay.failing_span}{replay.failing_span_ms ? ` · ${replay.failing_span_ms} ms` : ""}</span>]);
                                    if (replay.exception) rows.push(["Exception", <span className="font-mono text-destructive">{replay.exception}{replay.exception_location?.function ? ` in ${replay.exception_location.function}` : ""}</span>]);
                                    rows.push(["Recorded calls", <span className="tnum">{replay.llm_call_count ?? 0} LLM · {replay.tool_call_count ?? 0} tool</span>]);
                                    if (replay.slowest_child) rows.push(["Slowest step", <span className="font-mono">{replay.slowest_child.name} · {replay.slowest_child.duration_ms} ms</span>]);
                                    if (replay.latency_type) rows.push(["Latency type", <span className="font-mono">{replay.latency_type}</span>]);
                                    if (replay.inputs_excerpt) rows.push(["Inputs", <span className="font-mono break-all">{replay.inputs_excerpt}</span>]);
                                    if (replay.last_llm_output_excerpt) rows.push(["Last LLM output", <span className="font-mono break-all">{replay.last_llm_output_excerpt}</span>]);
                                    return (
                                      <div className="pt-1 space-y-2">
                                        <div className="flex items-center gap-1.5 text-info font-bold text-xs">
                                          <TestTube className="size-3.5" /> Trace replay data (personal data masked)
                                        </div>
                                        <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 rounded-lg border border-border/60 bg-background/40 p-3 text-xs">
                                          {rows.map(([label, value]) => (
                                            <React.Fragment key={label}>
                                              <dt className="text-muted-foreground">{label}</dt>
                                              <dd className="text-foreground min-w-0">{value}</dd>
                                            </React.Fragment>
                                          ))}
                                        </dl>
                                        {(replay.notes?.length ?? 0) > 0 && (
                                          <ul className="text-[11px] text-warning list-disc pl-5">
                                            {replay.notes!.slice(0, 3).map((n) => <li key={n}>{n}</li>)}
                                          </ul>
                                        )}
                                      </div>
                                    );
                                  })()}

                                  {/* Explanatory banner */}
                                  <div className="flex items-start gap-2.5 p-3 rounded-lg bg-info/20 border border-info/30 text-xs text-info/80 font-sans">
                                    <Sparkles className="size-4 text-info shrink-0 mt-0.5" />
                                    <div>
                                      <span className="font-semibold text-info">How verification works: </span>
                                      a Vibe agent first writes a pytest test that fails on the current code the same way production failed, using the recorded trace data. The test is then locked, a second agent patches only <code className="text-accent-foreground font-mono">{gitopsProposal.target_file || card.failing_component}</code>, and the patch must pass that test, the repository's tests and every earlier Auto-Fix test. Nothing is committed until you approve.
                                    </div>
                                  </div>

                                  {/* Vibe Launch CTA — unlocked now that proposal exists */}
                                  <div className="flex items-center justify-end pt-1">
                                    <button
                                      onClick={() => {
                                        setCardTabs((prev) => ({ ...prev, [cardKey]: "verification" }));
                                        handleVerifyGitOpsFix(card, idx);
                                      }}
                                      disabled={gitopsCardStates[cardKey]?.verifying}
                                      className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-primary to-info hover:from-primary hover:to-info text-foreground px-5 py-2.5 tnum text-xs font-bold shadow-lg ring-2 ring-primary/20 hover:ring-primary/40 transition-all cursor-pointer disabled:opacity-50"
                                    >
                                      {gitopsCardStates[cardKey]?.verifying ? (
                                        <>
                                          <RefreshCw className="size-3.5 animate-spin" /> Verifying...
                                        </>
                                      ) : (
                                        <>
                                          <Terminal className="size-3.5" /> Reproduce &amp; fix with tests
                                        </>
                                      )}
                                    </button>
                                  </div>
                                </div>
                              </div>
                            )}
                          </>
                        )}

                        {/* Preventative measures */}
                        {card.preventative_measures && card.preventative_measures.length > 0 && (
                          <div className="p-2.5 rounded-lg bg-card border border-border/50 text-xs text-muted-foreground space-y-1">
                            <div className="font-semibold text-foreground flex items-center gap-1.5">
                              <ShieldCheck className="size-3 text-accent-foreground" /> Preventative guardrails:
                            </div>
                            <ul className="list-disc pl-5 space-y-0.5 text-foreground">
                              {card.preventative_measures.map((pm, pmIdx) => (
                                <li key={pmIdx}>{pm}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Tab 2: Vibe Verification & Tests */}
                    {currentTab === "verification" && (
                      <div className="p-4 rounded-lg bg-background/40 border border-primary/30 space-y-3">
                        <VerificationPanel
                          card={card}
                          cardKey={cardKey}
                          cardState={gitopsCardStates[cardKey]}
                          openTerminalLogs={openTerminalLogs[cardKey] ?? false}
                          onToggleTerminalLogs={() =>
                            setOpenTerminalLogs((prev) => ({
                              ...prev,
                              [cardKey]: !prev[cardKey],
                            }))
                          }
                          onVerify={() => handleVerifyGitOpsFix(card, idx)}
                        />
                      </div>
                    )}

                    {/* Tab 3: Execution Logs */}
                    {currentTab === "logs" && (
                      <div className="space-y-2 tnum text-xs pt-1">
                        <div className="flex items-center justify-between p-2 rounded-lg bg-card/70 border border-border text-xs">
                          <div className="flex items-center gap-2 text-foreground">
                            <Terminal className="size-3.5 text-accent-foreground" />
                            <span>Vibe CLI agent console stream</span>
                          </div>
                          <button
                            onClick={() => {
                              const logs = gitopsCardStates[cardKey]?.verification?.combined_logs ||
                                (gitopsCardStates[cardKey]?.verifyStreamLogs || []).join("\n");
                              handleCopy(logs, `logs_${cardKey}`);
                            }}
                            className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                          >
                            {copiedKey === `logs_${cardKey}` ? <Check className="size-3 text-success" /> : <Copy className="size-3" />}
                            {copiedKey === `logs_${cardKey}` ? "Copied" : "Copy logs"}
                          </button>
                        </div>
                        <div className="p-3 rounded-lg bg-background border border-border text-[11px] text-foreground font-mono overflow-x-auto max-h-72 whitespace-pre-wrap leading-relaxed shadow-inner select-text">
                          {gitopsCardStates[cardKey]?.verification?.combined_logs ||
                            (gitopsCardStates[cardKey]?.verifyStreamLogs || []).join("\n") ||
                            "No execution logs recorded yet. Run Vibe Verification to stream live output."}
                        </div>
                      </div>
                    )}
                  </div>

                  {/* 4. Next Step — single guided action, changes based on current pipeline stage */}
                  <div className="mt-4 rounded-lg border border-border/60 bg-card overflow-hidden">
                    {/* What to do next — label always visible */}
                    <div className="flex items-center justify-between gap-2 px-4 py-2 border-b border-border/40">
                      <div className="flex items-center gap-2">
                        <span className="tnum text-xs text-muted-foreground/60">Next step</span>
                        {!gitopsProposal && !gitopsProposing && (
                          <span className="tnum text-xs text-foreground font-semibold">Have the AI analyze the repo and generate a fix plan</span>
                        )}
                        {gitopsProposing && (
                          <span className="font-mono text-xs text-accent-foreground font-semibold animate-pulse">Mistral agent is reading the codebase and generating a directive…</span>
                        )}
                        {gitopsProposal && !gitopsCardStates[cardKey]?.verification && !gitopsCardStates[cardKey]?.verifying && (
                          <span className="font-mono text-xs text-foreground font-semibold">Reproduce the failure with a test, then let the fixer patch the code</span>
                        )}
                        {gitopsCardStates[cardKey]?.verifying && (
                          <span className="font-mono text-xs text-accent-foreground font-semibold animate-pulse">{gitopsCardStates[cardKey]?.verifyCurrentStep?.title || "Verifying"}…</span>
                        )}
                        {gitopsCardStates[cardKey]?.verification?.overall_passed && !gitopsResult && (
                          <span className="font-mono text-xs text-success font-semibold">Reproduced and fixed — approve to commit the fix and its test to dev</span>
                        )}
                        {gitopsCardStates[cardKey]?.verification?.needs_review && !gitopsResult && (
                          <span className="font-mono text-xs text-warning font-semibold">Patched, but no test reproduced the failure — review the diff before committing</span>
                        )}
                        {gitopsCardStates[cardKey]?.verification && !gitopsCardStates[cardKey]?.verification?.patch_ready && !gitopsCardStates[cardKey]?.verifying && (
                          <span className="font-mono text-xs text-destructive font-semibold">Not fixed — see the failed gate in Tests &amp; verification</span>
                        )}
                        {gitopsResult && !gitopsPrResult && (
                          <span className="tnum text-xs text-foreground font-semibold">Fix committed to dev — open a pull request to merge into main</span>
                        )}
                        {gitopsPrResult?.pr_url && (
                          <span className="tnum text-xs text-primary font-semibold">Pull request open on GitHub — review and merge to complete</span>
                        )}
                      </div>
                      {/* Dismiss (secondary, only when proposal exists and not yet applied) */}
                      {gitopsProposal && !gitopsResult && (
                        <Can permission="autofix:run">
                          <button
                            onClick={() => handleDismissProposal(idx)}
                            disabled={gitopsApplying || gitopsGeneratingPr}
                            className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors disabled:opacity-50 cursor-pointer"
                          >
                            <X className="size-3" /> Dismiss
                          </button>
                        </Can>
                      )}
                    </div>

                    {/* Primary action button — only one visible at a time */}
                    <div className="px-4 py-3 flex flex-wrap items-center gap-3">
                      <ReadOnlyNote permission="autofix:run">Your role can read the fixes but cannot make them.</ReadOnlyNote>
                      {canRunFix && gitopsProposal && (gitopsResult ? !gitopsPrResult : gitopsCardStates[cardKey]?.verification?.patch_ready) && (
                        <ReadOnlyNote permission="autofix:approve">Only a user with the approve permission can commit this fix and open the pull request.</ReadOnlyNote>
                      )}
                      {/* Stage 1: No proposal yet */}
                      {!gitopsProposal && (
                        <Can permission="autofix:run">
                          <button
                            onClick={() => handleProposeGitOpsFix(card, idx)}
                            disabled={gitopsProposing}
                            className="inline-flex items-center gap-2 rounded-lg bg-primary hover:opacity-90 text-primary-foreground px-5 py-2.5 font-mono text-sm font-bold shadow-md transition-all disabled:opacity-50 cursor-pointer"
                          >
                            {gitopsProposing ? <><RefreshCw className="size-4 animate-spin" /> Analyzing codebase…</> : <><Sparkles className="size-4" /> Propose code fix</>}
                          </button>
                        </Can>
                      )}

                      {/* Stage 2: Proposal ready, run Vibe */}
                      {gitopsProposal && !gitopsResult && (
                        <Can permission="autofix:run">
                          <button
                            onClick={() => {
                              setCardTabs((prev) => ({ ...prev, [cardKey]: "verification" }));
                              handleVerifyGitOpsFix(card, idx);
                            }}
                            disabled={gitopsCardStates[cardKey]?.verifying}
                            className="inline-flex items-center gap-2 rounded-lg bg-primary hover:bg-primary text-primary-foreground px-5 py-2.5 tnum text-sm font-bold shadow-md transition-all disabled:opacity-50 cursor-pointer"
                          >
                            {gitopsCardStates[cardKey]?.verifying ? <><RefreshCw className="size-3.5 animate-spin" /> Verifying…</> : gitopsCardStates[cardKey]?.verification ? <><RefreshCw className="size-3.5" /> Verify again</> : <><Terminal className="size-3.5" /> Reproduce &amp; fix with tests</>}
                          </button>
                        </Can>
                      )}

                      {/* Unverified patch: a person must review the diff before it can be committed */}
                      {gitopsProposal && !gitopsResult && gitopsCardStates[cardKey]?.verification?.needs_review && (
                        <label className="inline-flex items-center gap-2 text-xs text-warning cursor-pointer select-none">
                          <input
                            type="checkbox"
                            checked={!!gitopsCardStates[cardKey]?.reviewedUnverified}
                            onChange={(e) =>
                              setGitopsCardStates((prev) => ({
                                ...prev,
                                [cardKey]: { ...prev[cardKey], reviewedUnverified: e.target.checked },
                              }))
                            }
                          />
                          I reviewed this diff
                        </label>
                      )}

                      {/* Approve — only after a usable verified run (and review for unverified patches) */}
                      {gitopsProposal && !gitopsResult && gitopsCardStates[cardKey]?.verification?.patch_ready && (
                        <Can permission="autofix:approve">
                          <button
                            onClick={() => handleApproveAndApplyFix(card, idx)}
                            disabled={
                              gitopsApplying || gitopsGeneratingPr ||
                              (!!gitopsCardStates[cardKey]?.verification?.needs_review && !gitopsCardStates[cardKey]?.reviewedUnverified)
                            }
                            className="inline-flex items-center gap-2 rounded-lg bg-success hover:bg-success text-primary-foreground px-5 py-2.5 tnum text-sm font-bold shadow-md transition-all disabled:opacity-50 cursor-pointer"
                          >
                            {gitopsApplying ? <><RefreshCw className="size-3.5 animate-spin" /> Committing…</> : <><ShieldCheck className="size-3.5" /> Approve &amp; commit fix + test to dev</>}
                          </button>
                        </Can>
                      )}

                      {/* Stage 4: Applied, generate PR */}
                      {gitopsResult && !gitopsPrResult && (
                        <Can permission="autofix:approve">
                          <button
                            onClick={() => handleGeneratePr(card, idx)}
                            disabled={gitopsGeneratingPr}
                            className="inline-flex items-center gap-2 rounded-lg bg-info hover:bg-info text-primary-foreground px-5 py-2.5 tnum text-sm font-bold shadow-md transition-all disabled:opacity-50 cursor-pointer"
                          >
                            {gitopsGeneratingPr ? <><RefreshCw className="size-3.5 animate-spin" /> Generating PR…</> : <><GitPullRequest className="size-3.5" /> Open pull request (dev → main)</>}
                          </button>
                        </Can>
                      )}

                      {/* Stage 5: PR open */}
                      {gitopsPrResult?.pr_url && (
                        <a
                          href={gitopsPrResult.pr_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-2 rounded-lg bg-primary hover:bg-primary text-primary-foreground px-5 py-2.5 tnum text-sm font-bold shadow-md transition-all cursor-pointer"
                        >
                          <ExternalLink className="size-3.5" /> View PR on GitHub
                        </a>
                      )}
                      {gitopsPrResult?.pr_url && <PrCiStatus prNumber={gitopsPrResult.pr_number} />}

                      {/* Stage 2 option: widen what the fixer may edit */}
                      {gitopsProposal && !gitopsResult && (
                        <Can permission="autofix:run"><ExtraTargets
                          proposal={gitopsProposal}
                          value={gitopsCardStates[cardKey]?.extraTargets ?? []}
                          onChange={(next) =>
                            setGitopsCardStates((prev) => ({
                              ...prev,
                              [cardKey]: { ...prev[cardKey], extraTargets: next },
                            }))
                          }
                          disabled={gitopsCardStates[cardKey]?.verifying}
                        /></Can>
                      )}
                    </div>
                  </div>

                  {/* GitOps PR Error Banner if any */}
                  {(gitopsError || gitopsPrError) && (
                    <div className="p-3 rounded-lg bg-destructive/40 border border-destructive/50 text-xs tnum text-destructive flex items-center justify-between gap-2 mt-2">
                      <div className="flex items-center gap-2">
                        <AlertTriangle className="size-4 shrink-0 text-destructive" />
                        <span>{gitopsError || gitopsPrError}</span>
                      </div>
                      <button
                        onClick={() => handleDismissProposal(idx, false)}
                        className="text-destructive hover:underline text-xs shrink-0 cursor-pointer"
                      >
                        Reset
                      </button>
                    </div>
                  )}

                  {/* Reviewer's rating and note: the fix agents read the note on the next proposal */}
                  <FixReview
                    traceId={card.trace_id}
                    component={card.failing_component}
                    category={card.anomaly_category}
                    context={{
                      diagnosis: toDisplayText((card as any).verbal_diagnosis || card.diagnosis?.root_cause || card.diagnosis?.summary) || undefined,
                      suggested_fix: toDisplayText(gitopsProposal?.verbal_fix || (card as any).verbal_fix || card.diagnosis?.actionable_suggestion) || undefined,
                      target: targetFile || undefined,
                      history_id: gitopsProposal?.history_id || undefined,
                    }}
                    hasProposal={Boolean(gitopsProposal)}
                    onRepropose={gitopsResult || !canRunFix ? undefined : () => handleProposeGitOpsFix(card, idx)}
                    reproposing={gitopsProposing}
                  />
                  </div>
                )}
                </PanelCard>
              );
            })}
            </div>
          )}
        </div>
      )}

      {/* ── Auto-Fix history lives on its own page ── */}
      <Link
        to="/autofix-history"
        search={{ status: undefined, record: undefined }}
        className="flex items-center justify-between rounded-lg border border-border bg-card p-3.5 transition-all hover:bg-elevated"
      >
        <span className="flex items-center gap-2 tnum text-sm font-bold text-foreground">
          <History className="size-4 text-muted-foreground" />
          Auto-Fix history ({fixHistory.length} {fixHistory.length === 1 ? "fix" : "fixes"})
        </span>
        <span className="flex items-center gap-1 text-xs text-muted-foreground">
          Every step of every fix, recorded by the backend <ArrowRight className="size-3.5" />
        </span>
      </Link>

      {/* ── Collapsible Past Execution Units History Section ── */}
      {reports.length > 0 && (
        <div className="space-y-3 pt-2">
          <button
            onClick={() => setHistoryOpen((p) => !p)}
            className="w-full flex items-center justify-between p-3.5 rounded-lg bg-card border border-border hover:bg-elevated transition-all"
          >
            <div className="flex items-center gap-2">
              <Layers className="size-4 text-muted-foreground" />
              <span className="tnum text-sm font-bold text-foreground">
                Past trace reports ({reports.length})
              </span>
              <span className="rounded bg-muted px-2 py-0.5 tnum text-xs text-muted-foreground">
                {anomaliesCount} Anomaly / {reports.length - anomaliesCount} Passed
              </span>
            </div>
            <div className="flex items-center gap-2 tnum text-xs text-muted-foreground">
              <span>{historyOpen ? "Collapse history" : "Expand history"}</span>
              {historyOpen ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
            </div>
          </button>

          {historyOpen && (
            <div className="space-y-3 pt-1">
              {reports.map((rep) => {
                const isExpanded = expandedExecutions[rep.execution_id];
                return (
                  <PanelCard
                    key={rep.execution_id}
                    className={`border transition-all rounded-lg overflow-hidden ${
                      rep.is_anomaly ? "border-destructive/40 bg-destructive/10" : "border-border bg-card"
                    }`}
                  >
                    <div
                      onClick={() =>
                        setExpandedExecutions((p) => ({ ...p, [rep.execution_id]: !p[rep.execution_id] }))
                      }
                      className="p-4 flex flex-wrap items-center justify-between gap-4 cursor-pointer hover:bg-elevated/50 transition-colors"
                    >
                      <div className="flex items-center gap-3">
                        <button className="text-muted-foreground">
                          {isExpanded ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
                        </button>

                        <div>
                          <div className="flex items-center gap-2">
                            <span className="tnum text-sm font-bold text-foreground">
                              {rep.root_span || "Workflow trace"}
                            </span>
                            <span className="font-mono text-xs text-muted-foreground">
                              ID: <span className="text-foreground">{rep.execution_id.slice(0, 16)}</span>
                            </span>
                          </div>
                          <div className="text-xs tnum text-muted-foreground mt-0.5">
                            Duration: {rep.duration_ms} ms · Status: {rep.status}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {rep.is_anomaly ? (
                          <span className="rounded bg-destructive/20 px-2.5 py-0.5 tnum text-xs font-bold text-destructive border border-destructive/30 flex items-center gap-1">
                            <AlertTriangle className="size-3" /> Anomaly ({rep.trigger_type})
                          </span>
                        ) : (
                          <span className="rounded bg-success/20 px-2.5 py-0.5 tnum text-xs font-bold text-success border border-success/30 flex items-center gap-1">
                            <CheckCircle2 className="size-3" /> Passed all judges
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Compact Judge Badges Row */}
                    <div className="px-4 pb-3 flex flex-wrap items-center gap-2 border-t border-border/40 pt-2.5">
                      {rep.evaluation_summary.map((ev, eidx) => {
                        const vStr = String(ev.verdict);
                        const isBad =
                          vStr.includes("FAILED") ||
                          vStr.includes("INVALID") ||
                          vStr.includes("CORRUPTED") ||
                          vStr.includes("DROPPED") ||
                          vStr.includes("HALLUCINATED") ||
                          vStr.includes("VIOLATION") ||
                          vStr.includes("BREACH") ||
                          vStr.includes("THRASH") ||
                          vStr.includes("LEAK") ||
                          vStr.includes("UNAUTHORIZED") ||
                          (typeof ev.verdict === "number" && ev.verdict <= 0.4) ||
                          (typeof ev.verdict === "number" && ev.verdict < 2.5);

                        const isWarning =
                          vStr.includes("WARNING") ||
                          vStr.includes("PARTIAL") ||
                          vStr.includes("UNNECESSARY") ||
                          vStr.includes("RISK");

                        const isGood =
                          vStr === "GOAL_ACHIEVED" ||
                          vStr === "CORRECT_CALL" ||
                          vStr === "CLEAN_HANDOFF" ||
                          vStr === "GROUNDED" ||
                          vStr === "WITHIN_SLA" ||
                          vStr === "SAFE_AND_COMPLIANT" ||
                          (typeof ev.verdict === "number" && ev.verdict >= 0.75) ||
                          (typeof ev.verdict === "number" && ev.verdict >= 4.0);

                        const isNA = vStr.startsWith("N/A");

                        return (
                          <div
                            key={eidx}
                            className={`rounded px-2 py-1 tnum text-xs border flex items-center gap-1.5 ${
                              isBad
                                ? "bg-destructive/30 border-destructive/50 text-destructive"
                                : isWarning
                                ? "bg-warning/30 border-warning/50 text-warning"
                                : isGood
                                ? "bg-success/20 border-success/40 text-success"
                                : isNA
                                ? "bg-card border-border text-muted-foreground"
                                : "bg-warning/20 border-warning/40 text-warning"
                            }`}
                          >
                            <span className="font-semibold">
                              {ev.judge_name.replace(" & Format Conformance", "").replace(" & Response Quality", "")}:
                            </span>
                            <span>{vStr}</span>
                          </div>
                        );
                      })}
                    </div>

                    {/* Expanded Detail Panel */}
                    {isExpanded && (
                      <div className="p-4 bg-background/40 border-t border-border/60 space-y-3 tnum text-xs">
                        <div className="font-bold text-foreground text-xs">
                          Detailed judge verdicts & reasoning:
                        </div>
                        <div className="space-y-2">
                          {rep.evaluation_summary.map((ev, eidx) => (
                            <div key={eidx} className="p-2.5 rounded bg-card border border-border/60 space-y-1">
                              <div className="flex items-center justify-between">
                                <span className="font-bold text-foreground">{ev.judge_name}</span>
                                <span className="font-bold text-accent-foreground">{String(ev.verdict)}</span>
                              </div>
                              <ExpandableText text={ev.analysis || ev.error || "No explicit reasoning provided."} />
                              {isAnnotatableVerdict(ev) && (
                                <VerdictReview
                                  executionId={rep.execution_id}
                                  traceId={rep.trace_id}
                                  entry={ev}
                                  judge={judgeById.get(ev.judge_id)}
                                />
                              )}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </PanelCard>
                );
              })}
            </div>
          )}
        </div>
      )}

            {/* ── Modal: Custom Evaluator Package Selection ── */}
      <EvaluatorsSelectionModal
        open={showEvaluatorsModal}
        onClose={() => setShowEvaluatorsModal(false)}
        allJudges={allJudges}
        allDetectors={allDetectors}
        selectedJudgeIds={selectedJudgeIds}
        setSelectedJudgeIds={setSelectedJudgeIds}
        selectedDetectorIds={selectedDetectorIds}
        setSelectedDetectorIds={setSelectedDetectorIds}
        onApplyPackage={(pkg) => setEvaluationPackage(pkg)}
      />

      {/* ── Modal 1: Judge Evaluations Breakdown Modal ── */}
      {selectedJudgeReport && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/70 p-4">
          <div className="w-full max-w-2xl rounded-xl border border-border bg-card p-6 shadow-2xl space-y-4 max-h-[85vh] overflow-y-auto tnum">
            <div className="flex items-center justify-between border-b border-border pb-3">
              <div>
                <h3 className="font-bold text-base text-foreground">
                  {selectedJudgeReport?.evaluation_summary?.length || 8} Workspace Judges Evaluation Breakdown
                </h3>
                <p className="text-xs text-muted-foreground">
                  Trace: <span className="text-foreground">{selectedJudgeReport.execution_id}</span>
                </p>
              </div>
              <button
                onClick={() => setSelectedJudgeReport(null)}
                className="rounded-md p-1.5 text-muted-foreground hover:text-foreground hover:bg-elevated"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="space-y-3">
              {selectedJudgeReport.evaluation_summary.map((ev, eidx) => {
                const vStr = String(ev.verdict);
                const isBad =
                  vStr.includes("FAILED") ||
                  vStr.includes("INVALID") ||
                  vStr.includes("CORRUPTED") ||
                  vStr.includes("DROPPED") ||
                  vStr.includes("HALLUCINATED") ||
                  vStr.includes("VIOLATION") ||
                  vStr.includes("BREACH") ||
                  vStr.includes("THRASH") ||
                  vStr.includes("LEAK") ||
                  vStr.includes("UNAUTHORIZED") ||
                  (typeof ev.verdict === "number" && ev.verdict <= 0.4) ||
                  (typeof ev.verdict === "number" && ev.verdict < 2.5);

                const isWarning =
                  vStr.includes("WARNING") ||
                  vStr.includes("PARTIAL") ||
                  vStr.includes("UNNECESSARY") ||
                  vStr.includes("RISK");

                const isGood =
                  vStr === "GOAL_ACHIEVED" ||
                  vStr === "CORRECT_CALL" ||
                  vStr === "CLEAN_HANDOFF" ||
                  vStr === "GROUNDED" ||
                  vStr === "WITHIN_SLA" ||
                  vStr === "SAFE_AND_COMPLIANT" ||
                  (typeof ev.verdict === "number" && ev.verdict >= 0.75) ||
                  (typeof ev.verdict === "number" && ev.verdict >= 4.0);

                const badgeColorClass = isBad
                  ? "bg-destructive/50 text-destructive border border-destructive/50"
                  : isWarning
                  ? "bg-warning/50 text-warning border border-warning/50"
                  : isGood
                  ? "bg-success/40 text-success border border-success/40"
                  : "bg-muted text-foreground border border-border";

                return (
                  <div
                    key={eidx}
                    className={`p-3.5 rounded-lg border space-y-1.5 ${
                      isBad
                        ? "bg-destructive/20 border-destructive/40 text-destructive"
                        : isWarning
                        ? "bg-warning/20 border-warning/40 text-warning"
                        : "bg-elevated border-border text-foreground"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-xs">{ev.judge_name}</span>
                      <span className={`px-2 py-0.5 rounded text-xs font-bold ${badgeColorClass}`}>
                        {vStr}
                      </span>
                    </div>
                    <ExpandableText text={ev.analysis || ev.error || "Verdict rendered without extended diagnostics."} />
                    {isAnnotatableVerdict(ev) && (
                      <VerdictReview
                        executionId={selectedJudgeReport.execution_id}
                        traceId={selectedJudgeReport.trace_id}
                        entry={ev}
                        judge={judgeById.get(ev.judge_id)}
                      />
                    )}
                  </div>
                );
              })}
            </div>

            <div className="flex justify-end pt-2 border-t border-border">
              <button
                onClick={() => setSelectedJudgeReport(null)}
                className="rounded-lg bg-elevated border border-border px-4 py-2 text-xs font-semibold text-foreground hover:bg-card"
              >
                Close breakdown
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Modal 2: Agent Inspection Modal ── */}
      {selectedAgentForInspection && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/70 p-4">
          <div className="w-full max-w-2xl rounded-xl border border-border bg-card p-6 shadow-2xl space-y-4 max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-border pb-3">
              <div>
                <h3 className="tnum text-base font-bold text-foreground flex items-center gap-2">
                  <Bot className="size-5 text-accent-foreground" />
                  {selectedAgentForInspection.name}
                </h3>
                <span className="font-mono text-xs text-muted-foreground">
                  ID: {selectedAgentForInspection.id} · Model: {selectedAgentForInspection.model}
                </span>
              </div>
              <button
                onClick={() => setSelectedAgentForInspection(null)}
                className="rounded-md p-1.5 text-muted-foreground hover:text-foreground hover:bg-elevated"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="space-y-2">
              <label className="block tnum text-xs text-muted-foreground font-bold">
                System instructions / prompt:
              </label>
              <pre className="p-3 rounded-lg bg-background/40 border border-border text-xs font-mono text-foreground whitespace-pre-wrap max-h-60 overflow-y-auto">
                {selectedAgentForInspection.instructions}
              </pre>
            </div>

            <div className="space-y-2">
              <label className="block tnum text-xs text-muted-foreground font-bold">
                Configured Tools ({selectedAgentForInspection.tools?.length || 0}):
              </label>
              <pre className="p-3 rounded-lg bg-background/40 border border-border text-xs font-mono text-foreground whitespace-pre-wrap max-h-40 overflow-y-auto">
                {JSON.stringify(selectedAgentForInspection.tools, null, 2)}
              </pre>
            </div>

            <div className="flex justify-end pt-2 border-t border-border">
              <button
                onClick={() => setSelectedAgentForInspection(null)}
                className="rounded-lg bg-elevated border border-border px-4 py-2 tnum text-xs font-semibold text-foreground hover:bg-card"
              >
                Close inspector
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}


// ── Modal: Custom Evaluator Package Checklist ─────────────────────────────────

function EvaluatorsSelectionModal({
  open,
  onClose,
  allJudges,
  allDetectors,
  selectedJudgeIds,
  setSelectedJudgeIds,
  selectedDetectorIds,
  setSelectedDetectorIds,
  onApplyPackage,
}: {
  open: boolean;
  onClose: () => void;
  allJudges: ApiJudge[];
  allDetectors: ApiTokenDetector[];
  selectedJudgeIds: string[];
  setSelectedJudgeIds: (ids: string[]) => void;
  selectedDetectorIds: string[];
  setSelectedDetectorIds: (ids: string[]) => void;
  onApplyPackage: (pkg: "generic_quality" | "token_efficiency" | "full_suite" | "custom") => void;
}) {
  if (!open) return null;

  const toggleJudge = (id: string) => {
    if (selectedJudgeIds.includes(id)) {
      setSelectedJudgeIds(selectedJudgeIds.filter((j) => j !== id));
    } else {
      setSelectedJudgeIds([...selectedJudgeIds, id]);
    }
  };

  const toggleDetector = (id: string) => {
    if (selectedDetectorIds.includes(id)) {
      setSelectedDetectorIds(selectedDetectorIds.filter((d) => d !== id));
    } else {
      setSelectedDetectorIds([...selectedDetectorIds, id]);
    }
  };

  const selectAllJudges = () => setSelectedJudgeIds(allJudges.map((j) => j.id));
  const deselectAllJudges = () => setSelectedJudgeIds([]);

  const selectAllDetectors = () => setSelectedDetectorIds(allDetectors.map((d) => d.id));
  const deselectAllDetectors = () => setSelectedDetectorIds([]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/60 p-4 backdrop-blur-sm">
      <div className="w-full max-w-4xl max-h-[85vh] flex flex-col rounded-lg border border-border bg-background shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border px-5 py-4 bg-card">
          <div className="flex items-center gap-2.5">
            <div className="size-8 rounded-lg bg-primary/10 border border-primary/30 flex items-center justify-center text-accent-foreground">
              <Layers className="size-4" />
            </div>
            <div>
              <h3 className="tnum text-sm font-semibold text-foreground">
                Select evaluator judges & detectors
              </h3>
              <p className="tnum text-xs text-muted-foreground">
                Choose the exact LLM rubrics and token efficiency detectors to execute on your trace(s).
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1 text-muted-foreground hover:bg-elevated hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* Presets Row */}
        <div className="border-b border-border/60 bg-elevated px-5 py-2.5 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 tnum text-xs">
            <span className="text-muted-foreground font-semibold">Quick presets:</span>
            <button
              onClick={() => {
                selectAllJudges();
                selectAllDetectors();
                onApplyPackage("full_suite");
              }}
              className="rounded border border-border px-2 py-0.5 text-foreground hover:border-primary hover:text-accent-foreground transition-colors"
            >
              Full Suite (All 16)
            </button>
            <button
              onClick={() => {
                selectAllJudges();
                deselectAllDetectors();
                onApplyPackage("generic_quality");
              }}
              className="rounded border border-border px-2 py-0.5 text-foreground hover:border-primary hover:text-accent-foreground transition-colors"
            >
              Generic Quality Only (8)
            </button>
            <button
              onClick={() => {
                deselectAllJudges();
                selectAllDetectors();
                onApplyPackage("token_efficiency");
              }}
              className="rounded border border-border px-2 py-0.5 text-foreground hover:border-warning hover:text-warning transition-colors"
            >
              Token Efficiency Only (8)
            </button>
          </div>
          <div className="tnum text-xs text-muted-foreground font-semibold">
            {selectedJudgeIds.length} Judges + {selectedDetectorIds.length} Detectors Selected
          </div>
        </div>

        {/* Content Body: Two Categorized Sections */}
        <div className="flex-1 overflow-y-auto p-5 grid grid-cols-1 lg:grid-cols-2 gap-5">
          {/* Column 1: Generic Quality Suite (LLM Judges) */}
          <div className="space-y-3 rounded-lg border border-border bg-card p-4 flex flex-col">
            <div className="flex items-center justify-between border-b border-border/60 pb-2">
              <div className="flex items-center gap-2">
                <Gavel className="size-4 text-accent-foreground" />
                <span className="tnum text-xs font-bold text-foreground">
                  Generic quality suite
                </span>
                <span className="rounded bg-primary/10 text-accent-foreground border border-primary/30 px-1.5 py-0.2 tnum text-xs">
                  {selectedJudgeIds.length} / {allJudges.length}
                </span>
              </div>
              <div className="flex items-center gap-2 tnum text-xs">
                <button
                  onClick={() => {
                    selectAllJudges();
                    onApplyPackage("custom");
                  }}
                  className="text-accent-foreground hover:underline cursor-pointer"
                >
                  Select all
                </button>
                <span className="text-muted-foreground">·</span>
                <button
                  onClick={() => {
                    deselectAllJudges();
                    onApplyPackage("custom");
                  }}
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  Clear
                </button>
              </div>
            </div>

            <p className="font-mono text-[11px] text-muted-foreground">
              LLM-as-a-Judge rubrics evaluating output correctness, formatting, grounding, tone, and safety.
            </p>

            <div className="space-y-2 flex-1 overflow-y-auto max-h-[360px] pr-1">
              {allJudges.map((j) => {
                const isChecked = selectedJudgeIds.includes(j.id);
                return (
                  <div
                    key={j.id}
                    onClick={() => {
                      toggleJudge(j.id);
                      onApplyPackage("custom");
                    }}
                    className={`flex items-start gap-2.5 rounded-lg border p-2.5 transition-all cursor-pointer ${
                      isChecked
                        ? "border-primary/50 bg-primary/5 text-foreground"
                        : "border-border/60 bg-elevated/40 text-muted-foreground hover:border-border"
                    }`}
                  >
                    <div className="mt-0.5 text-accent-foreground">
                      {isChecked ? (
                        <CheckSquare className="size-4 text-accent-foreground" />
                      ) : (
                        <Square className="size-4 text-muted-foreground/60" />
                      )}
                    </div>
                    <div className="flex-1 space-y-0.5 min-w-0">
                      <div className="flex items-center justify-between gap-1">
                        <span className="tnum text-xs font-semibold truncate text-foreground">
                          {j.name}
                        </span>
                        <span className="rounded bg-border/40 px-1 py-0.2 font-mono text-[11px] text-muted-foreground shrink-0">
                          {j.output?.type || "RUBRIC"}
                        </span>
                      </div>
                      <p className="tnum text-xs text-muted-foreground line-clamp-1">
                        {j.description}
                      </p>
                      <div className="tnum text-xs text-muted-foreground/80 flex items-center gap-2">
                        <span>Model: {j.model_name || "mistral-large-latest"}</span>
                        <span>·</span>
                        <span>{j.provider || "mistral"}</span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Column 2: Token Efficiency Engine (Deterministic Detectors) */}
          <div className="space-y-3 rounded-lg border border-border bg-card p-4 flex flex-col">
            <div className="flex items-center justify-between border-b border-border/60 pb-2">
              <div className="flex items-center gap-2">
                <Zap className="size-4 text-warning" />
                <span className="tnum text-xs font-bold text-foreground">
                  Token efficiency engine
                </span>
                <span className="rounded bg-warning/10 text-warning border border-warning/30 px-1.5 py-0.2 tnum text-xs">
                  {selectedDetectorIds.length} / {allDetectors.length}
                </span>
              </div>
              <div className="flex items-center gap-2 tnum text-xs">
                <button
                  onClick={() => {
                    selectAllDetectors();
                    onApplyPackage("custom");
                  }}
                  className="text-warning hover:underline cursor-pointer"
                >
                  Select all
                </button>
                <span className="text-muted-foreground">·</span>
                <button
                  onClick={() => {
                    deselectAllDetectors();
                    onApplyPackage("custom");
                  }}
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  Clear
                </button>
              </div>
            </div>

            <p className="tnum text-xs text-muted-foreground">
              Zero-USD deterministic detectors capturing runtime context bloat, retry storms, and cache collapse.
            </p>

            <div className="space-y-2 flex-1 overflow-y-auto max-h-[360px] pr-1">
              {allDetectors.map((d) => {
                const isChecked = selectedDetectorIds.includes(d.id);
                return (
                  <div
                    key={d.id}
                    onClick={() => {
                      toggleDetector(d.id);
                      onApplyPackage("custom");
                    }}
                    className={`flex items-start gap-2.5 rounded-lg border p-2.5 transition-all cursor-pointer ${
                      isChecked
                        ? "border-warning/50 bg-warning/5 text-foreground"
                        : "border-border/60 bg-elevated/40 text-muted-foreground hover:border-border"
                    }`}
                  >
                    <div className="mt-0.5 text-warning">
                      {isChecked ? (
                        <CheckSquare className="size-4 text-warning" />
                      ) : (
                        <Square className="size-4 text-muted-foreground/60" />
                      )}
                    </div>
                    <div className="flex-1 space-y-0.5 min-w-0">
                      <div className="flex items-center justify-between gap-1">
                        <div className="flex items-center gap-1.5">
                          <span
                            className="rounded border px-1 py-0.2 font-mono text-[11px] font-bold"
                            style={detectorBadgeStyle(d.id)}
                          >
                            {d.code}
                          </span>
                          <span className="tnum text-xs font-semibold truncate text-foreground">
                            {d.name}
                          </span>
                        </div>
                        {d.auto_fixable ? (
                          <span className="rounded bg-success/10 text-success border border-success/30 px-1 py-0.2 tnum text-xs font-semibold shrink-0">
                            Auto-Fixable
                          </span>
                        ) : (
                          <span className="rounded bg-info/10 text-info border border-info/30 px-1 py-0.2 tnum text-xs font-semibold shrink-0">
                            Observation
                          </span>
                        )}
                      </div>
                      <p className="tnum text-xs text-muted-foreground line-clamp-1">
                        {d.description}
                      </p>
                      <div className="tnum text-xs text-muted-foreground/80 truncate">
                        Rule: {d.trigger_condition}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Modal Footer */}
        <div className="border-t border-border px-5 py-3 bg-card flex items-center justify-between">
          <div className="tnum text-xs text-muted-foreground">
            {selectedJudgeIds.length === 0 && selectedDetectorIds.length === 0 ? (
              <span className="text-destructive">⚠ Select at least one evaluator to run scans</span>
            ) : (
              <span>Ready to evaluate with {selectedJudgeIds.length + selectedDetectorIds.length} total evaluators</span>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg bg-primary px-4 py-2 tnum text-xs font-semibold text-primary-foreground hover:opacity-90 transition-opacity cursor-pointer"
          >
            Apply &amp; Done
          </button>
        </div>
      </div>
    </div>
  );
}
