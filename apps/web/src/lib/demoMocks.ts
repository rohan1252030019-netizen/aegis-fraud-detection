/**
 * Synthetic fixtures for console surfaces that have no dedicated mock branch.
 *
 * These are ONLY served when `NEXT_PUBLIC_DEMO_MODE=true` and the live API is
 * unreachable. They are clearly labelled in the UI as demo data. They exist so
 * demo mode never renders an empty or broken screen for a route that the real
 * backend does implement.
 */
import type {
  AuditCheckpoint,
  AuditEventItem,
  AuditVerifyResult,
  AuthUser,
  DriftSummary,
  PipelineHealth,
  RegisteredModel,
} from "@/types/api";

export const DEMO_AUTH_USER: AuthUser = {
  id: "demo-user",
  email: "analyst@demo.aegis.local",
  full_name: "Demo Analyst",
  role: "ADMIN",
  org_id: "demo-org-0001",
};

export const DEMO_PIPELINE_HEALTH: PipelineHealth = {
  status: "HEALTHY",
  system: "DEMO (synthetic)",
  services: {
    database: { status: "OPERATIONAL", dialect: "sqlite (demo)" },
    temporal_engine: {
      status: "OPERATIONAL",
      transformer: { status: "OPERATIONAL", model_version: "demo-1.0" },
    },
    fraud_engine: { status: "OPERATIONAL" },
    graph_engine: { status: "OPERATIONAL" },
    ollama: { status: "NOT_CONFIGURED" },
    xrpl_connector: { status: "NOT_CONFIGURED" },
  },
  degraded_services: [],
  model_registry_health: {
    status: "HEALTHY",
    models_total: 2,
    degraded_models: [],
    unavailable_models: ["gnn_hybrid_sage_gat"],
    verified_artifacts: ["supervised_aml_v2", "isolation_forest_v1"],
  },
  intelligence_v2_status: {
    active_primary_model: "supervised_aml_v2",
    model_version: "2.1.0-demo",
    validation_status: "DEMO_FIXTURE",
    dataset_provenance: "SYNTHETIC_DEMO",
    calibration_status: "NOT_CALIBRATED",
    score_type: "UNVALIDATED_RISK_INDEX",
    excluded_layers: ["gnn_hybrid_sage_gat", "ja3_fingerprint"],
    feature_schema_version: "demo-v2",
    real_world_banking_validated: false,
  },
};

export const DEMO_MODELS: RegisteredModel[] = [
  {
    key: "supervised_aml_v2",
    model_name: "Supervised AML Champion",
    version: "2.1.0-demo",
    model_type: "SUPERVISED",
    status: "ACTIVE",
    deployment_status: "DEPLOYED",
    feature_schema: ["amount", "fan_in_velocity_60m", "structuring_proximity_ratio"],
    training: { dataset: "SYNTHETIC_DEMO", rows: 663373 },
    metrics: { pr_auc: 0.71, roc_auc: 0.88, precision: 0.64, recall: 0.59 },
    calibration: { status: "NOT_CALIBRATED", reason: "Demo fixture" },
    artifact: {
      sha256: "d2f1c6b8e4a79f0c5b3e1a8d7f6c4b2a9e8d1c3b5a7f9e0d2c4b6a8f1e3d5c7b",
      verification_status: "VERIFIED",
    },
    lifecycle: { stage: "PRODUCTION", is_active: true, approved_by: "demo-admin" },
    used_in_fused_score: true,
    notes: "Synthetic demo registry entry. Not a production model.",
    deployed_at: "2026-09-01T00:00:00Z",
    verified_at: "2026-09-01T00:00:00Z",
  },
  {
    key: "isolation_forest_v1",
    model_name: "Behavioral Isolation Forest",
    version: "1.4.0-demo",
    model_type: "UNSUPERVISED",
    status: "SHADOW",
    deployment_status: "LOADED",
    feature_schema: ["dormancy_burst_ratio", "tx_count_24h"],
    training: { dataset: "SYNTHETIC_DEMO", rows: 120000 },
    metrics: { pr_auc: null, roc_auc: 0.81 },
    calibration: { status: "NOT_CALIBRATED" },
    artifact: {
      sha256: "a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef0",
      verification_status: "VERIFIED",
    },
    lifecycle: { stage: "SHADOW", is_active: false, approved_by: null },
    used_in_fused_score: true,
    notes: "Synthetic demo registry entry. PR-AUC not reported for this layer.",
    deployed_at: null,
    verified_at: "2026-09-01T00:00:00Z",
  },
];

export const DEMO_DRIFT: DriftSummary = {
  status: "NOT_REPORTED",
  reason: "Demo fixture: no drift report is generated for synthetic data.",
  feature_set: "v2.1",
  alerts: [],
  features: {},
};

export const DEMO_AUDIT_EVENTS: AuditEventItem[] = [
  {
    id: "demo-audit-3",
    seq: 3,
    schema_version: 1,
    action: "CASE_FEEDBACK_RECORDED",
    entity_type: "CASE",
    entity_id: "CAS-2026-001",
    actor_email: "analyst@demo.aegis.local",
    outcome: "SUCCESS",
    key_id: "demo-key",
    signature: "demo-signature",
    entry_hash: "3f0c8b7a5d2e1f4a6b9c0d3e5f7a8b1c2d4e6f8a0b2c4d6e8f0a2b4c6d8e0f2a",
    created_at: "2026-09-14T10:20:00Z",
  },
  {
    id: "demo-audit-2",
    seq: 2,
    schema_version: 1,
    action: "INVESTIGATION_COMPLETED",
    entity_type: "INVESTIGATION",
    entity_id: "JOB-DEMO-1",
    actor_email: "analyst@demo.aegis.local",
    outcome: "SUCCESS",
    key_id: "demo-key",
    signature: "demo-signature",
    entry_hash: "2e1d0c9b8a7f6e5d4c3b2a1908f7e6d5c4b3a2910f8e7d6c5b4a3921f0e8d7c",
    created_at: "2026-09-14T10:15:00Z",
  },
  {
    id: "demo-audit-1",
    seq: 1,
    schema_version: 1,
    action: "DATASET_INGESTED",
    entity_type: "UPLOAD",
    entity_id: "demo-upload",
    actor_email: "analyst@demo.aegis.local",
    outcome: "SUCCESS",
    key_id: "demo-key",
    signature: "demo-signature",
    entry_hash: "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f809",
    created_at: "2026-09-14T10:00:00Z",
  },
];

export const DEMO_AUDIT_VERIFY: AuditVerifyResult = {
  status: "VALID",
  events: 3,
  signed_events: 3,
  checkpoints_verified: 1,
  broken_at: null,
  reason: "Demo fixture hash chain. Synthetic data.",
};

export const DEMO_AUDIT_CHECKPOINTS: AuditCheckpoint[] = [
  {
    id: "demo-checkpoint-1",
    from_seq: 1,
    to_seq: 3,
    head_hash: "3f0c8b7a5d2e1f4a6b9c0d3e5f7a8b1c2d4e6f8a0b2c4d6e8f0a2b4c6d8e0f2a",
    anchor_backend: "DEMO_LOCAL",
    key_id: "demo-key",
    created_at: "2026-09-14T10:21:00Z",
  },
];

export const DEMO_INVESTIGATION_JOBS = {
  items: [
    {
      job_id: "JOB-DEMO-1",
      case_id: "CAS-2026-001",
      account_id: "ACC00048599",
      status: "COMPLETED",
      current_stage: "FINAL_DOSSIER",
      current_stage_label: "Final Dossier Assembly",
      started_at: "2026-09-14T10:14:00Z",
      completed_at: "2026-09-14T10:15:00Z",
      elapsed_ms: 1840,
      stages: [] as Array<{ stage: string; label: string; status: string }>,
      error: null as string | null,
      failed_stage: null as string | null,
      result: null as unknown,
    },
  ],
  total: 1,
};
