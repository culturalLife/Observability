/**
 * api.ts
 * ------
 * Typed HTTP client for the Mistral Observability backend.
 *
 * All network calls go through `apiFetch` so the base URL is configured
 * in one place (VITE_API_URL env var, defaults to localhost:8001).
 *
 * No raw fetch() calls anywhere else in the codebase.
 */

// ── Base URL ─────────────────────────────────────────────────────────────────
const CONFIGURED_API_BASE: string =
  (import.meta.env['VITE_API_URL'] as string | undefined) ?? "http://localhost:8000";

/**
 * "localhost" and "127.0.0.1" are the same computer, but the browser sends the sign-in cookie only
 * when the page and the API use the same name. So a local API takes the name the page uses.
 */
export function matchPageHost(apiBase: string, pageHost: string | undefined): string {
  const local = ["localhost", "127.0.0.1"];
  if (!pageHost || !local.includes(pageHost)) return apiBase;
  return apiBase.replace(/^(https?:\/\/)(localhost|127\.0\.0\.1)(?=[:/]|$)/, `$1${pageHost}`);
}

let resolvedApiBase: string = matchPageHost(
  CONFIGURED_API_BASE,
  typeof window === "undefined" ? undefined : window.location.hostname,
);

export function getApiBase(): string {
  return resolvedApiBase;
}

// ── Errors ───────────────────────────────────────────────────────────────────

/** Default message shown when Mistral returns HTTP 429. */
export const MISTRAL_BUSY_MESSAGE = "Mistral is busy. Try again later.";

/** The server answered with an error. `message` is safe to show to the user. */
export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** True when an error represents HTTP 429 (Mistral rate limit). */
export function isRateLimitError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 429;
}

async function toApiError(res: Response, fallback: string): Promise<ApiError> {
  let message = res.status === 429 ? MISTRAL_BUSY_MESSAGE : fallback;
  try {
    const { detail } = (await res.json()) as { detail?: unknown };
    if (typeof detail === "string" && detail) message = detail;
    // FastAPI sends a list when a field of the request is not correct.
    else if (Array.isArray(detail)) {
      message = detail.map((d: { msg?: string }) => d.msg ?? "").filter(Boolean).join(" ") || message;
    }
  } catch {
    /* the body is not JSON */
  }
  return new ApiError(message, res.status);
}

const signedOutListeners = new Set<() => void>();

/** Calls `listener` when the server says that nobody is signed in. Returns the unsubscribe function. */
export function onSignedOut(listener: () => void): () => void {
  signedOutListeners.add(listener);
  return () => {
    signedOutListeners.delete(listener);
  };
}

// ── Core fetcher ─────────────────────────────────────────────────────────────

/** All requests go through here: sends the sign-in cookie, and throws ApiError on an error answer. */
async function request(path: string, init: RequestInit | undefined, errorLabel: string): Promise<Response> {
  const send = (base: string) =>
    fetch(`${base}${path}`, {
      ...init,
      credentials: "include",
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });

  let res: Response;
  try {
    res = await send(resolvedApiBase);
  } catch (fetchErr) {
    // Port mismatch fallback: if 8001 fails, try 8000 (and vice versa)
    const altBase = resolvedApiBase.includes(":8001")
      ? resolvedApiBase.replace(":8001", ":8000")
      : resolvedApiBase.replace(":8000", ":8001");
    if (altBase === resolvedApiBase) throw fetchErr;
    try {
      res = await send(altBase);
    } catch {
      throw fetchErr;
    }
    resolvedApiBase = altBase;
  }

  if (!res.ok) {
    if (res.status === 401) signedOutListeners.forEach((listener) => listener());
    throw await toApiError(res, `${errorLabel} ${res.status}`);
  }
  return res;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init, "API error");
  return res.json() as Promise<T>;
}

// ─────────────────────────────────────────────────────────────────────────────
// Response types (mirror the backend response shapes exactly)
// ─────────────────────────────────────────────────────────────────────────────

export interface ApiKpis {
  total_traces: number;
  total_spans: number;
  total_llm_calls: number;
  total_tool_calls: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_errors: number;
  avg_duration_sec: number;
  p50_duration_sec?: number;
  p95_duration_sec: number;
  p99_duration_sec?: number;
  error_rate_pct: number;
}

export interface ApiTokenByModel {
  model: string;
  input: number;
  output: number;
}

export interface ApiLatencyBucket {
  ms: number;
  label: string;
  count: number;
  band: "p50" | "p95" | "p99";
}

/** p50 / p95 trace duration for one time bucket; buckets without traces are not sent. */
export interface ApiLatencyPoint {
  /** bucket start, epoch seconds */
  bucket_ts: number;
  t: string;
  p50_ms: number;
  p95_ms: number;
  count: number;
}

/** Each entry is { label, t, [modelName]: count, ... } */
export type ApiVolumeEntry = Record<string, number | string>;

export interface ApiOverviewResponse {
  status: string;
  cached: boolean;
  kpis: ApiKpis;
  token_by_model: ApiTokenByModel[];
  latency_buckets: ApiLatencyBucket[];
  volume_series: ApiVolumeEntry[];
  latency_series?: ApiLatencyPoint[];
  sparklines?: {
    traces: number[];
    latency: number[];
    tokens: number[];
    error_rate: number[];
  };
}

export interface ApiSpan {
  span_id: string;
  parent_span_id: string | null;
  trace_id: string;
  name: string;
  kind: "agent" | "llm" | "tool" | "state" | "internal" | "activity";
  start_ms: number;
  duration_ms: number;
  status: "ok" | "error";
  agent_name: string | null;
  tokens: number | null;
  event_id: string | null;
  attributes: Record<string, string | number>;
}

export interface ApiTrace {
  trace_id: string;
  root: string;
  duration_ms: number;
  nb_spans: number;
  status: "ok" | "error";
  started_at: string;
  models_used?: string[];
  input_tokens?: number;
  output_tokens?: number;
  spans: ApiSpan[];
}

export interface ApiTracesResponse {
  status: string;
  total: number;
  traces: ApiTrace[];
}

export interface ApiTraceDetailResponse {
  status: string;
  trace: ApiTrace;
}

export interface ApiSpansResponse {
  status: string;
  trace_id: string;
  total_spans: number;
  spans: ApiSpan[];
}

export interface ApiHealthResponse {
  status: "ok";
  spark_ready: boolean;
}

export interface ApiLogEntry {
  log_id: string;
  ts: string;
  severity: "info" | "debug" | "warn" | "error";
  service: string;
  message: string;
  payload: Record<string, unknown>;
}

export interface ApiLogsResponse {
  status: string;
  total: number;
  logs: ApiLogEntry[];
}

// ── Workflow types ────────────────────────────────────────────────────────────

export interface ApiWorkflow {
  id: string;
  name: string;
  display_name: string;
  type: string;
  description: string | null;
  archived: boolean;
  tags: string[];
}

export interface ApiWorkflowExecution {
  execution_id: string;
  workflow_name: string;
  status: string;
  started_at: string;
  duration_ms: number;
  nb_activities: number;
  nb_errors: number;
  run_id: string | null;
  deployment_name: string | null;
  trace_id: string;
}

export interface ApiWorkflowsResponse {
  status: string;
  workflows: ApiWorkflow[];
  executions: ApiWorkflowExecution[];
  total_workflows: number;
  total_executions: number;
}

// ── Project types (a project is a workflow; its traces are the workflow's runs,
//    taken from observability traces by workflow name plus platform executions) ──

export interface ApiProjectStats {
  total_traces: number;
  completed_traces: number;
  failed_traces: number;
  running_traces: number;
  error_rate_pct: number;
  success_rate_pct: number;
  avg_duration_ms: number;
  p95_duration_ms: number;
  total_tokens: number;
  last_trace_at: string | null;
}

export type ApiTraceOutcome = "success" | "failed" | "running" | "other";

export interface ApiProject extends ApiProjectStats {
  id: string;
  name: string;
  display_name: string;
  description: string | null;
  type: string | null;
  archived: boolean;
  tags: string[];
  /** false when runs exist for a workflow that has no definition in the workspace */
  has_definition: boolean;
  last_trace_id: string | null;
  last_status: string | null;
  /** outcome of the most recent traces in range, oldest first (at most 12) */
  recent_outcomes?: ApiTraceOutcome[];
}

export interface ApiProjectsSummary extends ApiProjectStats {
  total_projects: number;
  active_projects: number;
  archived_projects: number;
}

export interface ApiProjectsResponse {
  status: string;
  summary: ApiProjectsSummary;
  projects: ApiProject[];
  /** true when the backend stopped scanning runs at its cap, so counts are a lower bound */
  truncated: boolean;
}

/** One run of a project's workflow. */
export interface ApiProjectTrace {
  trace_id: string;
  /** "telemetry": an observability trace; "platform": a Workflows API execution */
  source: "telemetry" | "platform";
  /** set for platform executions only */
  execution_id: string | null;
  workflow_name: string;
  /** root span name, or the execution id for platform executions */
  name: string;
  status: string;
  started_at: string | null;
  duration_ms: number;
  nb_spans: number | null;
  error_count: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  models_used: string[];
}

export interface ApiProjectDetailResponse {
  status: string;
  project: ApiProject;
  total: number;
  traces: ApiProjectTrace[];
}

export interface ApiWorkflowSpan {
  span_id: string;
  name: string;
  start_ms: number;
  duration_ms: number;
  status: string;
  attributes: Record<string, string>;
  events: Array<{
    event_id: string;
    ts_ms: number;
    type: string;
    message: string;
  }>;
}

export interface ApiWorkflowNode {
  id: string;
  label: string;
  x: number;
  y: number;
  color: string;
  elapsed_ms: number;
  status: string;
  span_id: string;
}

export interface ApiWorkflowEdge {
  from: string;
  to: string;
  at_ms: number;
  kind: string;
}

export interface ApiWorkflowFailure {
  message: string;
  failing_activity?: string | null;
  cause_message?: string | null;
  stack_trace?: string | null;
  application_failure_type?: string | null;
}

export interface ApiWorkflowDetailResponse {
  status: string;
  execution_id: string;
  workflow_name: string;
  started_at: string;
  duration_ms: number;
  result: unknown;
  failure?: ApiWorkflowFailure | null;
  spans: ApiWorkflowSpan[];
  agent_nodes: ApiWorkflowNode[];
  agent_edges: ApiWorkflowEdge[];
  nb_activities: number;
  events: Array<{
    event_id: string;
    ts_ms: number;
    type: string;
    message: string;
  }>;
}

export interface ApiWorkflowMetrics {
  status: string;
  workflow_name: string;
  execution_count: number;
  success_count: number;
  error_count: number;
  average_latency_ms: number;
  retry_rate: number;
}

// ─────────────────────────────────────────────────────────────────────────────
// API call functions (one per endpoint)
// ─────────────────────────────────────────────────────────────────────────────

export const api = {
  /** GET /api/health */
  health: (): Promise<ApiHealthResponse> =>
    apiFetch("/api/health"),

  /** GET /api/filters — environments and models seen on recent traces */
  filters: (): Promise<ApiFiltersResponse> => apiFetch("/api/filters"),

  /** GET /api/overview?hours=N&model=X&environment=E */
  overview: (params?: { hours?: number; model?: string; environment?: string | undefined }): Promise<ApiOverviewResponse> => {
    const qs = new URLSearchParams();
    if (params?.hours != null) qs.set("hours", String(params.hours));
    if (params?.model && params.model !== "all") qs.set("model", params.model);
    if (params?.environment) qs.set("environment", params.environment);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/overview${query}`);
  },

  /** GET /api/traces?page_size=N&service_name=X&status=Y */
  traces: (params?: {
    page_size?: number;
    service_name?: string;
    status?: string;
    environment?: string | undefined;
    hours?: number | undefined;
    model?: string | undefined;
    q?: string | undefined;
    /** bypass the backend trace cache (live tail) */
    fresh?: boolean | undefined;
  }): Promise<ApiTracesResponse> => {
    const qs = new URLSearchParams();
    if (params?.fresh) qs.set("fresh", "true");
    if (params?.hours != null) qs.set("hours", String(params.hours));
    if (params?.model) qs.set("model", params.model);
    if (params?.q) qs.set("q", params.q);
    if (params?.page_size != null) qs.set("page_size", String(params.page_size));
    if (params?.environment) qs.set("environment", params.environment);
    if (params?.service_name) qs.set("service_name", params.service_name);
    if (params?.status) qs.set("status", params.status);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/traces${query}`);
  },

  /** GET /api/traces/:id */
  traceDetail: (traceId: string): Promise<ApiTraceDetailResponse> =>
    apiFetch(`/api/traces/${traceId}`),

  /** GET /api/traces/:id/spans */
  traceSpans: (traceId: string): Promise<ApiSpansResponse> =>
    apiFetch(`/api/traces/${traceId}/spans`),

  /** GET /api/projects?hours=N */
  projects: (params?: { hours?: number; environment?: string | undefined }): Promise<ApiProjectsResponse> => {
    const qs = new URLSearchParams();
    if (params?.hours != null) qs.set("hours", String(params.hours));
    if (params?.environment) qs.set("environment", params.environment);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/projects${query}`);
  },

  /** GET /api/projects/:name?hours=N&status=X */
  projectDetail: (
    projectName: string,
    params?: { hours?: number; status?: string; environment?: string | undefined },
  ): Promise<ApiProjectDetailResponse> => {
    const qs = new URLSearchParams();
    if (params?.hours != null) qs.set("hours", String(params.hours));
    if (params?.environment) qs.set("environment", params.environment);
    if (params?.status) qs.set("status", params.status);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/projects/${encodeURIComponent(projectName)}${query}`);
  },

  /** GET /api/workflows */
  workflows: (params?: { workflow_name?: string; status?: string }): Promise<ApiWorkflowsResponse> => {
    const qs = new URLSearchParams();
    if (params?.workflow_name) qs.set("workflow_name", params.workflow_name);
    if (params?.status) qs.set("status", params.status);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/workflows${query}`);
  },

  /** GET /api/workflows/:executionId */
  workflowDetail: (executionId: string): Promise<ApiWorkflowDetailResponse> =>
    apiFetch(`/api/workflows/${executionId}`),

  /** POST /api/workflows/:id/eval */
  evaluateWorkflowExecution: (executionId: string, judgeId: string): Promise<ApiEvaluateWorkflowResponse> =>
    apiFetch(`/api/workflows/${encodeURIComponent(executionId)}/eval`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ judge_id: judgeId }),
    }),

  /** POST /api/traces/:id/eval */
  evaluateTraceSuite: (traceId: string, judgeIds?: string[]): Promise<ApiEvaluateTraceSuiteResponse> =>
    apiFetch(`/api/traces/${encodeURIComponent(traceId)}/eval`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ judge_ids: judgeIds }),
    }),

  /** GET /api/workflows/metrics/:workflowName */
  workflowMetrics: (workflowName: string): Promise<ApiWorkflowMetrics> =>
    apiFetch(`/api/workflows/metrics/${workflowName}`),

  /** GET /api/logs?page_size=N&severity=X&service_name=Y */
  logs: (params?: { page_size?: number; severity?: string; service_name?: string }): Promise<ApiLogsResponse> => {
    const qs = new URLSearchParams();
    if (params?.page_size != null) qs.set("page_size", String(params.page_size));
    if (params?.severity) qs.set("severity", params.severity);
    if (params?.service_name) qs.set("service_name", params.service_name);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/logs${query}`);
  },

  /** GET /api/judges/providers */
  judgeProviders: (): Promise<ApiProvidersResponse> =>
    apiFetch("/api/judges/providers"),

  /** POST /api/judges/credentials */
  saveCredentials: (payload: {
    provider: string;
    api_key?: string;
    base_url?: string;
  }): Promise<{ status: string; provider_id: string; api_key_configured: boolean }> =>
    apiFetch("/api/judges/credentials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** POST /api/judges/providers/test */
  testProviderKey: (payload: {
    provider: string;
    api_key?: string;
    base_url?: string;
  }): Promise<{
    status: string;
    provider: string;
    valid: boolean;
    message: string;
    model_count: number;
    models: ApiProviderModel[];
  }> =>
    apiFetch("/api/judges/providers/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** GET /api/judges */
  judges: (params?: {
    type_filter?: string[];
    model_filter?: string[];
    provider_filter?: string[];
    q?: string;
  }): Promise<ApiJudgesResponse> => {
    const qs = new URLSearchParams();
    if (params?.type_filter?.length) qs.set("type_filter", params.type_filter.join(","));
    if (params?.model_filter?.length) qs.set("model_filter", params.model_filter.join(","));
    if (params?.provider_filter?.length) qs.set("provider_filter", params.provider_filter.join(","));
    if (params?.q) qs.set("q", params.q);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/judges${query}`);
  },

  /** GET /api/judges/detectors */
  detectors: (): Promise<ApiDetectorsListResponse> =>
    apiFetch<ApiDetectorsListResponse>("/api/judges/detectors"),

  /** GET /api/judges/:id */
  judgeDetail: (judgeId: string): Promise<ApiJudgeDetailResponse> =>
    apiFetch(`/api/judges/${judgeId}`),

  /** POST /api/judges */
  createJudge: (payload: {
    name: string;
    description: string;
    provider?: string;
    model_name?: string;
    output_type?: "REGRESSION" | "CLASSIFICATION";
    instructions: string;
    min_val?: number;
    max_val?: number;
    min_desc?: string;
    max_desc?: string;
    options?: Array<{ value: string; description: string }>;
    tools?: string[];
    api_key?: string;
    base_url?: string;
  }): Promise<ApiJudgeDetailResponse> =>
    apiFetch("/api/judges", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** POST /api/judges/:id/eval */
  evalJudge: (
    judgeId: string,
    payload: {
      messages: Array<{ role: string; content: string }>;
      properties?: Record<string, unknown>;
      api_key_override?: string;
      base_url_override?: string;
    }
  ): Promise<ApiEvalResponse> =>
    apiFetch(`/api/judges/${judgeId}/eval`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** DELETE /api/judges/:id */
  deleteJudge: (judgeId: string): Promise<{ status: string; judge_id: string; message: string }> =>
    apiFetch(`/api/judges/${judgeId}`, {
      method: "DELETE",
    }),

  // ── Datasets ───────────────────────────────────────────────────────────────

  /** GET /api/datasets?page_size=N&page=N&q=X */
  datasets: (params?: { page_size?: number; page?: number; q?: string }): Promise<ApiDatasetsResponse> => {
    const qs = new URLSearchParams();
    if (params?.page_size != null) qs.set("page_size", String(params.page_size));
    if (params?.page != null) qs.set("page", String(params.page));
    if (params?.q) qs.set("q", params.q);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/datasets${query}`);
  },

  /** GET /api/datasets/:id */
  datasetDetail: (datasetId: string): Promise<ApiDatasetDetailResponse> =>
    apiFetch(`/api/datasets/${datasetId}`),

  /** POST /api/datasets */
  createDataset: (payload: { name: string; description: string }): Promise<ApiDatasetDetailResponse> =>
    apiFetch("/api/datasets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** DELETE /api/datasets/:id */
  deleteDataset: (datasetId: string): Promise<{ status: string; dataset_id: string; message: string }> =>
    apiFetch(`/api/datasets/${datasetId}`, {
      method: "DELETE",
    }),

  /** GET /api/datasets/:id/records */
  datasetRecords: (datasetId: string, params?: { page_size?: number; page?: number }): Promise<ApiDatasetRecordsResponse> => {
    const qs = new URLSearchParams();
    if (params?.page_size != null) qs.set("page_size", String(params.page_size));
    if (params?.page != null) qs.set("page", String(params.page));
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/datasets/${datasetId}/records${query}`);
  },

  /** POST /api/datasets/:id/records */
  createRecord: (
    datasetId: string,
    payload: {
      messages: Array<{ role: string; content: string }>;
      expected?: string | undefined;
      difficulty?: string | undefined;
      properties?: Record<string, unknown> | undefined;
    }
  ): Promise<ApiCreateRecordResponse> =>
    apiFetch(`/api/datasets/${datasetId}/records`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  /** POST /api/datasets/:id/export */
  exportDataset: (datasetId: string): Promise<ApiExportDatasetResponse> =>
    apiFetch(`/api/datasets/${datasetId}/export`, {
      method: "POST",
    }),




  // ── Events ─────────────────────────────────────────────────────────────────

  /** POST /api/events/search */
  searchEvents: (payload?: {
    search_params?: Record<string, unknown>;
    cursor?: string;
    page_size?: number;
    environment?: string | undefined;
  }): Promise<ApiEventsResponse> => {
    const qs = new URLSearchParams();
    if (payload?.page_size != null) qs.set("page_size", String(payload.page_size));
    if (payload?.environment) qs.set("environment", payload.environment);
    const query = qs.toString() ? `?${qs}` : "";
    return apiFetch(`/api/events/search${query}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        search_params: payload?.search_params,
        cursor: payload?.cursor,
      }),
    });
  },

  /** GET /api/events/:id */
  eventDetail: (eventId: string): Promise<{ status: string; event: Record<string, unknown> }> =>
    apiFetch(`/api/events/${eventId}`),

  // ── Batch Evaluation & Codestral Remediation ──────────────────────────────

  /** POST /api/evaluations/batch */
  runBatchEvaluation: (params: {
    count?: number;
    service_name?: string;
    status?: string;
    target_trace_id?: string;
    selected_judge_ids?: string[];
    selected_detector_ids?: string[];
    evaluation_packages?: string[];
  }): Promise<ApiBatchEvaluationResponse> =>
    apiFetch<ApiBatchEvaluationResponse>("/api/evaluations/batch", {
      method: "POST",
      body: JSON.stringify({
        count: params.count ?? 10,
        service_name: params.service_name || undefined,
        status: params.status || undefined,
        target_trace_id: params.target_trace_id || undefined,
        selected_judge_ids: params.selected_judge_ids || undefined,
        selected_detector_ids: params.selected_detector_ids || undefined,
        evaluation_packages: params.evaluation_packages || undefined,
      }),
    }),

  /** GET /api/agents */
  fetchAgentsList: (pageSize = 50): Promise<ApiAgentsListResponse> =>
    apiFetch<ApiAgentsListResponse>(`/api/agents?page_size=${pageSize}`),

  /** GET /api/agents/:agentId */
  fetchAgentConfig: (agentId: string): Promise<ApiAgentConfig> =>
    apiFetch<ApiAgentConfig>(`/api/agents/${encodeURIComponent(agentId)}`),

  // ── GitOps & Auto-Fix Remediation (HITL 2-Phase Pipeline) ─────────────────

  /** POST /api/gitops/propose-fix — Phase 1 (read-only) */
  proposeGitOpsFix: (payload: ApiProposeFixRequest): Promise<ApiProposeFixResponse> =>
    apiFetch<ApiProposeFixResponse>("/api/gitops/propose-fix", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** POST /api/gitops/verify-fix — Phase 2.5 (local sandbox test verification) */
  verifyGitOpsFix: (payload: ApiVerifyFixRequest): Promise<ApiVerifyFixResponse> =>
    apiFetch<ApiVerifyFixResponse>("/api/gitops/verify-fix", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** POST /api/gitops/apply-fix — Phase 2 (human-approved) */
  applyGitOpsFix: (payload: ApiApplyFixRequest): Promise<ApiApplyFixResponse> =>
    apiFetch<ApiApplyFixResponse>("/api/gitops/apply-fix", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** POST /api/gitops/generate-pr — Generate PR from dev to main */
  generateGitOpsPr: (payload: ApiGeneratePrRequest): Promise<ApiGeneratePrResponse> =>
    apiFetch<ApiGeneratePrResponse>("/api/gitops/generate-pr", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** POST /api/gitops/bulk-apply-fix — Commits N fixes to dev then opens ONE bundled PR */
  bulkApplyGitOpsFix: (payload: ApiBulkApplyFixRequest): Promise<ApiBulkApplyFixResponse> =>
    apiFetch<ApiBulkApplyFixResponse>("/api/gitops/bulk-apply-fix", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** POST /api/gitops/batch-propose — Consolidated Cloud Agent multi-error propose */
  batchProposeGitOpsFix: (payload: ApiBatchProposeFixRequest): Promise<ApiBatchProposeFixResponse> =>
    apiFetch<ApiBatchProposeFixResponse>("/api/gitops/batch-propose", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** GET /api/gitops/agent-status */
  gitOpsAgentStatus: (): Promise<ApiFixAgentStatus> =>
    apiFetch<ApiFixAgentStatus>("/api/gitops/agent-status"),

  /** GET /api/gitops/agent-status (the duplicate /api/gitops/status route was removed) */
  gitOpsStatus: (): Promise<ApiFixAgentStatus> =>
    apiFetch<ApiFixAgentStatus>("/api/gitops/agent-status"),
} as const;


export interface ApiFiltersResponse {
  status: string;
  /** "unset" stands for traces recorded without an environment */
  environments: string[];
  models: string[];
}

export interface ApiEventsResponse {
  status: string;
  count: number;
  events: Array<Record<string, unknown>>;
  cursor?: string | null;
  source?: string;
}



// ── Judge & Provider Types ───────────────────────────────────────────────────

export interface ApiProviderModel {
  id: string;
  name: string;
  description?: string;
}

export interface ApiProviderInfo {
  id: string;
  name: string;
  badge_color: string;
  env_key_name: string;
  default_base_url: string;
  models: ApiProviderModel[];
  supports_custom_models: boolean;
  api_key_configured: boolean;
  base_url_configured?: string;
}

export interface ApiProvidersResponse {
  status: string;
  count: number;
  providers: ApiProviderInfo[];
}

export interface ApiJudgeOutput {
  type: "REGRESSION" | "CLASSIFICATION";
  min?: number;
  max?: number;
  min_description?: string;
  max_description?: string;
  options?: Array<{ value: string; description: string }>;
}

export interface ApiJudge {
  id: string;
  name: string;
  description: string;
  provider?: string;
  model_name: string;
  base_url?: string;
  is_custom_provider?: boolean;
  output: ApiJudgeOutput;
  instructions: string;
  tools?: string[];
  created_at?: string;
  updated_at?: string;
}

export interface ApiTokenDetector {
  id: string;
  code: string;
  name: string;
  label: string;
  category: string;
  type: string;
  description: string;
  trigger_condition: string;
  waste_model: string;
  remediation_style: string;
  auto_fixable: boolean;
}

export interface ApiDetectorsListResponse {
  status: string;
  count: number;
  detectors: ApiTokenDetector[];
}

export interface ApiJudgesResponse {
  status: string;
  count: number;
  judges: ApiJudge[];
}

export interface ApiJudgeDetailResponse {
  status: string;
  judge: ApiJudge;
}

export interface ApiEvalResponse {
  status: string;
  judge_id: string;
  evaluation: {
    label?: string;
    score?: number;
    reasoning?: string;
    raw?: Record<string, unknown>;
  };
}


// ── Dataset Types ──────────────────────────────────────────────────────────────

export interface ApiDataset {
  id: string;
  name: string;
  description: string;
  created_at?: string;
  updated_at?: string;
  owner_id?: string;
  workspace_id?: string;
  nb_records?: number;
}

export interface ApiDatasetsResponse {
  status: string;
  count: number;
  datasets: ApiDataset[];
}

export interface ApiDatasetDetailResponse {
  status: string;
  dataset: ApiDataset;
}

export interface ApiDatasetRecord {
  id: string;
  dataset_id: string;
  created_at?: string;
  source?: string;
  payload?: {
    messages?: Array<{ role: string; content: string }>;
    [key: string]: unknown;
  };
  properties?: Record<string, unknown>;
}

export interface ApiDatasetRecordsResponse {
  status: string;
  dataset_id: string;
  count: number;
  records: ApiDatasetRecord[];
}

export interface ApiCreateRecordResponse {
  status: string;
  dataset_id: string;
  record: ApiDatasetRecord;
}

export interface ApiExportDatasetResponse {
  status: string;
  dataset_id: string;
  export: {
    url?: string;
    file_id?: string;
    [key: string]: unknown;
  };
}

export interface ApiEvaluateWorkflowResponse {
  status: string;
  execution_id: string;
  judge_id: string;
  evaluation: {
    status?: string;
    output?: {
      type?: string;
      value?: string | number;
      label?: string;
      score?: number;
      explanation?: string;
      reasoning?: string;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
}

export interface ApiTraceEvaluationItem {
  judge_id: string;
  judge_name: string;
  output_type: string;
  evaluation?: {
    status?: string;
    answer?: string;
    output?: {
      type?: string;
      value?: string | number;
      label?: string;
      score?: number;
      explanation?: string;
      reasoning?: string;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  error?: string;
}

export interface ApiEvaluateTraceSuiteResponse {
  status: string;
  trace_id: string;
  total_judges_evaluated: number;
  evaluations: ApiTraceEvaluationItem[];
}

export async function evaluateTraceSuite(traceId: string, judgeIds?: string[]): Promise<ApiEvaluateTraceSuiteResponse> {
  return apiFetch<ApiEvaluateTraceSuiteResponse>(`/api/traces/${encodeURIComponent(traceId)}/eval`, {
    method: "POST",
    body: JSON.stringify({ judge_ids: judgeIds }),
  });
}

// ─────────────────────────────────────────────────────────────────────────────
// Batch Evaluation & Codestral Remediation Types
// ─────────────────────────────────────────────────────────────────────────────

export interface ApiJudgeEvaluationVerdict {
  judge_id: string;
  judge_name: string;
  verdict: string | number;
  analysis?: string;
  /** Scorer version that gave the verdict (scan verdicts) */
  judge_version?: number | null;
  /** "scan": judged during the scan; "live_eval": reused from a Mistral live eval */
  verdict_source?: "scan" | "live_eval";
  status?: string;
  error?: string;
  /** "token_efficiency" for deterministic token detectors */
  category?: string;
}

export interface ApiBatchTraceReport {
  execution_id: string;
  /** Raw trace id (the execution id can be a business id such as a claim id) */
  trace_id?: string | null;
  root_span: string;
  status: string;
  duration_ms: number;
  is_anomaly: boolean;
  trigger_type: string;
  prerequisites_assembled: boolean;
  judges_evaluated: number;
  evaluation_summary: ApiJudgeEvaluationVerdict[];
}

export interface ApiRemediationPatchProposal {
  summary?: string;
  field_to_modify?: string;
  original_snippet?: string | null;
  proposed_snippet?: string;
  rationale?: string;
}

export interface ApiRemediationCard {
  anomaly_detected: boolean;
  trace_id: string;
  failing_component: string;
  failing_span_id: string;
  anomaly_category: string;
  target_agent_id?: string | null;
  target_agent_name?: string;
  diagnosis: {
    summary: string;
    root_cause: string;
    actionable_suggestion: string;
  };
  patch_proposal?: ApiRemediationPatchProposal;
  patch_type: string;
  preventative_measures: string[];
}

export interface ApiBatchEvaluationResponse {
  status: string;
  total_traces_scanned: number;
  total_anomalies_detected: number;
  batch_trace_reports: ApiBatchTraceReport[];
  remediation_cards: ApiRemediationCard[];
}

export interface ApiAgentConfig {
  id: string;
  name: string;
  description?: string;
  model: string;
  instructions: string;
  tools: any[];
  temperature?: number;
  version?: number;
  created_at?: string;
  updated_at?: string;
}

export interface ApiAgentsListResponse {
  count: number;
  next_page_token?: string | null;
  agents: ApiAgentConfig[];
}

export async function runBatchEvaluation(params: {
  count?: number;
  service_name?: string;
  status?: string;
  target_trace_id?: string;
  selected_judge_ids?: string[];
  selected_detector_ids?: string[];
  evaluation_packages?: string[];
}): Promise<ApiBatchEvaluationResponse> {
  return apiFetch<ApiBatchEvaluationResponse>("/api/evaluations/batch", {
    method: "POST",
    body: JSON.stringify({
      count: params.count ?? 10,
      service_name: params.service_name || undefined,
      status: params.status || undefined,
      target_trace_id: params.target_trace_id || undefined,
      selected_judge_ids: params.selected_judge_ids || undefined,
      selected_detector_ids: params.selected_detector_ids || undefined,
      evaluation_packages: params.evaluation_packages || undefined,
    }),
  });
}

export async function fetchAgentsList(pageSize = 50): Promise<ApiAgentsListResponse> {
  return apiFetch<ApiAgentsListResponse>(`/api/agents?page_size=${pageSize}`);
}

export async function fetchAgentConfig(agentId: string): Promise<ApiAgentConfig> {
  return apiFetch<ApiAgentConfig>(`/api/agents/${encodeURIComponent(agentId)}`);
}

// ─────────────────────────────────────────────────────────────────────────────
// GitOps & Auto-Fix Remediation Types & Functions (HITL 2-Phase Pipeline)
// ─────────────────────────────────────────────────────────────────────────────

/** Phase 1 request: propose a fix (read-only — no GitHub writes) */
export interface ApiProposeFixRequest {
  trace_id: string;
  failing_component: string;
  anomaly_category?: string;
  eval_summary?: ApiJudgeEvaluationVerdict[];
  prerequisites?: Record<string, unknown>;
  target_repo?: string;
  custom_file_path?: string;
  target_agent_id?: string | null;
  /** Where the finding came from; recorded in Auto-Fix history */
  source?: FixSource;
}

/** Code fix block returned in a proposal */
export interface ApiCodeFix {
  before: string;
  after: string;
  diff?: string;
  description: string;
}

/** Phase 1 response: the agent's patch proposal for human review */
export interface ApiProposeFixResponse {
  phase: "proposal";
  root_cause: string;
  /** The remediation agent's fix directive in plain words */
  verbal_fix?: string;
  patch_type: string;
  target_file: string;
  code_fix: ApiCodeFix;
  pr_title: string;
  pr_summary: string;
  trace_id?: string;
  failing_component?: string;
  target_repo?: string;
  target_agent_id?: string | null;
  target_agent_name?: string;
  initial_agent_version?: number;
  agent_version?: number;
  agent_model?: string;
  /** Route A: id of the agent instruction fix record (see /api/agent-fix) */
  agent_fix_id?: string;
  variants?: ApiAgentFixVariant[];
  original_instructions?: string;
  agent_update_applied?: boolean;
  callable_metadata?: Record<string, unknown>;
  /** Repo functions on the failing stack trace: candidates for allowed_targets */
  suggested_targets?: FixTarget[];
  /** Most functions one fix may touch, the main target included */
  max_targets?: number;
  /** Short view of the trace data the pytest engine reproduces the defect from (Route B) */
  replay_summary?: ApiReplaySummary;
  verbal_diagnosis?: string;
  remediation_recommendation?: string;
  anomaly_category?: string;
  /** Auto-Fix history record this proposal was recorded in (code fixes only) */
  history_id?: string;
  error?: string;
  raw_output?: string;
}

/** Apply (human-approved): commits the files of a verified run (fix + regression test) to dev */
export interface ApiApplyFixRequest {
  trace_id: string;
  failing_component: string;
  /** run_id returned by verify-fix */
  verification_run_id: string;
  /** Required for runs at level unverified_patch: a person reviewed the diff */
  reviewed_unverified?: boolean;
  proposal?: Partial<ApiProposeFixResponse>;
  target_repo?: string;
  anomaly_category?: string;
  source?: FixSource;
}

/** Phase 2.5 Verification Check detail */
export interface ApiInputSetResult {
  input_set_id: number | string;
  description: string;
  scenario_rationale?: string;
  passed: boolean;
  error?: string | null;
  traceback?: string;
  return_value?: Record<string, unknown> | unknown[] | string | null;
  duration_s?: number;
}

export interface ApiVerifyFixCheck {
  check: string;
  name?: string;
  passed: boolean;
  detail?: string;
  exit_code?: number;
  command?: string;
  duration_seconds?: number;
  stdout?: string;
  stderr?: string;
  combined_logs?: string;
  input_set_results?: ApiInputSetResult[];
  function_name?: string;
  module_path?: string;
}

/** Trace replay preview (what the reproduction test is built from) */
export interface ApiReplaySummary {
  trace_id?: string;
  failing_span?: string | null;
  failing_span_ms?: number | null;
  exception?: string | null;
  exception_location?: { file?: string; line?: number; function?: string } | null;
  has_stacktrace?: boolean;
  inputs_excerpt?: string | null;
  llm_call_count?: number;
  tool_call_count?: number;
  last_llm_output_excerpt?: string | null;
  slowest_child?: { name: string; kind: string; duration_ms: number; status: string } | null;
  latency_type?: string | null;
  notes?: string[];
}

/** One accepted test of a verification run: its result before and after the patch */
export interface ApiVerificationTest {
  nodeid: string;
  role: "repro" | "context" | string;
  before?: string | null;
  after?: string | null;
}

/** One deterministic gate the patch had to pass */
export interface ApiVerificationGate {
  gate: string;
  name: string;
  passed: boolean;
  skipped?: boolean | undefined;
  detail?: string | undefined;
}

export interface ApiCalibration {
  status?: "reproduced" | "not_reproduced" | "invalid" | string;
  kind?: "crash" | "logic" | "latency" | string;
  repro_ids?: string[];
  context_ids?: string[];
  discarded?: Array<{ nodeid: string; role: string; reason: string }>;
}

export type ApiVerificationLevel = "reproduced_and_fixed" | "unverified_patch" | "failed";

/** Verify a proposed code fix with the pytest engine (Route B) */
/** One function the fixer may edit */
export interface FixTarget {
  file: string;
  function: string;
}

export interface ApiVerifyFixRequest {
  target_file: string;
  failing_component: string;
  trace_id: string;
  root_cause?: string;
  actionable_fix?: string;
  verbal_diagnosis?: string;
  anomaly_category?: string;
  patch_type?: string;
  callable_metadata?: Record<string, unknown> | undefined;
  /** Verify on top of an earlier, not yet applied run of the same file */
  stack_on_run_id?: string | null | undefined;
  /** Let the fixer edit `allowed_targets` as well as the main target */
  allow_multi_target?: boolean;
  allowed_targets?: FixTarget[];
  /** The proposal's code_fix, kept in history */
  code_fix?: { before?: string; after?: string; description?: string };
  source?: FixSource;
}

/**
 * Verification result. Verification never commits: `run_id` is what apply-fix commits.
 * `overall_passed` is true only for reproduced_and_fixed; `patch_ready` also covers
 * unverified_patch (committable after a person reviews the diff).
 */
export interface ApiRoutingAttempt {
  role: string;
  attempt: number;
  model: string;
  model_id?: string | null;
  thinking?: string | null;
  duration_s?: number | null;
  tokens?: {
    input_tokens?: number;
    output_tokens?: number;
    cached_input_tokens?: number;
    total_tokens?: number;
  } | null;
  rate_limited?: boolean;
}

export interface ApiRoutingInfo {
  mode: "off" | "shadow" | "on" | string;
  defect_class?: "simple" | "complex" | string | null;
  reason?: string | null;
  used_judge?: boolean;
  used_fallback?: boolean;
  judge_model?: string | null;
  judge_attempts?: { model: string; ok: boolean; detail: string }[];
  latency_ms?: number | null;
  error?: string | null;
  attempts?: ApiRoutingAttempt[];
}

export interface ApiVerifyFixResponse {
  run_id?: string | null;
  overall_passed: boolean;
  patch_ready?: boolean;
  needs_review?: boolean;
  verification_level?: ApiVerificationLevel | string;
  verification_label?: string;
  /** Notes for the reviewer, e.g. a fix next to a shared helper other code also calls */
  warnings?: string[];
  duration_ms: number;
  target_file: string;
  resolved_file?: string;
  failing_component?: string;
  function_name?: string;
  module_path?: string;
  attempts?: number;
  toolchain?: string;
  toolchain_error?: string | null;
  checks: ApiVerifyFixCheck[];
  gates?: ApiVerificationGate[];
  tests?: ApiVerificationTest[];
  calibration?: ApiCalibration;
  replay_summary?: ApiReplaySummary;
  routing?: ApiRoutingInfo | null;
  test_file?: string | null;
  test_code?: string | null;
  combined_logs?: string;
  summary_text?: string;
  ai_summary?: string;
  input_set_results?: ApiInputSetResult[];
  unified_diff?: string;
  patched_code?: string;
  error?: string | null;
}

/** Apply response: the commit on dev (open the PR with generate-pr) */
export interface ApiApplyFixResponse {
  phase: "applied";
  branch: string;
  target_file: string;
  commit_sha?: string;
  files?: string[];
  local_files_written?: string[];
  notes?: string[];
  verification_run_id?: string;
  verification_level?: ApiVerificationLevel | string;
  /** PR-body section with this run's evidence */
  pr_section?: string;
  pr_url?: string;
  pr_number?: number;
  pr_title?: string;
  trace_id?: string;
  failing_component?: string;
  history_id?: string;
  error?: string;
}

export interface ApiGeneratePrRequest {
  target_repo?: string;
  pr_title: string;
  pr_body: string;
  /** Verified runs whose evidence (tests before/after, gates) is appended to the body */
  verification_run_ids?: string[];
}

export interface ApiGeneratePrResponse {
  pr_url: string;
  pr_number: number;
  pr_title: string;
  /** History records moved to "PR open": every committed fix on dev is in this PR */
  history_ids?: string[];
  error?: string;
}

/** unknown: GitHub reports no checks for the commit */
export type PrCiState = "success" | "failure" | "pending" | "unknown";

export interface PrCiStatusResponse {
  repo: string;
  pr_number: number | null;
  sha: string;
  status: PrCiState;
  check_runs: {
    name: string | null;
    status: string | null;
    conclusion: string | null;
    html_url: string | null;
  }[];
  statuses: { context: string | null; state: string | null; target_url: string | null }[];
}

export async function fetchPrCiStatus(
  prNumber: number,
  repo?: string | null,
): Promise<PrCiStatusResponse> {
  const qs = new URLSearchParams({ pr_number: String(prNumber) });
  if (repo) qs.set("target_repo", repo);
  return apiFetch<PrCiStatusResponse>(`/api/gitops/pr-status?${qs}`);
}

/** Fix Agent + GitHub connectivity status */
export interface ApiFixAgentStatus {
  status: "ready" | "partial" | "error";
  agent_id?: string;
  agent_name?: string;
  model?: string;
  connector_id?: string;
  target_repo?: string;
  tools?: unknown[];
  pat_configured?: boolean;
  repo_accessible?: boolean;
  default_branch?: string;
  fix_agent?: {
    status: string;
    agent_id?: string;
    agent_name?: string;
    model?: string;
  };
  error?: string | null;
}

// Backwards-compatible alias
export type ApiGitOpsStatusResponse = ApiFixAgentStatus;
export type ApiGitOpsApplyFixRequest = ApiProposeFixRequest;
export type ApiGitOpsApplyFixResponse = ApiApplyFixResponse;

// ── Batch Auto-Fix Pipeline Types ──────────────────────────────────────────

export interface ApiBatchErrorSpec {
  trace_id: string;
  failing_component: string;
  anomaly_category?: string;
  eval_summary?: ApiJudgeEvaluationVerdict[] | Array<Record<string, unknown>>;
  prerequisites?: Record<string, unknown>;
  custom_file_path?: string;
  target_agent_id?: string | null;
}

export interface ApiBatchProposeFixRequest {
  errors: ApiBatchErrorSpec[];
  target_repo?: string;
  batch_size?: number;
  source?: FixSource;
}

export interface ApiBatchProposeFixResponse {
  status: "completed" | "partial" | "failed";
  total_errors: number;
  batch_count: number;
  proposals: ApiProposeFixResponse[];
}

// ── API Functions ─────────────────────────────────────────────────────────────

/** Phase 1: Propose a fix (read-only) */
export async function proposeGitOpsFix(
  payload: ApiProposeFixRequest
): Promise<ApiProposeFixResponse> {
  return apiFetch<ApiProposeFixResponse>("/api/gitops/propose-fix", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Consolidated Cloud Agent multi-error propose */
export async function batchProposeGitOpsFix(
  payload: ApiBatchProposeFixRequest
): Promise<ApiBatchProposeFixResponse> {
  return apiFetch<ApiBatchProposeFixResponse>("/api/gitops/batch-propose", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** NDJSON events streamed by verify-fix-stream */
export interface VibeStreamEvent {
  type: "step" | "log" | "replay" | "test_result" | "code_patch" | "gate" | "done" | "error";
  step?: number;
  title?: string;
  detail?: string;
  status?: string;
  kind?: string;
  message?: string;
  /** replay */
  summary?: ApiReplaySummary;
  /** test_result: phase "before" (unpatched, calibration) or "after" (patched) */
  phase?: "before" | "after";
  nodeid?: string;
  role?: string;
  valid?: boolean;
  passed?: boolean;
  /** gate */
  gate?: string;
  name?: string;
  skipped?: boolean;
  /** code_patch */
  target_file?: string;
  unified_diff?: string;
  patched_code?: string;
  attempt?: number;
  error?: string;
  result?: ApiVerifyFixResponse;
}

/** Phase 2.5: Verify fix locally in isolated sandbox */
export async function verifyGitOpsFix(
  payload: ApiVerifyFixRequest
): Promise<ApiVerifyFixResponse> {
  return apiFetch<ApiVerifyFixResponse>("/api/gitops/verify-fix", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * POSTs `payload` and reads the NDJSON response, calling `onEvent` for every line.
 * Throws with the server's `detail` when the request itself fails.
 */
async function postNdjsonStream<E>(
  path: string,
  payload: unknown,
  onEvent: (event: E) => void,
  errorLabel: string
): Promise<void> {
  const res = await request(path, { method: "POST", body: JSON.stringify(payload) }, errorLabel);

  if (!res.body) {
    throw new Error("ReadableStream not supported by browser response.");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  const emit = (line: string) => {
    if (!line.trim()) return;
    try {
      onEvent(JSON.parse(line) as E);
    } catch (err) {
      console.warn("Failed to parse stream event:", line, err);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    lines.forEach(emit);
  }
  emit(buffer);
}

/** Phase 2.5 Streaming: Verify fix locally and stream live events & logs */
export async function verifyGitOpsFixStream(
  payload: ApiVerifyFixRequest,
  onEvent: (event: VibeStreamEvent) => void
): Promise<ApiVerifyFixResponse> {
  let finalResult: ApiVerifyFixResponse | null = null;
  await postNdjsonStream<VibeStreamEvent>(
    "/api/gitops/verify-fix-stream",
    payload,
    (ev) => {
      onEvent(ev);
      if (ev.type === "done" && ev.result) {
        finalResult = ev.result;
      }
    },
    "Verification stream error"
  );

  if (!finalResult) {
    throw new Error("Verification stream completed without a final result payload.");
  }

  return finalResult;
}

/** Phase 2: Apply an approved fix (commits directly to dev branch) */
export async function applyGitOpsFix(
  payload: ApiApplyFixRequest
): Promise<ApiApplyFixResponse> {
  return apiFetch<ApiApplyFixResponse>("/api/gitops/apply-fix", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Phase 3: Open a PR from dev -> main (call after apply-fix) */
export async function generateGitOpsPr(
  payload: ApiGeneratePrRequest
): Promise<ApiGeneratePrResponse> {
  return apiFetch<ApiGeneratePrResponse>("/api/gitops/generate-pr", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Bulk Apply types */
export interface ApiBulkFixItem {
  trace_id: string;
  failing_component: string;
  /** run_id returned by verify-fix for this fix */
  verification_run_id: string;
  reviewed_unverified?: boolean;
  proposal?: Record<string, unknown>;
  anomaly_category?: string | undefined;
}

export interface ApiBulkApplyFixRequest {
  fixes: ApiBulkFixItem[];
  target_repo?: string;
  pr_title?: string;
}

export interface ApiBulkApplyFixResponse {
  phase: "bulk_applied";
  fixes_total: number;
  fixes_committed: number;
  fixes_failed?: number;
  commits: Array<Record<string, unknown>>;
  pr_url?: string;
  pr_number?: number;
  pr_title?: string;
  pr_error?: string;
}

/** Bulk Apply: commits N fixes to dev then opens ONE PR with a combined body */
export async function bulkApplyGitOpsFix(
  payload: ApiBulkApplyFixRequest
): Promise<ApiBulkApplyFixResponse> {
  return apiFetch<ApiBulkApplyFixResponse>("/api/gitops/bulk-apply-fix", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Get Fix Agent and GitHub repo readiness status */
export async function fetchGitOpsAgentStatus(): Promise<ApiFixAgentStatus> {
  return apiFetch<ApiFixAgentStatus>("/api/gitops/agent-status");
}

/** Alias for backwards compatibility */
export async function fetchGitOpsStatus(): Promise<ApiFixAgentStatus> {
  return apiFetch<ApiFixAgentStatus>("/api/gitops/agent-status");
}


// ── Token Efficiency Agent Types & API Methods ──────────────────────────────

export interface ApiTokenFinding {
  finding_id: string;
  finding_type:
    | "RUNAWAY_RETRIES"
    | "FAILED_EXECUTIONS"
    | "EXPENSIVE_PROMPT"
    | "REDUNDANT_CALLS"
    | "OVER_PROVISIONED_MODEL"
    | "CONTEXT_GROWTH_LEAK"
    | "TOOL_CALL_AMPLIFICATION"
    | "CACHE_COLLAPSE";
  subtype: "FINDING" | "OBSERVATION";
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  confidence: number;
  title: string;
  affected_component: string;
  affected_spans: number;
  affected_traces: number;
  wasted_tokens: number;
  total_tokens_consumed?: number | null;
  token_p50?: number | null;
  token_p90?: number | null;
  token_p95?: number | null;
  p95_p50_ratio?: number | null;
  token_role_breakdown?: Record<string, number> | null;
  projection_basis: string;
  evidence: Record<string, any>;
  remediation_hint: string;
  related_findings: string[];
  auto_fixable: boolean;
  created_at: string;
}

export interface ApiWorkflowSummary {
  workflow_name: string;
  total_tokens: number;
  wasted_tokens: number;
  waste_pct: number;
  execution_count: number;
  finding_count: number;
  sample_trace_id: string | null;
  /** sum of the detectors' estimates before capping at the workflow's measured tokens */
  estimated_wasted_tokens?: number;
  /** true when the estimates exceeded the measured tokens and were capped */
  waste_capped?: boolean;
}

export interface ApiTokenBreakdown {
  /** sum of every finding's estimate, before capping at measured tokens */
  estimated_wasted_tokens?: number;
  window: string;
  total_tokens_analyzed: number;
  total_wasted_tokens: number;
  efficiency_score_pct: number;
  tokens_per_execution_p50: number;
  total_spans_analyzed: number;
  llm_spans_count: number;
  tokens_by_model: Record<string, number>;
  tokens_by_agent: Record<string, number>;
  tokens_by_workflow: Record<string, number>;
  top_workflows_by_waste: ApiWorkflowSummary[];
  token_time_series: Array<{
    timestamp: string;
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
  }>;
  findings_summary: Record<string, number>;
  sampling_notice: string;

  // Advanced Token Behavior KPIs
  cache_hit_rate_pct?: number | null;
  cache_read_tokens?: number;
  cache_creation_tokens?: number;
  avg_tokens_per_turn?: number | null;
  subagent_token_ratio_pct?: number | null;
  orchestrator_tokens?: number;
  subagent_tokens?: number;
}

export interface ApiTokenFindingsList {
  findings: ApiTokenFinding[];
  total_findings: number;
  total_wasted_tokens: number;
  sampling_notice: string;
}

export interface ApiTokenSpanTreeNode {
  span_id: string;
  parent_span_id?: string | null;
  trace_id: string;
  name: string;
  kind: string;
  status: "ok" | "error";
  start_ms: number;
  duration_ms: number;
  model?: string | null;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  wasted_tokens?: number;
  agent_name?: string | null;
  tool_name?: string | null;
  error_message?: string | null;
  prompt_snippet?: string | null;
  finding_ids: string[];
  finding_types: string[];
  attributes: Record<string, any>;
  children: ApiTokenSpanTreeNode[];
}

export interface ApiTraceTokenDeepDiveResponse {
  query_id: string;
  resolved_trace_id: string;
  execution_id?: string | null;
  workflow_name: string;
  status: "ok" | "error";
  total_spans: number;
  total_duration_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  wasted_tokens: number;
  efficiency_score_pct: number;
  findings: ApiTokenFinding[];
  tree: ApiTokenSpanTreeNode[];
  sampling_notice: string;
  /** Set when a failed run has no token findings; explains the failure from its error spans */
  llm_root_cause?: string | null;
}

export interface ApiPinpointedIssueDetail {
  step_index: number;
  finding_id: string;
  finding_type: string;
  severity: string;
  title: string;
  affected_component: string;
  span_id?: string | null;
  span_name?: string | null;
  agent_name?: string | null;
  offset_ms?: number | null;
  duration_ms?: number | null;
  wasted_tokens: number;
  verbal_diagnosis: string;
  verbal_fix: string;
  evidence_summary: Record<string, any>;
}

export interface ApiWorkflowHolisticDiagnosis {
  trace_id: string;
  workflow_name: string;
  status: string;
  total_spans: number;
  total_wasted_tokens: number;
  efficiency_score_pct: number;
  issue_count: number;
  executive_summary: string;
  path_narrative: string;
  pinpointed_issues: ApiPinpointedIssueDetail[];
  unified_verbal_fix: string;
  markdown_report: string;
}

export interface ApiTokenAutoFixBridgeRequest {

  trace_id: string;
  finding_id?: string;
  failing_component?: string;
  anomaly_category?: string;
  target_repo?: string;
  custom_file_path?: string;
  target_agent_id?: string;
}

export interface ApiTokenAutoFixBridgeResponse {
  status: string;
  trace_id: string;
  failing_component: string;
  proposal: Record<string, any>;
  redirect_url: string;
}

export async function fetchTokenBreakdown(window = "7d", limit = 50): Promise<ApiTokenBreakdown> {
  return apiFetch<ApiTokenBreakdown>(`/api/tokens/breakdown?window=${window}&limit=${limit}`);
}

export async function fetchTokenFindings(params?: {
  window?: string;
  type?: string;
  severity?: string;
  workflow?: string;
  agent?: string;
  limit?: number;
}): Promise<ApiTokenFindingsList> {
  const query = new URLSearchParams();
  if (params?.window) query.set("window", params.window);
  if (params?.type) query.set("type", params.type);
  if (params?.severity) query.set("severity", params.severity);
  if (params?.workflow) query.set("workflow", params.workflow);
  if (params?.agent) query.set("agent", params.agent);
  if (params?.limit) query.set("limit", params.limit.toString());
  return apiFetch<ApiTokenFindingsList>(`/api/tokens/findings?${query.toString()}`);
}

export async function fetchTokenFindingDetail(findingId: string): Promise<ApiTokenFinding> {
  return apiFetch<ApiTokenFinding>(`/api/tokens/findings/${findingId}`);
}

export async function fetchTraceTokenFindings(traceId: string): Promise<ApiTraceTokenDeepDiveResponse> {
  return apiFetch<ApiTraceTokenDeepDiveResponse>(`/api/tokens/traces/${traceId}/findings`);
}

export async function bridgeTokenFindingToAutoFix(
  payload: ApiTokenAutoFixBridgeRequest
): Promise<ApiTokenAutoFixBridgeResponse> {
  return apiFetch<ApiTokenAutoFixBridgeResponse>(`/api/tokens/auto-fix`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ─────────────────────────────────────────────────────────────────────────────
// Cluster → AutoFix Bridge
// ─────────────────────────────────────────────────────────────────────────────

export interface ApiClusterAutoFixBridgeRequest {
  trace_id: string;
  cluster_id?: string;
  category?: string;
  issue_type?: string;
  root_cause?: string;
  affected_component?: string;
  flagged_by?: string;
  rule_tags?: string[];
  cluster_label?: string;
  cluster_description?: string;
  target_repo?: string;
  custom_file_path?: string;
  target_agent_id?: string;
}

/** Same shape as ClusterAutoFixBridgeResponse on the backend */
export interface ApiClusterAutoFixBridgeResponse {
  status: string;
  trace_id: string;
  failing_component: string;
  proposal: Record<string, any>;
  redirect_url: string;
}

/**
 * Sends a cluster anomaly trace to the AutoFix pipeline.
 * Calls POST /api/clusters/auto-fix, which runs the Remediation Agent and returns a
 * proposal (diagnosis + replay preview) ready for
 * the AutoFix Studio to render without a second round-trip.
 */
export async function bridgeClusterToAutoFix(
  payload: ApiClusterAutoFixBridgeRequest
): Promise<ApiClusterAutoFixBridgeResponse> {
  return apiFetch<ApiClusterAutoFixBridgeResponse>(`/api/clusters/auto-fix`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}


// ── Auto-Fix history ──────────────────────────────────────────────────────────
// One record per fix. The backend writes records as each step runs; the browser only reads them.

/** Where a finding came from: the judge scan in Auto-Fix Studio, or a bridge from another page. */
export type FixSource = "scan" | "token_efficiency" | "cluster";

export type FixStatus =
  | "proposed"
  | "verification_passed"
  | "verification_failed"
  | "verification_unverified"
  | "committed"
  | "pr_open"
  | "verified_in_prod"
  | "regressed"
  | "applied"
  | "rolled_back"
  | "dismissed"
  | "error";

export interface FixEvent {
  at: string;
  /** proposed, re_proposed, verification_passed, verification_failed, committed, pr_opened, applied, … */
  event: string;
  status: FixStatus;
  actor: string;
  detail: string | null;
}

export interface FixRecord {
  id: string;
  fix_key: string;
  trace_id: string;
  failing_component: string;
  anomaly_category: string;
  /** code: patch to a file in the repo; agent: Route A instruction fix of a Mistral agent */
  route: "code" | "agent";
  source: FixSource;
  status: FixStatus;
  attempts: number;
  /** File path, or "agent:<id>" for Route A */
  target: string | null;
  target_agent_id: string | null;
  patch_type: string | null;
  proposal: {
    summary: string | null;
    root_cause: string | null;
    before: string | null;
    after: string | null;
    truncated: boolean;
  } | null;
  verification: {
    passed: boolean;
    checks_passed?: number;
    checks_total?: number;
    scenarios_passed?: number;
    scenarios_total?: number;
    /** Route B: reproduced_and_fixed, unverified_patch or failed */
    level?: string | null;
    run_id?: string | null;
    reproduced?: boolean;
    test_file?: string | null;
    /** Route A: RECOMMENDED, NEEDS_REVIEW, KEEP_ORIGINAL (or legacy AUTO_APPLY) */
    decision?: string | null;
    winner?: string | null;
    duration_ms?: number | null;
    routing?: ApiRoutingInfo | null;
    detail: string | null;
    at: string;
  } | null;
  commit: {
    repo: string | null;
    branch: string;
    sha: string | null;
    target_file?: string | null;
    files?: string[] | null;
    verification_run_id?: string | null;
    at: string;
  } | null;
  pr: { url: string | null; number: number | null; title: string | null; at: string } | null;
  prod_verification?: {
    checked_at: string;
    pr_merged: boolean;
    merged_at: string | null;
    wait_minutes?: number;
    counted_from?: string | null;
    traces_checked: number;
    matching_failures: number;
    sample_trace_ids: string[];
    verdict: string;
    detail: string | null;
  } | null;
  agent_fix_id: string | null;
  agent_version: { applied_version: number | null; previous_version: number | null } | null;
  dismiss_reason: string | null;
  events: FixEvent[];
  created_at: string;
  updated_at: string;
}

export interface DismissFixRequest {
  trace_id: string;
  failing_component: string;
  anomaly_category?: string | undefined;
  reason?: string | undefined;
}

export async function fetchFixHistory(limit = 1000): Promise<FixRecord[]> {
  return apiFetch<FixRecord[]>(`/api/autofix/history?limit=${limit}`);
}

/** Dismisses the fix's latest record (404 when it has none, 409 when it already shipped). */
export async function dismissFix(payload: DismissFixRequest): Promise<FixRecord> {
  return apiFetch<FixRecord>("/api/autofix/history/dismiss", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** One record's outcome; `prod_verification` is missing when the check failed or did not apply. */
export interface ProdCheckResult {
  record_id: string;
  outcome: string;
  status: FixStatus;
  detail?: string | null;
  prod_verification?: FixRecord["prod_verification"];
}

export interface CheckProdResponse {
  checked: number;
  verified_in_prod: number;
  regressed: number;
  results: ProdCheckResult[];
}

/** Checks one merged fix, or every shipped code fix, against its post-merge traces. */
export async function checkProd(payload: { record_id?: string }): Promise<CheckProdResponse> {
  return apiFetch<CheckProdResponse>("/api/autofix/history/check-prod", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteFixRecord(id: string): Promise<{ deleted: string }> {
  return apiFetch<{ deleted: string }>(`/api/autofix/history/${id}`, { method: "DELETE" });
}

// ── Annotations ───────────────────────────────────────────────────────────────
// A reviewer's rating and note on a judge verdict or a fix card: one per target per user.

export type AnnotationTargetType = "judge_verdict" | "fix_card";
export type AnnotationRating = "agree" | "partial" | "disagree";
export type Verdict = string | number;

/** The verdict as the reviewer rated it, with the exact input the judge read. */
export interface VerdictSnapshot {
  judge_id: string;
  judge_name: string | null;
  /** Scorer version that gave the verdict; a re-run uses the same version */
  judge_version?: number | null;
  verdict: Verdict | null;
  analysis: string | null;
  trace_id: string | null;
  input: string | null;
  /** scan: copied from the batch scan; rebuilt: rebuilt from the trace later */
  input_source: "scan" | "rebuilt" | null;
  input_truncated: boolean;
  captured_at: string;
}

/** The fix card as the reviewer rated it. */
export interface FixCardSnapshot {
  failing_component: string;
  anomaly_category: string | null;
  diagnosis: string | null;
  suggested_fix: string | null;
  target: string | null;
  history_id: string | null;
  captured_at: string;
}

/** The judge's answer when re-run on the saved input plus the reviewer's note. */
export interface JudgeRecheck {
  verdict: Verdict;
  analysis: string;
  judge_name: string | null;
  /** Scorer version the re-run used */
  judge_version?: number | null;
  model: string | null;
  with_note: boolean;
  input_source: "scan" | "rebuilt" | null;
  /** The re-run's verdict differs from the saved one */
  changed: boolean;
  ran_at: string;
  ran_by: string;
}

export interface Annotation<S = VerdictSnapshot | FixCardSnapshot> {
  id: string;
  target_type: AnnotationTargetType;
  /** Execution id (verdict) or trace id (fix card) */
  target_id: string;
  /** Judge id, or "component|category" for a fix card */
  sub_id: string;
  rating: AnnotationRating | null;
  comment: string | null;
  /** The verdict the reviewer thinks is right (Partial or Disagree on a verdict) */
  corrected_verdict: Verdict | null;
  snapshot: S | null;
  recheck: JudgeRecheck | null;
  author: string;
  created_at: string;
  updated_at: string;
}

export interface SaveAnnotationRequest {
  target_type: AnnotationTargetType;
  target_id: string;
  sub_id?: string | undefined;
  rating: AnnotationRating;
  comment?: string | null | undefined;
  corrected_verdict?: Verdict | null | undefined;
  /** Required the first time a verdict is rated */
  verdict?:
    | {
        judge_name: string;
        verdict: Verdict;
        analysis?: string | undefined;
        trace_id?: string | null | undefined;
        judge_version?: number | null | undefined;
      }
    | undefined;
  /** Required for fix cards */
  card?:
    | {
        failing_component: string;
        anomaly_category?: string | undefined;
        diagnosis?: string | undefined;
        suggested_fix?: string | undefined;
        target?: string | undefined;
        history_id?: string | undefined;
      }
    | undefined;
}

export async function fetchAnnotations(limit = 2000): Promise<Annotation[]> {
  return apiFetch<Annotation[]>(`/api/annotations?limit=${limit}`);
}

/** Creates or updates the current user's annotation of the target. */
export async function saveAnnotation(payload: SaveAnnotationRequest): Promise<Annotation> {
  return apiFetch<Annotation>("/api/annotations", { method: "PUT", body: JSON.stringify(payload) });
}

/** Re-runs the judge on the saved input plus the reviewer's note. The original verdict is kept. */
export async function recheckAnnotation(id: string): Promise<Annotation> {
  return apiFetch<Annotation>(`/api/annotations/${id}/recheck`, { method: "POST" });
}

export async function deleteAnnotation(id: string): Promise<{ deleted: string }> {
  return apiFetch<{ deleted: string }>(`/api/annotations/${id}`, { method: "DELETE" });
}

export async function fetchWorkflowBulkDiagnosis(traceId: string): Promise<ApiWorkflowHolisticDiagnosis> {
  return apiFetch<ApiWorkflowHolisticDiagnosis>(`/api/tokens/traces/${traceId}/bulk-diagnosis`);
}

// ─────────────────────────────────────────────────────────────────────────────
// Agent Instruction Fix (Route A): candidate instructions scored on a metric matrix
// ─────────────────────────────────────────────────────────────────────────────

export type AgentFixMode = "matrix" | "dspy";
export type AgentFixDecisionKind = "RECOMMENDED" | "AUTO_APPLY" | "NEEDS_REVIEW" | "KEEP_ORIGINAL";

export interface ApiAgentFixRecommendation {
  variant_id: string;
  label: string;
  strategy?: string | null;
  instructions: string;
  diff: string;
  rationale: string;
  decision: AgentFixDecisionKind;
  recommended_at: string;
}

export interface ApiAgentFixCheck {
  name: string;
  status: "pass" | "warn" | "fail";
  detail: string;
}

export interface ApiAgentFixVariant {
  id: string; // "original" | "A" | "B" | "D"
  label: string;
  strategy: string;
  instructions: string;
  rationale: string;
  diff: string;
  checks: ApiAgentFixCheck[];
  edited: boolean;
}

export interface ApiAgentFixCase {
  case_id: string;
  message: string;
  source: "failing" | "historical" | "synthetic";
  runs: number;
  description: string;
  is_placeholder: boolean;
}

export interface ApiAgentFixGateResult {
  passed: boolean | null; // null = could not be evaluated
  detail: string;
}

export interface ApiAgentFixMetricInfo {
  key: string;
  label: string;
  group: string;
  weight: number;
  source: "llm" | "deterministic";
  description: string;
}

export interface ApiAgentFixGateInfo {
  key: string;
  label: string;
  group: string;
  description: string;
}

export interface ApiAgentFixMatrixVariant {
  id: string;
  label: string;
  scores: Record<string, number | null>;
  gates: Record<string, ApiAgentFixGateResult>;
  weighted_score: number | null;
  metrics_won: number;
  eligible: boolean;
  avg_tokens: number;
  avg_latency_ms: number;
  run_count: number;
  error_count: number;
}

export interface ApiAgentFixMatrix {
  metrics: ApiAgentFixMetricInfo[];
  gates: ApiAgentFixGateInfo[];
  variants: ApiAgentFixMatrixVariant[];
  ranking: string[];
  not_applicable?: string[];
}

export interface ApiAgentFixDecision {
  decision: AgentFixDecisionKind;
  winner: string;
  baseline_score: number;
  winner_score: number;
  improvement: number;
  reasons: string[];
}

export interface ApiAgentFixRun {
  variant_id: string;
  case_id: string;
  run_index: number;
  text: string;
  tool_calls: { name: string; arguments: unknown; error: string | null; is_hallucinated: boolean }[];
  total_tokens: number;
  latency_ms: number;
  error: string | null;
  stopped_at_tool_call: boolean;
  tool_replays: number;
  scores: Record<string, { score: number | null; analysis: string }>;
  defect_resolved: boolean | null;
  defect_analysis: string;
  pii: string[];
  tool_contract_errors: string[];
}

export interface ApiAgentFixEvaluation {
  mode: AgentFixMode;
  metric_groups: string[];
  judge_mode: string;
  inciting_judge: string | null;
  variants: ApiAgentFixVariant[];
  cases: ApiAgentFixCase[];
  runs: ApiAgentFixRun[];
  matrix: ApiAgentFixMatrix;
  decision: ApiAgentFixDecision;
  dspy: { rationale?: string; metric_calls?: number; best_val_score?: number | null } | null;
  duration_ms: number;
  finished_at: string;
}

export interface ApiAgentFixRecord {
  id: string;
  created_at: string;
  status: "proposed" | "evaluating" | "evaluated" | "applied" | "rolled_back" | "failed";
  trace_id: string;
  agent_id: string;
  agent_name: string;
  agent_model: string | null;
  base_version: number | null;
  has_handoffs: boolean;
  tool_names: string[];
  failing_component: string;
  anomaly_category: string;
  root_cause: string;
  original_instructions: string;
  variants: ApiAgentFixVariant[];
  real_cases: ApiAgentFixCase[];
  evaluation: ApiAgentFixEvaluation | null;
  recommendation?: ApiAgentFixRecommendation | null;
  applied: {
    variant_id: string;
    applied_version: number | null;
    previous_version: number | null;
    applied_at: string;
    auto: boolean;
  } | null;
  rolled_back: { at: string; to_version: number | null } | null;
}

export interface ApiAgentFixCatalog {
  groups: string[];
  default_groups: string[];
  metrics: ApiAgentFixMetricInfo[];
  gates: ApiAgentFixGateInfo[];
  auto_apply_margin: number;
  max_metric_drop: number;
  judge_mode: string;
}

export interface ApiProposeAgentFixRequest {
  trace_id: string;
  agent_id: string;
  failing_component: string;
  anomaly_category?: string;
  eval_summary?: ApiJudgeEvaluationVerdict[];
  prerequisites?: Record<string, unknown>;
}

export interface ApiEvaluateAgentFixRequest {
  mode: AgentFixMode;
  metric_groups?: string[];
  variant_overrides?: Record<string, string>;
}

export type AgentFixStreamEvent =
  | { type: "step"; step: string; detail: string }
  | { type: "cases"; cases: (Omit<ApiAgentFixCase, "message"> & { replay_tools: string[] })[] }
  | { type: "variants"; variants: { id: string; label: string; strategy: string; edited: boolean }[] }
  | {
      type: "run";
      completed: number;
      total: number;
      run: {
        variant_id: string;
        case_id: string;
        run_index: number;
        error: string | null;
        defect_resolved: boolean | null;
        tool_calls: string[];
        scores: Record<string, number | null>;
      };
    }
  | { type: "dspy_progress"; metric_calls: number; best_score: number }
  | { type: "matrix"; matrix: ApiAgentFixMatrix }
  | { type: "decision"; decision: ApiAgentFixDecision }
  | { type: "recommended"; recommendation: ApiAgentFixRecommendation }
  | { type: "applied"; applied: ApiAgentFixRecord["applied"] }
  | { type: "done"; record: ApiAgentFixRecord }
  | { type: "error"; error: string };

export async function fetchAgentFixCatalog(): Promise<ApiAgentFixCatalog> {
  return apiFetch<ApiAgentFixCatalog>("/api/agent-fix/catalog");
}

export async function proposeAgentFix(payload: ApiProposeAgentFixRequest): Promise<ApiAgentFixRecord> {
  return apiFetch<ApiAgentFixRecord>("/api/agent-fix/propose", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Saved fixes, newest first, optionally only for one agent and/or trace */
export async function fetchAgentFixes(params: {
  agent_id?: string;
  trace_id?: string;
  limit?: number;
}): Promise<ApiAgentFixRecord[]> {
  const query = new URLSearchParams();
  if (params.agent_id) query.set("agent_id", params.agent_id);
  if (params.trace_id) query.set("trace_id", params.trace_id);
  if (params.limit) query.set("limit", String(params.limit));
  return apiFetch<ApiAgentFixRecord[]>(`/api/agent-fix?${query.toString()}`);
}

export async function fetchAgentFix(fixId: string): Promise<ApiAgentFixRecord> {
  return apiFetch<ApiAgentFixRecord>(`/api/agent-fix/${encodeURIComponent(fixId)}`);
}

/** Runs the metric matrix (or DSPy + matrix) and streams progress; resolves with the updated record. */
export async function evaluateAgentFixStream(
  fixId: string,
  payload: ApiEvaluateAgentFixRequest,
  onEvent: (event: AgentFixStreamEvent) => void
): Promise<ApiAgentFixRecord> {
  let record: ApiAgentFixRecord | null = null;
  let streamError: string | null = null;
  await postNdjsonStream<AgentFixStreamEvent>(
    `/api/agent-fix/${encodeURIComponent(fixId)}/evaluate`,
    payload,
    (ev) => {
      onEvent(ev);
      if (ev.type === "done") record = ev.record;
      if (ev.type === "error") streamError = ev.error;
    },
    "Evaluation stream error"
  );
  if (streamError) throw new Error(streamError);
  if (!record) throw new Error("Evaluation stream ended without a result.");
  return record;
}

export async function applyAgentFix(fixId: string, variantId: string): Promise<ApiAgentFixRecord> {
  return apiFetch<ApiAgentFixRecord>(`/api/agent-fix/${encodeURIComponent(fixId)}/apply`, {
    method: "POST",
    body: JSON.stringify({ variant_id: variantId }),
  });
}

export async function rollbackAgentFix(fixId: string): Promise<ApiAgentFixRecord> {
  return apiFetch<ApiAgentFixRecord>(`/api/agent-fix/${encodeURIComponent(fixId)}/rollback`, {
    method: "POST",
  });
}
