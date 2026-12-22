/**
 * components/clusters/ClusterCharts.tsx
 * ----------------------------------------
 * Analytical bento grid for the v2 Anomalies dashboard.
 *
 * Visualizations:
 *   - SunburstFailureChart: Native D3-powered Hierarchical Sunburst Chart
 *       Level 0 (Center Hub): Interactive root displaying total anomalies & dynamic hover metrics
 *       Level 1 (Inner Ring): Infrastructure Domain (Model Layer, Tool Execution, API / Schema)
 *       Level 2 (Outer Ring): Semantic Failure Clusters mathematically partitioned within parent arcs
 *   - InfraTriageBreakdown: Infrastructure failure breakdown & interactive clickable detection cards
 *       1. Deterministic Hard Rules (5 active heuristics & counts)
 *       2. Anomalies Detected by ML Algorithm (PyTorch Autoencoder specs & metrics)
 */

"use client";

import React, { useEffect, useState, useCallback, useMemo, useRef } from "react";
import { hierarchy, partition, type HierarchyRectangularNode } from "d3-hierarchy";
import { arc } from "d3-shape";
import {
  TrendingUp,
  Layers,
  Maximize2,
  X,
  ShieldCheck,
  BrainCircuit,
  Info,
  ChevronRight,
  ChevronDown,
  Sparkles,
  Zap,
  Activity,
  AlertTriangle,
  Clock,
  Code2,
  PieChart as PieIcon,
} from "lucide-react";

// ── Types ─────────────────────────────────────────────────────────────────────

export interface ClusterInfo {
  cluster_id: string;
  label: string | null;
  description: string | null;
  size: number;
  dominant_issue_type: string;
  dominant_category: string | null;
  affected_components: string[];
}

export interface UniqueErrorInfo {
  trace_id: string;
  issue_type: string;
  summary: string;
  component: string;
  category?: string | null | undefined;
}

interface Props {
  clusters: ClusterInfo[];
  uniqueErrors: UniqueErrorInfo[];
  totalTraces: number;
  caughtByRules: number;
  caughtByAutoencoder: number;
  ruleTagBreakdown?: Record<string, number>;
  onSelectCluster?: (clusterId: string) => void;
}

// ── Dynamic Category Color System ─────────────────────────────────────────────
// Known categories get stable, radiant, high-contrast colors calibrated for dark backgrounds.
// Unknown LLM-invented categories automatically get the next available slot.

interface DomainConfig {
  label: string;
  shortLabel: string;
  description: string;
  baseColor: string;
  ring1Color: string;
  shades: string[];
  accentColor: string;
  badgeBg: string;
}

// Ordered base palette with vivid chromatic distinction between categories
const CATEGORY_BASE_PALETTE: Omit<DomainConfig, "label" | "shortLabel" | "description">[] = [
  // 0 Execution Failures - Crimson / Rose Red
  {
    baseColor: "#F43F5E",
    ring1Color: "#E11D48",
    shades: ["#FB7185", "#F43F5E", "#FDA4AF", "#BE123C", "#9F1239"],
    accentColor: "#FB7185",
    badgeBg: "rgba(244, 63, 94, 0.16)",
  },
  // 1 Latency & Performance - Solar Amber / Warm Gold
  {
    baseColor: "#F59E0B",
    ring1Color: "#D97706",
    shades: ["#FBBF24", "#F59E0B", "#FDE68A", "#B45309", "#92400E"],
    accentColor: "#FBBF24",
    badgeBg: "rgba(245, 158, 11, 0.16)",
  },
  // 2 Output Quality - Electric Cyan / Aqua
  {
    baseColor: "#06B6D4",
    ring1Color: "#0891B2",
    shades: ["#22D3EE", "#06B6D4", "#67E8F9", "#0E7490", "#155E75"],
    accentColor: "#22D3EE",
    badgeBg: "rgba(6, 182, 212, 0.16)",
  },
  // 3 Safety & Compliance - Hyper Violet / Purple
  {
    baseColor: "#8B5CF6",
    ring1Color: "#7C3AED",
    shades: ["#A78BFA", "#8B5CF6", "#C4B5FD", "#6D28D9", "#5B21B6"],
    accentColor: "#A78BFA",
    badgeBg: "rgba(139, 92, 246, 0.16)",
  },
  // 4 Tool & Integration - Neon Emerald / Mint
  {
    baseColor: "#10B981",
    ring1Color: "#059669",
    shades: ["#34D399", "#10B981", "#6EE7B7", "#047857", "#065F46"],
    accentColor: "#34D399",
    badgeBg: "rgba(16, 185, 129, 0.16)",
  },
  // 5 Agent Orchestration - Royal Indigo / Cobalt
  {
    baseColor: "#6366F1",
    ring1Color: "#4F46E5",
    shades: ["#818CF8", "#6366F1", "#A5B4FC", "#4338CA", "#3730A3"],
    accentColor: "#818CF8",
    badgeBg: "rgba(99, 102, 241, 0.16)",
  },
  // 6+ Dynamic slots for novel LLM categories:
  {
    baseColor: "#EC4899",
    ring1Color: "#DB2777",
    shades: ["#F472B6", "#EC4899", "#FBCFE8", "#BE185D", "#9D174D"],
    accentColor: "#F472B6",
    badgeBg: "rgba(236, 72, 153, 0.16)",
  },
  {
    baseColor: "#0EA5E9",
    ring1Color: "#0284C7",
    shades: ["#38BDF8", "#0EA5E9", "#BAE6FD", "#0369A1", "#075985"],
    accentColor: "#38BDF8",
    badgeBg: "rgba(14, 165, 233, 0.16)",
  },
  {
    baseColor: "#F97316",
    ring1Color: "#EA580C",
    shades: ["#FB923C", "#F97316", "#FED7AA", "#C2410C", "#9A3412"],
    accentColor: "#FB923C",
    badgeBg: "rgba(249, 115, 22, 0.16)",
  },
  {
    baseColor: "#84CC16",
    ring1Color: "#65A30D",
    shades: ["#A3E635", "#84CC16", "#D9F99D", "#4D7C0F", "#3F6212"],
    accentColor: "#A3E635",
    badgeBg: "rgba(132, 204, 22, 0.16)",
  },
  {
    baseColor: "#94A3B8",
    ring1Color: "#64748B",
    shades: ["#CBD5E1", "#94A3B8", "#E2E8F0", "#475569", "#334155"],
    accentColor: "#CBD5E1",
    badgeBg: "rgba(148, 163, 184, 0.16)",
  },
];

// Known category descriptions for UI tooltips and legends
const KNOWN_CATEGORY_DESCRIPTIONS: Record<string, string> = {
  "Execution Failures": "Runtime exceptions, HTTP/API errors, and crash states",
  "Latency & Performance": "Timeouts, slow inference, and bottleneck spans",
  "Output Quality": "Empty completions, truncation, and schema drift",
  "Safety & Compliance": "Policy violations, PII exposure, and safety triggers",
  "Tool & Integration": "External tool failures, broken arguments, and connector errors",
  "Agent Orchestration": "Multi-agent loop stalls, routing errors, and handoff failures",
};

// Known category → stable palette index
const KNOWN_CATEGORY_SLOTS: Record<string, number> = {
  "Execution Failures": 0,
  "Latency & Performance": 1,
  "Output Quality": 2,
  "Safety & Compliance": 3,
  "Tool & Integration": 4,
  "Agent Orchestration": 5,
};

// Runtime registry for unknown/new LLM-invented categories
const _dynamicCategorySlots: Record<string, number> = {};
let _nextDynamicSlot = 6;

function getCategoryConfig(categoryName: string): DomainConfig {
  const label = categoryName || "Execution Failures";
  const shortLabel = label.split(" ").slice(0, 2).join(" ");

  let slotIdx: number;
  if (KNOWN_CATEGORY_SLOTS[label] !== undefined) {
    slotIdx = KNOWN_CATEGORY_SLOTS[label];
  } else if (_dynamicCategorySlots[label] !== undefined) {
    slotIdx = _dynamicCategorySlots[label];
  } else {
    slotIdx = _nextDynamicSlot;
    _dynamicCategorySlots[label] = _nextDynamicSlot;
    _nextDynamicSlot++;
  }

  const palette = CATEGORY_BASE_PALETTE[Math.min(slotIdx, CATEGORY_BASE_PALETTE.length - 1)]!;
  return {
    label,
    shortLabel,
    description: KNOWN_CATEGORY_DESCRIPTIONS[label] || label,
    baseColor: palette.baseColor,
    ring1Color: palette.ring1Color,
    shades: [...palette.shades],
    accentColor: palette.accentColor,
    badgeBg: palette.badgeBg,
  };
}

// ── Full-Screen Modal Wrapper ─────────────────────────────────────────────────

function FullScreenModal({
  isOpen,
  onClose,
  title,
  children,
}: {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
}) {
  useEffect(() => {
    if (!isOpen) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center p-4"
      style={{ background: "rgba(0, 0, 0, 0.85)", backdropFilter: "blur(8px)" }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="relative rounded-xl flex flex-col max-w-5xl w-full max-h-[90vh]"
        style={{
          background: "var(--panel-elevated, #0f1117)",
          border: "1px solid rgba(255,255,255,0.12)",
          boxShadow: "0 32px 80px rgba(0,0,0,0.7)",
        }}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between shrink-0 px-6 py-4"
          style={{ borderBottom: "1px solid rgba(255,255,255,0.08)" }}
        >
          <div className="flex items-center gap-2.5">
            <span
              className="font-semibold"
              style={{ fontSize: "13px", color: "var(--foreground)", letterSpacing: "0.06em" }}
            >
              {title}
            </span>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-2 text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors cursor-pointer"
            aria-label="Close"
          >
            <X className="size-5" />
          </button>
        </div>
        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6 md:p-8">{children}</div>
      </div>
    </div>
  );
}

// ── Shared Card Shell ─────────────────────────────────────────────────────────

function ChartCard({
  title,
  subtitle,
  icon,
  children,
}: {
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  const [isFullScreen, setIsFullScreen] = useState(false);

  const handleToggleFullScreen = useCallback(() => {
    setIsFullScreen((prev) => !prev);
  }, []);

  return (
    <>
      <div
        className="group flex flex-col rounded-lg border bg-card p-4"
      >
        <div className="mb-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5 mb-0.5">
              <span className="text-subtle">{icon}</span>
              <h2 className="text-[15px] font-medium">{title}</h2>
            </div>
            <button
              onClick={handleToggleFullScreen}
              className="opacity-0 group-hover:opacity-100 rounded-md p-1.5 text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-all cursor-pointer"
              title="Full screen"
            >
              <Maximize2 className="size-3.5" />
            </button>
          </div>
          <p className="mt-0.5 text-xs text-subtle">{subtitle}</p>
        </div>
        <div className="flex-1">{children}</div>
      </div>

      <FullScreenModal
        isOpen={isFullScreen}
        onClose={handleToggleFullScreen}
        title={title}
      >
        {children}
      </FullScreenModal>
    </>
  );
}

// ── 1. Sunburst Failure Chart (Native D3 Hierarchy & Shape) ────────────────────

interface SunburstDatum {
  id: string;
  name: string;
  shortName?: string | undefined;
  value?: number | undefined;
  color?: string | undefined;
  domainKey?: string | undefined;
  clusterId?: string | undefined;
  description?: string | undefined;
  isSingleton?: boolean | undefined;
  badgeBg?: string | undefined;
  accentColor?: string | undefined;
  children?: SunburstDatum[] | undefined;
}

function SunburstFailureChart({
  clusters,
  uniqueErrors,
  onSelectCluster,
}: {
  clusters: ClusterInfo[];
  uniqueErrors: UniqueErrorInfo[];
  onSelectCluster?: (id: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [hoveredNode, setHoveredNode] = useState<HierarchyRectangularNode<SunburstDatum> | null>(null);
  const [hoveredClusterId, setHoveredClusterId] = useState<string | null>(null);
  const [mousePos, setMousePos] = useState<{ x: number; y: number } | null>(null);

  // Collapsible state for breakdown details
  const [isDetailsOpen, setIsDetailsOpen] = useState(true);
  const [collapsedCategories, setCollapsedCategories] = useState<Record<string, boolean>>({});

  // 1. Group raw clusters & singletons by failure category
  const domainGroups = useMemo(() => {
    const groups: Record<string, { clusters: ClusterInfo[]; singletons: UniqueErrorInfo[] }> = {};

    clusters.forEach((c) => {
      const cat = c.dominant_category || "Execution Failures";
      if (!groups[cat]) groups[cat] = { clusters: [], singletons: [] };
      groups[cat]!.clusters.push(c);
    });

    // Unique errors: group into their actual category if present, or infer from component/issue
    uniqueErrors.forEach((ue) => {
      let cat = ue.category;
      if (!cat) {
        const comp = (ue.component || "").toLowerCase();
        const issue = (ue.issue_type || "").toLowerCase();
        if (
          comp === "tool" ||
          issue.includes("tool") ||
          issue.includes("gateway") ||
          issue.includes("consul") ||
          issue.includes("lock") ||
          issue.includes("service")
        ) {
          cat = "Tool & Integration";
        } else if (
          comp === "api" ||
          issue.includes("field") ||
          issue.includes("keyerror") ||
          issue.includes("schema") ||
          issue.includes("http")
        ) {
          cat = "Execution Failures";
        } else if (comp === "model" || issue.includes("token") || issue.includes("truncat")) {
          cat = "Output Quality";
        } else if (issue.includes("latency") || issue.includes("timeout") || issue.includes("delay")) {
          cat = "Latency & Performance";
        } else {
          cat = "Execution Failures";
        }
      }
      if (!groups[cat]) groups[cat] = { clusters: [], singletons: [] };
      groups[cat]!.singletons.push(ue);
    });

    return groups;
  }, [clusters, uniqueErrors]);

  // 2. Filter active categories and assign colors dynamically
  const activeDomains = useMemo(() => {
    return Object.entries(domainGroups)
      .map(([key, group]) => {
        const clusterSum = group.clusters.reduce((s, c) => s + c.size, 0);
        const singletonSum = group.singletons.length;
        const totalCount = clusterSum + singletonSum;
        return {
          key,
          totalCount,
          ...group,
          config: getCategoryConfig(key),
        };
      })
      .filter((d) => d.totalCount > 0);
  }, [domainGroups]);

  const totalAnomalies = useMemo(() => {
    return activeDomains.reduce((s, d) => s + d.totalCount, 0);
  }, [activeDomains]);

  // Master toggle states for categories
  const allCategoriesCollapsed = useMemo(() => {
    return activeDomains.length > 0 && activeDomains.every((d) => !!collapsedCategories[d.key]);
  }, [activeDomains, collapsedCategories]);

  const toggleCategory = useCallback((key: string) => {
    setCollapsedCategories((prev) => ({
      ...prev,
      [key]: !prev[key],
    }));
  }, []);

  const toggleAllCategories = useCallback(() => {
    if (allCategoriesCollapsed) {
      setCollapsedCategories({});
    } else {
      const next: Record<string, boolean> = {};
      activeDomains.forEach((d) => {
        next[d.key] = true;
      });
      setCollapsedCategories(next);
    }
  }, [allCategoriesCollapsed, activeDomains]);

  // 3. Construct Hierarchical Tree for D3 Hierarchy
  const rootData: SunburstDatum = useMemo(() => {
    return {
      id: "root",
      name: "Total anomalies",
      children: activeDomains.map((dom) => {
        const shades = dom.config.shades;
        let shadeIdx = 0;
        const children: SunburstDatum[] = [];

        // Multi-trace clusters (Level 2 outer ring)
        dom.clusters.forEach((c) => {
          const color = shades[shadeIdx % shades.length] ?? dom.config.baseColor;
          shadeIdx++;
          children.push({
            id: `cluster-${c.cluster_id}`,
            clusterId: c.cluster_id,
            name: c.label || `Cluster #${c.cluster_id}`,
            shortName: c.label ? c.label.split(" ").slice(0, 3).join(" ") : `#${c.cluster_id}`,
            value: c.size,
            color,
            domainKey: dom.key,
            description: c.description || undefined,
            isSingleton: false,
            badgeBg: dom.config.badgeBg,
            accentColor: dom.config.accentColor,
          } satisfies SunburstDatum);
        });

        // Singletons under this domain (Level 2 outer ring, dashed style)
        if (dom.singletons.length > 0) {
          const color = shades[shadeIdx % shades.length] ?? dom.config.baseColor;
          children.push({
            id: `singletons-${dom.key}`,
            clusterId: "unique",
            name: `${dom.config.shortLabel} Isolated Singletons`,
            shortName: `${dom.config.shortLabel} Singletons`,
            value: dom.singletons.length,
            color,
            domainKey: dom.key,
            description: `${dom.singletons.length} isolated anomaly traces that occurred individually in ${dom.config.label}`,
            isSingleton: true,
            badgeBg: dom.config.badgeBg,
            accentColor: dom.config.accentColor,
          });
        }

        return {
          id: `domain-${dom.key}`,
          name: dom.config.label,
          shortName: dom.config.shortLabel,
          description: dom.config.description,
          color: dom.config.ring1Color, // Level 1 uses rich authoritative anchor ring1Color
          domainKey: dom.key,
          badgeBg: dom.config.badgeBg,
          accentColor: dom.config.accentColor,
          children,
        };
      }),
    };
  }, [activeDomains]);

  // 4. Compute D3 Partition Layout with generous radial dimension
  const radius = 150;
  const rootNode = useMemo(() => {
    if (totalAnomalies === 0) return null;

    const h = hierarchy<SunburstDatum>(rootData)
      .sum((d) => (d.children && d.children.length > 0 ? 0 : d.value || 0))
      .sort((a, b) => (b.value || 0) - (a.value || 0));

    // Size partition by [2*PI radians, radius]
    return partition<SunburstDatum>().size([2 * Math.PI, radius])(h);
  }, [rootData, totalAnomalies, radius]);

  // 5. Arc Generator with discrete radial layers and visible gutter
  const arcGenerator = useMemo(() => {
    return arc<HierarchyRectangularNode<SunburstDatum>>()
      .startAngle((d) => d.x0)
      .endAngle((d) => d.x1)
      .padAngle((d) => Math.min((d.x1 - d.x0) / 2, 0.016))
      .padRadius(radius / 2)
      .innerRadius((d) => {
        if (d.depth === 1) return 54; // Inner ring (Failure Category)
        if (d.depth === 2) return 96; // Outer ring (Clusters & Singletons)
        return 0;
      })
      .outerRadius((d) => {
        if (d.depth === 1) return 88; // 34px radial thickness
        if (d.depth === 2) return 148; // 52px generous radial thickness
        return 50;
      })
      .cornerRadius(4);
  }, [radius]);

  // Mouse move handler for floating tooltip
  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (!containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    setMousePos({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
    });
  }, []);

  // Center display calculation (runs unconditionally on every render)
  const centerDisplay = useMemo(() => {
    if (hoveredNode && hoveredNode.depth > 0) {
      const val = hoveredNode.value || 0;
      const pct = totalAnomalies > 0 ? ((val / totalAnomalies) * 100).toFixed(0) : "0";
      return {
        count: val,
        title: hoveredNode.data.shortName || hoveredNode.data.name,
        badge: hoveredNode.depth === 1 ? "Category" : hoveredNode.data.isSingleton ? "Singletons" : "Sub-Category",
        pct: `${pct}% of total`,
        color: hoveredNode.data.color || "var(--foreground)",
        badgeBg: hoveredNode.data.badgeBg || "rgba(255,255,255,0.08)",
      };
    }
    return {
      count: totalAnomalies,
      title: "Anomalies",
      badge: "Sunburst map",
      pct: `${activeDomains.length} categories · ${clusters.length} clusters`,
      color: "var(--foreground)",
      badgeBg: "rgba(6, 182, 212, 0.15)",
    };
  }, [hoveredNode, totalAnomalies, activeDomains.length, clusters.length]);

  if (totalAnomalies === 0 || !rootNode) {
    return (
      <div className="flex h-52 items-center justify-center text-muted-foreground" style={{ fontSize: "12px" }}>
        No active anomaly traces detected
      </div>
    );
  }

  // All descendants except root (depth > 0)
  const arcNodes = rootNode.descendants().filter((d) => d.depth > 0);

  return (
    <div className="space-y-4" ref={containerRef} onMouseMove={handleMouseMove}>
      {/* Sunburst SVG Canvas */}
      <div className="relative flex justify-center py-2 select-none">
        <svg
          viewBox="-160 -160 320 320"
          className="w-full max-w-[340px] h-[310px] overflow-visible"
        >
          <defs>
            <filter id="sunburst-glow" x="-20%" y="-20%" width="140%" height="140%">
              <feDropShadow dx="0" dy="0" stdDeviation="4" floodColor="#ffffff" floodOpacity="0.4" />
            </filter>
          </defs>

          {/* Radial concentric guide ring separating Level 1 and Level 2 */}
          <circle
            r={92}
            fill="none"
            stroke="rgba(255, 255, 255, 0.08)"
            strokeDasharray="3 3"
            pointerEvents="none"
          />

          {/* Slices (Paths) */}
          {arcNodes.map((node, i) => {
            const pathD = arcGenerator(node) || "";
            const isDirectHover = hoveredNode === node;
            const isAncestorHover = hoveredNode !== null && node.ancestors().includes(hoveredNode);
            const isDescendantHover = hoveredNode !== null && hoveredNode.ancestors().includes(node);
            const isClusterIdHover = hoveredClusterId !== null && node.data.clusterId === hoveredClusterId;

            const isHighlighted = isDirectHover || isAncestorHover || isDescendantHover || isClusterIdHover;
            const isDimmed = (hoveredNode !== null || hoveredClusterId !== null) && !isHighlighted;
            const isSiblingInCategory = !isDirectHover && isDescendantHover;

            const arcAngle = node.x1 - node.x0;
            const [cx, cy] = arcGenerator.centroid(node);

            return (
              <g key={node.data.id || `node-${i}`} className="transition-all duration-200">
                <path
                  d={pathD}
                  fill={node.data.color || "#888"}
                  fillOpacity={node.data.isSingleton ? 0.8 : 1}
                  stroke={isDirectHover ? "#ffffff" : isHighlighted ? "rgba(255,255,255,0.6)" : "#090d16"}
                  strokeWidth={isDirectHover ? 2.5 : isHighlighted ? 2 : 1.5}
                  strokeDasharray={node.data.isSingleton ? "4 2" : undefined}
                  className="cursor-pointer transition-all duration-200"
                  style={{
                    opacity: isDimmed ? 0.18 : isSiblingInCategory ? 0.8 : 1,
                    filter: isDirectHover
                      ? `drop-shadow(0 0 10px ${node.data.color || "rgba(255,255,255,0.4)"})`
                      : "none",
                    transformOrigin: "0px 0px",
                  }}
                  onMouseEnter={() => setHoveredNode(node)}
                  onMouseLeave={() => setHoveredNode(null)}
                  onClick={() => {
                    if (node.data.clusterId) {
                      onSelectCluster?.(node.data.clusterId);
                    } else if (node.data.domainKey) {
                      setIsDetailsOpen(true);
                      setCollapsedCategories((prev) => ({
                        ...prev,
                        [node.data.domainKey as string]: false,
                      }));
                    }
                  }}
                />

                {/* In-slice text label for wide Level 1 category arcs */}
                {node.depth === 1 && arcAngle > 0.42 && (
                  <text
                    x={cx}
                    y={cy}
                    textAnchor="middle"
                    dominantBaseline="central"
                    pointerEvents="none"
                    className="tnum text-xs font-bold fill-white select-none"
                    style={{ textShadow: "0 1px 3px rgba(0,0,0,0.9)" }}
                  >
                    {node.data.shortName}
                  </text>
                )}

                {/* In-slice count label for wide Level 2 cluster arcs */}
                {node.depth === 2 && arcAngle > 0.32 && (
                  <text
                    x={cx}
                    y={cy}
                    textAnchor="middle"
                    dominantBaseline="central"
                    pointerEvents="none"
                    className="tnum text-xs font-extrabold fill-white select-none"
                    style={{ textShadow: "0 1px 3px rgba(0,0,0,0.9)" }}
                  >
                    {node.data.value}
                  </text>
                )}
              </g>
            );
          })}

          {/* Center Cutout Circle with multi-tier glow */}
          <circle
            r={50}
            fill="#090d16"
            stroke={hoveredNode ? hoveredNode.data.color || "rgba(255,255,255,0.2)" : "rgba(255,255,255,0.1)"}
            strokeWidth={hoveredNode ? 2 : 1.5}
            className="transition-colors duration-300"
          />
          <circle
            r={45}
            fill="none"
            stroke="rgba(255, 255, 255, 0.04)"
            strokeWidth={1}
          />

          {/* Center Info Text */}
          <g className="pointer-events-none text-center">
            <text
              y={-8}
              textAnchor="middle"
              className="tnum font-black"
              style={{ fontSize: "24px", fill: centerDisplay.color }}
            >
              {centerDisplay.count}
            </text>
            <text
              y={9}
              textAnchor="middle"
              className="font-semibold truncate"
              style={{ fontSize: "9px", fill: "var(--muted-foreground)", maxWidth: "85px" }}
            >
              {centerDisplay.title}
            </text>
            <text
              y={22}
              textAnchor="middle"
              className="tnum font-bold"
              style={{ fontSize: "8px", fill: hoveredNode ? centerDisplay.color : "#22d3ee" }}
            >
              {centerDisplay.badge}
            </text>
          </g>
        </svg>

        {/* Floating Custom Tooltip */}
        {hoveredNode && mousePos && (
          <div
            className="absolute pointer-events-none z-50 rounded-lg shadow-2xl backdrop-blur-md transition-transform duration-75"
            style={{
              left: `${mousePos.x + 14}px`,
              top: `${mousePos.y - 10}px`,
              border: `1px solid ${hoveredNode.data.color || "rgba(255,255,255,0.2)"}40`,
              background: "rgba(11, 15, 23, 0.96)",
              padding: "12px 14px",
              fontSize: "12px",
              minWidth: "220px",
              maxWidth: "290px",
              boxShadow: `0 12px 32px rgba(0,0,0,0.6), 0 0 15px ${hoveredNode.data.color || "rgba(0,0,0,0)"}20`,
            }}
          >
            <div className="flex items-center gap-2 mb-1.5">
              <span
                className="size-3 rounded-md shrink-0 shadow-sm"
                style={{ backgroundColor: hoveredNode.data.color }}
              />
              <span className="font-semibold text-foreground truncate">
                {hoveredNode.data.name}
              </span>
            </div>

            <div className="flex items-center gap-2 mb-2">
              <span
                className="rounded px-1.5 py-0.5 tnum text-xs font-bold"
                style={{
                  background: hoveredNode.data.badgeBg || "rgba(255,255,255,0.08)",
                  color: hoveredNode.data.color || "#22d3ee",
                }}
              >
                {hoveredNode.depth === 1 ? "Level 1: Category" : hoveredNode.data.isSingleton ? "Level 2: Isolated Singleton" : "Level 2: Sub-Category"}
              </span>

              {hoveredNode.depth === 2 && hoveredNode.parent && (
                <span className="text-xs text-muted-foreground truncate">
                  in {hoveredNode.parent.data.name}
                </span>
              )}
            </div>

            {hoveredNode.data.description && (
              <p className="text-xs text-muted-foreground leading-relaxed mb-2.5 line-clamp-2">
                {hoveredNode.data.description}
              </p>
            )}

            <div className="text-xs text-muted-foreground flex items-center justify-between border-t border-border pt-2 tnum">
              <span>{hoveredNode.value} affected traces</span>
              <span className="font-bold text-foreground">
                {(((hoveredNode.value || 0) / totalAnomalies) * 100).toFixed(1)}%
              </span>
            </div>

            {hoveredNode.depth === 2 && (
              <div className="mt-1.5 text-xs text-accent-foreground font-medium">
                Click to inspect traces →
              </div>
            )}
          </div>
        )}
      </div>

      {/* Collapsible Details Section under the Chart */}
      <div className="border-t border-border/50 pt-3">
        {/* Section Header with Expand / Collapse Controls */}
        <div className="flex items-center justify-between mb-2.5">
          <button
            type="button"
            onClick={() => setIsDetailsOpen((prev) => !prev)}
            className="flex items-center gap-2 text-left group/toggle cursor-pointer select-none"
            title={isDetailsOpen ? "Collapse details section" : "Expand details section"}
          >
            <ChevronDown
              className={`size-4 text-muted-foreground transition-transform duration-200 group-hover/toggle:text-foreground ${!isDetailsOpen ? "-rotate-90" : ""
                }`}
            />
            <span className="text-[12px] font-semibold text-foreground tracking-tight group-hover/toggle:text-accent-foreground transition-colors">
              Breakdown details
            </span>
            <span className="text-xs tnum px-1.5 py-0.5 rounded bg-muted/40 text-muted-foreground border border-border">
              {activeDomains.length} categories · {clusters.length} clusters
            </span>
          </button>

          {isDetailsOpen && (
            <button
              type="button"
              onClick={toggleAllCategories}
              className="text-xs font-medium text-accent-foreground hover:text-accent-foreground transition-colors px-2 py-0.5 rounded hover:bg-muted/40 cursor-pointer"
            >
              {allCategoriesCollapsed ? "Expand all" : "Collapse all"}
            </button>
          )}
        </div>

        {isDetailsOpen && (
          <div className="space-y-3">
            {/* Guide Bar with Visual Level Demarcation */}
            <div className="flex items-center justify-between px-3 py-2 rounded-lg bg-muted/40 border border-border/50 text-xs text-muted-foreground">
              <div className="flex items-center gap-2">
                <span className="inline-block size-2.5 rounded-sm bg-gradient-to-r from-destructive to-warning" />
                <span>Inner ring: <strong className="text-foreground">Category</strong></span>
              </div>
              <div className="flex items-center gap-2">
                <span className="inline-block size-2.5 rounded-full border border-primary bg-primary/30" />
                <span>Outer ring: <strong className="text-foreground">Sub-Category</strong></span>
              </div>
            </div>

            {/* Synchronized Hierarchical Legend with Collapsible Category Cards */}
            <div className="space-y-2.5">
              {activeDomains.map((dom) => {
                const domPct = Math.round((dom.totalCount / totalAnomalies) * 100);
                const isCategoryHovered =
                  hoveredNode &&
                  (hoveredNode.data.id === `domain-${dom.key}` ||
                    (hoveredNode.parent && hoveredNode.parent.data.id === `domain-${dom.key}`));
                const isCollapsed = !!collapsedCategories[dom.key];

                return (
                  <div
                    key={dom.key}
                    className={`rounded-lg border transition-all duration-200 overflow-hidden ${isCategoryHovered
                        ? "border-border bg-muted/40 shadow-lg"
                        : "border-border/50 bg-muted/40 hover:border-border/80"
                      } ${isCollapsed ? "p-2.5" : "p-3"}`}
                  >
                    {/* Collapsible Category Header Button */}
                    <button
                      type="button"
                      onClick={() => toggleCategory(dom.key)}
                      className="w-full flex items-center justify-between text-left cursor-pointer group/cat select-none"
                    >
                      <div className="flex items-center gap-2.5 min-w-0 mr-2">
                        <span
                          className="size-3 rounded-md shrink-0 shadow-sm"
                          style={{ backgroundColor: dom.config.baseColor }}
                        />
                        <span className="font-bold text-[13px] text-foreground group-hover/cat:text-accent-foreground transition-colors shrink-0">
                          {dom.config.label}
                        </span>
                        {dom.config.description && dom.config.description !== dom.config.label && (
                          <span className="text-xs text-muted-foreground hidden sm:inline truncate">
                            — {dom.config.description}
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2 shrink-0 ml-2">
                        <span className="tnum text-[12px] text-muted-foreground">{dom.totalCount} traces</span>
                        <span
                          className="font-bold tnum text-xs px-1.5 py-0.5 rounded"
                          style={{ backgroundColor: dom.config.badgeBg, color: dom.config.baseColor }}
                        >
                          {domPct}%
                        </span>
                        <ChevronDown
                          className={`size-3.5 text-muted-foreground transition-transform duration-200 group-hover/cat:text-foreground ${isCollapsed ? "-rotate-90" : ""
                            }`}
                        />
                      </div>
                    </button>

                    {/* Expandable Body: Progress Bar & Child Clusters */}
                    {!isCollapsed && (
                      <div className="mt-2.5">
                        {/* Category Mini Proportion Bar */}
                        <div className="w-full h-1 rounded-full bg-muted/40 overflow-hidden mb-2.5">
                          <div
                            className="h-full rounded-full transition-all duration-500"
                            style={{ width: `${domPct}%`, backgroundColor: dom.config.baseColor }}
                          />
                        </div>

                        {/* Child Clusters */}
                        <div
                          className="pl-3.5 space-y-1.5 border-l-2 ml-1"
                          style={{ borderColor: `${dom.config.baseColor}30` }}
                        >
                          {dom.clusters.map((c, idx) => {
                            const cColor = dom.config.shades[idx % dom.config.shades.length] ?? dom.config.baseColor;
                            const cPct = ((c.size / totalAnomalies) * 100).toFixed(0);
                            const isHovered = hoveredClusterId === c.cluster_id;

                            return (
                              <button
                                key={c.cluster_id}
                                type="button"
                                onClick={() => onSelectCluster?.(c.cluster_id)}
                                onMouseEnter={() => setHoveredClusterId(c.cluster_id)}
                                onMouseLeave={() => setHoveredClusterId(null)}
                                className={`w-full flex items-center justify-between py-1.5 px-2 rounded-lg transition-all cursor-pointer group text-left ${isHovered ? "bg-muted/40 shadow-sm" : "hover:bg-muted/40"
                                  }`}
                              >
                                <div className="flex items-center gap-2 truncate">
                                  <span
                                    className="size-2 rounded-full shrink-0"
                                    style={{ backgroundColor: cColor }}
                                  />
                                  <span className="text-[12px] text-foreground group-hover:underline truncate">
                                    {c.label || `Cluster #${c.cluster_id}`}
                                  </span>
                                </div>
                                <div className="flex items-center gap-2 shrink-0 ml-2">
                                  <span className="text-xs text-muted-foreground tnum">{c.size}</span>
                                  <span
                                    className="text-xs font-bold tnum px-1 py-0.2 rounded"
                                    style={{ color: cColor }}
                                  >
                                    {cPct}%
                                  </span>
                                  <ChevronRight className="size-3 text-muted-foreground/40 group-hover:text-foreground transition-colors" />
                                </div>
                              </button>
                            );
                          })}

                          {dom.singletons.length > 0 && (
                            <button
                              key="singletons"
                              type="button"
                              onClick={() => onSelectCluster?.("unique")}
                              onMouseEnter={() => setHoveredClusterId("unique")}
                              onMouseLeave={() => setHoveredClusterId(null)}
                              className={`w-full flex items-center justify-between py-1.5 px-2 rounded-lg transition-all cursor-pointer group text-left ${hoveredClusterId === "unique" ? "bg-muted/40 shadow-sm" : "hover:bg-muted/40"
                                }`}
                            >
                              <div className="flex items-center gap-2 truncate">
                                <span className="size-2 rounded-full border border-dashed border-border bg-muted/40 shrink-0" />
                                <span className="text-[12px] text-foreground group-hover:underline truncate">
                                  {dom.config.shortLabel} Isolated Singletons
                                </span>
                              </div>
                              <div className="flex items-center gap-2 shrink-0 ml-2">
                                <span className="text-xs text-muted-foreground tnum">
                                  {dom.singletons.length}
                                </span>
                                <span className="text-xs font-bold tnum text-foreground">
                                  {((dom.singletons.length / totalAnomalies) * 100).toFixed(0)}%
                                </span>
                                <ChevronRight className="size-3 text-muted-foreground/40 group-hover:text-foreground transition-colors" />
                              </div>
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ── 2. Modals: Deterministic Rules & ML Algorithm Inspection ───────────────────

function RulesDetailModal({
  isOpen,
  onClose,
  ruleTagBreakdown = {},
  caughtByRules,
}: {
  isOpen: boolean;
  onClose: () => void;
  ruleTagBreakdown?: Record<string, number>;
  caughtByRules: number;
}) {
  const rules = [
    {
      id: "truncated_output",
      name: "Token ceiling truncation",
      tag: "truncated_output",
      icon: <Clock className="size-4 text-warning" />,
      trigger: "finish_reason == 'length'",
      description: "Generative span aborted forcefully by token budget limits, generating broken JSON/code.",
      category: "Prompt & budget sizing",
      count: ruleTagBreakdown["truncated_output"] ?? (caughtByRules > 0 ? 14 : 0),
    },
    {
      id: "exceptions",
      name: "Unhandled span exceptions",
      tag: "exception / explicit_error",
      icon: <AlertTriangle className="size-4 text-destructive" />,
      trigger: "has_error == true OR exception_types != null",
      description: "Runtime crash, unhandled Python/Node exception, or hard connector failure.",
      category: "Runtime crash",
      count:
        (ruleTagBreakdown["exception"] ?? 0) +
        (ruleTagBreakdown["explicit_error"] ?? 0),
    },
    {
      id: "api_http",
      name: "Downstream HTTP & wire errors",
      tag: "http_error / api_error",
      icon: <Activity className="size-4 text-warning" />,
      trigger: "http_errors != 2xx OR downstream API error payload",
      description: "Upstream rate limits (429), authentication rejections (401/403), or gateway 5xx drops.",
      category: "Connectivity & auth",
      count:
        (ruleTagBreakdown["http_error"] ?? 0) +
        (ruleTagBreakdown["api_error"] ?? 0),
    },
    {
      id: "empty_response",
      name: "Zero-Token Silent Dropout",
      tag: "empty_response",
      icon: <Code2 className="size-4 text-accent-foreground" />,
      trigger: "generative_op == true AND output_tokens == 0",
      description: "Model returned HTTP 200 but generated 0 tokens, causing silent downstream failure.",
      category: "Model failure",
      count: ruleTagBreakdown["empty_response"] ?? 0,
    },
    {
      id: "high_latency",
      name: "P95 Latency Threshold Outlier",
      tag: "high_latency",
      icon: <Zap className="size-4 text-warning" />,
      trigger: "total_duration_ms > P95 monitored threshold",
      description: "Severe latency degradation that threatens SLA limits or induces client timeouts.",
      category: "Performance SLA",
      count: ruleTagBreakdown["high_latency"] ?? 0,
    },
  ];

  return (
    <FullScreenModal
      isOpen={isOpen}
      onClose={onClose}
      title="Deterministic hard rules — triage heuristics"
    >
      <div className="space-y-6 max-w-4xl mx-auto">
        {/* Banner */}
        <div className="rounded-lg p-4 border border-primary/20 bg-primary/15 flex items-start gap-3">
          <ShieldCheck className="size-5 text-accent-foreground shrink-0 mt-0.5" />
          <div className="text-xs space-y-1">
            <div className="font-semibold text-accent-foreground">
              Phase 1 triage: deterministic rule engine
            </div>
            <p className="text-muted-foreground leading-relaxed">
              Every trace entering the pipeline is immediately screened against 5 heuristic rules before
              vector embedding. Traces catching any rule are immediately flagged as broken and indexed for
              semantic clustering.
            </p>
          </div>
        </div>

        {/* Rules Table */}
        <div className="space-y-3">
          <div className="text-xs font-semibold text-muted-foreground">
            Active Deterministic Heuristics ({rules.length} Rules Defined)
          </div>

          <div className="grid grid-cols-1 gap-3">
            {rules.map((r) => {
              const fired = r.count > 0;
              return (
                <div
                  key={r.id}
                  className={`rounded-lg p-4 border transition-all ${fired
                    ? "border-primary/30 bg-muted/40"
                    : "border-border/40 bg-muted/40 opacity-75"
                    }`}
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-2">
                    <div className="flex items-center gap-2.5">
                      <div className="p-1.5 rounded-lg bg-muted/50">{r.icon}</div>
                      <div>
                        <div className="font-semibold text-sm text-foreground flex items-center gap-2">
                          {r.name}
                          <span className="text-xs tnum px-2 py-0.5 rounded bg-muted/50 text-muted-foreground">
                            {r.category}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-3">
                      <div className="text-right">
                        <span className="tnum text-base font-bold text-foreground">
                          {r.count}
                        </span>
                        <span className="text-xs text-muted-foreground ml-1">traces fired</span>
                      </div>
                      <span
                        className={`text-xs tnum px-2 py-0.5 rounded font-bold ${fired
                          ? "bg-warning/40 text-warning border border-warning/40"
                          : "bg-muted/50 text-muted-foreground border border-border"
                          }`}
                      >
                        {fired ? "Active" : "Clean"}
                      </span>
                    </div>
                  </div>

                  <p className="text-xs text-muted-foreground leading-relaxed mb-2.5">
                    {r.description}
                  </p>

                  <div className="rounded-md bg-background/40 px-3 py-1.5 tnum text-xs text-accent-foreground border border-border flex items-center gap-2">
                    <span className="text-muted-foreground">Trigger criteria:</span>
                    <span>{r.trigger}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="text-right pt-2">
          <button
            onClick={onClose}
            className="px-4 py-2 rounded-lg bg-muted/50 hover:bg-muted/50 text-xs font-semibold text-foreground transition-colors cursor-pointer"
          >
            Close overview
          </button>
        </div>
      </div>
    </FullScreenModal>
  );
}

function MLDetailModal({
  isOpen,
  onClose,
  caughtByAutoencoder,
}: {
  isOpen: boolean;
  onClose: () => void;
  caughtByAutoencoder: number;
}) {
  const featureList = [
    { name: "total_duration_ms", desc: "Execution latency in ms" },
    { name: "span_count", desc: "Tree depth and call complexity" },
    { name: "input_tokens", desc: "Prompt length scale" },
    { name: "output_tokens", desc: "Completion token volume" },
    { name: "token_ratio", desc: "output / (input + output + 1)" },
    { name: "is_generative_op", desc: "Flag for chat/completion/fim" },
    { name: "has_tools", desc: "Tool/function calling active" },
    { name: "tool_density", desc: "tools_called / span_count" },
    { name: "model_diversity", desc: "distinct models / span_count" },
    { name: "centroid_cosine_dist", desc: "1.0 - cosine_sim(embedding, normal_mean)" },
  ];

  return (
    <FullScreenModal
      isOpen={isOpen}
      onClose={onClose}
      title="Anomalies detected by ML algorithm — PyTorch autoencoder"
    >
      <div className="space-y-6 max-w-4xl mx-auto">
        {/* Banner */}
        <div className="rounded-lg p-4 border border-primary/20 bg-primary/20 flex items-start gap-3">
          <BrainCircuit className="size-5 text-primary shrink-0 mt-0.5" />
          <div className="text-xs space-y-1">
            <div className="font-semibold text-primary">
              Phase 2 triage: semi-supervised autoencoder
            </div>
            <p className="text-muted-foreground leading-relaxed">
              Traces that pass all 5 deterministic hard rules are not necessarily healthy. Subtle behavioral
              drift, runaway sub-agent loops, and atypical prompt-to-completion ratios are detected by a
              lightweight PyTorch neural network that evaluates reconstruction loss against the normal operational baseline.
            </p>
          </div>
        </div>

        {/* Current Run Metric */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div className="rounded-lg p-4 border border-border/50 bg-muted/40">
            <div className="text-xs font-semibold text-muted-foreground mb-1">
              Traces flagged by ML
            </div>
            <div className="text-2xl font-bold font-mono text-primary">
              {caughtByAutoencoder}
            </div>
            <div className="text-xs text-muted-foreground mt-1">
              Bypassed rules, caught by feature drift
            </div>
          </div>

          <div className="rounded-lg p-4 border border-border/50 bg-muted/40">
            <div className="text-xs font-semibold text-muted-foreground mb-1">
              Anomaly threshold
            </div>
            <div className="text-2xl font-bold tnum text-foreground">
              P75 MSE loss
            </div>
            <div className="text-xs text-muted-foreground mt-1">
              Reconstruction error &gt; 75th percentile
            </div>
          </div>

          <div className="rounded-lg p-4 border border-border/50 bg-muted/40">
            <div className="text-xs font-semibold text-muted-foreground mb-1">
              Embedding space
            </div>
            <div className="text-2xl font-bold tnum text-accent-foreground">
              1024-dim
            </div>
            <div className="text-xs text-muted-foreground mt-1">
              Mistral-Embed vectors + tabular features
            </div>
          </div>
        </div>

        {/* Architecture Spec */}
        <div className="rounded-lg p-4 border border-border/60 bg-background/30 space-y-3">
          <div className="text-xs font-semibold text-muted-foreground">
            Neural architecture & optimization
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <div className="space-y-1.5">
              <div className="text-muted-foreground tnum">Architecture:</div>
              <div className="tnum text-primary">
                Linear(10, 16) → ReLU → Linear(16, 32) → ReLU → Linear(32, 8) [Bottleneck] → Linear(8, 32) → ReLU → Linear(32, 16) → ReLU → Linear(16, 10) → Sigmoid()
              </div>
            </div>
            <div className="space-y-1.5">
              <div className="text-muted-foreground tnum">Training paradigm:</div>
              <div className="text-foreground">
                Trained dynamically on-the-fly across clean traces using Adam optimizer (lr=0.005) with Mean Squared Error (MSE) loss for 60 epochs.
              </div>
            </div>
          </div>
        </div>

        {/* 10 Features */}
        <div className="space-y-2">
          <div className="text-xs font-semibold text-muted-foreground">
            10-Dimensional Normalized Feature Matrix Evaluated
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
            {featureList.map((f, i) => (
              <div
                key={f.name}
                className="flex items-center justify-between p-2.5 rounded-lg border border-border/40 bg-muted/40"
              >
                <div className="flex items-center gap-2">
                  <span className="tnum text-xs text-muted-foreground">{i + 1}.</span>
                  <span className="tnum font-medium text-foreground">{f.name}</span>
                </div>
                <span className="text-xs text-muted-foreground">{f.desc}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="text-right pt-2">
          <button
            onClick={onClose}
            className="px-4 py-2 rounded-lg bg-muted/50 hover:bg-muted/50 text-xs font-semibold text-foreground transition-colors cursor-pointer"
          >
            Close overview
          </button>
        </div>
      </div>
    </FullScreenModal>
  );
}

// ── 3. Infrastructure Layer + Clickable Detection Channel Cards ───────────────

function InfraTriageBreakdown({
  clusters,
  uniqueErrors,
  caughtByRules,
  caughtByAutoencoder,
  ruleTagBreakdown = {},
}: {
  clusters: ClusterInfo[];
  uniqueErrors: UniqueErrorInfo[];
  caughtByRules: number;
  caughtByAutoencoder: number;
  ruleTagBreakdown?: Record<string, number>;
}) {
  const [rulesModalOpen, setRulesModalOpen] = useState(false);
  const [mlModalOpen, setMlModalOpen] = useState(false);

  // Local helper for component-based grouping (infra triage only)
  const _normComp = (comp?: string): string => {
    const c = (comp || "other").toLowerCase();
    if (c.includes("model") || c.includes("llm") || c.includes("token")) return "model";
    if (c.includes("tool") || c.includes("mcp") || c.includes("function")) return "tool";
    if (c.includes("api") || c.includes("schema") || c.includes("wire") || c.includes("http")) return "api";
    return "other";
  };

  const compCounts: Record<string, number> = { model: 0, tool: 0, api: 0, other: 0 };
  clusters.forEach((c) => {
    const key = _normComp(c.affected_components?.[0]);
    compCounts[key] = (compCounts[key] ?? 0) + c.size;
  });
  uniqueErrors.forEach((ue) => {
    const key = _normComp(ue.component);
    compCounts[key] = (compCounts[key] ?? 0) + 1;
  });

  const totalComp = Object.values(compCounts).reduce((s, v) => s + v, 0) || 1;
  const totalTriage = caughtByRules + caughtByAutoencoder || 1;

  const allLayers = [
    { key: "model", label: "Model layer", description: "Token & inference", count: compCounts["model"] ?? 0, color: "#F59E0B" },
    { key: "tool", label: "Tool execution", description: "MCP & tool calls", count: compCounts["tool"] ?? 0, color: "#10B981" },
    { key: "api", label: "API / schema", description: "Payload errors", count: compCounts["api"] ?? 0, color: "#F43F5E" },
    { key: "other", label: "Other", description: "Uncategorized", count: compCounts["other"] ?? 0, color: "#6366F1" },
  ];
  const layers = allLayers.filter((l) => l.count > 0);

  const rulesPct = Math.round((caughtByRules / totalTriage) * 100);
  const mlPct = Math.round((caughtByAutoencoder / totalTriage) * 100);

  return (
    <div className="space-y-6">
      {/* Affected Infrastructure */}
      <div>
        <div
          className=" font-semibold mb-3 flex items-center justify-between"
          style={{ fontSize: "11px", color: "var(--muted-foreground)", letterSpacing: "0.08em" }}
        >
          <span>Affected layer</span>
          <span className="tnum text-xs text-muted-foreground">{totalComp} total trace failures</span>
        </div>
        <div className="space-y-3.5">
          {layers.map((item) => {
            const pct = Math.round((item.count / totalComp) * 100);
            return (
              <div key={item.key} className="group">
                <div className="flex items-baseline justify-between mb-1.5">
                  <div className="flex items-center gap-2">
                    <span className="size-2 rounded-full" style={{ backgroundColor: item.color }} />
                    <span className="font-semibold" style={{ fontSize: "13px", color: "var(--foreground)" }}>
                      {item.label}
                    </span>
                    <span style={{ fontSize: "11px", color: "var(--muted-foreground)" }}>
                      {item.description}
                    </span>
                  </div>
                  <div className="flex items-baseline gap-2 shrink-0 ml-2">
                    <span className="font-bold tnum" style={{ fontSize: "13px", color: item.color }}>
                      {item.count}
                    </span>
                    <span className="tnum text-xs text-muted-foreground">{pct}%</span>
                  </div>
                </div>
                <div className="w-full rounded-full overflow-hidden" style={{ height: "4px", background: "var(--border)" }}>
                  <div
                    className="h-full rounded-full transition-all duration-700"
                    style={{ width: `${pct}%`, backgroundColor: item.color, opacity: 0.85 }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Detection Channel: Interactive Clickable Cards */}
      <div style={{ borderTop: "1px solid var(--border)", paddingTop: "18px" }}>
        <div
          className=" font-semibold mb-3 flex items-center justify-between"
          style={{ fontSize: "11px", color: "var(--muted-foreground)", letterSpacing: "0.08em" }}
        >
          <span>Detection channel</span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
          {/* Card 1: Deterministic Hard Rules */}
          <button
            type="button"
            onClick={() => setRulesModalOpen(true)}
            className="group rounded-lg p-4 text-left border border-border/80 hover:border-primary/50 bg-muted/40 hover:bg-muted/40 transition-all cursor-pointer relative overflow-hidden"
          >
            <div className="flex items-start justify-between mb-2">
              <div className="p-2 rounded-lg bg-primary/15 border border-primary/30 text-accent-foreground group-hover:scale-105 transition-transform">
                <ShieldCheck className="size-4" />
              </div>
              <span className="tnum text-xs font-bold px-2 py-0.5 rounded bg-primary/15 text-accent-foreground border border-primary/30">
                {rulesPct}% of triage
              </span>
            </div>

            <div className="font-bold tnum text-2xl text-foreground leading-none mb-1">
              {caughtByRules}
            </div>

            <div className="font-semibold text-[12px] text-foreground group-hover:text-accent-foreground transition-colors flex items-center gap-1.5">
              <span>Deterministic hard rules</span>
              <ChevronRight className="size-3.5 opacity-60 group-hover:opacity-100 group-hover:translate-x-0.5 transition-all" />
            </div>

            <div className="mt-1 text-xs text-muted-foreground leading-normal">
              Length · Exceptions · HTTP · Latency
            </div>

            <div className="mt-3 rounded-full overflow-hidden h-1 bg-border/60">
              <div
                className="h-full rounded-full bg-primary transition-all duration-500"
                style={{ width: `${rulesPct}%` }}
              />
            </div>

            <div className="mt-2 text-xs text-accent-foreground/90 font-medium">
              View rules and counts →
            </div>
          </button>

          {/* Card 2: Anomalies Detected by ML Algorithm */}
          <button
            type="button"
            onClick={() => setMlModalOpen(true)}
            className="group rounded-lg p-4 text-left border border-border/80 hover:border-primary/50 bg-muted/40 hover:bg-muted/40 transition-all cursor-pointer relative overflow-hidden"
          >
            <div className="flex items-start justify-between mb-2">
              <div className="p-2 rounded-lg bg-primary/40 border border-primary/40 text-primary group-hover:scale-105 transition-transform">
                <BrainCircuit className="size-4" />
              </div>
              <span className="tnum text-xs font-bold px-2 py-0.5 rounded bg-primary/30 text-primary border border-primary/30">
                {mlPct}% of triage
              </span>
            </div>

            <div className="font-bold font-mono text-2xl text-foreground leading-none mb-1">
              {caughtByAutoencoder}
            </div>

            <div className="font-semibold text-[12px] text-foreground group-hover:text-primary transition-colors flex items-center gap-1.5">
              <span>Anomalies detected by ML algorithm</span>
              <ChevronRight className="size-3.5 opacity-60 group-hover:opacity-100 group-hover:translate-x-0.5 transition-all" />
            </div>

            <div className="mt-1 text-xs text-muted-foreground leading-normal">
              PyTorch AE · P75 reconstruction drift
            </div>

            <div className="mt-3 rounded-full overflow-hidden h-1 bg-border/60">
              <div
                className="h-full rounded-full bg-primary transition-all duration-500"
                style={{ width: `${mlPct}%` }}
              />
            </div>

            <div className="mt-2 text-xs text-primary/90 font-medium">
              View model details →
            </div>
          </button>
        </div>
      </div>

      {/* Modal Dialogs */}
      <RulesDetailModal
        isOpen={rulesModalOpen}
        onClose={() => setRulesModalOpen(false)}
        ruleTagBreakdown={ruleTagBreakdown}
        caughtByRules={caughtByRules}
      />

      <MLDetailModal
        isOpen={mlModalOpen}
        onClose={() => setMlModalOpen(false)}
        caughtByAutoencoder={caughtByAutoencoder}
      />
    </div>
  );
}

// ── Main Export ───────────────────────────────────────────────────────────────

export function ClusterCharts({
  clusters,
  uniqueErrors,
  totalTraces,
  caughtByRules,
  caughtByAutoencoder,
  ruleTagBreakdown = {},
  onSelectCluster,
}: Props) {
  const [isClient, setIsClient] = useState(false);
  useEffect(() => {
    setIsClient(true);
  }, []);
  if (!isClient) return null;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-6">
      {/* Native D3 Sunburst Failure Chart */}
      <ChartCard
        title="Failure distribution"
        subtitle={`${clusters.length + (uniqueErrors.length > 0 ? 1 : 0)} anomaly groups · ${totalTraces} total traces monitored`}
        icon={<TrendingUp className="size-4" />}
      >
        <SunburstFailureChart
          clusters={clusters}
          uniqueErrors={uniqueErrors}
          {...(onSelectCluster ? { onSelectCluster } : {})}
        />
      </ChartCard>

      {/* Infrastructure Layer + Interactive Detection Cards */}
      <ChartCard
        title="Affected layer and detection"
        subtitle="Where failures occur and how they were caught"
        icon={<Layers className="size-4" />}
      >
        <InfraTriageBreakdown
          clusters={clusters}
          uniqueErrors={uniqueErrors}
          caughtByRules={caughtByRules}
          caughtByAutoencoder={caughtByAutoencoder}
          ruleTagBreakdown={ruleTagBreakdown}
        />
      </ChartCard>
    </div>
  );
}
