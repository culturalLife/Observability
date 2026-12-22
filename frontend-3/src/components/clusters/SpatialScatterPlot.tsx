/**
 * components/clusters/SpatialScatterPlot.tsx
 * ------------------------------------------
 * Part 2: Interactive Spatial Coordinate Manifold (v3).
 *
 * Improvements over v2:
 *   - Dynamic cluster colors derived from cluster_label — no hardcoded IDs
 *   - Data-driven axis bounds (no hardcoded 35s / 2400tok limits that clip outliers)
 *   - Cursor-following tooltip (no longer fixed bottom-left)
 *   - Convex hull cluster regions per cluster group
 *   - Cluster centroid markers with label callouts
 *   - Point radius encodes span_count (bigger = more spans)
 *   - AE-flagged = diamond shape; rule-flagged = circle
 *   - Search/highlight: find a trace by ID prefix
 *   - Mini-legend fully dynamic from actual data
 */

"use client";

import React, { useState, useMemo, useRef, useCallback } from "react";
import { Compass, Activity, Box, Clock, Search, X } from "lucide-react";
import { cn } from "@/lib/utils";

// ── Types ─────────────────────────────────────────────────────────────────────

export interface ClusterPointData {
  trace_id: string;
  cluster_id: string;
  cluster_label?: string | null;
  x: number;
  y: number;
  z?: number;
  duration_ms: number;
  input_tokens: number;
  output_tokens: number;
  span_count: number;
  is_error: boolean;
  flagged_by?: string | null;
  rule_tags: string[];
  ae_recon_error?: number | null;
  component: string;
  issue_type?: string;
  start_time: string;
}

interface Props {
  points: ClusterPointData[];
  onSelectTrace?: (traceId: string) => void;
  selectedTraceId?: string | null;
  activeClusterId?: string | null;
}

// ── Color palette for dynamic cluster IDs ─────────────────────────────────────
const CLUSTER_PALETTE: Array<{ fill: string; stroke: string; bg: string }> = [
  { fill: "#c2855a", stroke: "#d49b72", bg: "rgba(194,133,90,0.12)" },
  { fill: "#8b74c2", stroke: "#a591d8", bg: "rgba(139,116,194,0.12)" },
  { fill: "#c25a5a", stroke: "#d87373", bg: "rgba(194,90,90,0.12)" },
  { fill: "#4a9ec9", stroke: "#62b6e0", bg: "rgba(74,158,201,0.12)" },
  { fill: "#c2a85a", stroke: "#d4bf72", bg: "rgba(194,168,90,0.12)" },
  { fill: "#5ac27e", stroke: "#72d896", bg: "rgba(90,194,126,0.12)" },
  { fill: "#c25a9e", stroke: "#d872b6", bg: "rgba(194,90,158,0.12)" },
  { fill: "#5a8ec2", stroke: "#72a6d8", bg: "rgba(90,142,194,0.12)" },
  { fill: "#a8c25a", stroke: "#bfd872", bg: "rgba(168,194,90,0.12)" },
  { fill: "#c2745a", stroke: "#d88c72", bg: "rgba(194,116,90,0.12)" },
];
const UNIQUE_COLOR = { fill: "#64748b", stroke: "#94a3b8", bg: "rgba(100,116,139,0.10)" };
const HEALTHY_COLOR = { fill: "#4e9b7a", stroke: "#68b593", bg: "rgba(78,155,122,0.10)" };

type ColorEntry = typeof HEALTHY_COLOR;

/** A cluster colour used as text: darkened in light mode (see --sc-label-darken), unchanged in dark. */
const labelInk = (fill: string) => `color-mix(in oklab, ${fill}, black var(--sc-label-darken))`;

function buildColorMap(points: ClusterPointData[]): Map<string, ColorEntry> {
  const ids = Array.from(new Set(points.map((p) => p.cluster_id)));
  const map = new Map<string, ColorEntry>();
  let paletteIdx = 0;
  for (const id of ids) {
    if (id === "healthy") map.set(id, HEALTHY_COLOR);
    else if (id === "unique") map.set(id, UNIQUE_COLOR);
    else { map.set(id, CLUSTER_PALETTE[paletteIdx % CLUSTER_PALETTE.length] ?? UNIQUE_COLOR); paletteIdx++; }
  }
  return map;
}

// ── Convex Hull (gift-wrapping) ───────────────────────────────────────────────
function cross(O: [number, number], A: [number, number], B: [number, number]) {
  return (A[0] - O[0]) * (B[1] - O[1]) - (A[1] - O[1]) * (B[0] - O[0]);
}
function convexHull(pts: [number, number][]): [number, number][] {
  if (pts.length < 3) return pts;
  const sorted = [...pts].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const lower: [number, number][] = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2]!, lower[lower.length - 1]!, p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper: [number, number][] = [];
  for (const p of [...sorted].reverse()) {
    while (upper.length >= 2 && cross(upper[upper.length - 2]!, upper[upper.length - 1]!, p) <= 0) upper.pop();
    upper.push(p);
  }
  upper.pop(); lower.pop();
  return [...lower, ...upper];
}
function expandHull(hull: [number, number][], margin: number): [number, number][] {
  if (!hull.length) return hull;
  const cx = hull.reduce((s, p) => s + p[0], 0) / hull.length;
  const cy = hull.reduce((s, p) => s + p[1], 0) / hull.length;
  return hull.map(([x, y]) => {
    const dx = x - cx; const dy = y - cy;
    const len = Math.sqrt(dx * dx + dy * dy) || 1;
    return [x + (dx / len) * margin, y + (dy / len) * margin];
  });
}

// ── Main Component ─────────────────────────────────────────────────────────────
export function SpatialScatterPlot({ points, onSelectTrace, selectedTraceId, activeClusterId }: Props) {
  const [coordMode, setCoordMode] = useState<"telemetry" | "pca" | "temporal">("telemetry");
  const [is3D, setIs3D] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState<string | null>(activeClusterId || null);
  const [hoveredPoint, setHoveredPoint] = useState<ClusterPointData | null>(null);
  const [mousePos, setMousePos] = useState({ x: 0, y: 0 });
  const [searchQuery, setSearchQuery] = useState("");
  const [yaw, setYaw] = useState(30);
  const [pitch, setPitch] = useState(20);
  const svgRef = useRef<SVGSVGElement>(null);

  const colorMap = useMemo(() => buildColorMap(points), [points]);

  const countsByCategory = useMemo(() => {
    const counts: Record<string, number> = { all: points.length };
    points.forEach((p) => { counts[p.cluster_id] = (counts[p.cluster_id] || 0) + 1; });
    return counts;
  }, [points]);

  const categories = useMemo(() => {
    const seen = new Map<string, string>();
    points.forEach((p) => {
      if (!seen.has(p.cluster_id)) {
        const raw = p.cluster_label ?? (p.cluster_id === "healthy" ? "Clean Baseline" : p.cluster_id === "unique" ? "Unique Outliers" : `Cluster ${p.cluster_id}`);
        seen.set(p.cluster_id, raw.length > 22 ? raw.slice(0, 21) + "\u2026" : raw);
      }
    });
    return Array.from(seen.entries()).map(([id, label]) => ({ id, label }));
  }, [points]);

  const W = 920; const H = 530;
  const padding = { top: 44, right: 52, bottom: 64, left: 80 };
  const innerW = W - padding.left - padding.right;
  const innerH = H - padding.top - padding.bottom;

  // Data-driven axis limits with nice rounding
  const dataBounds = useMemo(() => {
    if (!points.length) return { maxDurationS: 35, maxTokens: 2400 };
    const maxDurRaw = Math.max(...points.map((p) => p.duration_ms / 1000));
    const maxTokRaw = Math.max(...points.map((p) => p.output_tokens));
    const nice = (v: number, step: number) => Math.ceil((v * 1.08) / step) * step;
    return { maxDurationS: nice(maxDurRaw, 5), maxTokens: nice(maxTokRaw, 500) };
  }, [points]);

  const durationTicks = useMemo(() => {
    const step = dataBounds.maxDurationS <= 20 ? 5 : dataBounds.maxDurationS <= 60 ? 10 : 30;
    const t: number[] = [];
    for (let v = 0; v <= dataBounds.maxDurationS; v += step) t.push(v);
    return t;
  }, [dataBounds]);

  const tokenTicks = useMemo(() => {
    const step = dataBounds.maxTokens <= 2000 ? 500 : dataBounds.maxTokens <= 10000 ? 2000 : 25000;
    const t: number[] = [];
    for (let v = 0; v <= dataBounds.maxTokens; v += step) t.push(v);
    return t;
  }, [dataBounds]);

  const timeExtent = useMemo(() => {
    const valid = points.map((p) => { try { return new Date(p.start_time).getTime(); } catch { return NaN; } }).filter((t) => !isNaN(t) && t > 0);
    if (!valid.length) return { t0: 0, tSpanMs: 1, tMaxMinutes: 1 };
    const t0 = Math.min(...valid); const t1 = Math.max(...valid);
    return { t0, tSpanMs: Math.max(t1 - t0, 1), tMaxMinutes: Math.max((t1 - t0) / 60000, 1) };
  }, [points]);

  const maxAEScore = useMemo(() => Math.max(...points.map((p) => p.ae_recon_error ?? 0), 0.001), [points]);
  const aeScoreTicks = useMemo(() => [0, 0.25, 0.5, 0.75, 1.0].map((f) => ({ val: f * maxAEScore, yFrac: f })), [maxAEScore]);

  const temporalTimeTicks = useMemo(() => {
    if (coordMode !== "temporal") return [] as number[];
    const m = timeExtent.tMaxMinutes;
    const c = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 240, 480, 1440];
    const interval = c.find((i) => m / i <= 7) ?? 1440;
    const ticks: number[] = [];
    for (let t = 0; t <= m + interval * 0.05; t += interval) ticks.push(Math.round(t * 10) / 10);
    return ticks;
  }, [coordMode, timeExtent]);

  const spanRange = useMemo(() => {
    const spans = points.map((p) => p.span_count);
    return { min: Math.min(...spans, 1), max: Math.max(...spans, 1) };
  }, [points]);

  const getRadius = useCallback((p: ClusterPointData) => {
    const norm = (p.span_count - spanRange.min) / Math.max(spanRange.max - spanRange.min, 1);
    return p.is_error ? 5.5 + norm * 4.5 : 4 + norm * 3;
  }, [spanRange]);

  const projectedPoints = useMemo(() => {
    const radYaw = (yaw * Math.PI) / 180;
    const radPitch = (pitch * Math.PI) / 180;
    const cx = W / 2; const cy = H / 2;
    return points.map((p) => {
      let x = 0, y = 0, z = 0;
      if (coordMode === "telemetry") {
        const durS = Math.min(dataBounds.maxDurationS, p.duration_ms / 1000);
        const tokens = Math.min(dataBounds.maxTokens, p.output_tokens);
        x = padding.left + (durS / dataBounds.maxDurationS) * innerW;
        y = padding.top + innerH - (tokens / dataBounds.maxTokens) * innerH;
        z = (p.ae_recon_error || 0) * 800 - 5;
      } else if (coordMode === "pca") {
        x = cx + p.x * 3.4; y = cy - p.y * 2.1; z = (p.z || 0) * 1.5;
      } else {
        const tMs = (() => { try { return new Date(p.start_time).getTime(); } catch { return timeExtent.t0; } })();
        x = padding.left + (Math.max(0, tMs - timeExtent.t0) / timeExtent.tSpanMs) * innerW;
        y = padding.top + innerH - ((p.ae_recon_error ?? 0) / maxAEScore) * innerH;
        z = Math.min(dataBounds.maxTokens, p.output_tokens) * 0.2;
      }
      if (is3D) {
        const relX = x - cx; const relY = cy - y;
        const x1 = relX * Math.cos(radYaw) - z * Math.sin(radYaw);
        const z1 = relX * Math.sin(radYaw) + z * Math.cos(radYaw);
        const y2 = relY * Math.cos(radPitch) - z1 * Math.sin(radPitch);
        const z2 = relY * Math.sin(radPitch) + z1 * Math.cos(radPitch);
        const pers = 320 / (320 + z2);
        return { ...p, projX: cx + x1 * pers, projY: cy - y2 * pers, scale: pers };
      }
      return { ...p, projX: x, projY: y, scale: 1 };
    });
  }, [points, coordMode, is3D, yaw, pitch, innerW, innerH, timeExtent, maxAEScore, dataBounds]);

  const centroids = useMemo(() => {
    const groups = new Map<string, { xs: number[]; ys: number[]; label: string; color: ColorEntry }>();
    for (const p of projectedPoints) {
      if (!groups.has(p.cluster_id)) {
        const raw = p.cluster_label ?? (p.cluster_id === "healthy" ? "Clean Baseline" : p.cluster_id === "unique" ? "Outliers" : `Cluster ${p.cluster_id}`);
        groups.set(p.cluster_id, { xs: [], ys: [], label: raw.length > 18 ? raw.slice(0, 17) + "\u2026" : raw, color: colorMap.get(p.cluster_id) ?? HEALTHY_COLOR });
      }
      const g = groups.get(p.cluster_id)!;
      g.xs.push(p.projX); g.ys.push(p.projY);
    }
    return Array.from(groups.entries()).map(([id, g]) => ({
      id, cx: g.xs.reduce((s, v) => s + v, 0) / g.xs.length,
      cy: g.ys.reduce((s, v) => s + v, 0) / g.ys.length,
      label: g.label, color: g.color, count: g.xs.length,
    }));
  }, [projectedPoints, colorMap]);

  const hulls = useMemo(() => {
    if (is3D) return [];
    const groups = new Map<string, [number, number][]>();
    for (const p of projectedPoints) {
      if (!groups.has(p.cluster_id)) groups.set(p.cluster_id, []);
      groups.get(p.cluster_id)!.push([p.projX, p.projY]);
    }
    const result: Array<{ id: string; path: string; color: ColorEntry }> = [];
    groups.forEach((pts, id) => {
      if (pts.length < 3) return;
      const hull = expandHull(convexHull(pts), 18);
      if (hull.length < 2) return;
      const d = hull.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ") + " Z";
      result.push({ id, path: d, color: colorMap.get(id) ?? HEALTHY_COLOR });
    });
    return result;
  }, [projectedPoints, colorMap, is3D]);

  const searchMatch = useMemo(() => {
    if (!searchQuery.trim()) return null;
    const q = searchQuery.trim().toLowerCase();
    return projectedPoints.find((p) => p.trace_id.toLowerCase().startsWith(q)) ?? null;
  }, [projectedPoints, searchQuery]);

  const handleSvgMouseMove = useCallback((e: React.MouseEvent<SVGSVGElement>) => {
    const rect = svgRef.current?.parentElement?.getBoundingClientRect();
    if (!rect) return;
    setMousePos({ x: e.clientX - rect.left, y: e.clientY - rect.top });
  }, []);

  const fmtDur = (ms: number) => ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${ms.toFixed(0)}ms`;
  const fmtTok = (n: number) => n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`;
  const PANEL_W = 302;
  const PANEL_H = 200;

  return (
    <div className="relative flex flex-col w-full rounded-xl border border-border/70 bg-[var(--sc-surface)] overflow-hidden shadow-sm dark:shadow-2xl">
      {/* Controls */}
      <div className="border-b border-border/50 bg-[var(--panel-elevated)]/70 px-4 py-3 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-mono text-[11px] font-bold uppercase tracking-wider text-muted-foreground">Axis Mode:</span>
            <div className="flex items-center rounded-lg border border-border bg-[var(--sc-inset)] p-0.5">
              {([
                { mode: "telemetry" as const, icon: <Clock className="size-3 text-cyan-600 dark:text-cyan-400" />, label: "Duration vs Tokens", active: "bg-cyan-500/15 text-cyan-700 border border-cyan-500/40 dark:bg-cyan-500/20 dark:text-cyan-300" },
                { mode: "pca" as const, icon: <Compass className="size-3 text-primary" />, label: "PCA Vector Space", active: "bg-primary/20 text-primary border border-primary/40" },
                { mode: "temporal" as const, icon: <Activity className="size-3 text-warning" />, label: "Time vs AE Score", active: "bg-warning/20 text-warning border border-warning/40" },
              ]).map(({ mode, icon, label, active }) => (
                <button key={mode} onClick={() => setCoordMode(mode)}
                  className={cn("flex items-center gap-1.5 rounded-md px-2.5 py-1 font-mono text-xs font-bold transition-all cursor-pointer",
                    coordMode === mode ? active : "text-muted-foreground hover:text-foreground dark:hover:text-white")}>
                  {icon}{label}
                </button>
              ))}
            </div>
            <button onClick={() => setIs3D((v) => !v)}
              className={cn("flex items-center gap-1 rounded-lg px-2.5 py-1 font-mono text-xs font-semibold border transition-all cursor-pointer",
                is3D ? "bg-primary/15 text-primary border-primary/50 dark:bg-primary/40" : "bg-card border-border text-muted-foreground hover:text-foreground dark:bg-zinc-900 dark:text-zinc-400 dark:hover:text-white")}>
              <Box className="size-3" />{is3D ? "3D: ON" : "3D: OFF"}
            </button>
          </div>
          {/* Search */}
          <div className="flex items-center gap-1.5 rounded-lg border border-border bg-[var(--sc-inset)] px-2 py-1">
            <Search className="size-3 text-subtle shrink-0 dark:text-zinc-500" />
            <input value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Highlight trace ID&hellip;"
              className="bg-transparent font-mono text-[11px] text-foreground placeholder:text-subtle outline-none w-32 dark:text-white dark:placeholder:text-zinc-600" />
            {searchQuery && (
              <button onClick={() => setSearchQuery("")} className="text-subtle hover:text-foreground cursor-pointer dark:text-zinc-500 dark:hover:text-white"><X className="size-3" /></button>
            )}
          </div>
        </div>

        {/* Filter Pills — dynamic */}
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          <span className="font-mono text-[10px] text-subtle uppercase tracking-wider mr-1 dark:text-zinc-500">Filter:</span>
          <button onClick={() => setSelectedCategory(null)}
            className={cn("rounded-full px-2.5 py-0.5 font-mono text-[11px] font-semibold transition-all cursor-pointer",
              selectedCategory === null
                ? "bg-foreground/10 text-foreground border border-foreground/25 dark:bg-white/15 dark:text-white dark:border-white/30"
                : "bg-card text-muted-foreground border border-border hover:text-foreground dark:bg-zinc-900/60 dark:text-zinc-400 dark:border-zinc-800 dark:hover:text-white")}>
            All ({points.length})
          </button>
          {categories.map(({ id, label }) => {
            const count = countsByCategory[id] || 0;
            if (!count) return null;
            const cfg = colorMap.get(id) ?? HEALTHY_COLOR;
            const isSel = selectedCategory === id;
            return (
              <button key={id} onClick={() => setSelectedCategory(isSel ? null : id)}
                className={cn("flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-mono text-[11px] font-semibold border transition-all cursor-pointer",
                  isSel ? "text-foreground shadow-sm dark:text-white" : "text-muted-foreground hover:text-foreground dark:text-zinc-400 dark:hover:text-zinc-200")}
                style={{ backgroundColor: isSel ? cfg.bg : "var(--sc-pill-bg)", borderColor: isSel ? cfg.stroke : "var(--sc-pill-border)" }}>
                <span className="size-2 rounded-full shrink-0" style={{ backgroundColor: cfg.fill }} />
                <span className="truncate max-w-[120px]">{label}</span>
                <span className="text-muted-foreground font-normal shrink-0">({count})</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* 3D Sliders */}
      {is3D && (
        <div className="flex items-center gap-4 bg-muted px-4 py-1.5 text-[11px] font-mono text-muted-foreground border-b border-border/40 dark:bg-zinc-950/80 dark:text-zinc-400">
          <div className="flex items-center gap-1.5">
            <span>Yaw:</span>
            <input type="range" min="-180" max="180" value={yaw} onChange={(e) => setYaw(Number(e.target.value))}
              className="w-20 accent-primary cursor-pointer h-1 bg-border rounded dark:accent-purple-400 dark:bg-zinc-800" />
            <span className="text-foreground w-8 dark:text-zinc-200">{yaw}&deg;</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span>Pitch:</span>
            <input type="range" min="-80" max="80" value={pitch} onChange={(e) => setPitch(Number(e.target.value))}
              className="w-20 accent-primary cursor-pointer h-1 bg-border rounded dark:accent-purple-400 dark:bg-zinc-800" />
            <span className="text-foreground w-8 dark:text-zinc-200">{pitch}&deg;</span>
          </div>
        </div>
      )}

      {/* SVG Canvas */}
      <div className="relative w-full" style={{ height: 540 }}>
        <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet"
          className="w-full h-full select-none" onMouseMove={handleSvgMouseMove}
          onMouseLeave={() => setHoveredPoint(null)}>
          <defs>
            <filter id="glow-lg" x="-50%" y="-50%" width="200%" height="200%">
              <feGaussianBlur stdDeviation="5" result="blur" />
              <feComposite in="SourceGraphic" in2="blur" operator="over" />
            </filter>
          </defs>

          {/* Telemetry Grid */}
          {coordMode === "telemetry" && !is3D && (
            <g>
              {tokenTicks.map((val) => {
                const y = padding.top + innerH - (val / dataBounds.maxTokens) * innerH;
                return (
                  <g key={`y-${val}`}>
                    <line x1={padding.left} y1={y} x2={W - padding.right} y2={y} stroke="var(--sc-grid)" strokeDasharray="3,4" />
                    <text x={padding.left - 8} y={y + 4} fill="var(--sc-tick)" fontSize="10" fontFamily="ui-monospace" textAnchor="end">
                      {val >= 1000 ? `${val / 1000}k` : val}
                    </text>
                  </g>
                );
              })}
              {durationTicks.map((sec) => {
                const x = padding.left + (sec / dataBounds.maxDurationS) * innerW;
                return (
                  <g key={`x-${sec}`}>
                    <line x1={x} y1={padding.top} x2={x} y2={H - padding.bottom} stroke="var(--sc-grid)" strokeDasharray="3,4" />
                    <text x={x} y={H - padding.bottom + 18} fill="var(--sc-tick)" fontSize="10" fontFamily="ui-monospace" textAnchor="middle">{sec}s</text>
                  </g>
                );
              })}
              <line x1={padding.left} y1={padding.top} x2={padding.left} y2={H - padding.bottom} stroke="var(--sc-axis)" strokeWidth="1" />
              <line x1={padding.left} y1={H - padding.bottom} x2={W - padding.right} y2={H - padding.bottom} stroke="var(--sc-axis)" strokeWidth="1" />
              <text x={W / 2} y={H - 10} fill="var(--sc-axis-label)" fontSize="11" fontFamily="ui-monospace" fontWeight="600" textAnchor="middle" letterSpacing="0.05em">EXECUTION DURATION &#8594;</text>
              <text x={-H / 2} y={20} transform="rotate(-90)" fill="var(--sc-axis-label)" fontSize="11" fontFamily="ui-monospace" fontWeight="600" textAnchor="middle" letterSpacing="0.05em">OUTPUT TOKENS &#8594;</text>
            </g>
          )}

          {/* PCA Grid */}
          {coordMode === "pca" && !is3D && (
            <g>
              <line x1={padding.left} y1={H / 2} x2={W - padding.right} y2={H / 2} stroke="var(--sc-grid-strong)" strokeWidth="1" />
              <line x1={W / 2} y1={padding.top} x2={W / 2} y2={H - padding.bottom} stroke="var(--sc-grid-strong)" strokeWidth="1" />
              {[80, 160, 240].map((r) => (
                <circle key={r} cx={W / 2} cy={H / 2} r={r} fill="none" stroke="var(--sc-ring)" strokeWidth="1" />
              ))}
              <text x={W - padding.right - 6} y={H / 2 - 10} fill="var(--sc-pca-label)" fontSize="10" fontFamily="ui-monospace" textAnchor="end">PC1 (latency/tokens) &#8594;</text>
              <text x={W / 2 + 8} y={padding.top + 16} fill="var(--sc-pca-label)" fontSize="10" fontFamily="ui-monospace">&#8593; PC2 (failure type)</text>
            </g>
          )}

          {/* Temporal Grid */}
          {coordMode === "temporal" && !is3D && (
            <g>
              {aeScoreTicks.map(({ val, yFrac }) => {
                const y = padding.top + innerH - yFrac * innerH;
                return (
                  <g key={`ae-${yFrac}`}>
                    <line x1={padding.left} y1={y} x2={W - padding.right} y2={y} stroke="var(--sc-grid)" strokeDasharray="3,4" />
                    <text x={padding.left - 8} y={y + 4} fill="var(--sc-tick)" fontSize="9" fontFamily="ui-monospace" textAnchor="end">{val.toFixed(3)}</text>
                  </g>
                );
              })}
              {temporalTimeTicks.map((min) => {
                const x = padding.left + (min / timeExtent.tMaxMinutes) * innerW;
                return (
                  <g key={`t-${min}`}>
                    <line x1={x} y1={padding.top} x2={x} y2={H - padding.bottom} stroke="var(--sc-grid)" strokeDasharray="3,4" />
                    <text x={x} y={H - padding.bottom + 18} fill="var(--sc-tick)" fontSize="10" fontFamily="ui-monospace" textAnchor="middle">
                      {min < 60 ? `${min}m` : `${Math.floor(min / 60)}h${min % 60 > 0 ? `${min % 60}m` : ""}`}
                    </text>
                  </g>
                );
              })}
              <line x1={padding.left} y1={padding.top + innerH - 0.75 * innerH} x2={W - padding.right} y2={padding.top + innerH - 0.75 * innerH}
                stroke="var(--sc-p75-line)" strokeWidth="1" strokeDasharray="6,3" />
              <text x={W - padding.right + 2} y={padding.top + innerH - 0.75 * innerH + 4} fill="var(--sc-p75-text)" fontSize="8" fontFamily="ui-monospace">P75</text>
              <line x1={padding.left} y1={padding.top} x2={padding.left} y2={H - padding.bottom} stroke="var(--sc-axis)" strokeWidth="1" />
              <line x1={padding.left} y1={H - padding.bottom} x2={W - padding.right} y2={H - padding.bottom} stroke="var(--sc-axis)" strokeWidth="1" />
              <text x={W / 2} y={H - 10} fill="var(--sc-axis-label)" fontSize="11" fontFamily="ui-monospace" fontWeight="600" textAnchor="middle" letterSpacing="0.05em">TIME ELAPSED SINCE FIRST TRACE &#8594;</text>
              <text x={-H / 2} y={20} transform="rotate(-90)" fill="var(--sc-axis-label)" fontSize="11" fontFamily="ui-monospace" fontWeight="600" textAnchor="middle" letterSpacing="0.05em">AUTOENCODER ANOMALY SCORE &#8594;</text>
            </g>
          )}

          {/* Convex Hull Regions */}
          {hulls.map(({ id, path, color }) => {
            const isDimmed = selectedCategory !== null && id !== selectedCategory;
            return (
              <path key={`hull-${id}`} d={path} fill={color.bg} stroke={color.stroke}
                strokeWidth="1" strokeDasharray="5,4"
                opacity={isDimmed ? 0 : 0.9} style={{ transition: "opacity 0.2s" }} />
            );
          })}

          {/* Data Points */}
          {projectedPoints.map((p) => {
            const isDimmed = selectedCategory !== null && p.cluster_id !== selectedCategory;
            const isHovered = hoveredPoint?.trace_id === p.trace_id;
            const isSelected = selectedTraceId === p.trace_id;
            const isSearchMatch = searchMatch?.trace_id === p.trace_id;
            const cfg = colorMap.get(p.cluster_id) ?? HEALTHY_COLOR;
            const baseR = getRadius(p);
            const r = (isSelected ? baseR + 4 : isHovered ? baseR + 2.5 : isSearchMatch ? baseR + 3 : baseR) * p.scale;
            const opacity = isDimmed ? 0.07 : (isHovered || isSelected || isSearchMatch) ? 1 : 0.82;
            const isAE = p.flagged_by === "autoencoder";
            const strokeColor = isSelected ? "var(--sc-selected)" : isHovered ? "var(--sc-hover)" : isSearchMatch ? "var(--sc-search)" : cfg.stroke;

            return (
              <g key={p.trace_id} onClick={() => onSelectTrace?.(p.trace_id)}
                onMouseEnter={() => setHoveredPoint(p)}
                className="cursor-pointer" style={{ transition: "opacity 0.15s" }}>
                {(isHovered || isSelected || isSearchMatch) && (
                  <circle cx={p.projX} cy={p.projY} r={r + 11}
                    fill={cfg.fill} opacity="0.18" filter="url(#glow-lg)" />
                )}
                {isAE ? (
                  <polygon
                    points={`${p.projX},${p.projY - r * 1.4} ${p.projX + r * 1.4},${p.projY} ${p.projX},${p.projY + r * 1.4} ${p.projX - r * 1.4},${p.projY}`}
                    fill={cfg.fill} stroke={strokeColor} strokeWidth={isSelected ? 2.5 : 1.5} opacity={opacity} />
                ) : (
                  <circle cx={p.projX} cy={p.projY} r={r}
                    fill={cfg.fill} stroke={strokeColor} strokeWidth={isSelected ? 2.5 : 1.5} opacity={opacity} />
                )}
                {p.is_error && !isAE && r > 5 && (
                  <>
                    <line x1={p.projX - r * 0.42} y1={p.projY - r * 0.42} x2={p.projX + r * 0.42} y2={p.projY + r * 0.42}
                      stroke="rgba(255,255,255,0.45)" strokeWidth="1.1" opacity={opacity} />
                    <line x1={p.projX + r * 0.42} y1={p.projY - r * 0.42} x2={p.projX - r * 0.42} y2={p.projY + r * 0.42}
                      stroke="rgba(255,255,255,0.45)" strokeWidth="1.1" opacity={opacity} />
                  </>
                )}
              </g>
            );
          })}

          {/* Cluster Centroid Labels */}
          {!is3D && centroids.map(({ id, cx, cy, label, color, count }) => {
            if ((selectedCategory !== null && id !== selectedCategory) || count < 2) return null;
            const labelW = Math.min(label.length * 5.8 + 12, 150);
            return (
              <g key={`centroid-${id}`} opacity="0.72">
                <line x1={cx - 7} y1={cy} x2={cx + 7} y2={cy} stroke={color.stroke} strokeWidth="1.5" />
                <line x1={cx} y1={cy - 7} x2={cx} y2={cy + 7} stroke={color.stroke} strokeWidth="1.5" />
                <circle cx={cx} cy={cy} r={2.5} fill={color.fill} />
                <rect x={cx + 9} y={cy - 9} width={labelW} height={15} rx="3.5"
                  fill="var(--sc-overlay)" stroke={color.stroke} strokeWidth="0.8" />
                <text x={cx + 14} y={cy + 2} style={{ fill: labelInk(color.fill) }} fontSize="9" fontFamily="ui-monospace" fontWeight="600">{label}</text>
              </g>
            );
          })}

          {/* Search pulse ring */}
          {searchMatch && (
            <circle cx={searchMatch.projX} cy={searchMatch.projY}
              r={getRadius(searchMatch) + 15}
              fill="none" stroke="var(--sc-search)" strokeWidth="1.8"
              strokeDasharray="5,4" opacity="0.65" />
          )}

          {/* Shape guide (top-right) */}
          {!is3D && (
            <g transform={`translate(${W - padding.right - 96}, ${padding.top + 2})`}>
              <rect x="0" y="0" width="94" height="50" rx="6" fill="var(--sc-overlay)" stroke="var(--sc-overlay-border)" strokeWidth="1" />
              <text x="7" y="12" fill="var(--sc-tick)" fontSize="8" fontFamily="ui-monospace" fontWeight="700" letterSpacing="0.07em">SHAPE GUIDE</text>
              <circle cx="15" cy="28" r="5.5" fill="#8b74c2" stroke="#a591d8" strokeWidth="1.2" />
              <line x1="12.7" y1="25.7" x2="17.3" y2="30.3" stroke="rgba(255,255,255,0.4)" strokeWidth="1" />
              <line x1="17.3" y1="25.7" x2="12.7" y2="30.3" stroke="rgba(255,255,255,0.4)" strokeWidth="1" />
              <text x="26" y="31" fill="var(--sc-legend-text)" fontSize="8.5" fontFamily="ui-monospace">&#9679; Rule-flagged</text>
              <polygon points="15,37 20.5,43 15,49 9.5,43" fill="#c25a5a" stroke="#d87373" strokeWidth="1.2" />
              <text x="26" y="46" fill="var(--sc-legend-text)" fontSize="8.5" fontFamily="ui-monospace">&#9670; AE-flagged</text>
            </g>
          )}

          {/* Size encoding hint (top-left) */}
          {!is3D && (
            <g transform={`translate(${padding.left + 4}, ${padding.top + 2})`}>
              <rect x="0" y="0" width="116" height="18" rx="4" fill="var(--sc-overlay-soft)" stroke="var(--sc-overlay-border)" strokeWidth="1" />
              <circle cx="9" cy="9" r="3" fill="var(--sc-size-fill)" stroke="var(--sc-size-stroke)" strokeWidth="1" />
              <circle cx="23" cy="9" r="5.5" fill="var(--sc-size-fill)" stroke="var(--sc-size-stroke)" strokeWidth="1" />
              <text x="34" y="13" fill="var(--sc-tick)" fontSize="8.5" fontFamily="ui-monospace">radius = span count</text>
            </g>
          )}
        </svg>

        {/* Cursor-following Tooltip */}
        {hoveredPoint && (() => {
          const cfg = colorMap.get(hoveredPoint.cluster_id) ?? HEALTHY_COLOR;
          const containerW = svgRef.current?.parentElement?.clientWidth ?? 900;
          const containerH = svgRef.current?.parentElement?.clientHeight ?? 540;
          const flipX = mousePos.x + PANEL_W + 18 > containerW;
          const flipY = mousePos.y + PANEL_H + 14 > containerH;
          const clusterLabel = hoveredPoint.cluster_id === "healthy" ? "Clean Baseline"
            : hoveredPoint.cluster_id === "unique" ? "Unique Outlier"
            : hoveredPoint.cluster_label ?? `Cluster ${hoveredPoint.cluster_id}`;
          return (
            <div className="absolute z-30 pointer-events-none rounded-xl border border-border/90 bg-popover/95 backdrop-blur-md shadow-xl dark:bg-zinc-950/97 dark:shadow-2xl"
              style={{ left: flipX ? mousePos.x - PANEL_W - 12 : mousePos.x + 14, top: flipY ? mousePos.y - PANEL_H - 8 : mousePos.y + 12, width: PANEL_W }}>
              <div className="px-3.5 pt-3 pb-2.5 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="rounded px-2 py-0.5 font-mono text-[10px] font-bold uppercase truncate max-w-[160px]"
                    style={{ backgroundColor: cfg.bg, color: labelInk(cfg.fill), border: `1px solid ${cfg.stroke}` }}>
                    {clusterLabel}
                  </span>
                  <div className="flex items-center gap-1 shrink-0">
                    {hoveredPoint.flagged_by === "autoencoder" && (
                      <span className="rounded px-1.5 py-0.5 bg-warning/15 text-warning border border-warning/30 font-mono text-[9px] font-bold">AE</span>
                    )}
                    {hoveredPoint.flagged_by === "rules" && (
                      <span className="rounded px-1.5 py-0.5 bg-red-500/15 text-red-600 border border-red-500/30 dark:text-red-400 font-mono text-[9px] font-bold">RULES</span>
                    )}
                    <span className="font-mono text-[10px] text-subtle dark:text-zinc-500">{hoveredPoint.component.toUpperCase()}</span>
                  </div>
                </div>
                <div className="font-semibold text-[12px] text-foreground leading-snug dark:text-white">
                  {hoveredPoint.issue_type || hoveredPoint.cluster_label || "Clean Trace"}
                </div>
                <div className="font-mono text-[10px] text-subtle truncate dark:text-zinc-600">{hoveredPoint.trace_id}</div>
                <div className="grid grid-cols-4 gap-1 bg-muted rounded-lg p-2 text-center border border-border dark:bg-zinc-900/60 dark:border-zinc-800">
                  {[
                    { l: "Duration", v: fmtDur(hoveredPoint.duration_ms), c: "text-warning" },
                    { l: "Out Tok", v: fmtTok(hoveredPoint.output_tokens), c: "text-cyan-700 dark:text-cyan-300" },
                    { l: "Spans", v: String(hoveredPoint.span_count), c: "text-foreground dark:text-white" },
                    { l: "AE Score", v: hoveredPoint.ae_recon_error != null ? hoveredPoint.ae_recon_error.toFixed(4) : "—", c: "text-violet-700 dark:text-violet-300" },
                  ].map(({ l, v, c }) => (
                    <div key={l}>
                      <div className="text-[8px] text-subtle uppercase tracking-wider dark:text-zinc-600">{l}</div>
                      <div className={cn("font-bold text-[11px] font-mono mt-0.5", c)}>{v}</div>
                    </div>
                  ))}
                </div>
                {hoveredPoint.rule_tags.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {hoveredPoint.rule_tags.map((tag) => (
                      <span key={tag} className="rounded-full px-1.5 py-0.5 bg-red-500/10 text-red-600 border border-red-500/20 dark:text-red-400 font-mono text-[9px]">
                        {tag.replace(/_/g, " ")}
                      </span>
                    ))}
                  </div>
                )}
                <div className="text-[10px] text-cyan-700 font-medium dark:text-cyan-500">Click to open Auto-Fix remediation &#8594;</div>
              </div>
            </div>
          );
        })()}
      </div>
    </div>
  );
}
