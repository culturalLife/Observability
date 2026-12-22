/**
 * components/clusters/TopologicalForceGraph.tsx
 * -----------------------------------------------
 * Radial Topology Map — SVG-based, physics-free, deterministic ring layout.
 *
 * Ring hierarchy (outward from center):
 *   Center  — Summary hub: aggregate trace / cluster counts
 *   Ring 1  — Component anchors: model · tool · api  (infrastructure layer)
 *   Ring 2  — Cluster hubs: semantic failure groups, arced around parent component
 *   Ring 3  — Trace satellites: error traces only (capped at MAX_TRACE_NODES)
 *
 * Key engineering decisions:
 *   - No physics simulation: layout computed once in a pure function (zero jitter, instant render)
 *   - SVG not Canvas: declarative node elements with native React event handlers
 *   - Curved quadratic-bezier paths: control point pulled 18% toward canvas center
 *   - Hover constellation: connected nodes stay at 1.0 opacity; unrelated fade to 0.1
 *   - Pan via drag on SVG background; zoom centered on cursor via scroll wheel
 *   - Same exported GraphNodeData / GraphLinkData types — zero upstream breakage
 */

"use client";

import React, { useState, useMemo, useRef } from "react";
import {
  RotateCcw,
  Eye,
  EyeOff,
  Filter,
  Layers,
  AlertTriangle,
  ShieldCheck,
} from "lucide-react";
import { cn } from "@/lib/utils";

// ── Types (backward-compatible; optional SimulationNodeDatum fields preserved) ──

export interface GraphNodeData {
  id: string;
  label: string;
  type: "cluster" | "trace" | "component";
  cluster_id?: string | null;
  component?: string | null;
  size: number;
  is_error: boolean;
  details?: Record<string, unknown>;
  // Optional d3-force compat fields — not used by radial layout
  x?: number;
  y?: number;
  vx?: number;
  vy?: number;
  fx?: number | null;
  fy?: number | null;
}

export interface GraphLinkData {
  source: string | GraphNodeData;
  target: string | GraphNodeData;
  type: "membership" | "dependency" | "similarity";
  weight: number;
}

interface Props {
  nodes: GraphNodeData[];
  links: GraphLinkData[];
  onSelectTrace?: (traceId: string) => void;
  selectedTraceId?: string | null;
  activeClusterId?: string | null;
  onSelectCluster?: (clusterId: string | null) => void;
}

// ── Canvas constants ───────────────────────────────────────────────────────────

const SVG_W = 960;
const SVG_H = 620;
const CX = SVG_W / 2;
const CY = SVG_H / 2;
const RING_R = [0, 95, 215, 360] as const;
const MAX_TRACE_NODES = 80;

// ── Color palettes ─────────────────────────────────────────────────────────────

const CLUSTER_COLORS: Record<string, { fill: string; stroke: string; glow: string }> = {
  "0":     { fill: "#c2855a", stroke: "#d49b72", glow: "rgba(194,133,90,0.32)" },
  "1":     { fill: "#8b74c2", stroke: "#a591d8", glow: "rgba(139,116,194,0.32)" },
  "2":     { fill: "#c25a5a", stroke: "#d87373", glow: "rgba(194,90,90,0.32)" },
  "3":     { fill: "#5a8bc2", stroke: "#73a4d8", glow: "rgba(90,139,194,0.32)" },
  "4":     { fill: "#5ac2a8", stroke: "#73d8bf", glow: "rgba(90,194,168,0.32)" },
  unique:  { fill: "#64748b", stroke: "#94a3b8", glow: "rgba(100,116,139,0.32)" },
  healthy: { fill: "#4e9b7a", stroke: "#68b593", glow: "rgba(78,155,122,0.32)" },
};

const COMPONENT_COLORS: Record<string, { fill: string; stroke: string }> = {
  model: { fill: "#c2855a", stroke: "#d49b72" },
  tool:  { fill: "#8b74c2", stroke: "#a591d8" },
  api:   { fill: "#c25a5a", stroke: "#d87373" },
};

// ── Layout engine ──────────────────────────────────────────────────────────────

interface LayoutNode extends GraphNodeData {
  px: number;
  py: number;
  ring: 1 | 2 | 3;
  angle: number;
  parentId: string | null;
}

function resolveId(ref: string | GraphNodeData): string {
  return typeof ref === "object" ? ref.id : ref;
}

function computeRadialLayout(
  nodes: GraphNodeData[],
  links: GraphLinkData[],
  filterComponent: string,
  filterHealth: "all" | "errors" | "healthy",
): { layoutNodes: LayoutNode[]; posMap: Map<string, { x: number; y: number }> } {
  const compNodes = nodes.filter((n) => n.type === "component");
  const clusterNodes = nodes.filter((n) => n.type === "cluster");
  let traceNodes = nodes.filter((n) => n.type === "trace" && n.is_error);
  if (filterHealth === "healthy") traceNodes = [];

  const visibleComps =
    filterComponent === "all" ? compNodes : compNodes.filter((n) => n.component === filterComponent);
  const visibleClusters =
    filterComponent === "all" ? clusterNodes : clusterNodes.filter((n) => n.component === filterComponent);

  // trace → cluster parent map
  const traceParentMap = new Map<string, string>();
  links.forEach((l) => {
    const src = resolveId(l.source);
    const tgt = resolveId(l.target);
    const srcNode = nodes.find((n) => n.id === src);
    const tgtNode = nodes.find((n) => n.id === tgt);
    if (srcNode?.type === "trace" && tgtNode?.type === "cluster") {
      traceParentMap.set(src, tgt);
    }
  });

  const visibleClusterIds = new Set(visibleClusters.map((n) => n.id));
  const cappedTraces = traceNodes
    .filter((n) => {
      const parent = traceParentMap.get(n.id);
      return !parent || visibleClusterIds.has(parent);
    })
    .slice(0, MAX_TRACE_NODES);

  const result: LayoutNode[] = [];
  const posMap = new Map<string, { x: number; y: number }>();

  // Ring 1: component anchors, start at top (-π/2)
  const compAngleMap = new Map<string, number>();
  visibleComps.forEach((n, i) => {
    const angle =
      visibleComps.length === 1
        ? -Math.PI / 2
        : -Math.PI / 2 + (2 * Math.PI / visibleComps.length) * i;
    compAngleMap.set(n.component ?? "", angle);
    const px = CX + RING_R[1] * Math.cos(angle);
    const py = CY + RING_R[1] * Math.sin(angle);
    result.push({ ...n, px, py, ring: 1, angle, parentId: null });
    posMap.set(n.id, { x: px, y: py });
  });

  // Ring 2: cluster hubs arced around parent component
  const clustersByComp = new Map<string, GraphNodeData[]>();
  visibleClusters.forEach((n) => {
    const key = n.component ?? "model";
    if (!clustersByComp.has(key)) clustersByComp.set(key, []);
    clustersByComp.get(key)!.push(n);
  });

  const clusterAngleMap = new Map<string, number>();

  clustersByComp.forEach((clusters, comp) => {
    const parentAngle = compAngleMap.get(comp) ?? 0;
    const parentCompNode = visibleComps.find((n) => n.component === comp);
    const minStep = 0.40;
    const rawStep = clusters.length > 1 ? (Math.PI * 0.85) / (clusters.length - 1) : 0;
    const step = Math.max(minStep, rawStep);
    const totalArc = step * (clusters.length - 1);
    const arcStart = clusters.length === 1 ? parentAngle : parentAngle - totalArc / 2;

    clusters.forEach((n, i) => {
      const angle = arcStart + i * step;
      clusterAngleMap.set(n.id, angle);
      const px = CX + RING_R[2] * Math.cos(angle);
      const py = CY + RING_R[2] * Math.sin(angle);
      result.push({ ...n, px, py, ring: 2, angle, parentId: parentCompNode?.id ?? null });
      posMap.set(n.id, { x: px, y: py });
    });
  });

  // Fallback for clusters without matched component
  const placedRing2 = new Set(result.filter((n) => n.ring === 2).map((n) => n.id));
  visibleClusters.filter((n) => !placedRing2.has(n.id)).forEach((n, i, arr) => {
    const angle = (2 * Math.PI * i) / Math.max(1, arr.length);
    clusterAngleMap.set(n.id, angle);
    const px = CX + RING_R[2] * Math.cos(angle);
    const py = CY + RING_R[2] * Math.sin(angle);
    result.push({ ...n, px, py, ring: 2, angle, parentId: null });
    posMap.set(n.id, { x: px, y: py });
  });

  // Ring 3: trace satellites arced around parent cluster
  const tracesByCluster = new Map<string, GraphNodeData[]>();
  cappedTraces.forEach((n) => {
    const parentId = traceParentMap.get(n.id) ?? "cluster_healthy";
    if (!tracesByCluster.has(parentId)) tracesByCluster.set(parentId, []);
    tracesByCluster.get(parentId)!.push(n);
  });

  tracesByCluster.forEach((traces, clusterId) => {
    const parentAngle = clusterAngleMap.get(clusterId);
    if (parentAngle === undefined) return;
    const minStep = 0.09;
    const rawStep = traces.length > 1 ? (Math.PI * 0.52) / (traces.length - 1) : 0;
    const step = Math.max(minStep, rawStep);
    const totalArc = step * (traces.length - 1);
    const arcStart = traces.length === 1 ? parentAngle : parentAngle - totalArc / 2;

    traces.forEach((n, i) => {
      const angle = arcStart + i * step;
      const px = CX + RING_R[3] * Math.cos(angle);
      const py = CY + RING_R[3] * Math.sin(angle);
      result.push({ ...n, px, py, ring: 3, angle, parentId: clusterId });
      posMap.set(n.id, { x: px, y: py });
    });
  });

  return { layoutNodes: result, posMap };
}

// ── Quadratic bezier edge path ─────────────────────────────────────────────────
// Control point = chord midpoint pulled 18% toward canvas center → subtle inward arc

function radialEdgePath(sx: number, sy: number, tx: number, ty: number): string {
  const mx = (sx + tx) / 2;
  const my = (sy + ty) / 2;
  const cpx = mx + (CX - mx) * 0.18;
  const cpy = my + (CY - my) * 0.18;
  return `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cpx.toFixed(1)} ${cpy.toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)}`;
}

// ── Component ──────────────────────────────────────────────────────────────────

export function TopologicalForceGraph({
  nodes: rawNodes,
  links: rawLinks,
  onSelectTrace,
  selectedTraceId,
  activeClusterId,
  onSelectCluster,
}: Props) {
  const [filterComponent, setFilterComponent] = useState("all");
  const [filterHealth, setFilterHealth] = useState<"all" | "errors" | "healthy">("all");
  const [showLinks, setShowLinks] = useState(true);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [transform, setTransform] = useState({ x: 0, y: 0, k: 1 });

  const svgRef = useRef<SVGSVGElement>(null);
  const isPanning = useRef(false);
  const panOrigin = useRef<{ mx: number; my: number; tx: number; ty: number } | null>(null);

  const { layoutNodes, posMap } = useMemo(
    () => computeRadialLayout(rawNodes, rawLinks, filterComponent, filterHealth),
    [rawNodes, rawLinks, filterComponent, filterHealth],
  );

  // Hover constellation — connected node set
  const connectedIds = useMemo((): Set<string> | null => {
    if (!hoveredId) return null;
    const ids = new Set<string>([hoveredId]);
    rawLinks.forEach((l) => {
      const src = resolveId(l.source);
      const tgt = resolveId(l.target);
      if (src === hoveredId) ids.add(tgt);
      if (tgt === hoveredId) ids.add(src);
    });
    const hovered = layoutNodes.find((n) => n.id === hoveredId);
    if (hovered?.type === "cluster") {
      layoutNodes.forEach((n) => { if (n.parentId === hoveredId) ids.add(n.id); });
    }
    if (hovered?.type === "component") {
      layoutNodes.forEach((n) => {
        if (n.parentId === hoveredId) {
          ids.add(n.id);
          layoutNodes.forEach((t) => { if (t.parentId === n.id) ids.add(t.id); });
        }
      });
    }
    return ids;
  }, [hoveredId, rawLinks, layoutNodes]);

  const totalTraces = rawNodes.filter((n) => n.type === "trace").length;
  const errorTraces = rawNodes.filter((n) => n.type === "trace" && n.is_error).length;
  const clusterCount = rawNodes.filter((n) => n.type === "cluster" && n.cluster_id !== "healthy").length;
  const hoveredNode = hoveredId ? (layoutNodes.find((n) => n.id === hoveredId) ?? null) : null;

  // Pan handlers
  const onSVGMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    if ((e.target as SVGElement).closest(".topo-node")) return;
    isPanning.current = true;
    panOrigin.current = { mx: e.clientX, my: e.clientY, tx: transform.x, ty: transform.y };
    (e.currentTarget as SVGSVGElement).style.cursor = "grabbing";
  };
  const onSVGMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    if (!isPanning.current || !panOrigin.current) return;
    setTransform((prev) => ({
      ...prev,
      x: panOrigin.current!.tx + (e.clientX - panOrigin.current!.mx),
      y: panOrigin.current!.ty + (e.clientY - panOrigin.current!.my),
    }));
  };
  const onSVGMouseUp = (e: React.MouseEvent<SVGSVGElement>) => {
    isPanning.current = false;
    panOrigin.current = null;
    (e.currentTarget as SVGSVGElement).style.cursor = "grab";
  };
  const onSVGWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.1 : 0.91;
    const rect = svgRef.current!.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    setTransform((prev) => {
      const newK = Math.max(0.25, Math.min(4, prev.k * factor));
      const ratio = newK / prev.k;
      return { k: newK, x: mx - ratio * (mx - prev.x), y: my - ratio * (my - prev.y) };
    });
  };
  const resetView = () => setTransform({ x: 0, y: 0, k: 1 });

  const handleNodeClick = (n: LayoutNode, e: React.MouseEvent) => {
    e.stopPropagation();
    if (n.type === "trace") {
      onSelectTrace?.(n.id);
    } else if (n.type === "cluster" && n.cluster_id) {
      onSelectCluster?.(n.cluster_id === activeClusterId ? null : n.cluster_id);
    }
  };

  return (
    <div className="relative flex flex-col w-full h-[640px] rounded-lg border border-border bg-background/40 overflow-hidden shadow-2xl">

      {/* Toolbar */}
      <div className="absolute top-3 left-3 right-3 z-10 flex flex-wrap items-center justify-between gap-2 pointer-events-none">
        <div className="flex items-center gap-1.5 rounded-lg border border-border/80 bg-background/85 backdrop-blur-md px-3 py-1.5 shadow-lg pointer-events-auto">
          <span className="flex items-center gap-1.5 tnum text-xs text-muted-foreground mr-1">
            <Filter className="size-3 text-accent-foreground" /> Layer:
          </span>
          {(["all", "model", "tool", "api"] as const).map((layer) => (
            <button
              key={layer}
              onClick={() => setFilterComponent(layer)}
              className={cn(
                "rounded px-2 py-0.5 tnum text-xs font-semibold transition-all cursor-pointer",
                filterComponent === layer
                  ? "bg-primary/20 text-accent-foreground border border-primary/40"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted",
              )}
            >
              {layer}
            </button>
          ))}
          <span className="h-3 w-px bg-muted mx-1" />
          <button
            onClick={() => setFilterHealth((h) => h === "all" ? "errors" : h === "errors" ? "healthy" : "all")}
            className="flex items-center gap-1 rounded px-2 py-0.5 tnum text-xs bg-muted/80 text-foreground hover:bg-muted transition-all cursor-pointer"
          >
            {filterHealth === "errors" ? (
              <span className="text-destructive font-bold flex items-center gap-1">
                <AlertTriangle className="size-2.5" />Errors only
              </span>
            ) : filterHealth === "healthy" ? (
              <span className="text-success font-bold flex items-center gap-1">
                <ShieldCheck className="size-2.5" />Healthy only
              </span>
            ) : (
              <span>All traces</span>
            )}
          </button>
        </div>

        <div className="flex items-center gap-1 rounded-lg border border-border/80 bg-background/85 backdrop-blur-md px-2 py-1 shadow-lg pointer-events-auto">
          <button onClick={() => setShowLinks((v) => !v)} title={showLinks ? "Hide links" : "Show links"}
            className="rounded p-1.5 text-muted-foreground hover:text-foreground hover:bg-muted transition-all cursor-pointer">
            {showLinks ? <Eye className="size-3.5" /> : <EyeOff className="size-3.5 text-subtle" />}
          </button>
          <button onClick={() => setTransform((p) => ({ ...p, k: Math.min(4, p.k * 1.15) }))} title="Zoom in"
            className="rounded p-1.5 text-muted-foreground hover:text-foreground hover:bg-muted transition-all cursor-pointer font-bold text-xs">+</button>
          <button onClick={() => setTransform((p) => ({ ...p, k: Math.max(0.25, p.k * 0.85) }))} title="Zoom out"
            className="rounded p-1.5 text-muted-foreground hover:text-foreground hover:bg-muted transition-all cursor-pointer font-bold text-xs">−</button>
          <button onClick={resetView} title="Reset view"
            className="rounded p-1.5 text-muted-foreground hover:text-foreground hover:bg-muted transition-all cursor-pointer">
            <RotateCcw className="size-3.5" />
          </button>
        </div>
      </div>

      {/* SVG canvas */}
      <svg
        ref={svgRef}
        viewBox={`0 0 ${SVG_W} ${SVG_H}`}
        className="w-full h-full cursor-grab select-none"
        onMouseDown={onSVGMouseDown}
        onMouseMove={onSVGMouseMove}
        onMouseUp={onSVGMouseUp}
        onMouseLeave={onSVGMouseUp}
        onWheel={onSVGWheel}
      >
        <defs>
          <radialGradient id="topo-centre-glow" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="rgba(56,189,248,0.22)" />
            <stop offset="100%" stopColor="rgba(56,189,248,0)" />
          </radialGradient>
          <filter id="topo-glow" x="-60%" y="-60%" width="220%" height="220%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.k})`}>

          {/* Ring guide circles */}
          {RING_R.slice(1).map((r, idx) => (
            <circle key={`rg-${idx}`} cx={CX} cy={CY} r={r}
              fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth={1}
              strokeDasharray={idx === 0 ? "none" : "5 7"} />
          ))}

          {/* Ring category labels */}
          {[
            { r: RING_R[1], label: "COMPONENTS", a: Math.PI * 0.22 },
            { r: RING_R[2], label: "CLUSTERS",   a: Math.PI * 0.16 },
            { r: RING_R[3], label: "TRACES",      a: Math.PI * 0.12 },
          ].map(({ r, label, a }) => (
            <text key={label} x={CX + r * Math.cos(a)} y={CY + r * Math.sin(a) + 3}
              textAnchor="middle" fill="rgba(255,255,255,0.11)" fontSize={7.5}
              fontFamily="ui-monospace, monospace" letterSpacing={0.8}>
              {label}
            </text>
          ))}

          {/* Edges */}
          {showLinks && (
            <g>
              {/* Centre → component spokes */}
              {layoutNodes.filter((n) => n.ring === 1).map((n) => {
                const lit = connectedIds ? connectedIds.has(n.id) : true;
                return (
                  <line key={`sp-${n.id}`} x1={CX} y1={CY} x2={n.px} y2={n.py}
                    stroke={lit ? "rgba(56,189,248,0.22)" : "rgba(255,255,255,0.03)"}
                    strokeWidth={lit ? 1.4 : 0.7} strokeDasharray="4 6" />
                );
              })}

              {/* Cluster → component dependency links (violet dashed) */}
              {rawLinks.filter((l) => l.type === "dependency").map((l, i) => {
                const src = resolveId(l.source);
                const tgt = resolveId(l.target);
                const sp = posMap.get(src);
                const tp = posMap.get(tgt);
                if (!sp || !tp) return null;
                const lit = connectedIds ? connectedIds.has(src) || connectedIds.has(tgt) : true;
                return (
                  <path key={`dep-${i}`} d={radialEdgePath(sp.x, sp.y, tp.x, tp.y)}
                    fill="none"
                    stroke={lit ? "rgba(168,85,247,0.75)" : "rgba(168,85,247,0.10)"}
                    strokeWidth={lit ? 1.6 : 0.6} strokeDasharray="4 4"
                    style={{ transition: "stroke 140ms" }} />
                );
              })}

              {/* Trace → cluster membership links (cluster-coloured) */}
              {rawLinks.filter((l) => l.type === "membership").map((l, i) => {
                const src = resolveId(l.source);
                const tgt = resolveId(l.target);
                const sp = posMap.get(src);
                const tp = posMap.get(tgt);
                if (!sp || !tp) return null;
                const lit = connectedIds ? connectedIds.has(src) || connectedIds.has(tgt) : true;
                const srcNode = layoutNodes.find((n) => n.id === src);
                const palKey = srcNode?.cluster_id ?? "healthy";
                const pal = CLUSTER_COLORS[palKey] ?? CLUSTER_COLORS["healthy"]!;
                return (
                  <path key={`mem-${i}`} d={radialEdgePath(sp.x, sp.y, tp.x, tp.y)}
                    fill="none"
                    stroke={lit ? pal.stroke : "rgba(255,255,255,0.07)"}
                    strokeWidth={lit ? 1.0 : 0.4}
                    opacity={lit ? 0.75 : 1}
                    style={{ transition: "stroke 120ms, opacity 120ms" }} />
                );
              })}
            </g>
          )}

          {/* Centre hub */}
          <g>
            <circle cx={CX} cy={CY} r={56} fill="url(#topo-centre-glow)" />
            <circle cx={CX} cy={CY} r={40}
              fill="rgba(8,12,28,0.96)" stroke="rgba(56,189,248,0.45)" strokeWidth={1.6} />
            <circle cx={CX} cy={CY} r={3.5} fill="#38bdf8" opacity={0.85} />
            <text x={CX} y={CY - 14} textAnchor="middle" fill="#38bdf8"
              fontSize={8} fontFamily="ui-monospace, monospace" fontWeight="bold" letterSpacing={0.8}>
              TOPOLOGY
            </text>
            <text x={CX} y={CY + 4} textAnchor="middle" fill="#ffffff"
              fontSize={12} fontFamily="ui-monospace, monospace" fontWeight="bold">
              {totalTraces}
            </text>
            <text x={CX} y={CY + 17} textAnchor="middle" fill="rgba(255,255,255,0.4)"
              fontSize={7.5} fontFamily="ui-monospace, monospace" letterSpacing={0.5}>
              TRACES
            </text>
            <text x={CX} y={CY + 28} textAnchor="middle"
              fill={errorTraces > 0 ? "#f87171" : "#4ade80"}
              fontSize={7.5} fontFamily="ui-monospace, monospace">
              {errorTraces} ERR · {clusterCount} CL
            </text>
          </g>

          {/* Nodes */}
          {layoutNodes.map((n) => {
            const isHovered = hoveredId === n.id;
            const isSelected = selectedTraceId === n.id || (n.type === "cluster" && activeClusterId === n.cluster_id);
            const dimmed = connectedIds ? !connectedIds.has(n.id) : false;
            const palKey = n.cluster_id ?? "healthy";
            const pal = CLUSTER_COLORS[palKey] ?? CLUSTER_COLORS["healthy"]!;
            const cpalKey = n.component ?? "";
            const cpal = COMPONENT_COLORS[cpalKey] ?? { fill: "#94a3b8", stroke: "#94a3b8" };

            return (
              <g key={n.id} className="topo-node cursor-pointer"
                transform={`translate(${n.px.toFixed(1)}, ${n.py.toFixed(1)})`}
                opacity={dimmed ? 0.1 : 1}
                onMouseEnter={() => setHoveredId(n.id)}
                onMouseLeave={() => setHoveredId(null)}
                onClick={(e) => handleNodeClick(n, e)}
                style={{ transition: "opacity 140ms" }}>

                {/* Ring 1: component anchor */}
                {n.ring === 1 && (
                  <>
                    {isHovered && <circle r={n.size * 2.2} fill={cpal.fill} opacity={0.12} />}
                    <circle r={n.size * 1.15} fill="rgba(8,12,28,0.96)"
                      stroke={isHovered ? "#ffffff" : cpal.stroke}
                      strokeWidth={isHovered ? 2.5 : 1.8}
                      filter={isHovered ? "url(#topo-glow)" : undefined} />
                    <text y={-n.size * 0.32} textAnchor="middle" fill={cpal.fill}
                      fontSize={7.5} fontFamily="ui-monospace, monospace" fontWeight="bold" letterSpacing={0.6}>
                      {(n.component ?? "").toUpperCase()}
                    </text>
                    <text y={n.size * 0.68} textAnchor="middle"
                      fill="rgba(255,255,255,0.45)" fontSize={6.5} fontFamily="ui-monospace, monospace">
                      LAYER
                    </text>
                    <text y={n.size * 2.1} textAnchor="middle"
                      fill="rgba(255,255,255,0.45)" fontSize={8.5} fontFamily="system-ui, sans-serif">
                      {n.label}
                    </text>
                  </>
                )}

                {/* Ring 2: cluster hub */}
                {n.ring === 2 && (
                  <>
                    <circle r={n.size + (isHovered ? 7 : 3)} fill={pal.glow} />
                    <circle r={n.size} fill={pal.fill}
                      stroke={isHovered || isSelected ? "#ffffff" : pal.stroke}
                      strokeWidth={isHovered || isSelected ? 2.5 : 1.8}
                      filter={isHovered ? "url(#topo-glow)" : undefined} />
                    <text y={n.size + 14} textAnchor="middle" fill="#ffffff"
                      fontSize={8.5} fontFamily="system-ui, sans-serif" fontWeight="600">
                      {n.label.length > 18 ? n.label.slice(0, 16) + "…" : n.label}
                    </text>
                    {n.details != null && (n.details["size"] as number | undefined) != null && (
                      <text y={n.size + 24} textAnchor="middle"
                        fill="rgba(255,255,255,0.4)" fontSize={7} fontFamily="ui-monospace, monospace">
                        {n.details["size"] as number} traces
                      </text>
                    )}
                  </>
                )}

                {/* Ring 3: trace satellite */}
                {n.ring === 3 && (
                  <>
                    {(isHovered || isSelected) && (
                      <circle r={n.size + 5} fill="none"
                        stroke={isSelected ? "rgba(255,255,255,0.65)" : "rgba(56,189,248,0.55)"}
                        strokeWidth={1.5} />
                    )}
                    <circle r={isSelected ? n.size + 2 : isHovered ? n.size + 1 : n.size}
                      fill={n.is_error ? pal.fill : "#10b981"}
                      stroke={isSelected ? "#ffffff" : isHovered ? "#38bdf8" : "rgba(0,0,0,0.55)"}
                      strokeWidth={isSelected ? 2 : 1} />
                  </>
                )}
              </g>
            );
          })}
        </g>
      </svg>

      {/* Tooltip */}
      {hoveredNode && (
        <div className="absolute bottom-12 left-4 z-20 pointer-events-none rounded-lg border border-border/90 bg-background/92 backdrop-blur-md px-4 py-2.5 shadow-2xl max-w-xs animate-in fade-in zoom-in-95 duration-100">
          <div className="flex items-center gap-2 mb-1.5">
            <span className={cn(
              "rounded px-1.5 py-0.5 tnum text-xs font-bold",
              hoveredNode.type === "cluster" ? "bg-warning/60 text-warning border border-warning/40"
                : hoveredNode.type === "component" ? "bg-primary/60 text-primary border border-primary/40"
                : hoveredNode.is_error ? "bg-destructive/60 text-destructive border border-destructive/40"
                : "bg-success/60 text-success border border-success/40"
            )}>
              {hoveredNode.type}
            </span>
            <span className="tnum text-xs font-bold text-foreground truncate">{hoveredNode.label}</span>
          </div>

          {hoveredNode.type === "trace" && hoveredNode.details && (
            <div className="space-y-0.5 text-[11px] font-mono text-foreground">
              <p className="text-muted-foreground text-xs">ID: {hoveredNode.id}</p>
              <p>Duration: <span className="text-foreground font-medium">
                {(((hoveredNode.details["duration_ms"] as number) ?? 0) / 1000).toFixed(2)}s
              </span> ({(hoveredNode.details["span_count"] as number) ?? 0} spans)</p>
              {hoveredNode.details["summary"] != null && (
                <p className="text-muted-foreground mt-1 italic line-clamp-2">"{String(hoveredNode.details["summary"])}"</p>
              )}
              <p className="text-accent-foreground text-xs mt-1 font-sans">Click to inspect and remediate →</p>
            </div>
          )}
          {hoveredNode.type === "cluster" && hoveredNode.details && (
            <div className="space-y-0.5 text-xs tnum text-foreground">
              <p className="text-muted-foreground text-xs line-clamp-2">{String(hoveredNode.details["description"] ?? "")}</p>
              <p className="text-warning font-semibold">{hoveredNode.details["size"] as number} anomalous traces</p>
              <p className="text-accent-foreground text-xs mt-0.5 font-sans">Click to filter cluster →</p>
            </div>
          )}
          {hoveredNode.type === "component" && (
            <p className="text-xs tnum text-foreground">
              Infrastructure layer: <span className="text-foreground font-semibold">{hoveredNode.component?.toUpperCase()}</span>
            </p>
          )}
        </div>
      )}

      {/* Legend */}
      <div className="absolute bottom-3 right-3 z-10 flex items-center gap-3 rounded-lg border border-border/80 bg-background/80 backdrop-blur-md px-3 py-1.5 text-xs tnum text-muted-foreground pointer-events-none">
        {[
          { color: "#c2855a", label: "Truncation" },
          { color: "#8b74c2", label: "Tool fail" },
          { color: "#c25a5a", label: "Schema err" },
          { color: "#4e9b7a", label: "Healthy" },
        ].map(({ color, label }) => (
          <span key={label} className="flex items-center gap-1.5">
            <span className="size-2 rounded-full" style={{ backgroundColor: color }} />
            {label}
          </span>
        ))}
      </div>

      {/* Mode badge */}
      <div className="absolute bottom-3 left-3 z-10 flex items-center gap-1.5 tnum text-xs text-subtle pointer-events-none">
        <Layers className="size-3 text-accent-foreground" />
        Radial Topology · {layoutNodes.length} nodes
      </div>
    </div>
  );
}

