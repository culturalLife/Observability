import { CheckCircle2, CircleDashed, ExternalLink, RefreshCw, XCircle } from "lucide-react";

import { usePrCiStatus } from "@/api/queries";
import type { PrCiState } from "@/api/client";
import { cn } from "@/lib/utils";

const LOOK: Record<PrCiState, { label: string; cls: string; Icon: typeof CheckCircle2 }> = {
  success: { label: "CI passed", cls: "text-success", Icon: CheckCircle2 },
  failure: { label: "CI failed", cls: "text-destructive", Icon: XCircle },
  pending: { label: "CI running", cls: "text-warning", Icon: CircleDashed },
  unknown: { label: "No CI checks found", cls: "text-muted-foreground", Icon: CircleDashed },
};

const FAILED = new Set([
  "failure",
  "timed_out",
  "cancelled",
  "action_required",
  "startup_failure",
  "error",
]);

/** CI result of an Auto-Fix pull request, read from GitHub. Refreshes itself while checks run. */
export function PrCiStatus({
  prNumber,
  repo,
  className,
}: {
  prNumber: number | null | undefined;
  repo?: string | null | undefined;
  className?: string;
}) {
  const { data, isLoading, isFetching, error, refetch } = usePrCiStatus(prNumber, repo);
  if (!prNumber) return null;

  const look = data ? LOOK[data.status] : null;
  const failed = data
    ? [
        ...data.check_runs
          .filter((c) => FAILED.has(c.conclusion ?? ""))
          .map((c) => ({ name: c.name, url: c.html_url })),
        ...data.statuses
          .filter((s) => FAILED.has(s.state ?? ""))
          .map((s) => ({ name: s.context, url: s.target_url })),
      ]
    : [];

  return (
    <span className={cn("inline-flex flex-wrap items-center gap-x-2 gap-y-1 text-xs", className)}>
      {look ? (
        <span className={cn("inline-flex items-center gap-1 font-medium", look.cls)}>
          <look.Icon className="size-3.5" /> {look.label}
        </span>
      ) : (
        <span className={error ? "text-destructive" : "text-muted-foreground"}>
          {isLoading ? "Checking CI…" : `Could not read CI status: ${(error as Error)?.message}`}
        </span>
      )}
      {failed.map((f, i) =>
        f.url ? (
          <a
            key={`${f.name}-${i}`}
            href={f.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-destructive hover:underline"
          >
            {f.name ?? "Failed check"} <ExternalLink className="size-3" />
          </a>
        ) : (
          <span key={`${f.name}-${i}`} className="text-destructive">
            {f.name ?? "Failed check"}
          </span>
        ),
      )}
      <button
        type="button"
        onClick={() => void refetch()}
        disabled={isFetching}
        aria-label="Refresh CI status"
        title="Refresh CI status"
        className="text-subtle hover:text-foreground disabled:opacity-50"
      >
        <RefreshCw className={cn("size-3", isFetching && "animate-spin")} />
      </button>
    </span>
  );
}
