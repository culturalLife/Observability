/**
 * filter-context.tsx
 * -------------------
 * Global filter state shared across all pages.
 * Wrap the app with <FilterProvider> and consume with useFilters().
 *
 * Range, environment, model and search are mirrored into the URL query
 * string (?range=7d&env=prod&model=…&q=…) so a view survives a reload and
 * can be shared as a link.
 */

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useRouter, useRouterState } from "@tanstack/react-router";

// ── Types ─────────────────────────────────────────────────────────────────────

export type TimeRange = "1h" | "24h" | "7d" | "30d" | "custom";

export interface FilterState {
  /** Free-text search against trace id / root name */
  search: string;
  /** Environment selector: "all" or a value from GET /api/filters */
  env: string;
  /** Model filter: "all" or a specific model name */
  model: string;
  /** Active time-range preset */
  range: TimeRange;
  /** ISO date string (start) — only used when range="custom" */
  customFrom: string;
  /** ISO date string (end) — only used when range="custom" */
  customTo: string;
  /** When false, auto-polling is suspended */
  streaming: boolean;
}

interface FilterContextValue {
  filters: FilterState;
  setFilters: (patch: Partial<FilterState>) => void;
  /** Number of hours corresponding to the active range */
  hours: number;
  /** Environment to send to the backend; undefined when "all" is selected */
  environment: string | undefined;
}

// ── Default values ────────────────────────────────────────────────────────────

const DEFAULT_FILTERS: FilterState = {
  search: "",
  env: "all",
  model: "all",
  range: "24h",
  customFrom: "",
  customTo: "",
  streaming: true,
};

const RANGE_VALUES: TimeRange[] = ["1h", "24h", "7d", "30d", "custom"];

export const RANGE_HOURS: Record<Exclude<TimeRange, "custom">, number> = {
  "1h": 1,
  "24h": 24,
  "7d": 168,
  "30d": 720,
};

export const RANGE_LABEL: Record<TimeRange, string> = {
  "1h": "last hour",
  "24h": "last 24 hours",
  "7d": "last 7 days",
  "30d": "last 30 days",
  custom: "custom range",
};

export function rangeToHours(range: TimeRange, customFrom?: string, customTo?: string): number {
  if (range !== "custom") return RANGE_HOURS[range];
  if (customFrom && customTo) {
    const from = new Date(customFrom);
    const to = new Date(customTo);
    if (!isNaN(from.getTime()) && !isNaN(to.getTime())) {
      return Math.max(1, Math.ceil((to.getTime() - from.getTime()) / 3_600_000));
    }
  }
  return 24;
}

// ── URL <-> state ─────────────────────────────────────────────────────────────

/** Query-string keys owned by the global filters. */
const URL_KEYS = ["range", "from", "to", "env", "model", "q"] as const;

/** Filters as query-string params; defaults are left out to keep URLs short. */
function toParams(f: FilterState): Partial<Record<(typeof URL_KEYS)[number], string>> {
  const p: Partial<Record<(typeof URL_KEYS)[number], string>> = {};
  if (f.range !== DEFAULT_FILTERS.range) p.range = f.range;
  if (f.range === "custom" && f.customFrom && f.customTo) {
    p.from = f.customFrom;
    p.to = f.customTo;
  }
  if (f.env !== "all") p.env = f.env;
  if (f.model !== "all") p.model = f.model;
  if (f.search.trim()) p.q = f.search;
  return p;
}

/** Reads the filters out of the router's parsed search object. */
function fromSearch(search: Record<string, unknown>): Partial<FilterState> {
  const str = (k: string) => (search[k] == null ? "" : String(search[k]));
  const patch: Partial<FilterState> = {};
  const range = str("range") as TimeRange;
  if (RANGE_VALUES.includes(range)) patch.range = range;
  if (str("from")) patch.customFrom = str("from");
  if (str("to")) patch.customTo = str("to");
  if (str("env")) patch.env = str("env");
  if (str("model")) patch.model = str("model");
  if (str("q")) patch.search = str("q");
  return patch;
}

// ── Context ───────────────────────────────────────────────────────────────────

const FilterContext = createContext<FilterContextValue | null>(null);

export function FilterProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [filters, setFiltersState] = useState<FilterState>(() => ({
    ...DEFAULT_FILTERS,
    ...fromSearch(router.state.location.search as Record<string, unknown>),
  }));

  const setFilters = useCallback((patch: Partial<FilterState>) => {
    setFiltersState((prev) => ({ ...prev, ...patch }));
  }, []);

  // Keep the URL in step with the filters. In-app links do not carry the
  // filter params, so this also re-applies them after every navigation.
  const href = useRouterState({ select: (s) => s.location.href });
  useEffect(() => {
    const url = new URL(window.location.href);
    const before = url.search;
    const params = toParams(filters);
    for (const key of URL_KEYS) {
      const value = params[key];
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    if (url.search !== before) window.history.replaceState(window.history.state, "", url);
  }, [filters, href]);

  const hours = rangeToHours(filters.range, filters.customFrom, filters.customTo);

  return (
    <FilterContext.Provider
      value={{
        filters,
        setFilters,
        hours,
        environment: filters.env === "all" ? undefined : filters.env,
      }}
    >
      {children}
    </FilterContext.Provider>
  );
}

export function useFilters(): FilterContextValue {
  const ctx = useContext(FilterContext);
  if (!ctx) throw new Error("useFilters must be used within <FilterProvider>");
  return ctx;
}
