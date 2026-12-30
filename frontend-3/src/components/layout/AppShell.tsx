import { Link, useRouterState } from "@tanstack/react-router";
import { useIsFetching } from "@tanstack/react-query";
import {
  Calendar,
  Database,
  FolderKanban,
  Gauge,
  Gavel,
  History,
  LayoutDashboard,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  ScrollText,
  Search,
  Sparkles,
  Users,
  Wand2,
  Waypoints,
  X,
  Sun,
  Moon,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { UserMenu } from "@/components/auth/UserMenu";
import { useAuth } from "@/context/auth-context";
import { cn } from "@/lib/utils";
import { RelTime, btnGhost, btnPrimary, inputCls } from "@/components/shared/primitives";
import { RANGE_HOURS, RANGE_LABEL, useFilters, type TimeRange } from "@/context/filter-context";
import { useFilterOptions, useHealth, useTraceList } from "@/api/queries";

// Grouped by the user's loop: see what is happening, find out why, fix it.
const NAV = [
  {
    group: "Monitor",
    items: [
      { to: "/", label: "Overview", icon: LayoutDashboard },
      { to: "/projects", label: "Workflows", icon: FolderKanban },
      { to: "/traces", label: "Traces", icon: Waypoints },
    ],
  },
  {
    group: "Diagnose",
    items: [
      { to: "/clusters", label: "Anomalies", icon: Network },
      { to: "/tokens", label: "Token economics", icon: Gauge },
    ],
  },
  {
    group: "Improve",
    items: [
      { to: "/evaluations", label: "Auto-Fix Studio", icon: Wand2 },
      { to: "/autofix-history", label: "Auto-Fix history", icon: History },
      { to: "/judges", label: "Judges", icon: Gavel },
      { to: "/datasets", label: "Datasets", icon: Database },
    ],
  },
  {
    group: "Live",
    beta: true,
    items: [
      { to: "/logs", label: "Logs", icon: ScrollText },
    ],
  },
  {
    group: "Admin",
    adminOnly: true,
    items: [{ to: "/users", label: "Users and roles", icon: Users }],
  },
] as const;

const RANGES: TimeRange[] = ["1h", "24h", "7d", "30d", "custom"];

type FilterControl = "search" | "env" | "model" | "range" | "streaming";

// The header shows only the controls a page actually reads, so changing one
// always changes what is on screen. First matching prefix wins.
const PAGE_FILTERS: [prefix: string, controls: FilterControl[]][] = [
  // Workflows and Traces have their own search box, bound to the same state.
  ["/projects", ["env", "range", "streaming"]],
  ["/traces", ["env", "model", "range", "streaming"]],
  ["/tokens", ["range"]],
  ["/clusters", ["range"]],
  ["/logs", ["search", "streaming"]],
  ["/judges", ["search"]],
];
const OVERVIEW_FILTERS: FilterControl[] = ["search", "env", "model", "range", "streaming"];

function controlsFor(pathname: string): FilterControl[] {
  if (pathname === "/") return OVERVIEW_FILTERS;
  return PAGE_FILTERS.find(([p]) => pathname === p || pathname.startsWith(`${p}/`))?.[1] ?? [];
}

const SEARCH_PLACEHOLDER: Record<string, string> = {
  "/logs": "Search log messages…",
  "/judges": "Search judges…",
};

// ── Live status ───────────────────────────────────────────────────────────────

type BackendState = "online" | "offline" | "checking";

/**
 * Backend health and auto-refresh in one control. With `onToggle` it is a
 * button that pauses or resumes auto-refresh; without it, a plain status.
 */
/**
 * Thin primary bar along the bottom of the header while data a page has not received yet is
 * loading. Background refreshes of data already on screen do not show it, and it waits a
 * moment so quick fetches do not flash.
 */
function FetchBar() {
  const loading = useIsFetching({ predicate: (q) => q.state.data === undefined }) > 0;
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!loading) {
      setVisible(false);
      return;
    }
    const t = setTimeout(() => setVisible(true), 250);
    return () => clearTimeout(t);
  }, [loading]);
  if (!visible) return null;
  return (
    <div role="progressbar" aria-label="Loading data" className="absolute inset-x-0 bottom-0 h-0.5 overflow-hidden">
      <div className="animate-fetch-bar h-full w-1/3 bg-primary" />
    </div>
  );
}

function LiveStatus({
  state,
  error,
  streaming,
  onToggle,
}: {
  state: BackendState;
  error?: string | undefined;
  streaming: boolean;
  onToggle?: (() => void) | undefined;
}) {
  const paused = !!onToggle && !streaming;
  const label =
    state === "offline" ? "Backend offline" : state === "checking" ? "Connecting" : paused ? "Paused" : onToggle ? "Live" : "Connected";
  const title =
    state === "offline"
      ? `Backend unreachable: ${error ?? "no response"}`
      : state === "checking"
        ? "Checking backend…"
        : !onToggle
          ? "Backend connected"
          : paused
            ? "Auto-refresh is paused — click to resume"
            : "Auto-refresh is on — click to pause";
  const dot = cn(
    "size-1.5 rounded-full",
    state === "offline" ? "bg-destructive" : state === "checking" || paused ? "bg-subtle" : "bg-success",
    state === "online" && onToggle && !paused && "animate-pulse",
  );
  const cls = "hidden h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs text-muted-foreground sm:inline-flex";

  if (!onToggle || state !== "online") {
    return (
      <span role="status" title={title} className={cls}>
        <span className={dot} />
        {label}
      </span>
    );
  }
  return (
    <button
      id="streaming-toggle"
      onClick={onToggle}
      aria-pressed={streaming}
      title={title}
      className={cn(cls, "bg-card hover:bg-muted", !paused && "text-foreground")}
    >
      <span className={dot} />
      {label}
    </button>
  );
}

// ── Empty-window hint ─────────────────────────────────────────────────────────

const PRESETS = ["1h", "24h", "7d", "30d"] as const;

/**
 * When the selected time range holds no traces but older ones exist, say when
 * the latest activity was and offer the smallest range that includes it.
 */
function EmptyWindowHint() {
  const { filters, setFilters, hours, environment } = useFilters();
  const inRange = useTraceList({ page_size: 1, hours, environment, streaming: filters.streaming });
  const isEmpty = !!inRange.data && !inRange.isPlaceholderData && inRange.data.traces.length === 0;
  const recent = useTraceList({
    page_size: 50,
    hours: RANGE_HOURS["30d"],
    environment,
    streaming: false,
  });

  if (!isEmpty || filters.range === "custom" || filters.range === "30d") return null;
  const latest = (recent.data?.traces ?? [])
    .map((t) => t.started_at)
    .filter((t): t is string => !!t)
    .sort()
    .at(-1);
  if (!latest) return null;

  const ageHours = (Date.now() - new Date(latest).getTime()) / 3_600_000;
  const wider = PRESETS.find((r) => RANGE_HOURS[r] > hours && RANGE_HOURS[r] >= ageHours);
  if (!wider) return null;

  return (
    <div role="status" className="border-b bg-card px-6 py-2.5 text-[13px] text-muted-foreground">
      <div className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center gap-x-3 gap-y-1">
        <span>
          No traces in the {RANGE_LABEL[filters.range]}. Latest activity was{" "}
          <RelTime iso={latest} className="text-foreground" />.
        </span>
        <button
          onClick={() => setFilters({ range: wider })}
          className="font-medium text-accent-foreground hover:underline"
        >
          Show {RANGE_LABEL[wider]}
        </button>
      </div>
    </div>
  );
}

// ── Custom date-picker popover ─────────────────────────────────────────────────

function CustomDatePicker({
  from,
  to,
  onApply,
  onClose,
}: {
  from: string;
  to: string;
  onApply: (from: string, to: string) => void;
  onClose: () => void;
}) {
  const [localFrom, setLocalFrom] = useState(from);
  const [localTo, setLocalTo] = useState(to);
  const ref = useRef<HTMLDivElement>(null);

  // Close on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [onClose]);

  return (
    <div
      ref={ref}
      className="glass absolute top-full right-0 z-50 mt-1.5 w-72 rounded-lg p-4 shadow-2xl"
    >
      <div className="mb-3 flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Calendar className="size-3.5" /> Custom range
        </span>
        <button
          onClick={onClose}
          aria-label="Close"
          className="rounded p-0.5 text-subtle hover:text-foreground"
        >
          <X className="size-3.5" />
        </button>
      </div>

      <div className="space-y-2.5">
        <div>
          <label className="mb-1 block text-xs text-subtle">From</label>
          <input
            type="datetime-local"
            className={cn(inputCls, "w-full")}
            value={localFrom}
            onChange={(e) => setLocalFrom(e.target.value)}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs text-subtle">To</label>
          <input
            type="datetime-local"
            className={cn(inputCls, "w-full")}
            value={localTo}
            onChange={(e) => setLocalTo(e.target.value)}
          />
        </div>
      </div>

      <div className="mt-3 flex gap-2">
        <button
          onClick={() => onApply(localFrom, localTo)}
          disabled={!localFrom || !localTo}
          className={cn(btnPrimary, "flex-1 justify-center")}
        >
          Apply
        </button>
        <button onClick={onClose} className={btnGhost}>
          Cancel
        </button>
      </div>
    </div>
  );
}

// ── AppShell ───────────────────────────────────────────────────────────────────

function withSelected(options: string[] | undefined, selected: string): string[] {
  const list = options ?? [];
  return selected === "all" || list.includes(selected) ? list : [...list, selected];
}

export function AppShell({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [showDatePicker, setShowDatePicker] = useState(false);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { user } = useAuth();
  const { filters, setFilters } = useFilters();
  const { data: filterOptions } = useFilterOptions();
  const health = useHealth();
  const backendState: BackendState = health.isError ? "offline" : health.isLoading ? "checking" : "online";
  // Keep the active selection listed even before (or without) backend options.
  const environmentOptions = withSelected(filterOptions?.environments, filters.env);
  const modelOptions = withSelected(filterOptions?.models, filters.model);
  const [isDark, setIsDark] = useState(true);
  const [themeReady, setThemeReady] = useState(false);

  useEffect(() => {
    setIsDark(localStorage.getItem("theme") !== "light");
    setThemeReady(true);
  }, []);

  useEffect(() => {
    if (!themeReady) return;
    document.documentElement.classList.toggle("dark", isDark);
    localStorage.setItem("theme", isDark ? "dark" : "light");
  }, [isDark, themeReady]);

  const handleRangeClick = (r: TimeRange) => {
    setFilters({ range: r });
    setShowDatePicker(r === "custom");
  };

  // A trace of a project opens under /workflows/:executionId.
  const isActive = (to: string) =>
    to === "/"
      ? pathname === "/"
      : pathname.startsWith(to) || (to === "/projects" && pathname.startsWith("/workflows"));
  const current = NAV.flatMap((g) => g.items as readonly { to: string; label: string }[]).find(
    (i) => isActive(i.to),
  );
  const currentLabel =
    current?.label ??
    "Not found";
  const controls = controlsFor(pathname);
  const show = (c: FilterControl) => controls.includes(c);
  const searchPlaceholder =
    Object.entries(SEARCH_PLACEHOLDER).find(([p]) => pathname.startsWith(p))?.[1] ??
    "Search trace id or name…";

  return (
    <div className="flex min-h-screen w-full">
      <aside
        className={cn(
          "sticky top-0 flex h-screen shrink-0 flex-col border-r border-sidebar-border bg-sidebar transition-[width] duration-200",
          collapsed ? "w-14" : "w-56",
        )}
      >
        <div className="flex h-14 items-center gap-2 border-b border-sidebar-border px-4">
          <div className="grid size-6 shrink-0 place-items-center rounded-md bg-primary text-primary-foreground">
            <Sparkles className="size-3.5" />
          </div>
          {!collapsed && (
            <div className="min-w-0 leading-tight">
              <div className="truncate font-semibold tracking-tight">
                Mistral <span className="text-accent-foreground">Observability</span>
              </div>
              <div className="truncate text-[10px] font-medium uppercase tracking-wider text-subtle">
                Workflow Reliability
              </div>
            </div>
          )}
        </div>

        <nav className="flex-1 space-y-5 overflow-y-auto px-2 py-4">
          {NAV.filter((s) => !("adminOnly" in s) || user?.role.is_admin).map((section) => (
            <div key={section.group}>
              {!collapsed && (
                <div className="mb-1.5 flex items-center justify-between px-2 text-[11px] font-medium text-subtle">
                  {section.group}
                  {"beta" in section && (
                    <span className="rounded bg-warning/15 px-1.5 py-0.5 text-[10px] font-medium text-warning">
                      Beta
                    </span>
                  )}
                </div>
              )}
              <ul className="space-y-0.5">
                {section.items.map((item) => {
                  const active = isActive(item.to);
                  return (
                    <li key={item.to}>
                      <Link
                        to={item.to}
                        title={collapsed ? item.label : undefined}
                        aria-label={item.label}
                        className={cn(
                          "flex h-8 items-center gap-2.5 rounded-md px-2 text-[13px] text-sidebar-foreground transition-colors hover:bg-muted hover:text-foreground",
                          active && "bg-sidebar-accent font-medium text-foreground",
                        )}
                      >
                        <item.icon
                          className={cn("size-4 shrink-0", active && "text-accent-foreground")}
                        />
                        {!collapsed && <span className="truncate">{item.label}</span>}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        <button
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="flex h-11 items-center gap-2 border-t border-sidebar-border px-4 text-xs text-subtle hover:text-foreground"
        >
          {collapsed ? (
            <PanelLeftOpen className="size-4" />
          ) : (
            <>
              <PanelLeftClose className="size-4" /> Collapse
            </>
          )}
        </button>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="glass sticky top-0 z-30 flex h-14 items-center gap-3 border-x-0 border-t-0 px-6">
          <div className="shrink-0 text-[13px] text-subtle">
            Platform <span className="mx-1.5">/</span>
            <span className="text-foreground">{currentLabel}</span>
          </div>

          {show("search") && (
            <div className="relative ml-3 w-full max-w-xs">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" />
              <input
                id="global-search"
                placeholder={searchPlaceholder}
                value={filters.search}
                onChange={(e) => setFilters({ search: e.target.value })}
                className={cn(inputCls, "w-full pr-7 pl-8")}
              />
              {filters.search && (
                <button
                  onClick={() => setFilters({ search: "" })}
                  aria-label="Clear search"
                  className="absolute top-1/2 right-2 -translate-y-1/2 text-subtle hover:text-foreground"
                >
                  <X className="size-3.5" />
                </button>
              )}
            </div>
          )}

          {show("env") && (
            <select
              id="env-select"
              aria-label="Environment"
              value={filters.env}
              onChange={(e) => setFilters({ env: e.target.value })}
              className={cn(inputCls, "hidden lg:block")}
            >
              <option value="all">All environments</option>
              {environmentOptions.map((env) => (
                <option key={env} value={env}>
                  {env === "unset" ? "No environment" : env}
                </option>
              ))}
            </select>
          )}

          {show("model") && (
            <select
              id="model-select"
              aria-label="Model"
              value={filters.model}
              onChange={(e) => setFilters({ model: e.target.value })}
              className={cn(inputCls, "hidden xl:block")}
            >
              <option value="all">All models</option>
              {modelOptions.map((model) => (
                <option key={model} value={model}>
                  {model}
                </option>
              ))}
            </select>
          )}

          <div className="ml-auto flex shrink-0 items-center gap-2">
            {/* One status control: backend health (GET /api/health) and, on pages
                that auto-refresh, the pause/resume toggle. */}
            <LiveStatus
              state={backendState}
              error={(health.error as Error | null)?.message}
              streaming={filters.streaming}
              onToggle={show("streaming") ? () => setFilters({ streaming: !filters.streaming }) : undefined}
            />

            {show("range") && (
              <div className="relative">
                <div className="inline-flex rounded-md border bg-card p-0.5">
                  {RANGES.map((r) => (
                    <button
                      key={r}
                      id={`range-${r}`}
                      onClick={() => handleRangeClick(r)}
                      className={cn(
                        "rounded px-2.5 py-1 text-xs text-muted-foreground",
                        filters.range === r && "bg-accent font-medium text-accent-foreground",
                      )}
                    >
                      {r === "custom" ? "Custom" : r}
                    </button>
                  ))}
                </div>

                {showDatePicker && (
                  <CustomDatePicker
                    from={filters.customFrom}
                    to={filters.customTo}
                    onApply={(from, to) => {
                      setFilters({ customFrom: from, customTo: to });
                      setShowDatePicker(false);
                    }}
                    onClose={() => {
                      // If no valid range was set, revert to 24h
                      if (!filters.customFrom || !filters.customTo) {
                        setFilters({ range: "24h" });
                      }
                      setShowDatePicker(false);
                    }}
                  />
                )}
              </div>
            )}

            <button
              onClick={() => setIsDark((d) => !d)}
              title="Toggle theme"
              aria-label="Toggle theme"
              className="grid size-8 place-items-center rounded-md border text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              {isDark ? <Sun className="size-4" /> : <Moon className="size-4" />}
            </button>
            <UserMenu />
          </div>
          <FetchBar />
        </header>

        {show("range") && <EmptyWindowHint />}

        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </div>
  );
}

export function PageHeader({
  title,
  description,
  right,
}: {
  title: string;
  description?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 text-[13px] text-muted-foreground">{description}</p>}
      </div>
      {right}
    </div>
  );
}
