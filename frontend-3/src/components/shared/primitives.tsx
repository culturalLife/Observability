import { ChevronRight, Check, Copy, Loader2, X, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/* ---------- shared control + chart styles ---------- */
export const inputCls =
  "h-8 rounded-md border bg-card px-2.5 text-[13px] outline-none placeholder:text-subtle focus:ring-2 focus:ring-ring/40";
export const btnPrimary =
  "inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-[13px] font-medium text-primary-foreground hover:bg-primary/90 disabled:pointer-events-none disabled:opacity-50";
export const btnGhost =
  "inline-flex h-8 items-center gap-1.5 rounded-md border bg-card px-3 text-[13px] hover:bg-muted disabled:pointer-events-none disabled:opacity-50";

/** Spread onto a recharts <Tooltip>. */
export const tooltipProps = {
  contentStyle: {
    background: "var(--popover)",
    border: "1px solid var(--border)",
    borderRadius: 6,
    fontSize: 12,
    color: "var(--foreground)",
  },
  labelStyle: { color: "var(--muted-foreground)" },
  itemStyle: { color: "var(--foreground)" },
  cursor: { fill: "var(--muted)", opacity: 0.4 },
};
/** Spread onto a recharts <XAxis> / <YAxis>. */
export const axisProps = { stroke: "var(--subtle)", fontSize: 11, tickLine: false, axisLine: false } as const;

export type Pop = "cyan" | "violet" | "lime" | "amber" | "pink" | "slate" | "primary";

export const popVar: Record<Pop, string> = {
  cyan: "var(--pop-cyan)",
  violet: "var(--pop-violet)",
  lime: "var(--pop-lime)",
  amber: "var(--pop-amber)",
  pink: "var(--pop-pink)",
  slate: "var(--pop-slate)",
  primary: "var(--primary)",
};

/* ---------- LiveDot ---------- */
export function LiveDot({ color = "lime", size = 6 }: { color?: Pop; size?: number }) {
  return (
    <span
      className="inline-block shrink-0 animate-pulse rounded-full"
      style={{ width: size, height: size, background: popVar[color] }}
    />
  );
}

/* ---------- StatusPill ---------- */
// One status vocabulary across the app: Success / Failed / Running.
const statusMap: Record<string, { c: Pop; label?: string; live?: boolean }> = {
  success: { c: "lime", label: "Success" },
  ok: { c: "lime", label: "Success" },
  completed: { c: "lime", label: "Success" },
  passed: { c: "lime" },
  alive: { c: "lime", live: true },
  warning: { c: "amber" },
  degraded: { c: "amber" },
  scheduled: { c: "slate" },
  error: { c: "pink", label: "Failed" },
  failed: { c: "pink", label: "Failed" },
  stalled: { c: "pink", live: true },
  running: { c: "cyan", live: true },
  live: { c: "cyan", live: true },
  RUNNING: { c: "cyan", live: true },
  COMPLETED: { c: "lime", label: "Success" },
  FAILED: { c: "pink", label: "Failed" },
  CANCELED: { c: "slate" },
  TERMINATED: { c: "amber" },
  TIMED_OUT: { c: "amber" },
  RETRYING_AFTER_ERROR: { c: "amber", live: true },
  CONTINUED_AS_NEW: { c: "violet" },
};

export function StatusPill({
  status,
  label,
  className,
}: {
  status: string;
  /** Overrides the text when the pill is used for something other than a run status. */
  label?: string;
  className?: string;
  mono?: boolean;
}) {
  const cfg = statusMap[status] ?? { c: "slate" as Pop };
  const color = popVar[cfg.c];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] leading-none font-medium whitespace-nowrap",
        className,
      )}
      style={{ color, background: `color-mix(in oklab, ${color} 15%, transparent)` }}
    >
      {cfg.live && <span className="size-1.5 animate-pulse rounded-full bg-current" />}
      {label ?? cfg.label ?? sentenceCase(status.replace(/_/g, " "))}
    </span>
  );
}

/** "TIMED OUT" / "timed out" -> "Timed out". */
export function sentenceCase(text: string) {
  const lower = text.toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

/* ---------- StatusDot ---------- */
const dotMap: Record<string, [string, string]> = {
  ok: ["bg-success", "Success"],
  success: ["bg-success", "Success"],
  completed: ["bg-success", "Success"],
  warning: ["bg-warning", "Degraded"],
  error: ["bg-destructive", "Failed"],
  failed: ["bg-destructive", "Failed"],
  running: ["bg-info", "Running"],
};

/** Compact dot + label status, for table cells. */
export function StatusDot({ status }: { status: string }) {
  const [dot, label] = dotMap[status] ?? ["bg-subtle", status];
  return (
    <span className="inline-flex items-center gap-1.5 text-xs whitespace-nowrap">
      <span className={cn("size-1.5 rounded-full", dot)} />
      {label}
    </span>
  );
}

/* ---------- Segmented ---------- */
/** Small single-choice toggle, for switching a view or a filter. */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: string }[];
}) {
  return (
    <div className="inline-flex rounded-md border bg-card p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "rounded px-2.5 py-1 text-xs",
            value === o.value
              ? "bg-muted font-medium text-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/* ---------- CountUp ---------- */
/** Formatted number. (Name kept from the animated original; it now renders statically.) */
export function CountUp({
  value,
  decimals = 0,
  suffix = "",
  prefix = "",
  compact = false,
}: {
  value: number;
  decimals?: number;
  suffix?: string;
  prefix?: string;
  compact?: boolean | undefined;
}) {
  const text = compact
    ? Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(value)
    : value.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  return (
    <span className="tnum">
      {prefix}
      {text}
      {suffix}
    </span>
  );
}

/* ---------- Sparkline ---------- */
export function Sparkline({
  data,
  seriesColor = "violet",
  height = 32,
  fill = false,
  strokeWidth = 1.5,
}: {
  data: number[];
  seriesColor?: Pop;
  height?: number;
  fill?: boolean;
  strokeWidth?: number;
}) {
  const color = popVar[seriesColor];
  const { d, area } = useMemo(() => {
    if (data.length < 2) return { d: "", area: "" };
    const max = Math.max(...data);
    const min = Math.min(...data);
    const span = max - min || 1;
    const pts = data.map((v, i) => {
      const x = (i / (data.length - 1)) * 100;
      const y = 100 - ((v - min) / span) * 92 - 4;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    });
    return { d: `M${pts.join("L")}`, area: `M0,100L${pts.join("L")}L100,100Z` };
  }, [data]);

  if (!d) return <div style={{ height }} />;
  return (
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" style={{ height }} className="w-full overflow-visible">
      {fill && <path d={area} fill={`color-mix(in oklab, ${color} 16%, transparent)`} />}
      <path
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={strokeWidth}
        vectorEffect="non-scaling-stroke"
        strokeLinecap="round"
      />
    </svg>
  );
}

/* ---------- KpiCard ---------- */
export function KpiCard({
  label,
  value,
  glow = "violet",
  data,
  delta,
  unit,
  compact,
  decimals,
  actions,
  hint,
}: {
  label: string;
  value: number;
  /** Sparkline colour; the value itself always uses the foreground colour. */
  glow?: Pop;
  data: number[];
  delta?: number | null;
  unit?: string;
  compact?: boolean;
  decimals?: number;
  actions?: ReactNode;
  /** One line under the value, e.g. what the number is a share of. */
  hint?: ReactNode;
}) {
  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">{label}</span>
        {actions}
      </div>
      <div className="mt-1.5 flex items-end justify-between gap-2">
        <div className="tnum text-[22px] font-semibold tracking-tight">
          <CountUp value={value} compact={compact} decimals={decimals ?? 0} />
          {unit && <span className="ml-1 text-xs font-normal text-subtle">{unit}</span>}
        </div>
        <div className="w-20 shrink-0">
          <Sparkline data={data} seriesColor={glow} />
        </div>
      </div>
      {hint && <div className="tnum mt-1 truncate text-xs text-subtle">{hint}</div>}
      {delta != null && (
        <div className={cn("tnum mt-1 text-xs", delta >= 0 ? "text-success" : "text-destructive")}>
          {delta >= 0 ? "↗" : "↘"} {Math.abs(delta).toFixed(1)}%<span className="ml-1 text-subtle">vs prev. period</span>
        </div>
      )}
    </div>
  );
}

/* ---------- TokenDonut ---------- */
export function TokenDonut({
  input,
  output,
  size = 132,
  thickness = 14,
  label = "tokens",
}: {
  input: number;
  output: number;
  size?: number;
  thickness?: number;
  label?: string;
}) {
  const total = input + output || 1;
  const r = (size - thickness) / 2;
  const c = 2 * Math.PI * r;
  const inLen = (input / total) * c;
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--muted)" strokeWidth={thickness} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="var(--chart-1)"
          strokeWidth={thickness}
          strokeDasharray={`${inLen} ${c}`}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="var(--chart-2)"
          strokeWidth={thickness}
          strokeDasharray={`${c - inLen} ${c}`}
          strokeDashoffset={-inLen}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="tnum text-lg font-semibold">
          <CountUp value={input + output} compact />
        </span>
        <span className="text-[11px] text-subtle">{label}</span>
      </div>
    </div>
  );
}

/* ---------- ScoreGauge ---------- */
export function ScoreGauge({ value, min = 0, max = 10 }: { value: number; min?: number; max?: number }) {
  const pct = Math.max(0, Math.min(1, (value - min) / (max - min)));
  const color = pct > 0.7 ? popVar.lime : pct > 0.4 ? popVar.amber : popVar.pink;
  const r = 58;
  const c = Math.PI * r;
  return (
    <div className="relative h-[86px] w-[150px]">
      <svg width={150} height={86} viewBox="0 0 150 86">
        <path d={`M17,75 A${r},${r} 0 0 1 133,75`} fill="none" stroke="var(--muted)" strokeWidth={10} strokeLinecap="round" />
        <path
          d={`M17,75 A${r},${r} 0 0 1 133,75`}
          fill="none"
          stroke={color}
          strokeWidth={10}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - pct)}
        />
      </svg>
      <div className="absolute inset-x-0 bottom-1 text-center">
        <div className="tnum text-2xl font-semibold">
          <CountUp value={value} decimals={1} />
        </div>
        <div className="tnum text-[11px] text-subtle">
          {min} – {max}
        </div>
      </div>
    </div>
  );
}

/* ---------- CopyId ---------- */
export function CopyId({ value, chars = 10, className }: { value: string; chars?: number; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        void navigator.clipboard?.writeText(value);
        setDone(true);
        setTimeout(() => setDone(false), 1200);
      }}
      className={cn(
        "group inline-flex items-center gap-1.5 rounded font-mono text-[11px] text-subtle transition-colors hover:text-foreground",
        className,
      )}
      title={value}
    >
      <span className="truncate">{value.length > chars + 4 ? `${value.slice(0, chars)}…` : value}</span>
      {done ? (
        <Check className="size-3" style={{ color: popVar.lime }} />
      ) : (
        <Copy className="size-3 opacity-0 transition-opacity group-hover:opacity-70" />
      )}
    </button>
  );
}

/* ---------- JsonInspector ---------- */
function JsonNode({ k, v, depth }: { k: string; v: unknown; depth: number }) {
  const [open, setOpen] = useState(depth < 1);
  const isObj = v !== null && typeof v === "object";
  if (!isObj) {
    const color =
      typeof v === "number" ? popVar.cyan : typeof v === "boolean" ? popVar.amber : v === null ? popVar.slate : popVar.lime;
    return (
      <div className="flex gap-2 py-0.5 font-mono text-xs" style={{ paddingLeft: depth * 14 }}>
        <span className="text-muted-foreground">{k}:</span>
        <span style={{ color }}>{typeof v === "string" ? `"${v}"` : String(v)}</span>
      </div>
    );
  }
  const entries = Array.isArray(v) ? v.map((x, i) => [String(i), x] as const) : Object.entries(v as object);
  return (
    <div style={{ paddingLeft: depth * 14 }}>
      <button
        onClick={() => setOpen(!open)}
        className="flex items-center gap-1 py-0.5 font-mono text-xs text-foreground/80 hover:text-foreground"
      >
        <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
        {k}
        <span className="text-muted-foreground">
          {Array.isArray(v) ? `[${entries.length}]` : `{${entries.length}}`}
        </span>
      </button>
      {open && entries.map(([ck, cv]) => <JsonNode key={ck} k={ck} v={cv} depth={depth + 1} />)}
    </div>
  );
}

export function JsonInspector({ data, className }: { data: Record<string, unknown>; className?: string }) {
  return (
    <div className={cn("overflow-x-auto rounded-md border bg-background p-3", className)}>
      {Object.entries(data).map(([k, v]) => (
        <JsonNode key={k} k={k} v={v} depth={0} />
      ))}
    </div>
  );
}

/* ---------- FilterBar ---------- */
export interface FilterChip {
  field: string;
  op: string;
  value: string;
}

export function FilterBar({
  filters,
  onRemove,
  children,
}: {
  filters: FilterChip[];
  onRemove?: (i: number) => void;
  children?: ReactNode;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      {children}
      {filters.map((f, i) => (
        <span
          key={`${f.field}-${i}`}
          className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-1 text-[11px] text-muted-foreground"
        >
          <span>{f.field}</span>
          <span className="text-accent-foreground">{f.op}</span>
          <span className="text-foreground">{f.value}</span>
          {onRemove && (
            <button onClick={() => onRemove(i)} aria-label="Remove filter" className="ml-0.5 hover:text-foreground">
              <X className="size-3" />
            </button>
          )}
        </span>
      ))}
    </div>
  );
}

/* ---------- DetailDrawer ---------- */
export function DetailDrawer({
  open,
  onClose,
  title,
  subtitle,
  children,
  width = 620,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  children: ReactNode;
  width?: number;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50" role="dialog">
      <div className="absolute inset-0 bg-background/60 backdrop-blur-sm" onClick={onClose} />
      <aside className="glass absolute inset-y-0 right-0 flex w-full flex-col shadow-2xl" style={{ maxWidth: width }}>
        <header className="flex items-center justify-between gap-4 border-b px-5 py-4">
          <div className="min-w-0">
            <div className="truncate font-medium">{title}</div>
            {subtitle && <div className="mt-0.5 truncate font-mono text-xs text-subtle">{subtitle}</div>}
          </div>
          <button onClick={onClose} aria-label="Close" className="grid size-8 shrink-0 place-items-center rounded-md hover:bg-muted">
            <X className="size-4" />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">{children}</div>
      </aside>
    </div>
  );
}

/* ---------- Panel ---------- */
export function PanelCard({
  title,
  subtitle,
  right,
  children,
  className,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("rounded-lg border bg-card", className)}>
      {title && (
        <div className="flex items-start justify-between gap-3 px-4 pt-4">
          <div className="min-w-0">
            <h2 className="text-[15px] font-medium">{title}</h2>
            {subtitle && <p className="mt-0.5 text-xs text-subtle">{subtitle}</p>}
          </div>
          {right}
        </div>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

/* ---------- StatCard ---------- */
export function StatCard({ label, value, sub }: { label: ReactNode; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="tnum mt-1.5 text-[22px] font-semibold tracking-tight">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-subtle">{sub}</div>}
    </div>
  );
}

export function relTime(iso: string) {
  const diff = Date.now() - new Date(iso).getTime();
  const s = Math.round(diff / 1000);
  if (s < 60) return `${s}s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

/** Full local date and time, e.g. "5 Oct 2026, 16:48:51". */
export function absTime(iso: string) {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/** Relative time ("3d ago") that shows the absolute timestamp on hover. */
export function RelTime({ iso, prefix, className }: { iso: string; prefix?: string; className?: string }) {
  return (
    <time dateTime={iso} title={absTime(iso)} className={className}>
      {prefix}
      {relTime(iso)}
    </time>
  );
}

export function fmtMs(ms: number) {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(2)}s`;
  return `${Math.floor(ms / 60000)}m ${Math.round((ms % 60000) / 1000)}s`;
}

/* ---------- PageLoader ---------- */
/**
 * Loading state for a page's first fetch: the page's icon on a primary tint, a spinner,
 * what is loading, and the elapsed time once it takes more than a few seconds (some
 * backend calls wait on the Mistral API).
 */
export function PageLoader({
  title = "Loading data",
  hint,
  icon: Icon,
  className,
}: {
  title?: string;
  hint?: ReactNode;
  icon?: LucideIcon;
  className?: string;
}) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const iv = setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(iv);
  }, []);

  const tint = (pct: number) => `color-mix(in oklab, ${popVar.primary} ${pct}%, transparent)`;
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn("flex min-h-[45vh] flex-col items-center justify-center gap-4 px-4 py-16 text-center", className)}
    >
      <div
        className="relative grid size-14 place-items-center rounded-2xl"
        style={{ background: tint(12), border: `1px solid ${tint(28)}` }}
      >
        {Icon ? (
          <>
            <Icon className="size-6" style={{ color: popVar.primary }} />
            <span className="absolute -right-1.5 -bottom-1.5 grid size-6 place-items-center rounded-full border bg-card">
              <Loader2 className="size-3.5 animate-spin" style={{ color: popVar.primary }} />
            </span>
          </>
        ) : (
          <Loader2 className="size-6 animate-spin" style={{ color: popVar.primary }} />
        )}
      </div>
      <div>
        <p className="text-sm font-semibold text-foreground">{title}</p>
        {hint && <p className="mx-auto mt-1 max-w-sm text-xs text-muted-foreground">{hint}</p>}
      </div>
      <div className="h-1 w-40 overflow-hidden rounded-full bg-muted">
        <div className="animate-fetch-bar h-full w-1/3 rounded-full" style={{ background: popVar.primary }} />
      </div>
      <p className={cn("tnum font-mono text-[11px] text-subtle", elapsed < 3 && "invisible")}>{elapsed}s elapsed</p>
    </div>
  );
}
