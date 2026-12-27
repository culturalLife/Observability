import type { FixRecord, FixSource, FixStatus } from "@/api/client";
import type { Pop } from "@/components/shared/primitives";

/** Label, colour and one-line meaning of each history status. */
export const FIX_STATUS: Record<FixStatus, { label: string; color: Pop; hint: string }> = {
  proposed: {
    label: "Proposed",
    color: "violet",
    hint: "A fix is proposed and has not been verified yet.",
  },
  verification_passed: {
    label: "Verified",
    color: "lime",
    hint: "Verification passed. Waiting for approval to commit.",
  },
  verification_failed: {
    label: "Tests failed",
    color: "pink",
    hint: "Verification ran and the fix did not pass.",
  },
  verification_unverified: {
    label: "Needs review",
    color: "amber",
    hint: "The patch passed every gate, but no test reproduced the failure. Review the diff before committing.",
  },
  committed: {
    label: "Committed",
    color: "cyan",
    hint: "Committed to the dev branch. No pull request yet.",
  },
  pr_open: { label: "PR open", color: "primary", hint: "Part of an open dev → main pull request." },
  verified_in_prod: {
    label: "Verified in prod",
    color: "lime",
    hint: "Merged PR checked against post-merge traces with no matching failures.",
  },
  regressed: {
    label: "Regressed",
    color: "pink",
    hint: "A post-merge trace reproduced the original defect.",
  },
  applied: {
    label: "Applied to agent",
    color: "lime",
    hint: "The new instructions are live on the Mistral agent.",
  },
  rolled_back: {
    label: "Rolled back",
    color: "amber",
    hint: "The agent's previous version was restored.",
  },
  dismissed: { label: "Dismissed", color: "slate", hint: "A reviewer dismissed this fix." },
  error: { label: "Error", color: "pink", hint: "The last step could not run. See the timeline." },
};

/** Filter order: the path a fix takes, then the ways it can leave that path. */
export const FIX_STATUS_ORDER: FixStatus[] = [
  "proposed",
  "verification_passed",
  "verification_failed",
  "verification_unverified",
  "committed",
  "pr_open",
  "verified_in_prod",
  "regressed",
  "applied",
  "rolled_back",
  "dismissed",
  "error",
];

export const FIX_SOURCE_LABEL: Record<FixSource, string> = {
  scan: "Judge scan",
  token_efficiency: "Token efficiency",
  cluster: "Anomalies",
};

const EVENT_LABEL: Record<string, string> = {
  proposed: "Proposed",
  re_proposed: "Proposed again",
  verification_passed: "Verification passed",
  verification_failed: "Verification failed",
  verification_unverified: "Patched, defect not reproduced",
  verification_error: "Verification could not run",
  evaluation_error: "Evaluation could not finish",
  propose_error: "Proposal failed",
  apply_error: "Commit failed",
  committed: "Committed to dev",
  pr_opened: "Pull request opened",
  verified_in_prod: "Verified in production",
  regressed: "Regressed in production",
  prod_check_pending_merge: "Waiting for PR merge",
  prod_check_waiting: "Waiting for post-merge traces",
  applied: "Applied to agent",
  rolled_back: "Rolled back",
  dismissed: "Dismissed",
  migrated: "Moved to the new history",
};

export function fixEventLabel(event: string): string {
  return EVENT_LABEL[event] ?? event.replace(/_/g, " ");
}

/** Statuses from which a reviewer can still dismiss a fix (it has not shipped). */
export const DISMISSABLE: ReadonlySet<FixStatus> = new Set([
  "proposed",
  "verification_passed",
  "verification_failed",
  "verification_unverified",
  "error",
  "rolled_back",
]);

/**
 * The newest history record for a fix card. When the card knows its category it must match,
 * which is how the backend tells two defects on the same component apart.
 */
export function latestFixFor(
  records: FixRecord[],
  traceId: string,
  component: string,
  category?: string | null,
): FixRecord | undefined {
  let latest: FixRecord | undefined;
  for (const r of records) {
    if (r.trace_id !== traceId || r.failing_component !== component) continue;
    if (category && r.anomaly_category !== category) continue;
    if (!latest || r.created_at > latest.created_at) latest = r;
  }
  return latest;
}

export function commitUrl(
  repo: string | null | undefined,
  sha: string | null | undefined,
): string | null {
  return repo && sha ? `https://github.com/${repo}/commit/${sha}` : null;
}
