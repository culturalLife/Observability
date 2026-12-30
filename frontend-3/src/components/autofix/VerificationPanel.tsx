/**
 * VerificationPanel.tsx
 * ---------------------
 * Live progress and result of a pytest-engine verification (Auto-Fix Route B):
 *   1 Prepare  sandbox + trace replay      4 Fix     the fixer patches the target function
 *   2 Reproduce a test fails like production 5 Gates  scope, compile, signature, tests, regression…
 *   3 Freeze   tests locked + baseline     6 Result  reproduced_and_fixed | unverified_patch | failed
 */

import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleDashed,
  MinusCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Terminal,
  TestTube,
  XCircle,
} from "lucide-react";
import {
  MISTRAL_BUSY_MESSAGE,
  type ApiRemediationCard,
  type ApiReplaySummary,
  type ApiRoutingInfo,
  type ApiVerificationGate,
  type ApiVerifyFixResponse,
} from "@/api/client";

// ── Types ────────────────────────────────────────────────────────────────────

export interface LiveTestState {
  role?: string | undefined;
  before?:
    { passed: boolean; valid?: boolean | undefined; detail?: string | undefined } | undefined;
  after?: { passed: boolean; detail?: string | undefined } | undefined;
}

export interface GitOpsCardState {
  proposing?: boolean;
  proposal?: any;
  verifying?: boolean;
  verifyStreamLogs?: string[];
  verifyCurrentStep?: { step: number; title: string; detail: string };
  verifyCompletedSteps?: number[];
  verifyTestsLive?: Record<string, LiveTestState>;
  verifyGatesLive?: ApiVerificationGate[];
  verifyReplay?: ApiReplaySummary | undefined;
  verifyAttempt?: number | undefined;
  reviewedUnverified?: boolean;
  verification?: ApiVerifyFixResponse | undefined;
  verifyError?: string | null;
  applying?: boolean;
  result?: any;
  generating_pr?: boolean;
  pr_result?: any;
  pr_error?: string | null;
  error?: string | null;
}

export interface VerificationPanelProps {
  card: ApiRemediationCard;
  cardKey: string;
  cardState: GitOpsCardState | undefined;
  openTerminalLogs: boolean;
  onToggleTerminalLogs: () => void;
  onVerify: () => void;
}

const STEPS = [
  { step: 1, title: "Prepare", desc: "Sandbox and trace replay" },
  { step: 2, title: "Reproduce", desc: "Test fails like production" },
  { step: 3, title: "Freeze", desc: "Tests locked, baseline run" },
  { step: 4, title: "Fix", desc: "Patch the target function" },
  { step: 5, title: "Gates", desc: "Scope, tests, regressions" },
  { step: 6, title: "Result", desc: "Nothing is committed" },
];

const LEVEL_STYLE: Record<string, { cls: string; label: string }> = {
  reproduced_and_fixed: {
    cls: "bg-success/20 border-success/60 text-success",
    label: "Reproduced and fixed",
  },
  unverified_patch: {
    cls: "bg-warning/20 border-warning/60 text-warning",
    label: "Patched, not reproduced — needs review",
  },
  failed: { cls: "bg-destructive/20 border-destructive/60 text-destructive", label: "Not fixed" },
};

function shortTestName(nodeid: string): string {
  return nodeid.split("::").slice(1).join("::") || nodeid;
}

function Outcome({ value }: { value?: string | null }) {
  if (!value) return <span className="text-muted-foreground">—</span>;
  const passed = value === "passed";
  return (
    <span
      className={`inline-flex items-center gap-1 ${passed ? "text-success" : "text-destructive"}`}
    >
      {passed ? (
        <CheckCircle2 className="size-3 shrink-0" />
      ) : (
        <XCircle className="size-3 shrink-0" />
      )}
      <span className="font-mono text-[11px] break-all">{value}</span>
    </span>
  );
}

function GateList({ gates }: { gates: ApiVerificationGate[] }) {
  if (gates.length === 0) return null;
  return (
    <ul className="space-y-1">
      {gates.map((g) => (
        <li key={g.gate} className="flex items-start gap-2 text-xs">
          {g.skipped ? (
            <MinusCircle className="size-3.5 text-muted-foreground shrink-0 mt-px" />
          ) : g.passed ? (
            <CheckCircle2 className="size-3.5 text-success shrink-0 mt-px" />
          ) : (
            <XCircle className="size-3.5 text-destructive shrink-0 mt-px" />
          )}
          <span className="font-semibold text-foreground shrink-0">{g.name}</span>
          {g.detail && (
            <span
              className={`min-w-0 break-words ${g.passed || g.skipped ? "text-muted-foreground" : "text-destructive"}`}
            >
              {g.detail}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function ReplayStrip({ replay }: { replay: ApiReplaySummary }) {
  const parts: string[] = [];
  if (replay.exception) parts.push(replay.exception);
  parts.push(
    `${replay.llm_call_count ?? 0} LLM / ${replay.tool_call_count ?? 0} tool calls recorded`,
  );
  if (replay.latency_type) parts.push(`latency: ${replay.latency_type}`);
  if (replay.slowest_child)
    parts.push(`slowest: ${replay.slowest_child.name} (${replay.slowest_child.duration_ms} ms)`);
  return (
    <div className="flex items-start gap-2 p-2 rounded-lg bg-info/10 border border-info/30 text-xs text-foreground">
      <TestTube className="size-3.5 text-info shrink-0 mt-px" />
      <span className="min-w-0 break-words">
        <span className="font-semibold text-info">Replay: </span>
        {parts.join(" · ")}
      </span>
    </div>
  );
}

function RoutingStrip({ routing }: { routing: ApiRoutingInfo }) {
  const attempts = routing.attempts ?? [];
  const classBadge =
    routing.defect_class === "simple"
      ? "bg-success/15 text-success border-success/40"
      : routing.defect_class === "complex"
        ? "bg-warning/15 text-warning border-warning/40"
        : "bg-muted text-muted-foreground border-border";
  return (
    <div className="p-2.5 rounded-lg bg-background/70 border border-border/70 space-y-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-foreground">Model routing</span>
        <span className="font-mono text-[11px] text-muted-foreground">mode: {routing.mode}</span>
        {routing.defect_class && (
          <span className={`rounded border px-1.5 py-0.5 text-[11px] font-semibold ${classBadge}`}>
            {routing.defect_class}
          </span>
        )}
        {routing.used_fallback && (
          <span className="text-[11px] text-muted-foreground">(fallback)</span>
        )}
        {routing.reason && (
          <span className="min-w-0 break-words text-muted-foreground">{routing.reason}</span>
        )}
      </div>
      {attempts.length > 0 && (
        <div className="overflow-x-auto rounded border border-border/60">
          <table className="w-full text-[11px]">
            <thead className="bg-muted/40 text-muted-foreground">
              <tr>
                <th className="text-left font-semibold p-1.5">Role</th>
                <th className="text-left font-semibold p-1.5">Try</th>
                <th className="text-left font-semibold p-1.5">Model</th>
                <th className="text-left font-semibold p-1.5">Thinking</th>
                <th className="text-right font-semibold p-1.5">Time</th>
                <th className="text-right font-semibold p-1.5">Tokens</th>
              </tr>
            </thead>
            <tbody>
              {attempts.map((a, idx) => (
                <tr key={`${a.role}-${a.attempt}-${idx}`} className="border-t border-border/50">
                  <td className="p-1.5">{a.role === "test_author" ? "test author" : a.role}</td>
                  <td className="p-1.5 tnum">{a.attempt}</td>
                  <td className="p-1.5 font-mono">{a.model}</td>
                  <td className="p-1.5 font-mono text-muted-foreground">{a.thinking ?? "default"}</td>
                  <td className="p-1.5 text-right tnum text-muted-foreground">
                    {a.duration_s != null ? `${a.duration_s.toFixed(1)}s` : "—"}
                  </td>
                  <td className="p-1.5 text-right tnum text-muted-foreground">
                    {a.tokens?.total_tokens != null ? a.tokens.total_tokens.toLocaleString() : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ── Component ────────────────────────────────────────────────────────────────

export function VerificationPanel({
  cardState,
  openTerminalLogs: termLogsOpen,
  onToggleTerminalLogs,
  onVerify,
}: VerificationPanelProps) {
  const [showTestCode, setShowTestCode] = useState(false);
  const verifying = cardState?.verifying ?? false;
  const verification = cardState?.verification;
  const verifyError = cardState?.verifyError;
  const liveTests = Object.entries(cardState?.verifyTestsLive ?? {});
  const logs = cardState?.verifyStreamLogs ?? [];

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          onClick={onVerify}
          disabled={verifying}
          className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold shadow transition-all cursor-pointer ${
            verifying
              ? "bg-primary/15 text-foreground cursor-wait"
              : "bg-primary hover:bg-primary text-primary-foreground"
          }`}
        >
          {verifying ? (
            <>
              <RefreshCw className="size-3 animate-spin" /> Verifying…
            </>
          ) : verification ? (
            <>
              <RefreshCw className="size-3" /> Verify again
            </>
          ) : (
            <>
              <TestTube className="size-3" /> Reproduce &amp; fix with tests
            </>
          )}
        </button>
        {verification?.run_id && (
          <span className="font-mono text-[11px] text-muted-foreground">
            run {verification.run_id}
          </span>
        )}
      </div>

      {!verifying && !verification && (
        <div className="p-4 rounded-lg bg-background/70 border border-border/80 text-muted-foreground space-y-2">
          <div className="flex items-center gap-2 text-foreground font-semibold">
            <ShieldCheck className="size-4 text-accent-foreground" />
            <span>Test-first verification</span>
          </div>
          <p className="leading-relaxed">
            A Vibe agent writes a pytest test from the recorded trace that fails on the current code
            the same way production failed. The test is then locked and a second agent patches only
            the target function. The patch must pass that test, the repository's tests and every
            earlier Auto-Fix test. Nothing is committed until you approve.
          </p>
        </div>
      )}

      {/* ── Live progress ── */}
      {verifying && (
        <div className="p-4 rounded-lg border border-primary/50 bg-card space-y-3">
          <div className="grid grid-cols-3 md:grid-cols-6 gap-2">
            {STEPS.map((s) => {
              const current = cardState?.verifyCurrentStep?.step ?? 1;
              const done =
                (cardState?.verifyCompletedSteps ?? []).includes(s.step) || current > s.step;
              const active = current === s.step && !done;
              return (
                <div
                  key={s.step}
                  className={`p-2 rounded-lg border ${
                    done
                      ? "bg-success/15 border-success/40 text-success"
                      : active
                        ? "bg-primary/15 border-primary text-primary"
                        : "bg-card/40 border-border/50 text-muted-foreground"
                  }`}
                >
                  <div className="flex items-center gap-1.5 font-semibold">
                    {done ? (
                      <CheckCircle2 className="size-3.5 shrink-0" />
                    ) : active ? (
                      <RefreshCw className="size-3.5 animate-spin shrink-0" />
                    ) : (
                      <CircleDashed className="size-3.5 shrink-0" />
                    )}
                    <span>{s.title}</span>
                  </div>
                  <div className="text-[11px] text-muted-foreground truncate">{s.desc}</div>
                </div>
              );
            })}
          </div>

          {cardState?.verifyCurrentStep && (
            <div className="flex items-center gap-2 p-2 rounded-lg bg-card/70 border border-border text-foreground">
              <RefreshCw className="size-3 animate-spin text-accent-foreground shrink-0" />
              <span className="font-semibold">{cardState.verifyCurrentStep.title}:</span>
              <span className="truncate">{cardState.verifyCurrentStep.detail}</span>
            </div>
          )}

          {cardState?.verifyReplay && <ReplayStrip replay={cardState.verifyReplay} />}

          {liveTests.length > 0 && (
            <div className="space-y-1">
              <div className="font-semibold text-muted-foreground">
                Tests (before → after the patch)
              </div>
              {liveTests.map(([nodeid, t]) => (
                <div
                  key={nodeid}
                  className="flex flex-wrap items-center gap-2 rounded border border-border/60 p-1.5"
                >
                  <span
                    className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${t.role === "repro" ? "bg-destructive/15 text-destructive" : "bg-muted text-muted-foreground"}`}
                  >
                    {t.role === "repro" ? "repro" : "context"}
                  </span>
                  <span className="font-mono text-[11px] text-foreground break-all">
                    {shortTestName(nodeid)}
                  </span>
                  <span className="ml-auto flex items-center gap-2">
                    {t.before && (
                      <span
                        className={
                          t.before.valid === false ? "text-warning" : "text-muted-foreground"
                        }
                      >
                        before: {t.before.passed ? "passed" : "failed"}
                        {t.before.valid === false ? " (rejected)" : ""}
                      </span>
                    )}
                    {t.after && (
                      <span className={t.after.passed ? "text-success" : "text-destructive"}>
                        after: {t.after.passed ? "passed" : "failed"}
                      </span>
                    )}
                  </span>
                </div>
              ))}
            </div>
          )}

          {(cardState?.verifyGatesLive?.length ?? 0) > 0 && (
            <div className="space-y-1">
              <div className="font-semibold text-muted-foreground">
                Gates, attempt {cardState?.verifyAttempt ?? "?"}
              </div>
              <GateList gates={cardState?.verifyGatesLive ?? []} />
            </div>
          )}

          <div className="space-y-1">
            <div className="flex items-center gap-1.5 text-muted-foreground">
              <Terminal className="size-3 text-accent-foreground" />
              <span>Agent activity</span>
            </div>
            <div className="bg-background/90 border border-border/80 rounded-lg p-2.5 font-mono text-[11px] max-h-40 overflow-y-auto space-y-0.5">
              {logs.slice(-200).map((line, i) => (
                <div key={i} className="leading-tight break-all text-muted-foreground">
                  {line}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* ── Result ── */}
      {verification && (
        <div className="space-y-3 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            {(() => {
              const level = String(
                verification.verification_level ||
                  (verification.overall_passed ? "reproduced_and_fixed" : "failed"),
              );
              const style = LEVEL_STYLE[level] ?? LEVEL_STYLE["failed"]!;
              return (
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border font-semibold ${style.cls}`}
                >
                  {level === "reproduced_and_fixed" ? (
                    <CheckCircle2 className="size-3.5" />
                  ) : level === "unverified_patch" ? (
                    <AlertTriangle className="size-3.5" />
                  ) : (
                    <XCircle className="size-3.5" />
                  )}
                  {verification.verification_label || style.label}
                </span>
              );
            })()}
            <span className="text-muted-foreground tnum">
              {Math.round((verification.duration_ms || 0) / 1000)}s
              {verification.attempts
                ? ` · ${verification.attempts} attempt${verification.attempts > 1 ? "s" : ""}`
                : ""}
              {verification.calibration?.kind ? ` · ${verification.calibration.kind} defect` : ""}
            </span>
          </div>

          {verification.warnings && verification.warnings.length > 0 && (
            <div className="p-2.5 rounded bg-warning/15 border border-warning/50 text-warning">
              <div className="font-semibold flex items-center gap-1">
                <AlertTriangle className="size-3" /> Check before applying
              </div>
              <ul className="list-disc pl-4 space-y-0.5 break-words">
                {verification.warnings.map((warning, i) => (
                  <li key={i}>{warning}</li>
                ))}
              </ul>
            </div>
          )}

          {verification.error && (
            <div className="p-2.5 rounded bg-destructive/15 border border-destructive/50 text-destructive">
              <div className="font-semibold flex items-center gap-1">
                <AlertTriangle className="size-3" /> Verification could not run
              </div>
              <div className="break-words">{verification.error}</div>
            </div>
          )}

          {verification.replay_summary && Object.keys(verification.replay_summary).length > 0 && (
            <ReplayStrip replay={verification.replay_summary} />
          )}

          {verification.routing && <RoutingStrip routing={verification.routing} />}

          {verification.summary_text && !verification.error && (
            <div className="rounded-lg border border-primary/40 bg-primary/5 p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-semibold text-primary">
                <Sparkles className="size-3.5" /> Summary
              </div>
              <div className="text-foreground/90 leading-relaxed whitespace-pre-wrap">
                {verification.summary_text}
              </div>
            </div>
          )}

          {(verification.tests?.length ?? 0) > 0 && (
            <div className="space-y-1">
              <div className="font-semibold text-foreground">Tests written for this defect</div>
              <div className="overflow-x-auto rounded border border-border/60">
                <table className="w-full text-xs">
                  <thead className="bg-muted/40 text-muted-foreground">
                    <tr>
                      <th className="text-left font-semibold p-1.5">Test</th>
                      <th className="text-left font-semibold p-1.5">Role</th>
                      <th className="text-left font-semibold p-1.5">Before the fix</th>
                      <th className="text-left font-semibold p-1.5">After the fix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {verification.tests!.map((t) => (
                      <tr key={t.nodeid} className="border-t border-border/50 align-top">
                        <td className="p-1.5 font-mono text-[11px] break-all">
                          {shortTestName(t.nodeid)}
                        </td>
                        <td className="p-1.5">{t.role}</td>
                        <td className="p-1.5">
                          <Outcome value={t.before ?? null} />
                        </td>
                        <td className="p-1.5">
                          <Outcome value={t.after ?? null} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {(verification.calibration?.discarded?.length ?? 0) > 0 && (
            <details className="rounded border border-border/60 p-2">
              <summary className="cursor-pointer text-muted-foreground">
                {verification.calibration!.discarded!.length} test(s) rejected during calibration
              </summary>
              <ul className="mt-1.5 space-y-1">
                {verification.calibration!.discarded!.map((d) => (
                  <li key={d.nodeid}>
                    <span className="font-mono text-[11px]">{shortTestName(d.nodeid)}</span>
                    <span className="text-muted-foreground">
                      {" "}
                      ({d.role}): {d.reason}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}

          {(verification.gates?.length ?? 0) > 0 && (
            <div className="space-y-1">
              <div className="font-semibold text-foreground">Gates</div>
              <GateList gates={verification.gates ?? []} />
            </div>
          )}

          {verification.test_code && (
            <div className="space-y-1">
              <button
                onClick={() => setShowTestCode((v) => !v)}
                className="flex items-center gap-1 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              >
                <TestTube className="size-3 text-accent-foreground" />
                <span className="font-mono text-[11px]">{verification.test_file}</span>
                {showTestCode ? (
                  <ChevronUp className="size-3" />
                ) : (
                  <ChevronDown className="size-3" />
                )}
              </button>
              {showTestCode && (
                <pre className="p-2.5 rounded bg-background/90 border border-border font-mono text-[11px] overflow-x-auto max-h-80 whitespace-pre">
                  {verification.test_code}
                </pre>
              )}
            </div>
          )}

          {logs.length > 0 && (
            <div className="space-y-1">
              <button
                onClick={onToggleTerminalLogs}
                className="flex items-center gap-1 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              >
                <Terminal className="size-3 text-accent-foreground" />
                <span>{termLogsOpen ? "Hide agent activity" : "Show agent activity"}</span>
                {termLogsOpen ? (
                  <ChevronUp className="size-3" />
                ) : (
                  <ChevronDown className="size-3" />
                )}
              </button>
              {termLogsOpen && (
                <div className="p-2.5 rounded bg-background/90 border border-border font-mono text-[11px] overflow-x-auto max-h-56 whitespace-pre-wrap leading-relaxed">
                  {logs.join("\n")}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {verifyError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 p-2 rounded bg-destructive/15 border border-destructive/50 text-destructive"
        >
          <span>{verifyError}</span>
          {verifyError.toLowerCase().includes(MISTRAL_BUSY_MESSAGE.slice(0, 15).toLowerCase()) && (
            <button
              type="button"
              onClick={onVerify}
              disabled={verifying}
              className="rounded border border-destructive/50 bg-card px-2 py-1 text-xs font-medium text-foreground hover:bg-muted disabled:opacity-50 cursor-pointer"
            >
              Try again
            </button>
          )}
        </div>
      )}
    </div>
  );
}
