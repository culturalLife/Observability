import type { Pop } from "@/components/shared/primitives";

const PROJECT_COLORS: Pop[] = ["cyan", "violet", "lime", "amber", "pink"];

/** Stable accent colour for a project, derived from its workflow name. */
export function projectColor(name: string): Pop {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
  return PROJECT_COLORS[Math.abs(hash) % PROJECT_COLORS.length]!;
}

export type WorkflowHealth = "idle" | "healthy" | "recovering" | "degraded" | "failing";

/** Higher is worse; used to sort the workflows that need attention first. */
export const HEALTH_SEVERITY: Record<WorkflowHealth, number> = {
  idle: 0,
  healthy: 1,
  recovering: 2,
  degraded: 3,
  failing: 4,
};

/**
 * Health of a workflow in the selected range, from how often its traces fail
 * and whether the most recent one did:
 *   healthy     no failed traces
 *   recovering  some failed, but the latest trace succeeded
 *   degraded    the latest trace did not succeed, and up to half of them failed
 *   failing     the latest trace did not succeed, and more than half of them failed
 */
export function workflowHealth(p: {
  total_traces: number;
  failed_traces: number;
  error_rate_pct: number;
  last_status: string | null;
}): WorkflowHealth {
  if (p.total_traces === 0) return "idle";
  if (p.failed_traces === 0) return "healthy";
  if (p.last_status === "COMPLETED") return "recovering";
  return p.error_rate_pct > 50 ? "failing" : "degraded";
}

/**
 * Readable name for a workflow. Workflows without a definition only have their
 * identifier ("wf_zero_day_vulnerability_triage"), which is turned into
 * "Zero day vulnerability triage"; the identifier stays available as `id`.
 */
export function workflowLabel(p: { name: string; display_name: string }): { label: string; id: string | null } {
  if (p.display_name && p.display_name !== p.name) {
    // "Unassigned" / "unassigned": the identifier adds nothing.
    const same = p.display_name.toLowerCase() === p.name.toLowerCase();
    return { label: p.display_name, id: same ? null : p.name };
  }
  const words = p.name.replace(/^wf[_-]/i, "").replace(/[_-]+/g, " ").trim();
  if (!words || words === p.name) return { label: p.name, id: null };
  return { label: words.charAt(0).toUpperCase() + words.slice(1), id: p.name };
}
