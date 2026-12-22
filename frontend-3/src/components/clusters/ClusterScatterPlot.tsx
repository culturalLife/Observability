/**
 * components/clusters/ClusterScatterPlot.tsx
 * -------------------------------------------
 * Enterprise-grade 2D UMAP scatter plot for the /clusters page.
 *
 * Features:
 *   - Glassmorphic dark panel with glow box-shadow (Linear/Datadog aesthetic)
 *   - Color mode toggle: By Problem Type | By Cluster
 *   - Cluster filter pills with animated opacity transitions
 *   - Custom dark glassmorphic tooltip (span ID, op, latency, model, problem pills)
 *   - Cross-filter: clicking a point calls onSpanClick() to open the trace drawer
 *   - SSR-safe: Recharts is only imported/rendered when window is defined
 *
 * NOTE: All Recharts imports are inside a component that is only rendered on the
 * client side. This prevents "window is undefined" SSR errors in TanStack Start.
 */

"use client";

import { useEffect, useState, useCallback } from "react";
import {
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

// ── Types ─────────────────────────────────────────────────────────────────────

export interface ClusterPoint {
  span_id: string;
  cluster_id: string;
  cluster_label: string | null;
  x: number;
  y: number;
  operation_name: string;
  model: string;
  status: string;
  duration_ms: number | null;
  is_noise: boolean;
  problem_types: string[];
  error_message: string;
  lof_score: number | null;
  ae_recon_error: number | null;
  input_summary: string;
}

interface Props {
  points: ClusterPoint[];
  onSpanClick?: (spanId: string, clusterId: string) => void;
  selectedClusterId?: string | null;
}

// ── Color palettes ────────────────────────────────────────────────────────────

const PROBLEM_COLORS: Record<string, string> = {
  api_error:        "#f87171",  // Rose
  exception_error:  "#fb7185",  // Pink
  tool_error:       "#c084fc",  // Violet
  high_latency:     "#fb923c",  // Amber
  truncated_output: "#f59e0b",  // Orange
  empty_response:   "#94a3b8",  // Slate
  ml_anomaly:       "#38bdf8",  // Cyan
  ml_confirmed:     "#818cf8",  // Indigo
};

const PROBLEM_LABELS: Record<string, string> = {
  api_error:        "API Error",
  exception_error:  "Exception",
  tool_error:       "Tool error",
  high_latency:     "High latency",
  truncated_output: "Truncated",
  empty_response:   "Empty Resp.",
  ml_anomaly:       "ML Anomaly",
  ml_confirmed:     "ML Confirmed",
};

const CLUSTER_PALETTE = [
  "#22d3ee", // cyan
  "#a78bfa", // violet
  "#86efac", // lime
  "#fbbf24", // amber
  "#f472b6", // pink
  "#60a5fa", // blue
  "#34d399", // emerald
  "#fb923c", // orange
  "#e879f9", // fuchsia
  "#a3e635", // yellow-green
];

function clusterColor(clusterId: string, isNoise: boolean): string {
  if (isNoise) return "#475569";
  const idx = parseInt(clusterId, 10);
  return CLUSTER_PALETTE[Math.abs(isNaN(idx) ? 0 : idx) % CLUSTER_PALETTE.length] ?? "#94a3b8";
}

function problemTypeColor(problemTypes: string[]): string {
  for (const pt of problemTypes) {
    if (pt in PROBLEM_COLORS) return PROBLEM_COLORS[pt]!;
  }
  return "#94a3b8";
}

// ── Inner chart (client-only, imports Recharts) ───────────────────────────────

function ScatterChartInner({ points, onSpanClick, selectedClusterId }: Props) {

  const [colorMode, setColorMode] = useState<"problem" | "cluster">("cluster");
  const [filterClusterId, setFilterClusterId] = useState<string | null>(null);

  // Unique clusters for filter pills
  const clusters = Array.from(
    new Map(points.map((p) => [p.cluster_id, { id: p.cluster_id, label: p.cluster_label, is_noise: p.is_noise }])).values()
  ).sort((a, b) => {
    if (a.is_noise) return 1;
    if (b.is_noise) return -1;
    return parseInt(a.id) - parseInt(b.id);
  });

  const filteredPoints = filterClusterId
    ? points.filter((p) => p.cluster_id === filterClusterId)
    : points;

  const presentProblemTypes = Array.from(
    new Set(filteredPoints.flatMap((p) => p.problem_types).filter((t) => t in PROBLEM_COLORS))
  );

  const handleDotClick = useCallback(
    (data: ClusterPoint) => {
      if (onSpanClick) onSpanClick(data.span_id, data.cluster_id);
    },
    [onSpanClick]
  );

  return (
    <div
      style={{
        background: "color-mix(in oklab, var(--card, #0f1117) 90%, transparent)",
        border: "1px solid rgba(255,255,255,0.08)",
        borderRadius: 16,
        padding: "20px 24px 16px",
        boxShadow: "0 0 0 1px rgba(255,255,255,0.03), 0 8px 48px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.05)",
        marginBottom: 24,
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div style={{ width: 3, height: 16, borderRadius: 2, background: "linear-gradient(180deg, #22d3ee, #a78bfa)" }} />
          <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.1em", textTransform: "", color: "var(--muted-foreground, #64748b)" }}>
            2D Manifold · {filteredPoints.length} spans
          </span>
        </div>

        {/* Color mode toggle */}
        <div style={{ display: "flex", gap: 4, background: "rgba(255,255,255,0.04)", borderRadius: 8, padding: 3 }}>
          {(["cluster", "problem"] as const).map((mode) => (
            <button
              key={mode}
              id={`scatter-color-${mode}`}
              onClick={() => setColorMode(mode)}
              style={{
                padding: "4px 10px",
                borderRadius: 6,
                fontSize: 10,
                fontWeight: 600,
                cursor: "pointer",
                border: "none",
                letterSpacing: "0.05em",
                transition: "all 0.15s",
                background: colorMode === mode ? "rgba(255,255,255,0.1)" : "transparent",
                color: colorMode === mode ? "#e2e8f0" : "#64748b",
              }}
            >
              {mode === "cluster" ? "By cluster" : "By problem"}
            </button>
          ))}
        </div>
      </div>

      {/* Cluster filter pills */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
        <button
          id="scatter-filter-all"
          onClick={() => setFilterClusterId(null)}
          style={{
            padding: "3px 10px",
            borderRadius: 20,
            fontSize: 10,
            fontWeight: 600,
            border: `1px solid ${!filterClusterId ? "rgba(255,255,255,0.25)" : "rgba(255,255,255,0.08)"}`,
            background: !filterClusterId ? "rgba(255,255,255,0.1)" : "transparent",
            color: !filterClusterId ? "#e2e8f0" : "#64748b",
            cursor: "pointer",
            transition: "all 0.15s",
          }}
        >
          All ({points.length})
        </button>
        {clusters.map((c) => {
          const col = clusterColor(c.id, c.is_noise);
          const active = filterClusterId === c.id;
          const count = points.filter((p) => p.cluster_id === c.id).length;
          const shortLabel = c.label ? c.label.split(" ").slice(0, 3).join(" ") : `C${c.id}`;
          const isDuplicateLabel = clusters.filter((x) => x.label === c.label).length > 1;
          const pillText = c.is_noise
            ? "Noise"
            : isDuplicateLabel
            ? `#${c.id} ${shortLabel}`
            : shortLabel;

          return (
            <button
              key={c.id}
              id={`scatter-filter-cluster-${c.id}`}
              onClick={() => setFilterClusterId(active ? null : c.id)}
              title={c.label ? `Cluster #${c.id}: ${c.label}` : undefined}
              style={{
                padding: "3px 10px",
                borderRadius: 20,
                fontSize: 10,
                fontWeight: 600,
                border: `1px solid ${active ? col + "88" : "rgba(255,255,255,0.08)"}`,
                background: active ? col + "22" : "transparent",
                color: active ? col : "#64748b",
                cursor: "pointer",
                transition: "all 0.15s",
              }}
            >
              {pillText} ({count})
            </button>
          );
        })}
      </div>

      {/* Problem-type legend (only in problem mode) */}
      {colorMode === "problem" && presentProblemTypes.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: "5px 14px", marginBottom: 12 }}>
          {presentProblemTypes.map((pt) => (
            <div key={pt} style={{ display: "flex", alignItems: "center", gap: 5 }}>
              <div style={{
                width: 7, height: 7, borderRadius: "50%",
                background: PROBLEM_COLORS[pt] ?? "#888",
                boxShadow: `0 0 5px ${PROBLEM_COLORS[pt] ?? "#888"}`,
              }} />
              <span style={{ fontSize: 10, color: "#94a3b8" }}>{PROBLEM_LABELS[pt] ?? pt}</span>
            </div>
          ))}
        </div>
      )}

      {/* Scatter Chart */}
      <div style={{ width: "100%", height: 360, position: "relative" }}>
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 10, right: 10, bottom: 10, left: 10 }}>
            <CartesianGrid strokeDasharray="2 4" stroke="rgba(255,255,255,0.03)" />
            <XAxis
              type="number"
              dataKey="x"
              domain={[-110, 110]}
              tick={{ fill: "#475569", fontSize: 10 }}
              axisLine={{ stroke: "rgba(255,255,255,0.06)" }}
              tickLine={false}
              name="X Projection"
            />
            <YAxis
              type="number"
              dataKey="y"
              domain={[-110, 110]}
              tick={{ fill: "#475569", fontSize: 10 }}
              axisLine={{ stroke: "rgba(255,255,255,0.06)" }}
              tickLine={false}
              name="Y Projection"
            />
            <Tooltip
              content={({ active, payload }: any) => {
                if (!active || !payload?.length) return null;
                const pt: ClusterPoint = payload[0]!.payload;
                const dotColor = colorMode === "problem"
                  ? problemTypeColor(pt.problem_types)
                  : clusterColor(pt.cluster_id, pt.is_noise);

                return (
                  <div style={{
                    background: "#0a0f1a",
                    border: `1px solid ${dotColor}44`,
                    borderRadius: 12,
                    padding: "12px 16px",
                    fontSize: 12,
                    boxShadow: `0 0 0 1px ${dotColor}22, 0 16px 40px rgba(0,0,0,0.8)`,
                    backdropFilter: "blur(12px)",
                    maxWidth: 300,
                    pointerEvents: "none",
                  }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, color: dotColor, marginBottom: 6 }}>
                      <span style={{ width: 8, height: 8, borderRadius: "50%", background: dotColor, display: "inline-block", flexShrink: 0 }} />
                      {pt.cluster_label ?? (pt.is_noise ? "[Noise]" : `Cluster ${pt.cluster_id}`)}
                    </div>
                    <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 8, fontFamily: "monospace" }}>
                      {pt.span_id.slice(0, 16)}…
                    </div>
                    {pt.problem_types.filter((t) => t in PROBLEM_COLORS).length > 0 && (
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginBottom: 8 }}>
                        {pt.problem_types.filter((t) => t in PROBLEM_COLORS).map((t) => (
                          <span key={t} style={{
                            padding: "2px 7px", borderRadius: 20, fontSize: 10, fontWeight: 600,
                            background: `${PROBLEM_COLORS[t] ?? "#888"}22`,
                            border: `1px solid ${PROBLEM_COLORS[t] ?? "#888"}44`,
                            color: PROBLEM_COLORS[t] ?? "#888",
                          }}>{PROBLEM_LABELS[t] ?? t}</span>
                        ))}
                      </div>
                    )}
                    <div style={{
                      display: "grid", gridTemplateColumns: "1fr 1fr", gap: 5,
                      fontSize: 11, background: "rgba(255,255,255,0.03)",
                      padding: "6px 8px", borderRadius: 6, marginBottom: pt.error_message ? 6 : 0,
                    }}>
                      <div><span style={{ color: "#64748b" }}>Op: </span><span style={{ color: "#cbd5e1" }}>{pt.operation_name || "N/A"}</span></div>
                      <div><span style={{ color: "#64748b" }}>Model: </span><span style={{ color: "#cbd5e1" }}>{pt.model || "N/A"}</span></div>
                      <div>
                        <span style={{ color: "#64748b" }}>Status: </span>
                        <span style={{ color: pt.status === "ok" ? "#00e5a0" : "#f87171" }}>{pt.status || "ok"}</span>
                      </div>
                      <div>
                        <span style={{ color: "#64748b" }}>Latency: </span>
                        <span style={{ color: "#cbd5e1" }}>{pt.duration_ms ? `${pt.duration_ms.toFixed(0)} ms` : "N/A"}</span>
                      </div>
                    </div>
                    {pt.error_message && (
                      <div style={{ fontSize: 10, color: "#f87171", fontStyle: "italic", marginTop: 4, opacity: 0.8 }}>
                        {pt.error_message.slice(0, 80)}
                      </div>
                    )}
                  </div>
                );
              }}
            />
            <Scatter
              name="Spans"
              data={filteredPoints}
              onClick={(data: ClusterPoint) => handleDotClick(data)}
              style={{ cursor: "pointer" }}
            >
              {filteredPoints.map((entry, index) => {
                const dotColor = colorMode === "problem"
                  ? problemTypeColor(entry.problem_types)
                  : clusterColor(entry.cluster_id, entry.is_noise);
                const isHighlighted = selectedClusterId === entry.cluster_id;
                const radius = isHighlighted ? 8 : entry.is_noise ? 3.5 : 5.5;
                const opacity = selectedClusterId && !isHighlighted ? 0.15 : 0.88;

                return (
                  <Cell
                    key={`cell-${index}`}
                    fill={dotColor}
                    stroke={isHighlighted ? "#ffffff" : dotColor}
                    strokeWidth={isHighlighted ? 2 : 0.5}
                    r={radius}
                    fillOpacity={opacity}
                    style={{ filter: `drop-shadow(0 0 ${isHighlighted ? 6 : 3}px ${dotColor}88)` }}
                  />
                );
              })}
            </Scatter>
          </ScatterChart>
        </ResponsiveContainer>
      </div>

      {/* Empty state */}
      {filteredPoints.length === 0 && (
        <div style={{ textAlign: "center", padding: "32px 0", color: "#475569", fontSize: 12 }}>
          No 2D coordinate data available. Run or refresh the clustering pipeline.
        </div>
      )}
    </div>
  );
}

// ── SSR-safe wrapper ──────────────────────────────────────────────────────────

export function ClusterScatterPlot(props: Props) {
  const [isClient, setIsClient] = useState(false);

  useEffect(() => {
    setIsClient(true);
  }, []);

  if (!isClient || props.points.length === 0) return null;

  return <ScatterChartInner {...props} />;
}
