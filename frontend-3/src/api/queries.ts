import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  api,
  type ApiOverviewResponse,
  type ApiTracesResponse,
  type ApiSpansResponse,
  type ApiProjectsResponse,
  type ApiProjectDetailResponse,
  type ApiWorkflowsResponse,
  type ApiWorkflowDetailResponse,
  type ApiWorkflowMetrics,
  type ApiJudgesResponse,
  type ApiDetectorsListResponse,
  type ApiJudgeDetailResponse,
  type ApiProvidersResponse,
  type ApiProviderInfo,
  type ApiDatasetsResponse,
  type ApiDatasetDetailResponse,
  type ApiDatasetRecordsResponse,
  type ApiEventsResponse,
  type ApiFiltersResponse,
  type ApiProposeAgentFixRequest,
  type Annotation,
  type DismissFixRequest,
  type SaveAnnotationRequest,
  applyAgentFix,
  checkProd,
  deleteAnnotation,
  deleteFixRecord,
  dismissFix,
  fetchAgentFixCatalog,
  fetchAnnotations,
  fetchFixHistory,
  fetchPrCiStatus,
  proposeAgentFix,
  recheckAnnotation,
  rollbackAgentFix,
  saveAnnotation,
} from "./client";
import { upsertAnnotation } from "@/lib/annotations";


// ── Query key factory ─────────────────────────────────────────────────────────
export const queryKeys = {
  health:     ["health"] as const,
  overview:   ["overview"] as const,
  providers:  ["judge_providers"] as const,
  detectors:  ["detectors"] as const,
  traces:     (params?: { page_size?: number; service_name?: string; status?: string; environment?: string | undefined; hours?: number | undefined; model?: string | undefined; q?: string | undefined; fresh?: boolean | undefined }) =>
    ["traces", params ?? {}] as const,
  traceDetail: (traceId: string) => ["traces", traceId] as const,
  traceSpans:  (traceId: string) => ["traces", traceId, "spans"] as const,
  projects:    (params?: { hours?: number; environment?: string | undefined }) => ["projects", params ?? {}] as const,
  projectDetail: (projectName: string, params?: { hours?: number; status?: string; environment?: string | undefined }) =>
    ["projects", projectName, params ?? {}] as const,
  workflows:   (params?: { workflow_name?: string; status?: string }) =>
    ["workflows", params ?? {}] as const,
  workflowDetail: (executionId: string) => ["workflows", executionId] as const,
  workflowMetrics: (workflowName: string) => ["workflows", workflowName, "metrics"] as const,
  logs: (params?: { page_size?: number; severity?: string; service_name?: string }) =>
    ["logs", params ?? {}] as const,
  judges: (params?: { type_filter?: string[]; model_filter?: string[]; provider_filter?: string[]; q?: string }) =>
    ["judges", params ?? {}] as const,
  judgeDetail: (judgeId: string) => ["judges", judgeId] as const,
  datasets: (params?: { page_size?: number; page?: number; q?: string }) =>
    ["datasets", params ?? {}] as const,
  datasetDetail: (datasetId: string) => ["datasets", datasetId] as const,
  datasetRecords: (datasetId: string) => ["datasets", datasetId, "records"] as const,
  events: (params?: Record<string, unknown>) => ["events", params ?? {}] as const,
} as const;


// ── Health ────────────────────────────────────────────────────────────────────
export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn:  api.health,
    staleTime: 10_000,
    refetchInterval: 30_000,
    retry: 1,
  });
}

// ── Global filter options (environments + models) ────────────────────────────
export function useFilterOptions() {
  return useQuery<ApiFiltersResponse>({
    queryKey: ["filters"],
    queryFn:  api.filters,
    staleTime: 5 * 60_000,
    retry: 1,
  });
}

// ── Overview (KPIs + charts) ──────────────────────────────────────────────────
export function useOverview(params?: {
  hours?: number;
  model?: string;
  environment?: string | undefined;
  streaming?: boolean;
}) {
  const { hours = 24, model, environment, streaming = true } = params ?? {};
  const overviewParams: { hours?: number; model?: string; environment?: string | undefined } = { hours, environment };
  if (model) overviewParams.model = model;
  return useQuery<ApiOverviewResponse>({
    queryKey:  ["overview", hours, model ?? "all", environment ?? "all"],
    queryFn:   () => api.overview(overviewParams),
    staleTime: 60_000,
    refetchInterval: streaming ? 90_000 : false,
    retry: 2,
  });
}


// ── Trace list ────────────────────────────────────────────────────────────────
export function useTraceList(params?: {
  page_size?: number;
  service_name?: string;
  status?: string;
  environment?: string | undefined;
  hours?: number | undefined;
  model?: string | undefined;
  q?: string | undefined;
  /** bypass the backend trace cache, for the live tail */
  fresh?: boolean | undefined;
  /** polling interval while streaming; defaults to one minute */
  refetchMs?: number;
  streaming?: boolean;
}) {
  const { streaming = true, refetchMs = 60_000, ...apiParams } = params ?? {};
  return useQuery<ApiTracesResponse>({
    placeholderData: (prev) => prev,
    queryKey:  queryKeys.traces(apiParams),
    queryFn:   () => api.traces(apiParams),
    staleTime: Math.min(30_000, refetchMs),
    refetchInterval: streaming ? refetchMs : false,
    retry: 2,
  });
}

// ── Single trace (with embedded spans) ───────────────────────────────────────
export function useTraceDetail(traceId: string | null) {
  return useQuery({
    queryKey:  queryKeys.traceDetail(traceId ?? ""),
    queryFn:   () => api.traceDetail(traceId!),
    enabled:   !!traceId,
    staleTime: 60_000,
    retry: 1,
  });
}

// ── Spans for waterfall ───────────────────────────────────────────────────────
export function useTraceSpans(traceId: string | null) {
  return useQuery<ApiSpansResponse>({
    queryKey:  queryKeys.traceSpans(traceId ?? ""),
    queryFn:   () => api.traceSpans(traceId!),
    enabled:   !!traceId,
    staleTime: 60_000,
    retry: 1,
  });
}

// ── Projects (one per workflow) ───────────────────────────────────────────────
export function useProjects(params?: { hours?: number; environment?: string | undefined; streaming?: boolean }) {
  const { streaming = true, ...apiParams } = params ?? {};
  return useQuery<ApiProjectsResponse>({
    queryKey: queryKeys.projects(apiParams),
    queryFn:  () => api.projects(apiParams),
    staleTime: 30_000,
    refetchInterval: streaming ? 60_000 : false,
    retry: 2,
  });
}

// ── Single project with its traces (workflow runs) ────────────────────────────
export function useProjectDetail(
  projectName: string | null,
  params?: { hours?: number; status?: string; environment?: string | undefined; streaming?: boolean },
) {
  const { streaming = true, ...apiParams } = params ?? {};
  return useQuery<ApiProjectDetailResponse>({
    queryKey: queryKeys.projectDetail(projectName ?? "", apiParams),
    queryFn:  () => api.projectDetail(projectName!, apiParams),
    enabled:  !!projectName,
    staleTime: 30_000,
    refetchInterval: streaming ? 60_000 : false,
    retry: 1,
  });
}

// ── Workflow list ─────────────────────────────────────────────────────────────
export function useWorkflowList(params?: {
  workflow_name?: string;
  status?: string;
  streaming?: boolean;
}) {
  const { streaming = true, ...apiParams } = params ?? {};
  return useQuery<ApiWorkflowsResponse>({
    queryKey: queryKeys.workflows(apiParams),
    queryFn:  () => api.workflows(apiParams),
    staleTime: 30_000,
    refetchInterval: streaming ? 60_000 : false,
    retry: 2,
  });
}

// ── Single workflow execution detail ──────────────────────────────────────────
export function useWorkflowDetail(executionId: string | null) {
  return useQuery<ApiWorkflowDetailResponse>({
    queryKey: queryKeys.workflowDetail(executionId ?? ""),
    queryFn:  () => api.workflowDetail(executionId!),
    enabled:  !!executionId,
    staleTime: 30_000,
    retry: 1,
  });
}

// ── Workflow metrics ──────────────────────────────────────────────────────────
export function useWorkflowMetrics(workflowName: string | null) {
  return useQuery<ApiWorkflowMetrics>({
    queryKey: queryKeys.workflowMetrics(workflowName ?? ""),
    queryFn:  () => api.workflowMetrics(workflowName!),
    enabled:  !!workflowName,
    staleTime: 60_000,
    retry: 1,
  });
}

// ── Log list ──────────────────────────────────────────────────────────────────
export function useLogList(params?: {
  page_size?: number;
  severity?: string;
  service_name?: string;
  streaming?: boolean;
}) {
  const { streaming = true, ...apiParams } = params ?? {};
  return useQuery({
    queryKey: queryKeys.logs(apiParams),
    queryFn:  () => api.logs(apiParams),
    staleTime: 15_000,
    refetchInterval: streaming ? 10_000 : false,
    retry: 2,
  });
}

// ── Judges & Providers hooks ──────────────────────────────────────────────────
export function useJudgeProviders() {
  return useQuery<ApiProvidersResponse>({
    queryKey: queryKeys.providers,
    queryFn:  () => api.judgeProviders(),
    staleTime: 10_000,
    retry: 2,
  });
}

export function useSaveCredentials() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.saveCredentials,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.providers });
      qc.invalidateQueries({ queryKey: ["judges"] });
    },
  });
}

export function useTestProviderCredentials() {
  return useMutation({
    mutationFn: api.testProviderKey,
  });
}

export function useJudgesList(params?: {
  type_filter?: string[];
  model_filter?: string[];
  provider_filter?: string[];
  q?: string;
}) {
  return useQuery<ApiJudgesResponse>({
    queryKey: queryKeys.judges(params),
    queryFn:  () => api.judges(params),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: 2,
  });
}

export function useJudgeDetail(judgeId: string | null) {
  return useQuery<ApiJudgeDetailResponse>({
    queryKey: queryKeys.judgeDetail(judgeId ?? ""),
    queryFn:  () => api.judgeDetail(judgeId!),
    enabled:  !!judgeId,
    staleTime: 60_000,
    retry: 1,
  });
}

export function useDetectorsList() {
  return useQuery<ApiDetectorsListResponse>({
    queryKey: queryKeys.detectors,
    queryFn: () => api.detectors(),
    staleTime: 60_000,
    retry: 2,
  });
}

export function useCreateJudge() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.createJudge,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["judges"] });
      qc.invalidateQueries({ queryKey: queryKeys.providers });
    },
  });
}

export function useEvalJudge() {
  return useMutation({
    mutationFn: ({
      judgeId,
      payload,
    }: {
      judgeId: string;
      payload: {
        messages: Array<{ role: string; content: string }>;
        properties?: Record<string, unknown>;
        api_key_override?: string;
        base_url_override?: string;
      };
    }) => api.evalJudge(judgeId, payload),
  });
}

export function useEvaluateWorkflowExecution() {
  return useMutation({
    mutationFn: ({ executionId, judgeId }: { executionId: string; judgeId: string }) =>
      api.evaluateWorkflowExecution(executionId, judgeId),
  });
}

export function useEvaluateTraceSuite() {
  return useMutation({
    mutationFn: ({ traceId, judgeIds }: { traceId: string; judgeIds?: string[] }) =>
      api.evaluateTraceSuite(traceId, judgeIds),
  });
}



export function useDeleteJudge() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (judgeId: string) => api.deleteJudge(judgeId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["judges"] });
    },
  });
}


// ── Dataset hooks ──────────────────────────────────────────────────────────────
export function useDatasetsList(params?: { page_size?: number; page?: number; q?: string }) {
  return useQuery<ApiDatasetsResponse>({
    queryKey: queryKeys.datasets(params),
    queryFn:  () => api.datasets(params),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: 2,
  });
}

export function useDatasetDetail(datasetId: string | null) {
  return useQuery<ApiDatasetDetailResponse>({
    queryKey: queryKeys.datasetDetail(datasetId ?? ""),
    queryFn:  () => api.datasetDetail(datasetId!),
    enabled:  !!datasetId,
    staleTime: 30_000,
    retry: 1,
  });
}

export function useDatasetRecords(datasetId: string | null) {
  return useQuery<ApiDatasetRecordsResponse>({
    queryKey: queryKeys.datasetRecords(datasetId ?? ""),
    queryFn:  () => api.datasetRecords(datasetId!),
    enabled:  !!datasetId,
    staleTime: 30_000,
    retry: 1,
  });
}

export function useCreateDataset() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.createDataset,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}

export function useDeleteDataset() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (datasetId: string) => api.deleteDataset(datasetId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}

export function useCreateRecord() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      datasetId,
      payload,
    }: {
      datasetId: string;
      payload: {
        messages: Array<{ role: string; content: string }>;
        expected?: string | undefined;
        difficulty?: string | undefined;
        properties?: Record<string, unknown> | undefined;
      };
    }) => api.createRecord(datasetId, payload),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: ["datasets", variables.datasetId, "records"] });
      qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}


export function useExportDataset() {
  return useMutation({
    mutationFn: (datasetId: string) => api.exportDataset(datasetId),
  });
}

// ── Events hooks ───────────────────────────────────────────────────────────────
export function useEventsSearch(
  params?: {
    search_params?: Record<string, unknown>;
    cursor?: string;
    page_size?: number;
  },
  enabled = true,
) {
  return useQuery<ApiEventsResponse>({
    queryKey: queryKeys.events(params?.search_params),
    queryFn: () => api.searchEvents(params),
    enabled,
    staleTime: 10_000,
    refetchInterval: enabled ? 10_000 : false,
    retry: 2,
  });
}

export function useEventDetail(eventId: string | null) {
  return useQuery({
    queryKey: ["events", "detail", eventId ?? ""] as const,
    queryFn: () => api.eventDetail(eventId!),
    enabled: !!eventId,
    staleTime: 60_000,
    retry: 1,
  });
}

// ── Batch Evaluation & Codestral Remediation Hooks ─────────────────────────────

export function useBatchEvaluation() {
  return useMutation({
    mutationFn: (params: {
      count?: number;
      service_name?: string;
      status?: string;
      target_trace_id?: string;
      selected_judge_ids?: string[];
      selected_detector_ids?: string[];
      evaluation_packages?: string[];
    }) => api.runBatchEvaluation(params),
  });
}

export function useAgentsList(pageSize = 50) {
  return useQuery({
    queryKey: ["agents", pageSize],
    queryFn: () => api.fetchAgentsList(pageSize),
    staleTime: 30_000,
  });
}

export function useAgentDetail(agentId: string | null) {
  return useQuery({
    queryKey: ["agent", agentId],
    queryFn: () => api.fetchAgentConfig(agentId!),
    enabled: !!agentId,
    staleTime: 60_000,
  });
}

// ── Agent Instruction Fix (Route A) ──────────────────────────────────────────

export function useAgentFixCatalog() {
  return useQuery({
    queryKey: ["agent-fix", "catalog"],
    queryFn: fetchAgentFixCatalog,
    staleTime: 5 * 60_000,
  });
}

export function useProposeAgentFix() {
  return useMutation({
    mutationFn: (payload: ApiProposeAgentFixRequest) => proposeAgentFix(payload),
  });
}

export function useApplyAgentFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ fixId, variantId }: { fixId: string; variantId: string }) => applyAgentFix(fixId, variantId),
    onSuccess: (record) => {
      qc.invalidateQueries({ queryKey: ["agent", record.agent_id] });
    },
  });
}

export function useRollbackAgentFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (fixId: string) => rollbackAgentFix(fixId),
    onSuccess: (record) => {
      qc.invalidateQueries({ queryKey: ["agent", record.agent_id] });
    },
  });
}


// ── GitOps & Auto-Fix Hooks (HITL 2-Phase Pipeline) ──────────────────────────

export function useGitOpsStatus() {
  return useQuery({
    queryKey: ["gitops", "status"],
    queryFn: () => api.gitOpsStatus(),
    staleTime: 60_000,
    retry: 1,
  });
}

export function useGitOpsAgentStatus() {
  return useQuery({
    queryKey: ["gitops", "agent-status"],
    queryFn: () => api.gitOpsAgentStatus(),
    staleTime: 60_000,
    retry: 1,
  });
}

// Every GitOps step is recorded in Auto-Fix history on the backend, failures included,
// so each mutation refreshes the history once it settles.

export function useProposeGitOpsFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.proposeGitOpsFix>[0]) =>
      api.proposeGitOpsFix(payload),
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useVerifyGitOpsFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.verifyGitOpsFix>[0]) =>
      api.verifyGitOpsFix(payload),
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useApplyGitOpsFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.applyGitOpsFix>[0]) =>
      api.applyGitOpsFix(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gitops", "status"] });
      qc.invalidateQueries({ queryKey: ["gitops", "agent-status"] });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useGenerateGitOpsPr() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.generateGitOpsPr>[0]) =>
      api.generateGitOpsPr(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gitops", "status"] });
      qc.invalidateQueries({ queryKey: ["gitops", "agent-status"] });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useBulkApplyGitOpsFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: Parameters<typeof api.bulkApplyGitOpsFix>[0]) =>
      api.bulkApplyGitOpsFix(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gitops", "status"] });
      qc.invalidateQueries({ queryKey: ["gitops", "agent-status"] });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

/** CI status of a pull request; polls while checks are running or have not appeared yet. */
export function usePrCiStatus(prNumber: number | null | undefined, repo?: string | null) {
  return useQuery({
    queryKey: ["gitops", "pr-ci", repo ?? null, prNumber ?? null],
    queryFn: () => fetchPrCiStatus(prNumber as number, repo),
    enabled: Boolean(prNumber),
    staleTime: 15_000,
    retry: 1,
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      return status === "pending" ? 30_000 : status === "unknown" ? 60_000 : false;
    },
  });
}

// ── Token Efficiency Query Hooks ─────────────────────────────────────────────

export function useTokenBreakdown(window = "7d", limit = 50) {
  return useQuery({
    queryKey: ["tokens", "breakdown", window, limit],
    queryFn: async () => {
      const { fetchTokenBreakdown } = await import("./client");
      return fetchTokenBreakdown(window, limit);
    },
    staleTime: 30_000,
  });
}

export function useTokenFindings(params?: {
  window?: string;
  type?: string;
  severity?: string;
  workflow?: string;
  agent?: string;
  limit?: number;
}) {
  return useQuery({
    queryKey: ["tokens", "findings", params],
    queryFn: async () => {
      const { fetchTokenFindings } = await import("./client");
      return fetchTokenFindings(params);
    },
    staleTime: 30_000,
  });
}

export function useTokenFindingDetail(findingId: string) {
  return useQuery({
    queryKey: ["tokens", "findings", findingId],
    queryFn: async () => {
      const { fetchTokenFindingDetail } = await import("./client");
      return fetchTokenFindingDetail(findingId);
    },
    enabled: Boolean(findingId),
  });
}

export function useTraceTokenFindings(traceId: string) {
  return useQuery({
    queryKey: ["tokens", "traces", traceId],
    queryFn: async () => {
      const { fetchTraceTokenFindings } = await import("./client");
      return fetchTraceTokenFindings(traceId);
    },
    enabled: Boolean(traceId),
  });
}

export function useBridgeTokenFindingToAutoFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: import("./client").ApiTokenAutoFixBridgeRequest) => {
      const { bridgeTokenFindingToAutoFix } = await import("./client");
      return bridgeTokenFindingToAutoFix(payload);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gitops"] });
    },
  });
}

export function useWorkflowBulkDiagnosis(traceId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["tokens", "bulk-diagnosis", traceId],
    queryFn: async () => {
      const { fetchWorkflowBulkDiagnosis } = await import("./client");
      return fetchWorkflowBulkDiagnosis(traceId);
    },
    enabled: Boolean(traceId) && enabled,
    staleTime: 60_000, // 1 min — expensive call, don't re-fetch on every render
  });
}

// ── Auto-Fix History ──────────────────────────────────────────────────────────
// Read-only on this side: the backend records every step. Dismiss and delete are the only writes.

export const FIX_HISTORY_KEY = ["autofix-history"] as const;

export function useFixHistory() {
  return useQuery({
    queryKey: FIX_HISTORY_KEY,
    queryFn: () => fetchFixHistory(),
    refetchInterval: 15_000,
    staleTime: 5_000,
  });
}

export function useDismissFix() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: DismissFixRequest) => dismissFix(payload),
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useCheckProd() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: { record_id?: string }) => checkProd(payload),
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

export function useDeleteFixRecord() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteFixRecord(id),
    onSettled: () => qc.invalidateQueries({ queryKey: FIX_HISTORY_KEY }),
  });
}

// ── Annotations ───────────────────────────────────────────────────────────────
// One list for the whole page; each verdict or card looks up its own annotation in it.

export const ANNOTATIONS_KEY = ["annotations"] as const;

export function useAnnotations() {
  return useQuery({
    queryKey: ANNOTATIONS_KEY,
    queryFn: () => fetchAnnotations(),
    staleTime: 10_000,
  });
}

/** Saving or re-running puts the returned annotation straight into the cached list. */
function useAnnotationWrite<V>(write: (vars: V) => Promise<Annotation>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: write,
    onSuccess: (saved) =>
      qc.setQueryData<Annotation[]>(ANNOTATIONS_KEY, (prev) => upsertAnnotation(prev, saved)),
    onSettled: () => qc.invalidateQueries({ queryKey: ANNOTATIONS_KEY }),
  });
}

export function useSaveAnnotation() {
  return useAnnotationWrite((payload: SaveAnnotationRequest) => saveAnnotation(payload));
}

export function useRecheckAnnotation() {
  return useAnnotationWrite((id: string) => recheckAnnotation(id));
}

export function useDeleteAnnotation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteAnnotation(id),
    onSuccess: (_res, id) =>
      qc.setQueryData<Annotation[]>(ANNOTATIONS_KEY, (prev) => (prev ?? []).filter((a) => a.id !== id)),
    onSettled: () => qc.invalidateQueries({ queryKey: ANNOTATIONS_KEY }),
  });
}
