import type { Worker } from "@/types/observability";
import { LiveDot, popVar } from "@/components/shared/primitives";

export function HeartbeatCard({ worker }: { worker: Worker }) {
  const alive = worker.status === "alive";
  const color = alive ? popVar.lime : popVar.pink;
  return (
    <div
      className="rounded-lg border bg-card p-3"
      style={{ borderColor: `color-mix(in oklab, ${color} 32%, transparent)`, boxShadow: `0 0 26px -18px ${color}` }}
    >
      <div className="flex items-center justify-between">
        <span className="font-mono text-xs">{worker.worker_id}</span>
        <LiveDot color={alive ? "lime" : "pink"} />
      </div>
      <div className="mt-1 tnum text-xs text-muted-foreground">{worker.host}</div>
      <div className="mt-3 space-y-1 tnum text-xs">
        <div className="flex justify-between">
          <span className="text-muted-foreground">queue</span>
          <span>{worker.task_queue}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-muted-foreground">assignment</span>
          <span style={{ color }}>{worker.assignment}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-muted-foreground">heartbeat</span>
          <span style={{ color: worker.last_heartbeat_s > 30 ? popVar.pink : popVar.lime }}>
            {worker.last_heartbeat_s}s ago
          </span>
        </div>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-card">
        <div
          className="h-full rounded-full"
          style={{ width: `${worker.load * 100}%`, background: color, boxShadow: `0 0 10px ${color}` }}
        />
      </div>
      <div className="mt-1 tnum text-xs text-muted-foreground">load {(worker.load * 100).toFixed(0)}%</div>
    </div>
  );
}