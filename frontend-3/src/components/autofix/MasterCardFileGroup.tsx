/**
 * MasterCardFileGroup.tsx
 * -----------------------
 * Consolidated Master Card for batch auto-fix mode.
 * Groups all issues targeting the same file into a single master card with
 * sub-part breaks (n <= 3 issues per part), an integrated live Vibe execution
 * console, and a unified progressive action bar (Propose -> Vibe Fix -> Apply/PR).
 */

import React, { useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Code2,
  Copy,
  Cpu,
  ExternalLink,
  FileCode,
  GitBranch,
  GitPullRequest,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Terminal,
  TestTube,
  XCircle,
  Zap,
} from "lucide-react";
import type {
  ApiRemediationCard,
  ApiBulkApplyFixResponse,
} from "@/api/client";
import { Can } from "@/context/auth-context";
import { PrCiStatus } from "./PrCiStatus";
import type { GitOpsCardState } from "./VerificationPanel";

export interface MasterCardFileGroupProps {
  groupKey: string;
  targetFile: string;
  cardIndices: number[];
  groupVerifying?: boolean | undefined;
  groupVerifyLogs?: string[] | undefined;
  groupVerification?: any;
  groupResult?: any;
  groupError?: string | null | undefined;
  cards: ApiRemediationCard[];
  gitopsCardStates: Record<string, GitOpsCardState>;
  onVerifyGroup: (groupKey: string) => void;
  onProposeBatch: () => void;
  onApplyAll: () => void;
  isProposingBatch?: boolean | undefined;
  bulkCommitResult?: ApiBulkApplyFixResponse | null | undefined;
  bulkCommitting?: boolean | undefined;
  humanizeCategory: (cat: string) => { label: string; tagClass: string };
  toDisplayText: (val: any, fallback?: string) => string;
}

export function MasterCardFileGroup({
  groupKey,
  targetFile,
  cardIndices,
  groupVerifying = false,
  groupVerifyLogs = [],
  groupVerification,
  groupResult,
  groupError,
  cards,
  gitopsCardStates,
  onVerifyGroup,
  onProposeBatch,
  onApplyAll,
  isProposingBatch = false,
  bulkCommitResult,
  bulkCommitting = false,
  humanizeCategory,
  toDisplayText,
}: MasterCardFileGroupProps) {
  // Collapsed sub-parts & diff view states
  const [collapsedParts, setCollapsedParts] = useState<Record<number, boolean>>({});
  const [expandedDiffs, setExpandedDiffs] = useState<Record<number, boolean>>({});
  const [showVibeConsole, setShowVibeConsole] = useState<boolean>(true);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const handleCopy = (text: string, key: string) => {
    navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2000);
  };

  const togglePart = (partIdx: number) => {
    setCollapsedParts((prev) => ({ ...prev, [partIdx]: !prev[partIdx] }));
  };

  const toggleDiff = (cardIdx: number) => {
    setExpandedDiffs((prev) => ({ ...prev, [cardIdx]: !prev[cardIdx] }));
  };

  // Aggregate stats for this file
  const fileCards = cardIndices
    .map((i) => ({ card: cards[i], idx: i }))
    .filter((x): x is { card: ApiRemediationCard; idx: number } => Boolean(x.card));
  const totalWastedTokens = fileCards.reduce((acc, { card }) => acc + ((card as any)?.wasted_tokens ?? 0), 0);
  const shortFile = targetFile.split("/").pop() || targetFile;

  // Pipeline states
  const allHaveProposals = fileCards.every(({ idx }) => Boolean(gitopsCardStates[`card_${idx}`]?.proposal));
  const anyProposing = fileCards.some(({ idx }) => Boolean(gitopsCardStates[`card_${idx}`]?.proposing)) || isProposingBatch;
  const anyVerified = fileCards.some(({ idx }) => Boolean(gitopsCardStates[`card_${idx}`]?.verification)) || Boolean(groupVerification);
  // A fix is ready to commit when its run produced a usable patch (and, if unverified, was reviewed).
  const allVerifiedPassed = fileCards.every(({ idx }) => {
    const st = gitopsCardStates[`card_${idx}`];
    return Boolean(st?.verification?.patch_ready) && (!st?.verification?.needs_review || Boolean(st?.reviewedUnverified));
  }) || (groupVerification?.overall_passed ?? false);
  const allCommitted = fileCards.every(({ idx }) => Boolean(gitopsCardStates[`card_${idx}`]?.result)) || Boolean(groupResult) || Boolean(bulkCommitResult);

  // Sub-part breaks: partition into chunks of n <= 3
  const chunkSize = 3;
  const subParts: Array<{ partIndex: number; cardEntries: typeof fileCards }> = [];
  for (let i = 0; i < fileCards.length; i += chunkSize) {
    subParts.push({
      partIndex: Math.floor(i / chunkSize),
      cardEntries: fileCards.slice(i, i + chunkSize),
    });
  }

  // File-level stage calculation
  const currentStage = allCommitted
    ? (bulkCommitResult?.pr_url ? 4 : 3)
    : allVerifiedPassed
    ? 3
    : groupVerifying
    ? 2
    : allHaveProposals
    ? 2
    : 1;

  const stages = [
    { n: 1, label: "Batch diagnosis", desc: "The remediation agent diagnoses every error in this file" },
    { n: 2, label: "Reproduce & fix", desc: "One fix at a time, each verified on top of the previous one" },
    { n: 3, label: "Commit & PR", desc: "Each verified fix and its test committed to dev, one PR" },
  ];

  return (
    <div className="rounded-xl border border-border/80 bg-elevated shadow-xl overflow-hidden transition-all space-y-0">
      {/* ── File Master Header ── */}
      <div className="border-b border-border/70 bg-card p-5">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/10 px-2.5 py-1 text-xs font-mono font-bold text-accent-foreground">
                <FileCode className="size-3.5" />
                Target File: <span className="text-foreground">{targetFile}</span>
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs tnum font-semibold text-primary">
                <Layers className="size-3" />
                {cardIndices.length} {cardIndices.length === 1 ? "Issue" : "Issues"} Consolidated
              </span>
              {totalWastedTokens > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full border border-warning/30 bg-warning/10 px-2.5 py-0.5 text-xs tnum font-bold text-warning">
                  <Zap className="size-3" />
                  {totalWastedTokens.toLocaleString()} Wasted Tokens
                </span>
              )}
            </div>

            <div className="flex items-center gap-2">
              <h3 className="tnum text-base font-bold text-foreground truncate">
                File Master Card: <span className="text-accent-foreground">{shortFile}</span>
              </h3>
              <span className="text-xs text-muted-foreground tnum hidden sm:inline">
                ({subParts.length} {subParts.length === 1 ? "Part" : "Parts"} · Max {chunkSize} per Part)
              </span>
            </div>
            <p className="text-xs text-muted-foreground font-sans leading-relaxed">
              All issues in this file are resolved in a unified batch pipeline. Vibe runs sequentially on this file to guarantee zero Git locks and workspace write collisions.
            </p>
          </div>

          {/* Top Status & Quick Action Badge */}
          <div className="flex items-center gap-2 shrink-0">
            {allCommitted ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-success/30 bg-success/40 px-3 py-1.5 text-xs tnum font-semibold text-success">
                <CheckCircle2 className="size-4 text-success" />
                All Fixes Committed &amp; Applied
              </span>
            ) : groupVerifying ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/15 px-3 py-1.5 text-xs tnum font-semibold text-accent-foreground">
                <RefreshCw className="size-3.5 animate-spin text-accent-foreground" />
                Vibe CLI agent verifying file...
              </span>
            ) : allVerifiedPassed ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-success/30 bg-success/40 px-3 py-1.5 text-xs tnum font-semibold text-success">
                <ShieldCheck className="size-4 text-success" />
                Verified &amp; Ready for Commit
              </span>
            ) : anyProposing ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/10 px-3 py-1.5 text-xs tnum font-semibold text-accent-foreground">
                <RefreshCw className="size-3.5 animate-spin text-accent-foreground" />
                Synthesizing batch proposals...
              </span>
            ) : allHaveProposals ? (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/15 px-3 py-1.5 text-xs tnum font-semibold text-accent-foreground">
                <Sparkles className="size-3.5 text-accent-foreground" />
                {cardIndices.length} Proposals Ready
              </span>
            ) : (
              <Can permission="autofix:run">
                <button
                  onClick={onProposeBatch}
                  disabled={anyProposing}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary hover:opacity-90 text-primary-foreground px-3.5 py-1.5 text-xs tnum font-bold shadow transition-all cursor-pointer disabled:opacity-50"
                >
                  <Sparkles className="size-3.5" /> Propose batch fix
                </button>
              </Can>
            )}
          </div>
        </div>

        {/* ── 3-Step Pipeline Bar ── */}
        <div className="mt-4 pt-3 border-t border-border/50">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
            {stages.map((s) => {
              const isActive = currentStage === s.n;
              const isDone = currentStage > s.n;
              return (
                <div
                  key={s.n}
                  className={`flex items-start gap-2.5 rounded-lg border p-2.5 transition-all ${
                    isDone
                      ? "border-success/40 bg-success/20 text-success"
                      : isActive
                      ? "border-primary/50 bg-primary/10 text-foreground ring-1 ring-[var(--primary)]/30"
                      : "border-border/40 bg-background/40 text-muted-foreground/60"
                  }`}
                >
                  <div className="mt-0.5 shrink-0">
                    {isDone ? (
                      <CheckCircle2 className="size-4 text-success" />
                    ) : (
                      <span
                        className={`grid size-4 place-items-center rounded-full text-xs font-bold ${
                          isActive
                            ? "bg-primary text-primary-foreground"
                            : "bg-muted/60 text-muted-foreground"
                        }`}
                      >
                        {s.n}
                      </span>
                    )}
                  </div>
                  <div className="space-y-0.5 min-w-0">
                    <div className="tnum text-xs font-semibold">{s.label}</div>
                    <div className="text-xs text-muted-foreground leading-tight line-clamp-1">
                      {s.desc}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* ── File Sub-Parts (n <= 3 chunks) ── */}
      <div className="p-5 space-y-5 bg-background/30">
        {subParts.map(({ partIndex, cardEntries }) => {
          const isCollapsed = Boolean(collapsedParts[partIndex]);
          const startNum = partIndex * chunkSize + 1;
          const endNum = startNum + cardEntries.length - 1;
          const partWasted = cardEntries.reduce(
            (acc, { card }) => acc + ((card as any)?.wasted_tokens ?? 0),
            0
          );
          const partProposalsReady = cardEntries.every(({ idx }) =>
            Boolean(gitopsCardStates[`card_${idx}`]?.proposal)
          );

          return (
            <div
              key={partIndex}
              className="rounded-lg border border-border/80 bg-card shadow-sm overflow-hidden transition-all"
            >
              {/* Part Header */}
              <div
                onClick={() => togglePart(partIndex)}
                className="flex items-center justify-between gap-3 px-4 py-3 bg-background/80 hover:bg-background border-b border-border/60 cursor-pointer select-none transition-colors"
              >
                <div className="flex items-center gap-3">
                  <span className="grid size-6 place-items-center rounded-lg bg-primary/60 border border-primary/50 tnum text-xs font-bold text-primary">
                    {partIndex + 1}
                  </span>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="tnum text-xs font-bold text-foreground">
                        Part {partIndex + 1} of {subParts.length}
                      </span>
                      <span className="text-xs tnum text-muted-foreground">
                        · Issues {startNum}–{endNum} ({cardEntries.length} {cardEntries.length === 1 ? "inefficiency" : "inefficiencies"})
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-3">
                  {partWasted > 0 && (
                    <span className="tnum text-xs font-bold text-warning bg-warning/30 border border-warning/40 px-2 py-0.5 rounded">
                      🪙 {partWasted.toLocaleString()} tokens
                    </span>
                  )}
                  {partProposalsReady ? (
                    <span className="tnum text-xs text-accent-foreground bg-primary/15 border border-primary/30 px-2 py-0.5 rounded flex items-center gap-1">
                      <Sparkles className="size-2.5" /> Proposals ready
                    </span>
                  ) : (
                    <span className="tnum text-xs text-muted-foreground">Drafting...</span>
                  )}
                  <button className="text-muted-foreground hover:text-foreground">
                    {isCollapsed ? <ChevronDown className="size-4" /> : <ChevronUp className="size-4" />}
                  </button>
                </div>
              </div>

              {/* Part Content: List of Issues */}
              {!isCollapsed && (
                <div className="p-4 space-y-4 divide-y divide-border/40">
                  {cardEntries.map(({ card, idx }, localIndex) => {
                    const cardKey = `card_${idx}`;
                    const state = gitopsCardStates[cardKey];
                    const catInfo = humanizeCategory(card.anomaly_category);
                    const proposal = state?.proposal;
                    const diffOpen = Boolean(expandedDiffs[idx]);
                    // The patch only exists after verification (the fixer writes it in the sandbox).
                    const unifiedDiff = state?.verification?.unified_diff || "";
                    const hasCodeDiff = Boolean(unifiedDiff);
                    const reproTests = (state?.verification?.tests || []).filter((t) => t.role === "repro").length;

                    return (
                      <div key={idx} className={`space-y-3 ${localIndex > 0 ? "pt-4" : ""}`}>
                        {/* Issue Sub-Header */}
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="tnum text-xs font-bold text-muted-foreground">
                              Issue #{idx + 1}
                            </span>
                            <span className={`rounded-md px-2 py-0.5 tnum text-xs font-bold border ${catInfo.tagClass}`}>
                              {catInfo.label}
                            </span>
                            <span className="tnum text-xs text-foreground font-semibold flex items-center gap-1">
                              <Cpu className="size-3 text-accent-foreground" />
                              {card.failing_component}
                            </span>
                          </div>

                          <div className="flex items-center gap-2">
                            {(card as any).wasted_tokens > 0 && (
                              <span className="tnum text-xs font-bold text-destructive">
                                -{(card as any).wasted_tokens.toLocaleString()} tok
                              </span>
                            )}
                            {state?.verification && (
                              <span
                                className={`text-xs px-1.5 py-0.5 rounded border flex items-center gap-1 ${
                                  state.verification.overall_passed
                                    ? "text-success bg-success/15 border-success/40"
                                    : state.verification.patch_ready
                                      ? "text-warning bg-warning/15 border-warning/40"
                                      : "text-destructive bg-destructive/15 border-destructive/40"
                                }`}
                              >
                                <CheckCircle2 className="size-3" /> {state.verification.verification_label || "Verified"}
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Dual Diagnosis / Fix Box */}
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs">
                          {/* Diagnosis */}
                          <div className="p-3 rounded-lg bg-destructive/15 border border-destructive/30 space-y-1">
                            <div className="flex items-center gap-1 text-xs tnum font-bold text-destructive">
                              <AlertTriangle className="size-3" /> Problem &amp; Diagnosis
                            </div>
                            <p className="text-foreground font-sans text-xs leading-relaxed">
                              {toDisplayText(
                                (card as any).verbal_diagnosis ||
                                  card.diagnosis?.root_cause ||
                                  card.diagnosis?.summary,
                                "Token inefficiency detected during execution trace."
                              )}
                            </p>
                          </div>

                          {/* Fix Directive */}
                          <div className="p-3 rounded-lg bg-success/15 border border-success/30 space-y-1">
                            <div className="flex items-center gap-1 text-xs tnum font-bold text-success">
                              <CheckCircle2 className="size-3" /> Actionable fix directive
                            </div>
                            <p className="text-foreground font-sans text-xs leading-relaxed">
                              {toDisplayText(
                                (card as any).verbal_fix ||
                                  proposal?.code_fix?.description ||
                                  card.diagnosis?.actionable_suggestion,
                                "Apply response caching & optimize redundant invocation loop."
                              )}
                            </p>
                          </div>
                        </div>

                        {/* Code Diff Preview (if proposal generated) */}
                        {proposal && hasCodeDiff && (
                          <div className="rounded-lg border border-border/60 bg-background overflow-hidden">
                            <button
                              type="button"
                              onClick={() => toggleDiff(idx)}
                              className="w-full flex items-center justify-between px-3 py-2 text-xs tnum text-foreground hover:text-foreground bg-background/30 border-b border-border/40 transition-colors"
                            >
                              <span className="flex items-center gap-2">
                                <Code2 className="size-3.5 text-accent-foreground" />
                                <span className="font-semibold">Verified patch for #{idx + 1}</span>
                                {proposal.pr_title && (
                                  <span className="text-muted-foreground truncate max-w-sm">
                                    — {proposal.pr_title}
                                  </span>
                                )}
                              </span>
                              <span className="text-xs text-accent-foreground flex items-center gap-1">
                                {diffOpen ? "Hide diff" : "Inspect diff"}
                                {diffOpen ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />}
                              </span>
                            </button>

                            {diffOpen && (
                              <div className="p-3 space-y-2">
                                <div className="text-xs text-muted-foreground">
                                  {reproTests > 0
                                    ? `${reproTests} reproduction test(s) failed before this patch and pass after it.`
                                    : "No test reproduced this defect; review the patch before committing."}
                                </div>
                                <pre className="p-2 rounded bg-background/50 border border-border/60 font-mono text-[11px] overflow-x-auto whitespace-pre max-h-72">
                                  {unifiedDiff}
                                </pre>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}

        {/* ── Live Vibe Terminal Console (embedded inside Master Card) ── */}
        {(groupVerifying || (groupVerifyLogs && groupVerifyLogs.length > 0)) && (
          <div className="rounded-lg border border-primary/30 bg-background overflow-hidden shadow-inner tnum text-xs">
            <div className="flex items-center justify-between px-4 py-2.5 bg-card/80 border-b border-border">
              <div className="flex items-center gap-2 text-accent-foreground font-semibold text-xs">
                <Terminal className="size-3.5 text-accent-foreground" />
                <span>Live Mistral Vibe Console — {shortFile}</span>
                {groupVerifying && <RefreshCw className="size-3 animate-spin text-accent-foreground ml-1" />}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleCopy(groupVerifyLogs.join("\n"), `grp_logs_${groupKey}`)}
                  className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                >
                  {copiedKey === `grp_logs_${groupKey}` ? <Check className="size-3 text-success" /> : <Copy className="size-3" />}
                  {copiedKey === `grp_logs_${groupKey}` ? "Copied" : "Copy output"}
                </button>
                <button
                  type="button"
                  onClick={() => setShowVibeConsole(!showVibeConsole)}
                  className="text-muted-foreground hover:text-foreground"
                >
                  {showVibeConsole ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                </button>
              </div>
            </div>

            {showVibeConsole && (
              <div className="p-3.5 max-h-56 overflow-y-auto space-y-1 text-xs text-foreground leading-relaxed tnum select-text bg-background/60">
                {groupVerifyLogs.map((logLine, logIdx) => (
                  <div
                    key={logIdx}
                    className={`${
                      logLine.includes("✅")
                        ? "text-success font-semibold"
                        : logLine.includes("❌")
                        ? "text-destructive font-semibold"
                        : logLine.includes("──")
                        ? "text-accent-foreground pt-1"
                        : "text-foreground"
                    }`}
                  >
                    {logLine}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* ── File Master Unified Action Bar ── */}
      <div className="p-5 border-t border-border/80 bg-card">
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="space-y-0.5 text-center sm:text-left">
            <div className="tnum text-xs font-bold text-foreground">
              Master Action: {shortFile} ({cardIndices.length} Issues)
            </div>
            <p className="text-xs font-sans text-muted-foreground">
              {allCommitted
                ? "All code changes applied and committed to Git branch."
                : allVerifiedPassed
                ? "Verification complete. Approve to atomically commit all fixes."
                : groupVerifying
                ? "Mistral Vibe CLI agent is patching code and executing tests..."
                : allHaveProposals
                ? "Proposals synthesized. Launch Vibe batch agent to verify."
                : "Generate consolidated proposals to begin remediation."}
            </p>
          </div>

          <div className="flex items-center gap-3 flex-wrap justify-center sm:justify-end">
            {/* Step 1: Propose Batch */}
            {!allHaveProposals && (
              <Can permission="autofix:run">
                <button
                  type="button"
                  onClick={onProposeBatch}
                  disabled={anyProposing}
                  className="inline-flex items-center gap-2 rounded-lg bg-primary hover:opacity-90 text-primary-foreground px-5 py-2.5 tnum text-xs font-bold shadow-md transition-all cursor-pointer disabled:opacity-50"
                >
                  {anyProposing ? (
                    <>
                      <RefreshCw className="size-3.5 animate-spin" /> Synthesizing proposals...
                    </>
                  ) : (
                    <>
                      <Sparkles className="size-3.5" /> Generate Proposals for All {cardIndices.length} Issues
                    </>
                  )}
                </button>
              </Can>
            )}

            {/* Step 2: Run Vibe Batch Verification */}
            {allHaveProposals && !allCommitted && (
              <Can permission="autofix:run">
                <button
                  type="button"
                  onClick={() => onVerifyGroup(groupKey)}
                  disabled={groupVerifying}
                  className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-primary to-info hover:from-primary hover:to-info text-foreground px-5 py-2.5 tnum text-xs font-bold shadow-lg transition-all cursor-pointer disabled:opacity-50"
                >
                  {groupVerifying ? (
                    <>
                      <RefreshCw className="size-3.5 animate-spin" /> Running Vibe Agent for {shortFile}...
                    </>
                  ) : anyVerified ? (
                    <>
                      <RefreshCw className="size-3.5" /> Re-run Vibe batch verification
                    </>
                  ) : (
                    <>
                      <Terminal className="size-3.5" /> Run Vibe Batch Fix for {shortFile}
                    </>
                  )}
                </button>
              </Can>
            )}

            {/* Step 3: Atomic Commit All & Open PR */}
            {allVerifiedPassed && !allCommitted && (
              <Can permission="autofix:approve">
                <button
                  type="button"
                  onClick={onApplyAll}
                  disabled={bulkCommitting}
                  className="inline-flex items-center gap-2 rounded-lg bg-success hover:bg-success text-primary-foreground px-5 py-2.5 tnum text-xs font-bold shadow-lg transition-all cursor-pointer disabled:opacity-50"
                >
                  {bulkCommitting ? (
                    <>
                      <RefreshCw className="size-3.5 animate-spin" /> Committing fixes...
                    </>
                  ) : (
                    <>
                      <GitPullRequest className="size-3.5" /> Commit All &amp; Open PR
                    </>
                  )}
                </button>
              </Can>
            )}

            {/* PR Details if opened */}
            {bulkCommitResult && (
              <div className="flex items-center gap-2 text-xs tnum text-success bg-success/40 border border-success/40 rounded-lg px-4 py-2">
                <CheckCircle2 className="size-4 text-success" />
                <span className="font-semibold">PR #{bulkCommitResult.pr_number || "Open"} Created</span>
                {bulkCommitResult.pr_url && (
                  <a
                    href={bulkCommitResult.pr_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline hover:text-foreground flex items-center gap-1 font-bold ml-1"
                  >
                    <ExternalLink className="size-3" /> View on GitHub
                  </a>
                )}
                <PrCiStatus prNumber={bulkCommitResult.pr_number} />
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
