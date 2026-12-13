"""
AEGIS - End-to-End Detection Pipeline Orchestrator
Connects:
DATA PREPROCESSING
       ↓
┌──────────────┬───────────────┬───────────────┐
│              │               │
TEMPORAL       BEHAVIORAL      GRAPH
ANALYSIS       ANOMALY         CORRELATION
│              │               │
└──────────────┴───────────────┘
       ↓
EVIDENCE FUSION
       ↓
SHAP EXPLAINABILITY
       ↓
FORMAL VERIFICATION
       ↓
THREAT MEMORY RETRIEVAL
       ↓
LOCAL OLLAMA INTELLIGENCE
       ↓
VERIFIED REPORT ARTIFACT
"""
from __future__ import annotations
import asyncio
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Optional
import pandas as pd
from ml.preprocessing.pipeline import DataQualityPipeline, PreprocessingReport
from ml.temporal.engine import TemporalAnalysisEngine
from ml.behavioral.detector import BehavioralAnomalyDetector
from ml.graph.engine import FinancialGraphEngine
from ml.graph.engine_v2 import FinancialGraphEngineV2, configured_variant
from ml.graph.gnn_service import GNNPredictionResult, LiveGNNService
from ml.fusion.engine import EvidenceFusionEngine
from ml.fusion.engine_v2 import EvidenceFusionV2, LayerEvidenceInput
from ml.fusion.evidence import EvidenceItem
from ml.explainability.engine import SHAPExplainabilityEngine
from ml.features.p0_signals import P0Config
from ml.graph.intelligence_v2 import GraphIntelligenceV2
from ml.supervised.champion import ChampionDetector
from ml.verification.engine import FormalVerificationEngine
from ml.verification.gate import apply_verification_gate
from ml.threat_memory.store import ThreatMemoryStore
from ml.llm.client import OllamaIntelligenceClient
from ml.pipeline_stages import validate_stage_order


@dataclass
class PipelineContext:
    """Batch-scoped state shared by every account investigation.

    Building this once removes the per-account preprocessing pass, graph build
    and ledger index rebuild. The context is read-only during a batch.
    """

    clean_df: pd.DataFrame
    quality_report: PreprocessingReport
    graph_context: Any
    verification_context: Any
    account_count: int
    preprocessing_ms: float = 0.0
    graph_build_ms: float = 0.0
    verification_index_ms: float = 0.0
    v2_graph_context: Any = None
    graph_v2_build_ms: float = 0.0
    # Optional batch-scoped feature snapshot used by the V2 champion. Rebuilding
    # the causal graph per account was the dominant cost on large batches.
    prepared_feature_df: Any = None
    feature_graph_stats: Any = None
    feature_context_ms: float = 0.0


class AegisPipelineOrchestrator:
    def __init__(self, behavioral_detector: Optional[BehavioralAnomalyDetector] = None):
        self.preprocessor = DataQualityPipeline()
        self.temporal_engine = TemporalAnalysisEngine()
        self.behavioral_detector = behavioral_detector or BehavioralAnomalyDetector()
        self.graph_rule_version = configured_variant()
        self.graph_engine = (
            FinancialGraphEngineV2(self.graph_rule_version)
            if self.graph_rule_version != "v1"
            else FinancialGraphEngine()
        )
        self.fusion_engine = EvidenceFusionEngine()
        self.champion_detector = ChampionDetector()
        self.graph_v2 = GraphIntelligenceV2()
        self.gnn_service = LiveGNNService()
        self.fusion_v2 = EvidenceFusionV2()
        self._active_lifecycle_marker: str | None = None
        self.shap_engine = SHAPExplainabilityEngine(self.behavioral_detector)
        self.verifier = FormalVerificationEngine()
        self.threat_memory = ThreatMemoryStore()
        self.ollama_client = OllamaIntelligenceClient()

    @staticmethod
    def _build_p0_config() -> P0Config:
        """Build the batch P0 config: explicit env/Settings > YAML > code fallback."""
        try:
            from app.core.config import settings

            overrides: dict[str, Any] = {}
            if getattr(settings, "COLD_START_MIN_TX", None) is not None:
                overrides["cold_start_min_tx"] = int(settings.COLD_START_MIN_TX)
            if getattr(settings, "GEO_MAX_SPEED_KMH", None) is not None:
                overrides["geo_max_speed_kmh"] = float(settings.GEO_MAX_SPEED_KMH)
            if getattr(settings, "SHARED_IP_WINDOW_SECONDS", None) is not None:
                overrides["shared_ip_window_sec"] = float(settings.SHARED_IP_WINDOW_SECONDS)
            if getattr(settings, "SHARED_IP_MIN_ACCOUNTS", None) is not None:
                overrides["shared_ip_min_accounts"] = int(settings.SHARED_IP_MIN_ACCOUNTS)
            if getattr(settings, "SHARED_IP_ALLOWLIST", None) is not None:
                overrides["shared_ip_allowlist"] = frozenset(
                    str(x).strip() for x in settings.SHARED_IP_ALLOWLIST if str(x).strip()
                )
            if getattr(settings, "SHARED_IP_SKIP_PRIVATE_AND_CGNAT", None) is not None:
                overrides["shared_ip_skip_private_and_cgnat"] = bool(
                    settings.SHARED_IP_SKIP_PRIVATE_AND_CGNAT
                )
            bal_sem = getattr(settings, "ACCOUNT_BALANCE_SEMANTICS", None)
            if bal_sem is not None and str(bal_sem).strip():
                overrides["balance_semantics"] = str(bal_sem).strip().upper()
            elif getattr(settings, "BALANCE_IS_PRE_TX", None) is not None:
                overrides["balance_semantics"] = (
                    "PRE_TX" if bool(settings.BALANCE_IS_PRE_TX) else "POST_TX"
                )
            if getattr(settings, "ENABLE_JA3_SIGNAL", None) is not None:
                overrides["enable_ja3_signal"] = bool(settings.ENABLE_JA3_SIGNAL)
            if getattr(settings, "JA3_SHARED_WINDOW_SECONDS", None) is not None:
                overrides["ja3_shared_window_sec"] = float(settings.JA3_SHARED_WINDOW_SECONDS)
            if getattr(settings, "JA3_SHARED_MIN_ACCOUNTS", None) is not None:
                overrides["ja3_shared_min_accounts"] = int(settings.JA3_SHARED_MIN_ACCOUNTS)
            if getattr(settings, "JA3_ROTATION_WINDOW_SECONDS", None) is not None:
                overrides["ja3_rotation_window_sec"] = float(settings.JA3_ROTATION_WINDOW_SECONDS)
            if getattr(settings, "JA3_ROTATION_MIN_DISTINCT", None) is not None:
                overrides["ja3_rotation_min_distinct"] = int(settings.JA3_ROTATION_MIN_DISTINCT)
            if getattr(settings, "JA3_CONFIG_PATH", None):
                overrides["ja3_config_path"] = str(settings.JA3_CONFIG_PATH)
            return replace(P0Config(), **overrides)
        except Exception:
            return P0Config()

    def reload_active_models(self) -> dict[str, Any]:
        """Hot-reload active model artifacts in-place and verify integrity."""
        reloaded: dict[str, Any] = {}
        self.behavioral_detector._load_verified()
        if hasattr(self.shap_engine, "explainer"):
            self.shap_engine.explainer = None
        if not self.behavioral_detector.degraded:
            reloaded["behavioral_detector"] = {
                "version": getattr(self.behavioral_detector, "version", "1.0.0"),
                "status": "LOADED",
            }
        else:
            reloaded["behavioral_detector"] = {
                "status": "DEGRADED",
                "reason": self.behavioral_detector.degraded_reason,
            }

        self.champion_detector._load_verified()
        reloaded["champion_supervised_v2"] = {
            "model_name": (
                self.champion_detector.bundle.get("model_name")
                if self.champion_detector.bundle
                else None
            ),
            "status": self.champion_detector.model_status,
            "degraded": self.champion_detector.degraded,
        }

        if hasattr(self.temporal_engine, "transformer_engine") and self.temporal_engine.transformer_engine is not None:
            self.temporal_engine.transformer_engine._load_verified()
            reloaded["temporal_transformer"] = {
                "status": self.temporal_engine.transformer_engine.model_status,
                "deployment_status": self.temporal_engine.transformer_engine.deployment_status,
                "fusion_eligible": self.temporal_engine.transformer_engine.fusion_eligible,
            }
        return reloaded

    async def sync_with_lifecycle_db(self, db: Any) -> bool:
        """Cross-process worker & API sync: reload artifacts if DB active lifecycle records changed."""
        try:
            from sqlalchemy import select
            from app.models.mlops import ModelLifecycleRecord

            rows = (
                await db.execute(
                    select(
                        ModelLifecycleRecord.model_key,
                        ModelLifecycleRecord.version,
                        ModelLifecycleRecord.artifact_sha256,
                        ModelLifecycleRecord.stage,
                    ).where(ModelLifecycleRecord.is_active.is_(True))
                )
            ).all()
            marker = "|".join(f"{r[0]}:{r[1]}:{r[2]}:{r[3]}" for r in sorted(rows))
            if self._active_lifecycle_marker is not None and marker != self._active_lifecycle_marker:
                self.reload_active_models()
                self._active_lifecycle_marker = marker
                return True
            self._active_lifecycle_marker = marker
        except Exception:
            pass
        return False

    def build_context(
        self,
        df: pd.DataFrame,
        *,
        clean_df: pd.DataFrame | None = None,
        quality_report: PreprocessingReport | None = None,
        include_feature_context: bool = False,
    ) -> PipelineContext:
        """Preprocess, build the graph and build the ledger index once.

        Callers that already ran the quality pipeline (the upload route does)
        can pass the result so a large batch is not validated twice.
        ``include_feature_context`` additionally builds the causal feature
        graph once for the batch; bulk ingestion uses it so the V2 champion
        does not rebuild that graph for every account.
        """
        t0 = time.monotonic()
        if clean_df is None or quality_report is None:
            clean_df, quality_report = self.preprocessor.process(df)
            preprocessing_ms = round((time.monotonic() - t0) * 1000, 2)
        else:
            preprocessing_ms = 0.0

        p0_cfg = self._build_p0_config()
        t0 = time.monotonic()
        if isinstance(self.graph_engine, FinancialGraphEngine):
            graph_context = self.graph_engine.build_context(clean_df, p0_config=p0_cfg)
        else:
            graph_context = self.graph_engine.build_context(clean_df)
        graph_build_ms = round((time.monotonic() - t0) * 1000, 2)

        # Graph-V2 (structural intelligence) shares the same batch window and is
        # built exactly once per batch; per-account rebuilds were O(accounts * rows).
        t0 = time.monotonic()
        v2_graph_context = self.graph_v2.build_context(clean_df, p0_config=p0_cfg)
        graph_v2_build_ms = round((time.monotonic() - t0) * 1000, 2)

        t0 = time.monotonic()
        verification_context = self.verifier.build_context(clean_df)
        verification_index_ms = round((time.monotonic() - t0) * 1000, 2)

        account_count = int(
            len(
                set(clean_df["sender_account_id"].astype(str)).union(
                    set(clean_df["receiver_account_id"].astype(str))
                )
            )
        ) if not clean_df.empty else 0

        prepared_feature_df = None
        feature_graph_stats = None
        feature_context_ms = 0.0
        if include_feature_context and not clean_df.empty:
            from ml.features.extractor_v2 import (
                _build_causal_graph_stats,
                _prepare_causal_frame,
            )

            t0 = time.monotonic()
            prepared_feature_df = _prepare_causal_frame(clean_df)
            feature_graph_stats = _build_causal_graph_stats(prepared_feature_df)
            feature_context_ms = round((time.monotonic() - t0) * 1000, 2)

        return PipelineContext(
            clean_df=clean_df,
            quality_report=quality_report,
            graph_context=graph_context,
            verification_context=verification_context,
            account_count=account_count,
            preprocessing_ms=preprocessing_ms,
            graph_build_ms=graph_build_ms,
            verification_index_ms=verification_index_ms,
            v2_graph_context=v2_graph_context,
            graph_v2_build_ms=graph_v2_build_ms,
            prepared_feature_df=prepared_feature_df,
            feature_graph_stats=feature_graph_stats,
            feature_context_ms=feature_context_ms,
        )

    def run_account_investigation(
        self,
        account_id: str,
        df: pd.DataFrame,
        progress_callback: Any = None,
        cancellation_check: Any = None,
        context: Optional[PipelineContext] = None,
        *,
        org_id: str | None = None,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """
        Runs the complete, multi-layer verified detection pipeline for an account.
        Measures monotonic duration for every pipeline step with real timestamps and counts.
        """
        trace = []
        start_total = time.monotonic()

        def _check_cancel():
            if cancellation_check and cancellation_check():
                raise asyncio.CancelledError("Investigation cancelled by user.")

        def _notify(stage_name: str, status: str, meta: dict[str, Any]):
            if progress_callback:
                try:
                    progress_callback(stage_name, status, meta)
                except Exception:
                    pass

        # Step 1: Preprocessing & Data Quality check
        _check_cancel()
        _notify("PREPROCESSING", "RUNNING", {"label": "Running Preprocessing & Data Validation...", "input_count": len(df)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        if context is not None:
            clean_df = context.clean_df
            quality_report = context.quality_report
            # The batch preprocessing pass is shared; report its amortised cost.
            dur_prep = round(
                context.preprocessing_ms / max(1, context.account_count), 2
            )
            shared_preprocessing = True
        else:
            clean_df, quality_report = self.preprocessor.process(df)
            dur_prep = round((time.monotonic() - t0) * 1000, 2)
            shared_preprocessing = False
        t_end_iso = datetime.now(timezone.utc).isoformat()
        prep_meta = {
            "stage": "PREPROCESSING",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_prep,
            "input_count": len(df),
            "output_count": len(clean_df),
            "error": None,
            "quality_score": quality_report.quality_score,
            "shared_batch_context": shared_preprocessing,
        }
        trace.append(prep_meta)
        _notify("PREPROCESSING", "COMPLETED", prep_meta)

        # Step 2: Temporal Analysis (Rules: velocity, burst, passthrough, structuring + P0)
        _check_cancel()
        p0_cfg = self._build_p0_config()
        acc_txs_count = len(clean_df[(clean_df["sender_account_id"] == account_id) | (clean_df["receiver_account_id"] == account_id)])
        _notify("TEMPORAL_ANALYSIS", "RUNNING", {"label": "Running Temporal Velocity & Burst Analysis...", "input_count": acc_txs_count})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        shared_ip_stats = None
        shared_ja3_stats = None
        batch_ctx = None
        if context is not None:
            shared_ip_stats = context.graph_context.shared_ip_accounts.get(account_id)
            shared_ja3_stats = context.graph_context.shared_ja3_accounts.get(account_id)
            batch_ctx = context.graph_context.p1_p2_context
        elif p0_cfg.enable_ja3_signal:
            from ml.features.p0_signals import build_shared_ja3_context

            shared_ja3_stats = build_shared_ja3_context(clean_df, cfg=p0_cfg).get(account_id)
        rule_score, detected_patterns, evidence_list = self.temporal_engine.analyze_rules(
            account_id,
            clean_df,
            p0_config=p0_cfg,
            shared_ip_stats=shared_ip_stats,
            shared_ja3_stats=shared_ja3_stats,
            batch_ctx=batch_ctx,
        )
        dur_temp = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        temp_meta = {
            "stage": "TEMPORAL_ANALYSIS",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_temp,
            "input_count": acc_txs_count,
            "output_count": len(detected_patterns),
            "error": None,
            "rule_score": rule_score,
            "patterns": [p["pattern"] for p in detected_patterns],
        }
        trace.append(temp_meta)
        _notify("TEMPORAL_ANALYSIS", "COMPLETED", temp_meta)

        # Step 3: Transformer Inference (PyTorch sequence anomaly model)
        _check_cancel()
        _notify("TRANSFORMER_INFERENCE", "RUNNING", {"label": "Running Transformer Sequence Inference...", "input_count": min(50, acc_txs_count)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        trans_result = self.temporal_engine.transformer_engine.predict_account(account_id, clean_df)
        t_score = trans_result["temporal_transformer_score"]
        temp_evidence = self.temporal_engine.blend_results(
            account_id,
            rule_score,
            detected_patterns,
            evidence_list,
            t_score,
            informative=acc_txs_count >= p0_cfg.cold_start_min_tx,
        )
        dur_trans = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        trans_meta = {
            "stage": "TRANSFORMER_INFERENCE",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_trans,
            "input_count": min(50, acc_txs_count),
            "output_count": 1,
            "error": None,
            "transformer_score": t_score,
            "experimental": trans_result.get("experimental", True),
            "degraded": trans_result.get("degraded", True),
            "model_status": trans_result.get("model_status", "UNTRAINED"),
        }
        trace.append(trans_meta)
        _notify("TRANSFORMER_INFERENCE", "COMPLETED", trans_meta)

        # Step 4: Behavioral Anomaly Detection (Isolation Forest)
        _check_cancel()
        _notify("BEHAVIORAL_ANALYSIS", "RUNNING", {"label": "Running Behavioral Anomaly Profiling (Isolation Forest)...", "input_count": 8})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        behav_evidence = self.behavioral_detector.assess_account(account_id, clean_df)
        dur_behav = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        behav_meta = {
            "stage": "BEHAVIORAL_ANALYSIS",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_behav,
            "input_count": 8,
            "output_count": 1,
            "error": None,
            "score": behav_evidence.behavioral_score,
            "is_outlier": behav_evidence.is_anomalous,
            "model_status": behav_evidence.model_status,
            "degraded": behav_evidence.degraded,
            "degraded_reason": behav_evidence.degraded_reason,
        }
        trace.append(behav_meta)
        _notify("BEHAVIORAL_ANALYSIS", "COMPLETED", behav_meta)

        # Step 5: Graph Correlation (NetworkX Topology, Fan-in/out, Cycles)
        _check_cancel()
        _notify("GRAPH_CORRELATION", "RUNNING", {"label": "Running Graph Correlation & Topology Analysis...", "input_count": len(clean_df)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        if isinstance(self.graph_engine, FinancialGraphEngine):
            graph_evidence = self.graph_engine.analyze_account(
                account_id,
                clean_df,
                context=context.graph_context if context is not None else None,
                p0_config=p0_cfg,
            )
        else:
            graph_evidence = self.graph_engine.analyze_account(
                account_id,
                clean_df,
                context=context.graph_context if context is not None else None,
            )
        dur_graph = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        graph_meta = {
            "stage": "GRAPH_CORRELATION",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_graph,
            "input_count": len(clean_df),
            "output_count": len(graph_evidence.detected_patterns),
            "error": None,
            "score": graph_evidence.network_risk_score,
            "cycles_found": len(graph_evidence.cycles_detected),
            "shared_batch_context": context is not None,
        }
        trace.append(graph_meta)
        _notify("GRAPH_CORRELATION", "COMPLETED", graph_meta)

        # Step 6: SHAP Explainability (TreeExplainer feature attribution)
        _check_cancel()
        _notify("SHAP_EXPLANATION", "RUNNING", {"label": "Computing SHAP Explainability & Risk Drivers...", "input_count": 8})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        explanation = self.shap_engine.explain_account(account_id, clean_df)
        dur_shap = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        shap_meta = {
            "stage": "SHAP_EXPLANATION",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_shap,
            "input_count": 8,
            "output_count": len(explanation.top_risk_drivers),
            "error": None,
            "top_drivers": explanation.top_risk_drivers,
        }
        trace.append(shap_meta)
        _notify("SHAP_EXPLANATION", "COMPLETED", shap_meta)

        # Collect all corroborated evidence items
        all_evidence: list[EvidenceItem] = (
            temp_evidence.evidence_items
            + behav_evidence.evidence_items
            + graph_evidence.evidence_items
        )

        # Step 7: Rule-Based Formal Verification
        _check_cancel()
        _notify("FORMAL_VERIFICATION", "RUNNING", {"label": "Executing Formal Decision Verification...", "input_count": len(all_evidence)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        verif_report = self.verifier.verify_evidence(
            account_id,
            all_evidence,
            clean_df,
            tx_map=(
                context.verification_context.tx_map if context is not None else None
            ),
            valid_accounts=(
                context.verification_context.valid_accounts if context is not None else None
            ),
        )
        dur_verif = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        verif_meta = {
            "stage": "FORMAL_VERIFICATION",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_verif,
            "input_count": len(all_evidence),
            "output_count": verif_report.passed_checks,
            "error": None,
            "verification_status": verif_report.overall_status,
        }
        trace.append(verif_meta)
        _notify("FORMAL_VERIFICATION", "COMPLETED", verif_meta)

        # Step 8: Threat Memory Pattern Retrieval
        _check_cancel()
        _notify("THREAT_MEMORY", "RUNNING", {"label": "Searching Historical Threat Memory Patterns...", "input_count": 1})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        query_sig = [behav_evidence.extracted_features.get(k, 0.0) for k in behav_evidence.extracted_features]
        t_matches = self.threat_memory.search_similar_patterns(query_sig, top_k=2, org_id=org_id)
        hist_scores = [
            m["historical_risk"] * m["similarity_score"]
            for m in t_matches
            if m.get("confirmed_status") == "TRUE_POSITIVE"
        ]
        hist_score = max(hist_scores, default=0.0)
        dur_tm = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        tm_meta = {
            "stage": "THREAT_MEMORY",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_tm,
            "input_count": 1,
            "output_count": len(t_matches),
            "error": None,
            "matches_found": len(t_matches),
        }
        trace.append(tm_meta)
        _notify("THREAT_MEMORY", "COMPLETED", tm_meta)

        # Step 9: Multi-Layer Evidence Fusion
        _check_cancel()
        _notify("EVIDENCE_FUSION", "RUNNING", {"label": "Executing Multi-Layer Evidence Fusion...", "input_count": len(all_evidence)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        fused_profile = self.fusion_engine.fuse(
            account_id=account_id,
            temporal_score=temp_evidence.temporal_score,
            behavioral_score=behav_evidence.behavioral_score,
            graph_score=graph_evidence.network_risk_score,
            historical_score=hist_score,
            evidence_items=all_evidence,
            threat_memory_matches=t_matches,
            shap_contributions=explanation.to_dict(),
            verification_status=verif_report.overall_status,
            available_layers={
                "temporal": True,
                # A degraded behavioral detector is a heuristic cold start, not
                # a model score, so its layer is excluded rather than counted
                # as zero risk.
                "behavioral": not behav_evidence.degraded,
                "graph": True,
                # Threat memory is available even with no match; zero is real.
                "historical": True,
                # No contextual feature source is wired into the pipeline yet.
                "contextual": False,
            },
        )
        dur_fusion = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        fusion_meta = {
            "stage": "EVIDENCE_FUSION",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_fusion,
            "input_count": len(all_evidence),
            "output_count": 1,
            "error": None,
            "composite_score": fused_profile.composite_score,
            "risk_level": fused_profile.risk_level,
        }
        trace.append(fusion_meta)
        _notify("EVIDENCE_FUSION", "COMPLETED", fusion_meta)

        # Step 10: Local Ollama Investigation Narrative
        _check_cancel()
        _notify("OLLAMA_INVESTIGATION", "RUNNING", {"label": "Generating Local Investigation Intelligence (Ollama / Llama 3)...", "input_count": len(all_evidence)})
        t0 = time.monotonic()
        t_start_iso = datetime.now(timezone.utc).isoformat()
        evidence_descriptions = [e.description for e in all_evidence]
        brief = self.ollama_client.generate_investigation_brief(
            account_id=account_id,
            composite_score=fused_profile.composite_score,
            risk_level=fused_profile.risk_level,
            classification=fused_profile.classification,
            evidence_descriptions=evidence_descriptions,
            top_shap_factors=explanation.top_risk_drivers,
            threat_memory_matches=t_matches,
            formal_verification_status=verif_report.overall_status,
            use_llm=use_llm,
        )

        # Step 10b: Verify the LLM narrative against the ledger, then gate the dossier.
        valid_accounts = (
            context.verification_context.valid_accounts
            if context is not None
            else set(clean_df["sender_account_id"].astype(str)).union(
                set(clean_df["receiver_account_id"].astype(str))
            )
        )
        narrative_check = self.verifier.verify_llm_claims(
            llm_text=brief.get("narrative", ""),
            df=clean_df,
            valid_accounts=valid_accounts,
            account_id=account_id,
            tx_map=(
                context.verification_context.tx_map if context is not None else None
            ),
        )
        brief["verification"] = narrative_check
        brief["is_grounded"] = narrative_check["is_grounded"]
        brief["verification_status"] = narrative_check["verification_status"]
        gate_result = apply_verification_gate(
            profile=fused_profile,
            narrative_check=narrative_check,
            evidence_status=verif_report.overall_status,
            brief=brief,
        )

        dur_llm = round((time.monotonic() - t0) * 1000, 2)
        t_end_iso = datetime.now(timezone.utc).isoformat()
        llm_meta = {
            "stage": "OLLAMA_INVESTIGATION",
            "status": "COMPLETED",
            "started_at": t_start_iso,
            "completed_at": t_end_iso,
            "duration_ms": dur_llm,
            "input_count": len(all_evidence),
            "output_count": 1,
            "error": None,
            "provider": brief["provider"],
            "is_grounded": narrative_check["is_grounded"],
            "verification_status": narrative_check["verification_status"],
            "withheld": brief.get("withheld", False),
        }
        trace.append(llm_meta)
        _notify("OLLAMA_INVESTIGATION", "COMPLETED", llm_meta)

        dur_total = round((time.monotonic() - start_total) * 1000, 2)
        validate_stage_order([stage["stage"] for stage in trace])

        # Intelligence Engine V2 (Supervised Champion + GraphV2 + Missing-Evidence-Aware Fusion)
        prepared_feature_df = (
            context.prepared_feature_df if context is not None else None
        )
        feature_graph_stats = (
            context.feature_graph_stats if context is not None else None
        )
        champ_pred = self.champion_detector.predict_account(
            account_id,
            clean_df,
            prepared_df=prepared_feature_df,
            graph_stats=feature_graph_stats,
        )
        g2_res = self.graph_v2.analyze_account(
            account_id,
            clean_df,
            v2_context=context.v2_graph_context if context is not None else None,
            p0_config=p0_cfg,
        )
        primary_layer = LayerEvidenceInput(
            layer_name="champion_supervised_v2",
            score=champ_pred.risk_score,
            available=not champ_pred.degraded,
            informative=not champ_pred.degraded,
            confidence=0.92 if not champ_pred.degraded else 0.0,
            ood_detected=champ_pred.ood_detected,
            ood_score=champ_pred.ood_score,
        )
        supporting_layers = [
            LayerEvidenceInput(
                layer_name="graph_intelligence_v2",
                score=g2_res.graph_risk_score,
                available=True,
                informative=g2_res.topology_informative,
                confidence=0.88 if g2_res.topology_informative else 0.40,
                reason=g2_res.explanation,
            ),
            LayerEvidenceInput(
                layer_name="temporal_rules",
                score=temp_evidence.temporal_score,
                available=True,
                informative=acc_txs_count >= p0_cfg.cold_start_min_tx,
                confidence=0.80 if acc_txs_count >= p0_cfg.cold_start_min_tx else 0.40,
            ),
            LayerEvidenceInput(
                layer_name="behavioral_iforest",
                score=behav_evidence.behavioral_score,
                available=not behav_evidence.degraded,
                informative=not behav_evidence.degraded,
                confidence=0.75 if not behav_evidence.degraded else 0.0,
            ),
            LayerEvidenceInput(
                layer_name="threat_memory",
                score=hist_score,
                available=True,
                informative=bool(t_matches),
                confidence=0.85 if t_matches else 0.40,
            ),
        ]
        temporal_informative = acc_txs_count >= p0_cfg.cold_start_min_tx
        graph_informative = bool(g2_res.topology_informative)

        # Additive Live GNN (feature-flagged default OFF; fail-closed on timeout/missing/hash-mismatch)
        gnn_res: GNNPredictionResult | None = None
        stacker_weights: dict[str, float] | None = None
        gnn_fusion_w = 0.20
        try:
            from app.core.config import settings as api_settings

            live_gnn_enabled = bool(getattr(api_settings, "ENABLE_LIVE_GNN", False))
            gnn_timeout_ms = float(getattr(api_settings, "GNN_TIMEOUT_MS", 300.0))
            gnn_lookback = int(getattr(api_settings, "GNN_SUBGRAPH_LOOKBACK_DAYS", 30))
            gnn_hops = int(getattr(api_settings, "GNN_SUBGRAPH_HOPS", 2))
            gnn_max_nodes = int(getattr(api_settings, "GNN_SUBGRAPH_MAX_NODES", 250))
            gnn_fusion_w = float(getattr(api_settings, "GNN_FUSION_WEIGHT", 0.20))
        except Exception:
            live_gnn_enabled = False
            gnn_timeout_ms = 300.0
            gnn_lookback = 30
            gnn_hops = 2
            gnn_max_nodes = 250

        if live_gnn_enabled:
            gnn_res = self.gnn_service.score_account(
                account_id,
                clean_df,
                timeout_ms=gnn_timeout_ms,
                lookback_days=gnn_lookback,
                hops=gnn_hops,
                max_nodes=gnn_max_nodes,
            )
            gnn_ok = gnn_res.status == "VERIFIED" and gnn_res.gnn_score is not None
            if gnn_ok and gnn_res.stacker_weights:
                stacker_weights = gnn_res.stacker_weights
            supporting_layers.append(
                LayerEvidenceInput(
                    layer_name="gnn_hybrid_sage_gat",
                    score=float(gnn_res.gnn_risk_score_100 or 0.0) if gnn_ok else 0.0,
                    available=gnn_ok,
                    informative=gnn_ok and graph_informative,
                    confidence=0.88 if (gnn_ok and graph_informative) else 0.35,
                    reason=gnn_res.unavailable_reason or "Hybrid SAGE->GAT->SAGE inference",
                )
            )

        f2_decision = self.fusion_v2.fuse_with_supporting_intelligence(
            account_id,
            primary_layer=primary_layer,
            supporting_layers=supporting_layers,
            # Cold-start accounts (< cold_start_min_tx) with no topology are not
            # "routine clearances" even when the champion emits a low score.
            insufficient_evidence=(not temporal_informative and not graph_informative),
            stacker_weights=stacker_weights,
            gnn_weight=gnn_fusion_w,
        )
        excluded_layers = []
        if not self.temporal_engine.transformer_engine.fusion_eligible:
            excluded_layers.append({
                "layer": "temporal_transformer",
                "reason": self.temporal_engine.transformer_engine.degraded_reason or "NOT_PROMOTED",
            })

        # Ordered unique explainable reason codes across temporal + graph layers
        reason_codes: list[str] = []
        for code in (
            list(getattr(temp_evidence, "reason_codes", []) or [])
            + [str(p.get("pattern", "")) for p in graph_evidence.detected_patterns]
            + [str(p.get("pattern", "")) for p in g2_res.detected_patterns]
        ):
            if code and code not in reason_codes:
                reason_codes.append(code)
        if acc_txs_count < p0_cfg.cold_start_min_tx and "COLD_START_UNINFORMATIVE" not in reason_codes:
            reason_codes.append("COLD_START_UNINFORMATIVE")

        # Whale OOD scale-invariant triage hint (parallel normalized context when OOD triggers)
        supporting_summary = f2_decision.supporting_summary
        if champ_pred.ood_detected:
            from ml.features.extractor_v2 import FeatureExtractorV2

            v2_feats = FeatureExtractorV2.extract_account(
                account_id,
                clean_df,
                include_v2_1=True,
                p0_config=p0_cfg,
                prepared_df=prepared_feature_df,
                graph_stats=feature_graph_stats,
            )
            scale_inv_note = (
                f" [Scale-Invariant OOD Triage: passthrough_24h={v2_feats.get('passthrough_ratio_24h', 0.0):.2f}, "
                f"amount_cv={v2_feats.get('amount_cv', 0.0):.2f}, reciprocity={v2_feats.get('reciprocity_ratio', 0.0):.2f}, "
                f"drain_max={v2_feats.get('balance_drain_ratio_max', 0.0):.2f}]"
            )
            supporting_summary = f"{supporting_summary}{scale_inv_note}".strip()

        expl_dict = explanation.to_dict()
        expl_dict["reason_codes"] = reason_codes

        ja3_flags = [
            str(p.get("pattern", ""))
            for p in detected_patterns
            if str(p.get("pattern", "")) in {"SHARED_JA3_ACCOUNTS", "JA3_KNOWN_AUTOMATION", "JA3_ROTATION"}
        ]

        champ_train_meta = (self.champion_detector.meta.get("training") or {}) if not champ_pred.degraded else {}
        intelligence_v2_payload = {
            "active_primary_model": champ_pred.model_name if not champ_pred.degraded else "BehavioralAnomalyDetector_Fallback",
            "model_version": champ_pred.model_version if not champ_pred.degraded else behav_evidence.model_version,
            "validation_status": (
                (self.champion_detector.meta.get("deployment") or {}).get("status", "UNVERIFIED")
                if not champ_pred.degraded
                else "FALLBACK"
            ),
            "dataset_provenance": (
                f"{champ_train_meta.get('dataset_name', 'unknown')} (SYNTHETIC_INTERNAL; non-bank prevalence)"
                if not champ_pred.degraded
                else "synthetic_seed_v1"
            ),
            "calibration_status": (
                "SYNTHETIC_VALIDATION_CALIBRATED" if not champ_pred.degraded else "UNAVAILABLE"
            ),
            "score_type": (
                "SUPERVISED_V2_INDEX" if not champ_pred.degraded else "UNVALIDATED_RISK_INDEX"
            ),
            "composite_v2_score": f2_decision.composite_risk_score,
            "fusion_strategy": f2_decision.fusion_strategy,
            "evidence_states": f2_decision.layer_states,
            "evidence_weights": f2_decision.layer_weights,
            "missing_layers": f2_decision.missing_layers,
            "excluded_layers": excluded_layers,
            "contradictory_evidence": f2_decision.contradictory_evidence,
            "disagreement_std": f2_decision.disagreement_std,
            "uncertainty": f2_decision.uncertainty,
            "abstention_state": f2_decision.abstention_state,
            "human_review_recommended": f2_decision.human_review_recommended,
            "human_review_reason": f2_decision.human_review_reason,
            "ood_detected": champ_pred.ood_detected,
            "ood_score": champ_pred.ood_score,
            "shap_drivers": champ_pred.shap_drivers,
            "shap_additivity_verified": champ_pred.shap_additivity_verified,
            "graph_v2_explanation": g2_res.explanation,
            "supporting_summary": supporting_summary,
            "reason_codes": reason_codes,
            "ja3_flags": ja3_flags,
            "gnn_score": gnn_res.gnn_score if gnn_res is not None else None,
            "gnn_version": gnn_res.gnn_version if gnn_res is not None else None,
            "gnn_status": gnn_res.status if gnn_res is not None else "DISABLED",
            "gnn_unavailable_reason": gnn_res.unavailable_reason if gnn_res is not None else None,
            "gnn_top_neighbors": gnn_res.top_neighbor_attentions if gnn_res is not None else [],
            "gnn_latency_ms": gnn_res.latency_ms if gnn_res is not None else None,
        }

        return {
            "account_id": account_id,
            "gnn_score": gnn_res.gnn_score if gnn_res is not None else None,
            "gnn_version": gnn_res.gnn_version if gnn_res is not None else None,
            "gnn_evidence": gnn_res.to_dict() if gnn_res is not None else None,
            "risk_profile": fused_profile.to_dict(),
            "intelligence_v2": intelligence_v2_payload,
            "temporal_evidence": {
                "score": temp_evidence.temporal_score,
                "transformer_score": temp_evidence.transformer_score,
                "transformer_experimental": temp_evidence.transformer_experimental,
                "transformer_status": temp_evidence.transformer_status,
                "patterns": temp_evidence.detected_patterns,
            },
            "behavioral_evidence": {
                "score": behav_evidence.behavioral_score,
                "raw_score": behav_evidence.raw_anomaly_score,
                "features": behav_evidence.extracted_features,
                "model_status": behav_evidence.model_status,
                "degraded": behav_evidence.degraded,
                "degraded_reason": behav_evidence.degraded_reason,
            },
            "degraded_mode": bool(behav_evidence.degraded or trans_result.get("degraded", True)),
            "model_provenance": {
                "behavioral": behav_evidence.provenance,
                "transformer": self.temporal_engine.transformer_engine.provenance,
                **({"gnn": self.gnn_service.provenance()} if gnn_res is not None else {}),
            },
            "graph_evidence": {
                "score": graph_evidence.network_risk_score,
                "patterns": graph_evidence.detected_patterns,
                "fan_in": graph_evidence.fan_in_degree,
                "fan_out": graph_evidence.fan_out_degree,
                "cycles": graph_evidence.cycles_detected,
                "shared_device_accounts": graph_evidence.shared_device_accounts,
                "features": (
                    context.graph_context.account_features(account_id)
                    if context is not None
                    else {}
                ),
            },
            "explainability": expl_dict,
            "formal_verification": verif_report.to_dict(),
            "narrative_verification": narrative_check,
            "dossier_status": gate_result["dossier_status"],
            "threat_memory_matches": t_matches,
            "investigation_brief": brief,
            "data_quality": quality_report.to_dict(),
            "pipeline_trace": trace,
            "pipeline_context": {
                "shared": context is not None,
                "batch_preprocessing_ms": context.preprocessing_ms if context else None,
                "batch_graph_build_ms": context.graph_build_ms if context else None,
                "batch_verification_index_ms": (
                    context.verification_index_ms if context else None
                ),
                "batch_account_count": context.account_count if context else None,
            },
            "total_execution_ms": dur_total,
        }


pipeline_orchestrator = AegisPipelineOrchestrator()
