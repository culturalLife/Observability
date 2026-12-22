import { motion } from "motion/react";
import type { Span } from "@/types/observability";
import { fmtMs, popVar } from "@/components/shared/primitives";

const KIND_COLOR: Record<Span["kind"], string> = {
  agent: popVar.primary,
  activity: popVar.cyan,
  llm: popVar.violet,
  tool: popVar.lime,
  state: popVar.amber,
  internal: popVar.slate,
};

export function WaterfallTimeline({
  spans,
  total,
  onSelect,
  selectedId,
}: {
  spans: Span[];
  total: number;
  onSelect?: (s: Span) => void;
  selectedId?: string | null;
}) {
  const depthOf = (s: Span): number => {
    let d = 0;
    let cur = s;
    while (cur.parent_span_id) {
      const p = spans.find((x) => x.span_id === cur.parent_span_id);
      if (!p) break;
      cur = p;
      d++;
    }
    return d;
  };
  const ticks = Array.from({ length: 6 }, (_, i) => Math.round((total / 5) * i));

  return (
    <div className="w-full">
      <div className="relative mb-2 h-5 border-b border-border">
        {ticks.map((t, i) => (
          <span
            key={i}
            className="absolute -translate-x-1/2 tnum text-xs text-muted-foreground"
            style={{ left: `${(i / 5) * 100}%` }}
          >
            {fmtMs(t)}
          </span>
        ))}
      </div>
      <div className="space-y-1">
        {spans.map((s, i) => {
          const color = KIND_COLOR[s.status === "error" ? "internal" : s.kind];
          const barColor = s.status === "error" ? popVar.pink : color;
          const left = (s.start_ms / total) * 100;
          const width = Math.max(0.6, (s.duration_ms / total) * 100);
          const selected = selectedId === s.span_id;
          return (
            <button
              key={s.span_id}
              onClick={() => onSelect?.(s)}
              className="group grid w-full grid-cols-[minmax(160px,240px)_1fr] items-center gap-3 rounded px-1 py-0.5 text-left hover:bg-accent/40"
              style={selected ? { background: "color-mix(in oklab, var(--primary) 12%, transparent)" } : undefined}
            >
              <span
                className="truncate tnum text-xs text-foreground/80"
                style={{ paddingLeft: depthOf(s) * 12 }}
                title={s.name}
              >
                <span style={{ color: barColor }}>■ </span>
                {s.name}
              </span>
              <span className="relative h-4">
                <motion.span
                  initial={{ scaleX: 0 }}
                  animate={{ scaleX: 1 }}
                  transition={{ duration: 0.5, delay: i * 0.02 }}
                  className="absolute inset-y-0 origin-left rounded-sm"
                  style={{
                    left: `${left}%`,
                    width: `${width}%`,
                    background: `color-mix(in oklab, ${barColor} 65%, transparent)`,
                    boxShadow: `0 0 12px -4px ${barColor}`,
                  }}
                />
                <span
                  className="absolute top-0 tnum text-xs text-muted-foreground opacity-0 group-hover:opacity-100"
                  style={{ left: `calc(${left + width}% + 6px)` }}
                >
                  {fmtMs(s.duration_ms)}
                </span>
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}