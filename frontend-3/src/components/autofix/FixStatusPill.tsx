import type { FixStatus } from "@/api/client";
import { popVar } from "@/components/shared/primitives";
import { FIX_STATUS } from "@/lib/fix-history";
import { cn } from "@/lib/utils";

/** Status of an Auto-Fix history record, with its meaning on hover. */
export function FixStatusPill({ status, className }: { status: FixStatus; className?: string }) {
  const meta = FIX_STATUS[status] ?? { label: status, color: "slate" as const, hint: "" };
  const color = popVar[meta.color];
  return (
    <span
      title={meta.hint}
      className={cn(
        "inline-flex items-center rounded px-1.5 py-0.5 text-[11px] leading-none font-medium whitespace-nowrap",
        className,
      )}
      style={{ color, background: `color-mix(in oklab, ${color} 15%, transparent)` }}
    >
      {meta.label}
    </span>
  );
}
