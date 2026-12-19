/**
 * Shared API response types.
 *
 * Hand-written from the FastAPI routers because the backend does not publish a
 * generated client in this repo. When a router changes, update this file — do
 * not re-declare shapes inline in pages.
 */

export type RiskLevel = "LOW" | "MODERATE" | "ELEVATED" | "HIGH" | "CRITICAL";
export type AlertSeverity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type UserRole = "SUPER_ADMIN" | "ADMIN" | "INVESTIGATOR" | "ANALYST" | "VIEWER";

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

/* ------------------------------------------------------------------ */
/* Auth                                                               */
/* ------------------------------------------------------------------ */

export interface AuthUser {
  id?: string;
  email: string;
  full_name: string;
  role: UserRole | string;
  org_id: string | null;
}

export interface AuthSessionResponse {
  access_token: string;
  refresh_token?: string;
  token_type?: string;
  user?: AuthUser;
  org_id?: string | null;
}

/* ------------------------------------------------------------------ */
/* Analytics, alerts, graph                                           */
/* ------------------------------------------------------------------ */

export interface OverviewMetrics {
  total_accounts: number;
  total_transactions?: number;
  high_risk_accounts: number;
  flagged_entities?: number;
  active_alerts: number;
  open_cases: number;
  risk_breakdown?: Record<string, number>;
}

export interface AlertItem {
  id: string;
  title: string;
  severity: AlertSeverity | string;
  status: string;
  alert_type: string;
  entity_id: string;
  risk_score: number;
  risk_level: RiskLevel | string;
  created_at: string | null;
  description?: string;
}

export interface GraphNode {
  id: string;
  risk_level: string;
  risk_score: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  amount: number;
}

export interface GraphSubgraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  center_account_id: string;
  truncated?: boolean;
  warning?: string | null;
  total_returned_txs?: number;
}

/* ------------------------------------------------------------------ */
/* Accounts & transactions                                            */
/* ------------------------------------------------------------------ */

export interface AccountListItem {
  id: string;
  account_id: string;
  classification: string;
  risk_level: string;
  composite_risk_score: number;
  total_transactions: number;
  total_sent: number;
  total_received: number;
  is_watchlisted: boolean;
  /** Not returned by the current router; present for forward compatibility. */
  currency?: string;
}

export interface AccountDetail extends AccountListItem {
  individual_risk_score: number;
  network_risk_score: number;
  first_seen: string | null;
  last_seen: string | null;
}

export interface TransactionItem {
  id: string;
  transaction_id: string;
  sender_account_id: string;
  receiver_account_id: string;
  amount: number;
  currency: string;
  timestamp: string | null;
  is_flagged: boolean;
  risk_score: number;
  risk_level: string;
  /** XRPL-only fields; absent for bank CSV rows. */
  tx_hash?: string | null;
  rail?: "BANK_CSV" | "XRPL" | string;
}

/* ------------------------------------------------------------------ */
/* Cases & investigations                                             */
/* ------------------------------------------------------------------ */

export interface CaseNoteItem {
  text: string;
  author: string;
  created_at: string;
}

export interface CaseBriefingClaim {
  claim: string;
  status: "VERIFIED" | "REJECTED" | string;
  reason: string;
}

export interface CaseBriefingResult {
  briefing: string;
  provider: string;
  generated_at: string;
  verification: {
    is_grounded: boolean;
    overall_status: "VERIFIED" | "REJECTED" | string;
    verified_count: number;
    rejected_count: number;
    claims: CaseBriefingClaim[];
  };
}

export interface CaseItem {
  id: string;
  case_number: string;
  title: string;
  description: string;
  status: string;
  priority: string;
  final_decision: string | null;
  source?: string;
  severity?: string | null;
  assigned_to?: string | null;
  ml_scored_event_id?: string | null;
  cluster_id?: string | null;
  evidence_json?: Record<string, any> | null;
  notes_json?: CaseNoteItem[];
  briefing_json?: CaseBriefingResult | null;
  created_at: string | null;
  updated_at?: string | null;
}

export interface PipelineStage {
  stage: string;
  label?: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED" | string;
  started_at?: string | null;
  completed_at?: string | null;
  duration_ms?: number | null;
  input_count?: number | null;
  output_count?: number | null;
  error?: string | null;
  [key: string]: unknown;
}

export interface IntelligenceV2 {
  active_primary_model: string;
  model_version: string;
  validation_status: string;
  dataset_provenance: string;
  calibration_status: string;
  score_type: string;
  composite_v2_score?: number;
  fusion_strategy?: string;
  evidence_states?: Record<string, string>;
  evidence_weights?: Record<string, number>;
  missing_layers?: string[];
  excluded_layers?: Array<{ layer: string; reason: string }>;
  contradictory_evidence?: boolean;
  disagreement_std?: number;
  uncertainty?: number;
  abstention_state?: string;
  human_review_recommended?: boolean;
  human_review_reason?: string;
  ood_detected?: boolean;
  ood_score?: number;
  shap_drivers?: Array<Record<string, unknown>>;
  shap_additivity_verified?: boolean;
  graph_v2_explanation?: string;
  supporting_summary?: string;
  reason_codes?: string[];
}

export interface RiskProfile {
  account_id?: string;
  composite_score: number;
  risk_level: string;
  classification?: string;
  layer_scores?: Record<string, number>;
  [key: string]: unknown;
}

export interface InvestigationResult {
  account_id: string;
  risk_profile: RiskProfile;
  intelligence_v2?: IntelligenceV2;
  temporal_evidence?: Record<string, unknown>;
  behavioral_evidence?: Record<string, unknown>;
  graph_evidence?: Record<string, unknown>;
  explainability?: Record<string, unknown>;
  formal_verification?: Record<string, unknown>;
  narrative_verification?: Record<string, unknown>;
  dossier_status?: string;
  threat_memory_matches?: Array<Record<string, unknown>>;
  investigation_brief?: Record<string, unknown>;
  data_quality?: Record<string, unknown>;
  pipeline_trace?: PipelineStage[];
  total_execution_ms?: number;
  degraded_mode?: boolean;
  model_provenance?: Record<string, unknown>;
  subgraph_scope?: Record<string, unknown>;
  case_id?: string;
  investigation_id?: string;
}

export interface InvestigationJob {
  job_id?: string;
  id?: string;
  case_id: string;
  account_id: string;
  status: string;
  current_stage?: string | null;
  current_stage_label?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  elapsed_ms?: number;
  stages?: PipelineStage[];
  error?: string | null;
  failed_stage?: string | null;
  result?: InvestigationResult | null;
  live?: boolean;
}

/* ------------------------------------------------------------------ */
/* Health, models, audit                                              */
/* ------------------------------------------------------------------ */

export interface ServiceState {
  status?: string;
  [key: string]: unknown;
}

export interface ModelRegistryHealth {
  status?: string;
  models_total?: number;
  degraded_models?: string[];
  unavailable_models?: string[];
  verified_artifacts?: string[];
}

export interface IntelligenceV2Status {
  active_primary_model?: string;
  model_version?: string;
  validation_status?: string;
  dataset_provenance?: string;
  calibration_status?: string;
  score_type?: string;
  excluded_layers?: string[];
  feature_schema_version?: string;
  real_world_banking_validated?: boolean;
}

export interface PipelineHealth {
  status: string;
  system?: string;
  services: Record<string, ServiceState>;
  degraded_services: string[];
  model_registry_health?: ModelRegistryHealth;
  model_registry?: RegisteredModel[];
  intelligence_v2_status?: IntelligenceV2Status;
}

export interface RegisteredModel {
  key: string;
  model_name: string;
  version: string;
  model_type: string;
  status: string;
  deployment_status: string;
  feature_schema: string[];
  training: Record<string, unknown>;
  metrics: Record<string, unknown>;
  calibration: Record<string, unknown>;
  artifact: Record<string, unknown> & {
    sha256?: string;
    verification_status?: string;
    reason?: string;
  };
  lifecycle?: {
    stage?: string;
    is_active?: boolean;
    approved_by?: string | null;
    [key: string]: unknown;
  } | null;
  used_in_fused_score: boolean;
  notes: string;
  deployed_at: string | null;
  verified_at: string;
}

export interface DriftSummary {
  status?: string;
  max_psi?: number;
  transactions_evaluated?: number;
  baseline_samples?: number;
  current_samples?: number;
  alerts?: Array<{ feature: string; severity: string; psi?: number; ks?: number }>;
  features?: Record<string, unknown>;
  reason?: string;
  v21?: Record<string, unknown>;
  feature_set?: string;
  cached?: boolean;
  cache_age_seconds?: number;
}

export interface AuditEventItem {
  id: string;
  seq: number;
  schema_version: number;
  action: string;
  entity_type: string;
  entity_id?: string | null;
  actor_email?: string | null;
  outcome: string;
  key_id?: string | null;
  signature?: string | null;
  entry_hash: string;
  created_at?: string | null;
}

export interface AuditCheckpoint {
  id: string;
  from_seq: number;
  to_seq: number;
  head_hash: string;
  anchor_backend?: string;
  key_id?: string | null;
  signed?: boolean;
  created_at?: string | null;
  [key: string]: unknown;
}

export interface AuditSigningStatus {
  signing_configured: boolean;
  active_key_id?: string | null;
  trusted_key_ids?: string[];
  algorithm?: string | null;
}

export interface AuditVerifyResult {
  status: string;
  events?: number;
  signed_events?: number;
  checkpoints_verified?: number;
  broken_at?: number | null;
  reason?: string;
  signing?: AuditSigningStatus;
  [key: string]: unknown;
}

export interface AuditEventsResponse extends Paginated<AuditEventItem> {
  chain_id?: string;
  signing?: Record<string, unknown>;
}

/* ------------------------------------------------------------------ */
/* Live ML Service Gateway (/api/v1/ml/*)                             */
/* ------------------------------------------------------------------ */

export type MlDataset = "baf" | "ieee_cis" | "paysim" | "ibm_aml";

export interface MlTopReason {
  feature: string;
  value: unknown;
  shap_impact: number;
}

export interface MlScoreResponse {
  event_id: string;
  score: number;
  risk_band: string;
  threshold: number;
  flagged: boolean;
  feature_completeness: number;
  warning?: string | null;
  top_reasons: MlTopReason[];
  model_name: string;
  model_version: string;
  dataset: MlDataset;
  mode: string;
  latency_ms: number;
  created_at: string;
  case_id?: string | null;
  case_number?: string | null;
}

export interface MlReplaySample {
  transaction_id: string;
  dataset: MlDataset;
  ground_truth_label: number;
  amount: number | null;
}

export interface MlReplaySamplesResponse {
  dataset: MlDataset;
  samples: MlReplaySample[];
}

export interface MlBatchSchemaResponse {
  dataset: MlDataset;
  required_columns: string[];
  numeric_required: string[];
  label_columns: string[];
  time_column: string;
  entity_column: string | null;
  max_file_bytes: number;
  max_rows: number;
  sample_row: Record<string, unknown>;
}

export interface MlBatchScoreResponse {
  summary: {
    dataset: MlDataset;
    model_name: string;
    model_version: string;
    row_count: number;
    flagged_count: number;
    threshold: number;
    mean_completeness: number;
    null_rates: Record<string, number>;
    score_histogram: Array<{ bin: string; count: number }>;
    drift: {
      status: string;
      max_psi: number;
      top_drifted: Array<{ feature: string; psi: number; ks_stat: number; severity: string }>;
    };
    metrics: {
      label_column: string;
      prevalence: number;
      pr_auc: number;
      roc_auc: number;
      recall_at_1pct_fpr: number;
      precision_at_threshold: number;
      recall_at_threshold: number;
    } | null;
    warnings: string[];
  };
  top_flagged_rows: Array<{
    row_index: number;
    score: number;
    risk_band: string;
    flagged: boolean;
    feature_completeness: number;
    top_reasons: MlTopReason[];
  }>;
  scored_csv: string;
}

export interface MlScoredAlertItem {
  id: string;
  dataset: MlDataset | string;
  mode: string;
  model_name: string;
  model_version: string;
  score: number;
  threshold: number;
  flagged: boolean;
  risk_band: string;
  latency_ms: number;
  top_reasons: MlTopReason[];
  record_summary: Record<string, unknown>;
  created_by?: string | null;
  created_at: string | null;
  case_id?: string | null;
  case_number?: string | null;
}

export interface MlAlertsResponse {
  items: MlScoredAlertItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface MlModelComparisonRow {
  dataset: string;
  model: string;
  pr_auc: number | null;
  roc_auc: number | null;
  recall_at_1pct_fpr: number | null;
  precision_at_1000: number | null;
  f1: number | null;
  ece: number | null;
  prevalence: number | null;
  status: string;
}

export interface MlModelsResponse {
  ml_service_status: string;
  loaded_datasets: string[];
  models: MlModelComparisonRow[];
  fairness_disparity: {
    dataset: string;
    group_gte_50_fpr: number;
    group_lt_50_fpr: number;
    summary: string;
  };
  limitations: string;
}

export interface MlClusterNode {
  id: string;
  kind: string;
  risk_band: string;
  risk_score: number;
}

export interface MlClusterEdge {
  source: string;
  target: string;
  amount: number;
  relation: string;
}

export interface MlClusterGroup {
  cluster_id: string;
  dataset: string;
  pattern_type: string;
  risk_band: string;
  total_laundering_tx: number;
  nodes: MlClusterNode[];
  edges: MlClusterEdge[];
  case_id?: string | null;
  case_number?: string | null;
}

export interface MlClustersResponse {
  clusters: MlClusterGroup[];
  source: string;
}

export interface LiveEventSummary {
  event_id: string;
  event_type: string;
  event_version: number;
  aggregate_type: string;
  aggregate_id: string;
  producer: string;
  status: string;
  occurred_at: string | null;
  created_at: string | null;
  published_at: string | null;
  attempts: number;
  summary: Record<string, string | number | boolean>;
}

export interface LiveEvidenceItem {
  id: string;
  org_id: string;
  entity_type: string;
  entity_id: string;
  case_id?: string | null;
  event_id?: string | null;
  evidence_type: string;
  source: string;
  summary: string;
  payload?: Record<string, unknown>;
  occurred_at: string | null;
  created_by?: string | null;
  created_at: string | null;
}

export interface LiveMonitoringSnapshot {
  enabled: boolean;
  status: string;
  reason?: string;
  org_id: string;
  generated_at: string;
  stale_after_seconds: number;
  last_event_at?: string | null;
  last_published_at?: string | null;
  consumer_lag_seconds: number;
  outbox: {
    status: string;
    counts?: Record<string, number>;
    pending?: number;
    processing?: number;
    published?: number;
    failed?: number;
    dead_letter?: number;
    attempts_total?: number;
    retry_attempts?: number;
    consumer_enabled?: boolean;
    delivery_semantics?: string;
    [key: string]: unknown;
  };
  monitoring: {
    status: string;
    counts?: Record<string, number>;
    active_leases?: number;
    [key: string]: unknown;
  };
  events: LiveEventSummary[];
  evidence: LiveEvidenceItem[];
  empty: boolean;
}

export interface LiveEntityTimelineResponse {
  org_id: string;
  entity_id: string;
  generated_at: string;
  events: LiveEventSummary[];
  evidence: LiveEvidenceItem[];
  empty: boolean;
}

export interface AccountRiskTimelineEntry {
  timestamp: string | null;
  investigation_id: string;
  case_id: string | null;
  account_id: string;
  composite_score: number;
  risk_level: string;
  classification: string;
  risk_delta: number | null;
  engine_scores?: Record<string, number | null>;
  model_versions?: Record<string, unknown>;
}

export interface AccountRiskHistoryResponse {
  org_id: string;
  account_id: string;
  account: {
    id: string;
    account_id: string;
    classification: string;
    risk_level: string;
    composite_risk_score: number;
    individual_risk_score: number;
    network_risk_score: number;
    total_transactions: number;
    total_sent: number;
    total_received: number;
    is_watchlisted: boolean;
    first_seen: string | null;
    last_seen: string | null;
  };
  risk_timeline: AccountRiskTimelineEntry[];
  alerts: Array<{
    id: string;
    alert_type: string;
    severity: string;
    status: string;
    title: string;
    risk_score: number | null;
    risk_level: string | null;
    created_at: string | null;
  }>;
  recent_transactions: Array<{
    transaction_id: string;
    sender_account_id: string;
    receiver_account_id: string;
    amount: number;
    currency: string;
    direction: string;
    is_flagged: boolean;
    risk_score: number | null;
    risk_level: string | null;
    timestamp: string | null;
  }>;
  monitoring: {
    status: string;
    enabled: boolean;
    reason?: string;
    state?: {
      entity_id: string;
      monitoring_state: string;
      previous_state?: string | null;
      composite_score: number;
      risk_level: string;
      evidence_count: number;
      case_id?: string | null;
      last_event_at?: string | null;
      updated_at?: string | null;
    } | null;
    evidence?: Array<{
      id: string;
      entity_type: string;
      entity_id: string;
      evidence_type: string;
      source: string;
      summary: string;
      occurred_at: string | null;
    }>;
  };
  continuous_ml: {
    status: string;
    enabled: boolean;
    items: Array<Record<string, unknown>>;
  };
  insufficient_data: boolean;
  generated_at: string;
}

export type SimulatorMode = "historical" | "accelerated" | "synthetic" | "continuous";

export interface SimulatorRun {
  id: string;
  org_id: string;
  name: string;
  mode: SimulatorMode | string;
  status: string;
  source: string;
  tps: number;
  speed: number;
  batch_size: number;
  total_events: number | null;
  emitted_events: number;
  cursor: number;
  last_error?: string | null;
  created_by?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  paused_at?: string | null;
  stopped_at?: string | null;
  last_tick_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface SimulatorStatusResponse {
  org_id: string;
  status: string;
  enabled: boolean;
  unified_ingestion_enabled: boolean;
  scheduler_enabled: boolean;
  tick_interval_seconds: number;
  max_batch_per_tick: number;
  backpressure_limit_reached: number;
  counts: Record<string, number>;
  modes: string[];
  data_notice: string;
}

export interface SimulatorRunsResponse {
  org_id?: string;
  items: SimulatorRun[];
}

export interface SimulatorRunResponse {
  run: SimulatorRun;
}

export interface SimulatorTickResponse {
  run_id: string;
  status: string;
  ticked: boolean;
  batch?: number;
  emitted_events?: number;
  accepted?: number;
  duplicates?: number;
  dead_lettered?: number;
  reason?: string;
  error?: string;
  run?: SimulatorRun;
}
