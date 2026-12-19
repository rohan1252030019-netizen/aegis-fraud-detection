"use client";

import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAuth } from "@/hooks/useAuth";
import type {
  AccountListItem,
  AlertItem,
  AuditCheckpoint,
  AuditEventsResponse,
  AuditVerifyResult,
  AuthUser,
  DriftSummary,
  GraphSubgraph,
  MlAlertsResponse,
  MlBatchSchemaResponse,
  MlBatchScoreResponse,
  MlClustersResponse,
  MlDataset,
  MlModelsResponse,
  MlReplaySamplesResponse,
  MlScoreResponse,
  ModelRegistryHealth,
  OverviewMetrics,
  Paginated,
  PipelineHealth,
  RegisteredModel,
  TransactionItem,
  IntelligenceV2Status,
  CaseItem,
  CaseBriefingResult,
  InvestigationJob,
  MlClusterGroup,
  LiveMonitoringSnapshot,
  LiveEntityTimelineResponse,
  AccountRiskHistoryResponse,
  SimulatorStatusResponse,
  SimulatorRunsResponse,
  SimulatorRunResponse,
  SimulatorTickResponse,
} from "@/types/api";

/**
 * Typed query hooks.
 *
 * Every tenant-scoped key includes `orgId`, so switching organization can never
 * serve another org's cached page. `orgId` is read from the cached identity.
 */

export function useOverview() {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["overview", orgId],
    queryFn: async () => (await api.get<OverviewMetrics>("/analytics/overview")).data,
  });
}

export function usePipelineHealth() {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["pipeline-health", orgId],
    queryFn: async () => (await api.get<PipelineHealth>("/system/pipeline-health")).data,
    refetchInterval: 30_000,
  });
}

export function useRecentAlerts(limit = 5) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["alerts", orgId, "recent", limit],
    queryFn: async () =>
      (
        await api.get<Paginated<AlertItem>>("/alerts", {
          params: { page: 1, page_size: limit },
        })
      ).data,
  });
}

export function useAlerts() {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["alerts", orgId, "window", 200],
    queryFn: async () =>
      (
        await api.get<Paginated<AlertItem>>("/alerts", {
          params: { page: 1, page_size: 200 },
        })
      ).data,
  });
}

export function useUpdateAlert() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      alertId: string;
      status?: string;
      risk_score?: number;
      risk_level?: string;
      reason?: string;
    }) => {
      const { alertId, ...body } = payload;
      return (
        await api.patch<{
          id: string;
          status: string;
          risk_score: number | null;
          risk_level: string | null;
        }>(`/alerts/${encodeURIComponent(alertId)}`, body)
      ).data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["alerts", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["overview", orgId] });
    },
  });
}

export interface AccountQueryParams {
  page: number;
  pageSize: number;
  search?: string;
  riskLevel?: string;
}

export function useAccounts({ page, pageSize, search, riskLevel }: AccountQueryParams) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["accounts", orgId, page, pageSize, search ?? "", riskLevel ?? "ALL"],
    queryFn: async () => {
      const params: Record<string, string | number> = {
        page,
        page_size: pageSize,
      };
      if (search?.trim()) params.search = search.trim();
      if (riskLevel && riskLevel !== "ALL") params.risk_level = riskLevel;
      return (await api.get<Paginated<AccountListItem>>("/accounts", { params })).data;
    },
    placeholderData: (previous) => previous,
  });
}

export interface TransactionQueryParams {
  page: number;
  pageSize: number;
  accountId?: string;
  flaggedOnly?: boolean;
}

export function useTransactions({ page, pageSize, accountId, flaggedOnly }: TransactionQueryParams) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["transactions", orgId, page, pageSize, accountId ?? "", Boolean(flaggedOnly)],
    queryFn: async () => {
      const params: Record<string, string | number | boolean> = {
        page,
        page_size: pageSize,
      };
      if (accountId?.trim()) params.account_id = accountId.trim();
      if (flaggedOnly) params.is_flagged = true;
      return (await api.get<Paginated<TransactionItem>>("/transactions", { params })).data;
    },
    placeholderData: (previous) => previous,
  });
}

export function useGraph(accountId: string) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["graph", orgId, accountId],
    queryFn: async () =>
      (await api.get<GraphSubgraph>(`/graph/subgraph/${encodeURIComponent(accountId)}`)).data,
    enabled: Boolean(accountId),
  });
}

export function useCases() {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["cases", orgId],
    queryFn: async () =>
      (await api.get<Paginated<CaseItem>>("/cases", { params: { page: 1, page_size: 200 } })).data,
  });
}

export function useInvestigationJobs(limit = 15) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["investigation-jobs", orgId, limit],
    queryFn: async () =>
      (
        await api.get<{ items: InvestigationJob[]; total: number }>("/cases/investigations", {
          params: { limit },
        })
      ).data,
  });
}

export function useModels(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["models", orgId],
    queryFn: async () => (await api.get<RegisteredModel[]>("/models")).data,
    enabled,
  });
}

export function useModelDrift(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["model-drift", orgId],
    queryFn: async () => (await api.get<DriftSummary>("/models/drift")).data,
    enabled,
  });
}

export function useAuditEvents(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["audit-events", orgId],
    queryFn: async () =>
      (
        await api.get<AuditEventsResponse>("/audit/events", {
          params: { page: 1, page_size: 50 },
        })
      ).data,
    enabled,
  });
}

export function useAuditVerify(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["audit-verify", orgId],
    queryFn: async () => (await api.get<AuditVerifyResult>("/audit/verify")).data,
    enabled,
  });
}

export function useAuditCheckpoints(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["audit-checkpoints", orgId],
    queryFn: async () =>
      (
        await api.get<{ items: AuditCheckpoint[]; chain_id?: string }>("/audit/checkpoints", {
          params: { limit: 20 },
        })
      ).data,
    enabled,
  });
}

export function useRegistryHealth() {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["registry-health", orgId],
    queryFn: async () => {
      const data = (await api.get<PipelineHealth>("/system/pipeline-health")).data;
      return {
        health: data.model_registry_health ?? null,
        v2: data.intelligence_v2_status ?? null,
      } as { health: ModelRegistryHealth | null; v2: IntelligenceV2Status | null };
    },
  });
}

/**
 * Resolve and refresh the signed-in identity from `GET /auth/me`.
 *
 * The role and `org_id` are server-authoritative; the local cache is only a
 * first-paint hint. Callers must still treat the UI role as a *reflection* of
 * server enforcement, never as the security boundary.
 */
export function useMe(enabled = true) {
  return useQuery({
    queryKey: ["auth-me"],
    queryFn: async () => (await api.get<AuthUser>("/auth/me")).data,
    enabled,
    staleTime: 5 * 60_000,
    retry: 1,
  });
}

export type QueryOptions<T> = Omit<UseQueryOptions<T>, "queryKey" | "queryFn">;

export function useMlModels(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["ml-models", orgId],
    queryFn: async () => (await api.get<MlModelsResponse>("/ml/models")).data,
    enabled,
  });
}

export interface MlAlertsParams {
  dataset?: string;
  risk_band?: string;
  flagged_only?: boolean;
  date_from?: string;
  date_to?: string;
  sort_by?: "created_at" | "score";
  sort_dir?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export function useMlAlerts(params: MlAlertsParams = {}, enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["ml-alerts", orgId, params],
    queryFn: async () =>
      (await api.get<MlAlertsResponse>("/ml/alerts", { params })).data,
    enabled,
  });
}

export function useMlClusters(limit = 6, enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["ml-clusters", orgId, limit],
    queryFn: async () =>
      (await api.get<MlClustersResponse>("/ml/clusters", { params: { limit } })).data,
    enabled,
  });
}

export function useMlReplaySamples(dataset: MlDataset, enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["ml-replay-samples", orgId, dataset],
    queryFn: async () =>
      (
        await api.get<MlReplaySamplesResponse>("/ml/replay-samples", {
          params: { dataset, limit: 8 },
        })
      ).data,
    enabled,
  });
}

export function useMlSchema(dataset: MlDataset, enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["ml-schema", orgId, dataset],
    queryFn: async () =>
      (
        await api.get<MlBatchSchemaResponse>("/ml/schema", {
          params: { dataset },
        })
      ).data,
    enabled,
  });
}

export function useScoreBatchCsv() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      dataset: MlDataset;
      file: File;
      columnMapping?: Record<string, string>;
    }) => {
      const form = new FormData();
      form.append("file", payload.file);
      if (payload.columnMapping && Object.keys(payload.columnMapping).length > 0) {
        form.append("column_mapping", JSON.stringify(payload.columnMapping));
      }
      return (
        await api.post<MlBatchScoreResponse>("/ml/score-batch", form, {
          params: { dataset: payload.dataset },
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 300_000,
        })
      ).data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["ml-alerts", orgId] });
    },
  });
}

export function useScoreMlEvent() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      dataset: MlDataset;
      mode?: "realtime" | "replay" | "post_hoc_audit";
      top_k?: number;
      explain?: boolean;
      transaction_id?: string | number;
      entity_key?: string;
      record?: Record<string, unknown>;
    }) => (await api.post<MlScoreResponse>("/ml/score", payload)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["ml-alerts", orgId] });
    },
  });
}

export interface CreateCaseResponse {
  case_id: string;
  case_number: string;
  created: boolean;
  status: string;
  severity: string | null;
  source: string;
}

export function useCreateCaseFromMlAlert() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (eventId: string) =>
      (await api.post<CreateCaseResponse>(`/ml/alerts/${eventId}/case`)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["ml-alerts", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["cases", orgId] });
    },
  });
}

export function useCreateCaseFromCluster() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { clusterId: string; cluster?: MlClusterGroup }) =>
      (
        await api.post<CreateCaseResponse>(
          `/ml/clusters/${encodeURIComponent(payload.clusterId)}/case`,
          payload.cluster ?? null,
        )
      ).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["ml-clusters", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["cases", orgId] });
    },
  });
}

export function useUpdateCase() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      caseId: string;
      status?: string;
      priority?: string;
      assigned_to?: string;
      note?: string;
    }) => {
      const { caseId, ...body } = payload;
      return (await api.patch<CaseItem>(`/cases/${caseId}`, body)).data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["cases", orgId] });
    },
  });
}

export function useGenerateCaseBriefing() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (caseId: string) =>
      (await api.post<CaseBriefingResult>(`/cases/${caseId}/briefing`, {}, { timeout: 60_000 })).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["cases", orgId] });
    },
  });
}

/**
 * Live monitoring snapshot. The backend returns an explicit DISABLED snapshot
 * when the feature flag is off (never synthetic data); polling complements the
 * optional SSE stream so the page stays truthful if the stream drops.
 */
export function useLiveMonitoringSnapshot(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["live-monitoring-snapshot", orgId],
    queryFn: async () =>
      (await api.get<LiveMonitoringSnapshot>("/live/snapshot")).data,
    enabled,
    refetchInterval: enabled ? 5_000 : false,
    retry: false,
  });
}

export function useLiveEntityTimeline(entityId: string, enabled = true) {
  const { orgId } = useAuth();
  const trimmed = entityId.trim();
  return useQuery({
    queryKey: ["live-monitoring-timeline", orgId, trimmed],
    queryFn: async () =>
      (
        await api.get<LiveEntityTimelineResponse>(
          `/live/entities/${encodeURIComponent(trimmed)}/timeline`
        )
      ).data,
    enabled: enabled && trimmed.length > 0,
    retry: false,
  });
}

export function useAccountRiskHistory(accountId: string, enabled = true) {
  const { orgId } = useAuth();
  const trimmed = accountId.trim();
  return useQuery({
    queryKey: ["account-risk-history", orgId, trimmed],
    queryFn: async () =>
      (
        await api.get<AccountRiskHistoryResponse>(
          `/accounts/${encodeURIComponent(trimmed)}/risk-history`
        )
      ).data,
    enabled: enabled && trimmed.length > 0,
    retry: false,
  });
}

export function useSimulatorStatus(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["simulator-status", orgId],
    queryFn: async () =>
      (await api.get<SimulatorStatusResponse>("/simulator/status")).data,
    enabled,
    refetchInterval: enabled ? 10_000 : false,
    retry: false,
  });
}

export function useSimulatorRuns(enabled = true) {
  const { orgId } = useAuth();
  return useQuery({
    queryKey: ["simulator-runs", orgId],
    queryFn: async () =>
      (await api.get<SimulatorRunsResponse>("/simulator/runs")).data,
    enabled,
    refetchInterval: enabled ? 8_000 : false,
    retry: false,
  });
}

export function useStartSimulatorRun() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      name: string;
      mode: string;
      tps?: number;
      speed?: number;
      batch_size?: number;
      total_events?: number;
    }) => (await api.post<SimulatorRunResponse>("/simulator/runs", payload)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["simulator-runs", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["simulator-status", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["live-monitoring-snapshot", orgId] });
    },
  });
}

export function useSimulatorAction() {
  const { orgId } = useAuth();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      runId: string;
      action: "pause" | "resume" | "stop" | "tick" | "controls";
      controls?: { tps?: number; speed?: number; batch_size?: number };
    }) => {
      const path =
        payload.action === "controls"
          ? `/simulator/runs/${payload.runId}/controls`
          : `/simulator/runs/${payload.runId}/${payload.action}`;
      return (
        await api.post<SimulatorRunResponse | SimulatorTickResponse>(
          path,
          payload.action === "controls" ? payload.controls ?? {} : {}
        )
      ).data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["simulator-runs", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["simulator-status", orgId] });
      void queryClient.invalidateQueries({ queryKey: ["live-monitoring-snapshot", orgId] });
    },
  });
}
