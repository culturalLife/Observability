import { cn } from "@/lib/utils";
import { workflowHealth, type WorkflowHealth } from "@/lib/projects";
import type { ApiTraceOutcome } from "@/api/client";

const HEALTH: Record<Exclude<WorkflowHealth, "idle">, { dot: string; label: string; hint: string }> = {
  healthy: { dot: "bg-success", label: "Healthy", hint: "No failed traces in this range" },
  recovering: { dot: "bg-info", label: "Recovering", hint: "Some traces failed, but the latest one succeeded" },
  degraded: { dot: "bg-warning", label: "Degraded", hint: "The latest trace failed; up to half of the traces failed" },
  failing: { dot: "bg-destructive", label: "Failing", hint: "The latest trace failed; more than half of the traces failed" },
};

/** Health of a workflow in the selected range, from its error rate and its latest trace. */
export function ProjectHealth({
  project,
}: {
  project: { total_traces: number; failed_traces: number; error_rate_pct: number; last_status: string | null };
}) {
  const health = workflowHealth(project);
  if (health === "idle") return <span className="text-xs whitespace-nowrap text-subtle">No traces</span>;
  const h = HEALTH[health];
  return (
    <span className="inline-flex items-center gap-1.5 text-xs whitespace-nowrap" title={h.hint}>
      <span className={cn("size-1.5 rounded-full", h.dot)} />
      {h.label}
    </span>
  );
}

const OUTCOME_CLASS: Record<ApiTraceOutcome, string> = {
  success: "bg-success/80",
  failed: "bg-destructive/80",
  running: "bg-info/80",
  other: "bg-subtle",
};

/** One bar per recent trace, oldest first: shows whether failures are old or still happening. */
export function OutcomeTrend({ outcomes, slots = 12 }: { outcomes: ApiTraceOutcome[] | undefined; slots?: number }) {
  const recent = (outcomes ?? []).slice(-slots);
  if (recent.length === 0) return <span className="text-subtle">—</span>;
  const failed = recent.filter((o) => o === "failed").length;
  return (
    <div
      className="flex h-4 items-end gap-0.5"
      role="img"
      aria-label={`Last ${recent.length} traces, oldest first: ${failed} failed`}
      title={`Last ${recent.length} trace${recent.length === 1 ? "" : "s"}, oldest first · ${failed} failed`}
    >
      {/* Empty slots keep the newest trace at the same position in every row. */}
      {Array.from({ length: slots - recent.length }).map((_, i) => (
        <span key={`empty-${i}`} className="h-1 w-1 rounded-[1px] bg-muted" />
      ))}
      {recent.map((o, i) => (
        <span key={i} className={cn("w-1 rounded-[1px]", OUTCOME_CLASS[o], o === "failed" ? "h-4" : "h-2.5")} />
      ))}
    </div>
  );
}

/** Stacked bar of run outcomes: completed, failed, still running. */
export function OutcomeBar({
  completed,
  failed,
  running,
  className,
}: {
  completed: number;
  failed: number;
  running: number;
  className?: string;
}) {
  const total = completed + failed + running;
  return (
    <div
      className={cn("flex h-1.5 overflow-hidden rounded-full bg-muted", className)}
      title={`${completed} success · ${failed} failed · ${running} running`}
    >
      {total > 0 && (
        <>
          <div className="bg-success/80" style={{ width: `${(completed / total) * 100}%` }} />
          <div className="bg-destructive/80" style={{ width: `${(failed / total) * 100}%` }} />
          <div className="bg-info/80" style={{ width: `${(running / total) * 100}%` }} />
        </>
      )}
    </div>
  );
}
