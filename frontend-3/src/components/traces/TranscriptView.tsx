import { cn } from "@/lib/utils";
import type { TranscriptMessage } from "@/types/observability";
import { popVar } from "@/components/shared/primitives";

const ROLE: Record<TranscriptMessage["role"], { color: string; align: string }> = {
  system: { color: popVar.slate, align: "" },
  user: { color: popVar.cyan, align: "" },
  assistant: { color: popVar.primary, align: "" },
  tool: { color: popVar.violet, align: "" },
};

export function TranscriptView({ messages }: { messages: TranscriptMessage[] }) {
  return (
    <div className="space-y-2">
      {messages.map((m, i) => {
        const c = (ROLE[m.role] ?? ROLE.tool).color;
        return (
          <div
            key={i}
            className={cn("rounded-lg border p-3", m.role === "assistant" && "bg-elevated")}
            style={{
              borderColor: `color-mix(in oklab, ${c} 30%, transparent)`,
              background: `color-mix(in oklab, ${c} 6%, transparent)`,
            }}
          >
            <div className="mb-1.5 flex items-center gap-2">
              <span className="tnum text-xs" style={{ color: c }}>
                {m.role}
              </span>
              {m.tool_name && (
                <span className="rounded border border-border px-1.5 tnum text-xs text-muted-foreground">
                  {m.tool_name}
                </span>
              )}
            </div>
            <p
              className={cn(
                "text-xs leading-relaxed whitespace-pre-wrap",
                m.role === "tool" ? "tnum text-xs" : "text-foreground/90",
              )}
            >
              {m.content}
            </p>
          </div>
        );
      })}
    </div>
  );
}