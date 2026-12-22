import { useState } from "react";
import { motion, AnimatePresence } from "motion/react";
import { Check, PencilLine, Sparkles, Wrench } from "lucide-react";
import type { AgentGrade, AgentHealth, AgentNode } from "@/types/observability";
import { gradeColor } from "./AgentFlowGraph";
import { fmtMs, popVar } from "@/components/shared/primitives";

export function GradeBadge({ grade }: { grade: AgentGrade }) {
  const c = gradeColor(grade);
  return (
    <span
      className="rounded px-1.5 py-0.5 tnum text-xs"
      style={{ color: c, background: `color-mix(in oklab, ${c} 14%, transparent)`, border: `1px solid color-mix(in oklab, ${c} 45%, transparent)` }}
    >
      {grade}
    </span>
  );
}

export function AgentHealthPanel({
  agents,
  health,
}: {
  agents: AgentNode[];
  health: Record<string, AgentHealth>;
}) {
  const [applied, setApplied] = useState<Record<string, string>>({});
  const [manualFor, setManualFor] = useState<string | null>(null);
  const [manualText, setManualText] = useState("");

  return (
    <div className="space-y-2">
      {agents.map((a) => {
        const h = health[a.id];
        if (!h) return null;
        const c = gradeColor(h.grade);
        const done = applied[a.id];
        return (
          <div key={a.id} className="rounded-lg border border-border bg-card p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="size-1.5 rounded-full" style={{ background: c, boxShadow: `0 0 8px ${c}` }} />
              <span className="tnum text-[12px]">{a.label}</span>
              <GradeBadge grade={done ? "good" : h.grade} />
              <span className="ml-auto tnum text-xs text-muted-foreground">
                score <span style={{ color: c }}>{done ? Math.min(97, h.score + 24) : h.score}</span>/100
              </span>
            </div>

            <div className="mt-2 flex flex-wrap gap-4 tnum text-xs text-muted-foreground">
              <span>err <span style={{ color: popVar.pink }}>{h.error_rate}%</span></span>
              <span>p95 <span>{fmtMs(h.p95_ms)}</span></span>
              <span>retries <span style={{ color: popVar.amber }}>{h.retry_rate}%</span></span>
            </div>

            {h.issues.length > 0 && !done && (
              <ul className="mt-2 space-y-1">
                {h.issues.map((i) => (
                  <li key={i} className="tnum text-xs leading-relaxed text-muted-foreground">
                    · {i}
                  </li>
                ))}
              </ul>
            )}

            {done && (
              <div
                className="mt-2 flex items-center gap-1.5 rounded-md px-2 py-1.5 tnum text-xs"
                style={{ color: popVar.lime, background: "color-mix(in oklab, var(--pop-lime) 10%, transparent)" }}
              >
                <Check className="size-3" /> fix applied — {done} · queued for next replay
              </div>
            )}

            <AnimatePresence initial={false}>
              {!done &&
                h.suggestions.map((s) => (
                  <motion.div
                    key={s.fix_id}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    className="mt-2 rounded-md border border-border bg-elevated p-2"
                  >
                    <div className="flex items-center gap-1.5">
                      <Sparkles className="size-3" style={{ color: popVar.primary }} />
                      <span className="text-xs font-medium">{s.title}</span>
                      <span className="ml-auto tnum text-xs" style={{ color: popVar.lime }}>
                        {s.expected_gain}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{s.rationale}</p>
                    <pre className="mt-2 overflow-x-auto rounded bg-background p-2 font-mono text-[11px] whitespace-pre text-foreground/80">
                      {s.patch}
                    </pre>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        onClick={() => setApplied((p) => ({ ...p, [a.id]: s.title }))}
                        className="flex items-center gap-1.5 rounded-md px-2 py-1 tnum text-xs text-primary-foreground"
                        style={{ background: popVar.primary }}
                      >
                        <Wrench className="size-3" /> proceed with fix
                      </button>
                      <button
                        onClick={() => {
                          setManualFor(manualFor === a.id ? null : a.id);
                          setManualText("");
                        }}
                        className="flex items-center gap-1.5 rounded-md border border-border px-2 py-1 tnum text-xs text-muted-foreground hover:text-foreground"
                      >
                        <PencilLine className="size-3" /> add fix manually
                      </button>
                    </div>
                  </motion.div>
                ))}
            </AnimatePresence>

            {!done && manualFor === a.id && (
              <div className="mt-2 rounded-md border border-border bg-elevated p-2">
                <textarea
                  value={manualText}
                  onChange={(e) => setManualText(e.target.value)}
                  rows={4}
                  placeholder={`# custom patch for ${a.label}`}
                  className="w-full resize-y rounded bg-background p-2 tnum text-xs outline-none placeholder:text-muted-foreground focus:ring-1 focus:ring-[var(--primary)]"
                />
                <button
                  disabled={!manualText.trim()}
                  onClick={() => setApplied((p) => ({ ...p, [a.id]: "manual patch" }))}
                  className="mt-2 rounded-md px-2 py-1 tnum text-xs text-primary-foreground disabled:opacity-40"
                  style={{ background: popVar.cyan }}
                >
                  process manual fix
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}