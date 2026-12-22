import { Link } from "@tanstack/react-router";
import { ArrowUpRight } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { CountUp, StatusPill, fmtMs, popVar, RelTime, type Pop } from "@/components/shared/primitives";
import { projectColor } from "@/lib/projects";
import type { ApiProject } from "@/api/client";

/* ---------- StatTile ---------- */
export function StatTile({
  label,
  value,
  sub,
  children,
}: {
  label: string;
  /** Number to format; pass `children` instead for a pre-formatted value. */
  value?: number;
  /** Kept for call-site compatibility; values render in the foreground colour. */
  color?: Pop;
  sub?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="tnum mt-1.5 text-[22px] font-semibold tracking-tight">
        {children ?? <CountUp value={value ?? 0} />}
      </div>
      {sub && <div className="tnum mt-0.5 truncate text-xs text-subtle">{sub}</div>}
    </div>
  );
}

/* ---------- ProjectCard ---------- */
export function ProjectCard({ project, className }: { project: ApiProject; className?: string }) {
  const hasTraces = project.total_traces > 0;

  return (
    <Link
      to="/projects/$projectName"
      params={{ projectName: project.name }}
      className={cn(
        "group flex flex-col justify-between rounded-md border p-3.5 transition-colors hover:bg-muted/50",
        className,
      )}
    >
      <div>
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="size-2 shrink-0 rounded-sm" style={{ background: popVar[projectColor(project.name)] }} />
            <span className="truncate font-medium">{project.display_name}</span>
          </div>
          <ArrowUpRight className="size-4 shrink-0 text-subtle group-hover:text-accent-foreground" />
        </div>

        <div className="mt-2 flex items-center gap-2 text-xs text-subtle">
          {project.last_status && <StatusPill status={project.last_status} />}
          <span className="truncate" suppressHydrationWarning>
            {project.last_trace_at ? <RelTime iso={project.last_trace_at} prefix="Last trace " /> : "No traces in this range"}
          </span>
          {project.archived && <span className="rounded bg-muted px-1.5 py-0.5 text-[11px]">Archived</span>}
        </div>
      </div>

      <dl className="mt-4 grid grid-cols-3 gap-2 border-t pt-3 text-xs">
        <div>
          <dt className="text-subtle">Traces</dt>
          <dd className="tnum mt-0.5 text-[13px] font-medium">{project.total_traces}</dd>
        </div>
        <div>
          <dt className="text-subtle">Error rate</dt>
          <dd className={cn("tnum mt-0.5 text-[13px] font-medium", project.failed_traces > 0 && "text-destructive")}>
            {hasTraces ? `${project.error_rate_pct}%` : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-subtle">Avg latency</dt>
          <dd className="tnum mt-0.5 text-[13px] font-medium">
            {project.avg_duration_ms > 0 ? fmtMs(project.avg_duration_ms) : "—"}
          </dd>
        </div>
      </dl>
    </Link>
  );
}
