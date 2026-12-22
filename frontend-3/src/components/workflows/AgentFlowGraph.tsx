import { motion } from "motion/react";
import type { AgentEdge, AgentNode } from "@/types/observability";
import { fmtMs, popVar, type Pop } from "@/components/shared/primitives";

export function gradeColor(g: "good" | "average" | "bad") {
  return g === "good" ? popVar.lime : g === "average" ? popVar.amber : popVar.pink;
}

export function AgentFlowGraph({
  nodes,
  edges,
  activeAgentId,
  timeMs,
  onSelect,
  onStateClick,
  selectedId,
  grades,
}: {
  nodes: AgentNode[];
  edges: AgentEdge[];
  activeAgentId?: string | null;
  timeMs: number;
  onSelect?: (n: AgentNode) => void;
  onStateClick?: () => void;
  selectedId?: string | null;
  grades?: Record<string, "good" | "average" | "bad">;
}) {
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));

  return (
    <div className="relative h-[520px] w-full overflow-hidden rounded-lg border border-border bg-background">
      {/* grid backdrop */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{
          backgroundImage:
            "linear-gradient(to right, var(--border) 1px, transparent 1px), linear-gradient(to bottom, var(--border) 1px, transparent 1px)",
          backgroundSize: "36px 36px",
        }}
      />

      <svg className="absolute inset-0 h-full w-full">
        {edges.map((e, i) => {
          const a = byId[e.from];
          const b = byId[e.to];
          if (!a || !b) return null;
          const fired = timeMs >= e.at_ms;
          const color = popVar[(e.kind === "handoff" ? a.color : "violet") as Pop];
          const x1 = `${a.x}%`;
          const y1 = `${a.y}%`;
          const x2 = `${b.x}%`;
          const y2 = `${b.y}%`;
          return (
            <g key={`${e.from}-${e.to}-${i}`}>
              <line
                x1={x1}
                y1={y1}
                x2={x2}
                y2={y2}
                stroke={fired ? color : "var(--border)"}
                strokeWidth={fired ? 1.6 : 1}
                strokeDasharray={e.kind === "handoff" ? undefined : "4 4"}
                opacity={fired ? 0.65 : 0.35}
              />
              {fired && (
                <motion.circle
                  cx={x1}
                  cy={y1}
                  r={3.5}
                  fill={color}
                  style={{ filter: `drop-shadow(0 0 6px ${color})` }}
                  animate={{ cx: [x1, x2], cy: [y1, y2] } as never}
                  transition={{ duration: 1.8, repeat: Infinity, ease: "linear", delay: i * 0.18 }}
                />
              )}
            </g>
          );
        })}
      </svg>

      {nodes.map((n) => {
        const isState = n.id === "state";
        const color = popVar[n.color];
        const active = activeAgentId === n.id || n.status === "running";
        return (
          <motion.button
            key={n.id}
            initial={{ opacity: 0, scale: 0.85 }}
            animate={{ opacity: 1, scale: 1 }}
            onClick={() => (isState ? onStateClick?.() : onSelect?.(n))}
            className="absolute -translate-x-1/2 -translate-y-1/2 rounded-lg border px-3 py-2 text-left backdrop-blur-sm"
            style={{
              left: `${n.x}%`,
              top: `${n.y}%`,
              minWidth: isState ? 128 : 176,
              borderColor: `color-mix(in oklab, ${color} ${active ? 70 : 34}%, transparent)`,
              background: `color-mix(in oklab, var(--elevated) 92%, ${color})`,
              boxShadow: selectedId === n.span_id ? `0 0 0 1px ${color}, 0 0 28px -6px ${color}` : `0 0 24px -12px ${color}`,
            }}
          >
            {active && (
              <span
                className="pointer-events-none absolute inset-0 rounded-lg animate-live-pulse"
                style={{ boxShadow: `0 0 0 2px color-mix(in oklab, ${color} 55%, transparent)` }}
              />
            )}
            <div className="flex items-center gap-1.5">
              <span className="size-1.5 rounded-full" style={{ background: color, boxShadow: `0 0 8px ${color}` }} />
              <span className="tnum text-xs font-medium" style={{ color }}>
                {n.label}
              </span>
            </div>
            {isState ? (
              <div className="mt-1 tnum text-xs text-muted-foreground">shared state · click to inspect</div>
            ) : (
              <>
                <div className="mt-1 tnum text-xs text-muted-foreground">{n.model}</div>
                <div className="mt-1 flex items-center gap-3 tnum text-xs">
                  <span style={{ color: popVar.violet }}>{n.tokens.toLocaleString()} tok</span>
                  <span>{fmtMs(n.elapsed_ms)}</span>
                  <span className="text-muted-foreground">{n.status}</span>
                </div>
                {grades?.[n.id] && (
                  <span
                    className="mt-1.5 inline-block rounded px-1.5 py-0.5 font-mono text-[11px]"
                    style={{
                      color: gradeColor(grades[n.id]!),
                      background: `color-mix(in oklab, ${gradeColor(grades[n.id]!)} 16%, transparent)`,
                      border: `1px solid color-mix(in oklab, ${gradeColor(grades[n.id]!)} 45%, transparent)`,
                    }}
                  >
                    {grades[n.id]}
                  </span>
                )}
              </>
            )}
          </motion.button>
        );
      })}

      <div className="absolute bottom-3 left-3 flex flex-wrap gap-3 rounded-lg border border-border bg-card/90 px-3 py-2 tnum text-xs text-muted-foreground backdrop-blur">
        <span>— hand-off</span>
        <span>-- state read/write</span>
        <span>● running</span>
        <span style={{ color: popVar.lime }}>● done</span>
        <span style={{ color: popVar.amber }}>● waiting</span>
      </div>
    </div>
  );
}