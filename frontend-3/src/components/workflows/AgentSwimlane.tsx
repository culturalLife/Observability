import { motion } from "motion/react";
import type { AgentNode } from "@/types/observability";
import { fmtMs, popVar } from "@/components/shared/primitives";

export interface LaneActivity {
  agent: string;
  name: string;
  start_ms: number;
  duration_ms: number;
  status: "ok" | "error";
}

export function AgentSwimlane({
  agents,
  activities,
  total,
}: {
  agents: AgentNode[];
  activities: LaneActivity[];
  total: number;
}) {
  return (
    <div className="space-y-1.5">
      <div className="relative h-4 border-b border-border">
        {Array.from({ length: 6 }, (_, i) => (
          <span
            key={i}
            className="absolute tnum text-xs text-muted-foreground"
            style={{ left: `calc(180px + ${(i / 5) * 100}% - ${(i / 5) * 180}px)` }}
          >
            {fmtMs((total / 5) * i)}
          </span>
        ))}
      </div>
      {agents.map((a) => {
        const color = popVar[a.color];
        const rows = activities.filter((x) => x.agent === a.id);
        return (
          <div key={a.id} className="grid grid-cols-[180px_1fr] items-center gap-3">
            <span className="truncate tnum text-xs" style={{ color }}>
              {a.label}
            </span>
            <div className="relative h-7 rounded bg-card">
              {rows.map((r, i) => (
                <motion.div
                  key={i}
                  initial={{ scaleX: 0, opacity: 0 }}
                  animate={{ scaleX: 1, opacity: 1 }}
                  transition={{ duration: 0.45, delay: i * 0.06 }}
                  title={`${r.name} · ${fmtMs(r.duration_ms)}`}
                  className="absolute inset-y-1 origin-left overflow-hidden rounded px-1.5"
                  style={{
                    left: `${(r.start_ms / total) * 100}%`,
                    width: `${Math.max(1.5, (r.duration_ms / total) * 100)}%`,
                    background: `color-mix(in oklab, ${r.status === "error" ? popVar.pink : color} 40%, transparent)`,
                    border: `1px solid color-mix(in oklab, ${r.status === "error" ? popVar.pink : color} 60%, transparent)`,
                  }}
                >
                  <span className="tnum text-xs whitespace-nowrap text-foreground/80">{r.name}</span>
                </motion.div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}