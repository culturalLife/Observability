import { Pause, Play, RotateCcw } from "lucide-react";
import type { WorkflowEvent } from "@/types/observability";
import { fmtMs, popVar } from "@/components/shared/primitives";

export function ExecutionScrubber({
  events,
  value,
  total,
  playing,
  onScrub,
  onTogglePlay,
  onReset,
}: {
  events: WorkflowEvent[];
  value: number;
  total: number;
  playing: boolean;
  onScrub: (ms: number) => void;
  onTogglePlay: () => void;
  onReset: () => void;
}) {
  return (
    <div className="rounded-lg border border-border bg-card p-3">
      <div className="flex items-center gap-3">
        <button
          onClick={onTogglePlay}
          className="grid size-8 place-items-center rounded-md border border-border hover:bg-accent"
          style={{ color: popVar.primary }}
        >
          {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </button>
        <button
          onClick={onReset}
          className="grid size-8 place-items-center rounded-md border border-border text-muted-foreground hover:bg-accent"
        >
          <RotateCcw className="size-4" />
        </button>

        <div className="relative flex-1">
          <input
            type="range"
            min={0}
            max={total}
            step={100}
            value={value}
            onChange={(e) => onScrub(Number(e.target.value))}
            className="w-full accent-[var(--primary)]"
          />
          <div className="pointer-events-none absolute inset-x-0 top-0 h-1.5">
            {events.map((e) => (
              <span
                key={e.event_id}
                className="absolute top-3 h-2 w-[2px] -translate-x-1/2 rounded"
                style={{
                  left: `${(e.ts_ms / total) * 100}%`,
                  background:
                    e.type === "error"
                      ? popVar.pink
                      : e.type === "handoff"
                        ? popVar.cyan
                        : e.type === "state_updated"
                          ? popVar.violet
                          : e.type === "retry"
                            ? popVar.amber
                            : popVar.slate,
                }}
              />
            ))}
          </div>
        </div>

        <span className="w-24 text-right tnum text-xs">
          {fmtMs(value)}
        </span>
      </div>
    </div>
  );
}