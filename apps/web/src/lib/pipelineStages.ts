// AUTO-GENERATED FILE - DO NOT EDIT BY HAND.
// Source: config/pipeline_stages.json
// Regenerate: python scripts/generate_stage_config.py

export interface PipelineStageDefinition {
  stage: string;
  label: string;
  desc: string;
}

export const PIPELINE_STAGES: PipelineStageDefinition[] = [
  { stage: "DATA_INGESTION", label: "Data Ingestion", desc: "Load case and account transactions from the ledger" },
  { stage: "PREPROCESSING", label: "Preprocessing & Data Quality", desc: "Validate, normalize and de-duplicate transactions" },
  { stage: "TEMPORAL_ANALYSIS", label: "Temporal Velocity & Structuring Rules", desc: "Velocity bursts, pass-through and structuring rules" },
  { stage: "TRANSFORMER_INFERENCE", label: "Transformer Sequence Inference", desc: "PyTorch sequence model (experimental; not used in the fused score)" },
  { stage: "BEHAVIORAL_ANALYSIS", label: "Behavioral Outlier Detection (Isolation Forest)", desc: "Unsupervised Isolation Forest profiling across behavioral features" },
  { stage: "GRAPH_CORRELATION", label: "Graph Correlation & Cycle Analysis", desc: "Fan-in/fan-out, pass-through and cycle detection (experimental / unproven for performance claims)" },
  { stage: "SHAP_EXPLANATION", label: "SHAP Feature Attribution (TreeExplainer)", desc: "Feature attribution for the behavioral Isolation Forest" },
  { stage: "FORMAL_VERIFICATION", label: "Rule-Based Evidence Verification", desc: "Ledger checks on evidence items and LLM claims" },
  { stage: "THREAT_MEMORY", label: "Threat Memory Retrieval & Vector Search", desc: "Cosine similarity against stored historical patterns" },
  { stage: "EVIDENCE_FUSION", label: "Multi-Layer Evidence Fusion", desc: "Weighted risk synthesis and confidence estimation" },
  { stage: "OLLAMA_INVESTIGATION", label: "Local Investigation Intelligence (Ollama)", desc: "On-premise narrative generation with deterministic fallback" },
  { stage: "FINAL_DOSSIER", label: "Final Compliance Dossier Compilation", desc: "Package the auditable investigation dossier" },
];
