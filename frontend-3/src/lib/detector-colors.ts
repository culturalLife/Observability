import type { CSSProperties } from "react";

/**
 * Badge colours for the token-efficiency detectors, keyed by detector id.
 * Presentation only: the API describes the detectors, the UI decides how they look.
 */
const DETECTOR_COLORS: Record<string, string> = {
  RUNAWAY_RETRIES: "var(--pop-pink)",
  REDUNDANT_CALLS: "var(--pop-violet)",
  FAILED_EXECUTIONS: "var(--pop-amber)",
  EXPENSIVE_PROMPT: "var(--pop-cyan)",
  OVER_PROVISIONED_MODEL: "#60a5fa",
  CONTEXT_GROWTH_LEAK: "#34d399",
  TOOL_CALL_AMPLIFICATION: "#fb923c",
  CACHE_COLLAPSE: "#f43f5e",
};

/** Used for a detector the backend adds before the UI has a colour for it. */
const FALLBACK_DETECTOR_COLOR = "var(--muted-foreground)";

export function detectorColor(detectorId: string): string {
  return DETECTOR_COLORS[detectorId] ?? FALLBACK_DETECTOR_COLOR;
}

/** Inline style for a detector's code badge: text in the detector colour on a tint of it. */
export function detectorBadgeStyle(detectorId: string): CSSProperties {
  const color = detectorColor(detectorId);
  const isVar = color.startsWith("var(");
  return {
    backgroundColor: isVar ? `color-mix(in oklab, ${color} 18%, transparent)` : `${color}22`,
    color,
    borderColor: isVar ? `color-mix(in oklab, ${color} 40%, transparent)` : `${color}55`,
  };
}
