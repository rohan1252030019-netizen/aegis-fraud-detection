"""
AEGIS - Multi-Layer Evidence Fusion Engine

Formula:
    R = f(T, A, G, H, C)

Where:
- T: Temporal Anomaly Score
- A: Behavioral Anomaly Score (Isolation Forest)
- G: Graph Correlation Score (Network topology)
- H: Historical Threat Memory Match Score
- C: Contextual / Entity Risk Score

Design rules:
- A layer that is genuinely unavailable is *missing*, not zero risk. Its weight
  is redistributed across the available layers and the profile reports coverage.
- Every layer's effective weight and contribution is reported.
- Engine disagreement is measured and lowers confidence.
- The output is a risk index, not a calibrated probability of fraud.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from ml.fusion.evidence import EvidenceItem, LayerScore, UnifiedRiskProfile

LAYER_NAMES = ("temporal", "behavioral", "graph", "historical", "contextual")


class EvidenceFusionEngine:
    def __init__(
        self,
        weight_temporal: float = 0.25,
        weight_behavioral: float = 0.25,
        weight_graph: float = 0.30,
        weight_historical: float = 0.10,
        weight_contextual: float = 0.10,
    ):
        # Configurable weights summing to 1.0
        self.w_t = weight_temporal
        self.w_a = weight_behavioral
        self.w_g = weight_graph
        self.w_h = weight_historical
        self.w_c = weight_contextual
        self.weights = {
            "temporal": self.w_t,
            "behavioral": self.w_a,
            "graph": self.w_g,
            "historical": self.w_h,
            "contextual": self.w_c,
        }

    def fuse(
        self,
        account_id: str,
        temporal_score: float = 0.0,
        behavioral_score: float = 0.0,
        graph_score: float = 0.0,
        historical_score: float = 0.0,
        contextual_score: float = 0.0,
        evidence_items: Optional[list[EvidenceItem]] = None,
        threat_memory_matches: Optional[list[dict[str, Any]]] = None,
        shap_contributions: Optional[dict[str, Any]] = None,
        verification_status: str = "VERIFIED",
        available_layers: Optional[dict[str, bool]] = None,
        calibrator: Any = None,
    ) -> UnifiedRiskProfile:
        all_evidence = evidence_items or []
        t_matches = threat_memory_matches or []

        scores = {
            "temporal": float(temporal_score),
            "behavioral": float(behavioral_score),
            "graph": float(graph_score),
            "historical": float(historical_score),
            "contextual": float(contextual_score),
        }
        # Default: every layer is available (backward-compatible weighted sum).
        availability = {
            name: True if available_layers is None else bool(available_layers.get(name, True))
            for name in LAYER_NAMES
        }
        available_names = [
            name for name in LAYER_NAMES if availability[name] and self.weights[name] > 0
        ]
        missing_names = [name for name in LAYER_NAMES if not availability[name]]

        total_weight = sum(self.weights.values()) or 1.0
        available_weight = sum(self.weights[name] for name in available_names)
        coverage = round(available_weight / total_weight, 4) if total_weight else 0.0

        effective_weights = {
            name: (
                self.weights[name] / available_weight
                if name in available_names and available_weight > 0
                else 0.0
            )
            for name in LAYER_NAMES
        }

        raw_weighted = round(
            min(
                100.0,
                max(
                    0.0,
                    sum(scores[name] * self.weights[name] for name in LAYER_NAMES),
                ),
            ),
            1,
        )
        composite = round(
            min(
                100.0,
                max(
                    0.0,
                    sum(scores[name] * effective_weights[name] for name in available_names),
                ),
            ),
            1,
        )
        contributions = {
            name: round(scores[name] * effective_weights[name], 2)
            for name in LAYER_NAMES
        }

        # Weighted standard deviation of the available layer scores. Large
        # disagreement means the engines tell different stories.
        disagreement = 0.0
        if available_names:
            variance = sum(
                effective_weights[name] * (scores[name] - composite) ** 2
                for name in available_names
            )
            disagreement = round(math.sqrt(max(0.0, variance)), 2)
        disagreement_normalised = min(1.0, disagreement / 50.0)
        engine_agreement = round(1.0 - disagreement_normalised, 2)

        # Confidence: converging layers + evidence volume + verification +
        # threat-memory relevance, then penalised for missing coverage and
        # engine disagreement.
        signals_triggered = sum(
            1 for name in available_names if scores[name] >= 40.0
        )
        signal_agreement = (
            signals_triggered / len(available_names) if available_names else 0.0
        )

        confidence_factors = {
            "signal_agreement": round(signal_agreement, 2),
            "evidence_volume": round(min(1.0, len(all_evidence) / 5.0), 2),
            "verification_confidence": 1.0 if verification_status == "VERIFIED" else 0.7,
            "threat_memory_relevance": 0.95 if t_matches else 0.85,
            "layer_coverage": coverage,
            "engine_agreement": engine_agreement,
        }

        derived_confidence = (
            (confidence_factors["signal_agreement"] * 0.35)
            + (confidence_factors["evidence_volume"] * 0.25)
            + (confidence_factors["verification_confidence"] * 0.25)
            + (confidence_factors["threat_memory_relevance"] * 0.15)
        )
        derived_confidence *= 0.90 + 0.10 * coverage
        derived_confidence *= 0.92 + 0.08 * engine_agreement
        derived_confidence = round(max(0.50, min(0.99, derived_confidence)), 2)

        conf_exp = (
            f"Confidence calculated at {round(derived_confidence * 100)}% based on "
            f"{signals_triggered}/{len(available_names) or 0} converging detection "
            f"layers, {len(all_evidence)} corroborated evidence items, "
            f"{coverage:.0%} layer coverage, and {verification_status} audit trail."
        )

        # Classify Account Risk & Typology
        if composite >= 80.0:
            risk_level = "CRITICAL"
            # Never auto-confirm a mule: confirmation requires analyst action.
            classification = "HIGH_RISK_CANDIDATE" if signals_triggered >= 2 else "POTENTIAL_MULE"
        elif composite >= 60.0:
            risk_level = "HIGH"
            classification = "POTENTIAL_MULE"
        elif composite >= 40.0:
            risk_level = "ELEVATED"
            classification = "UNUSUAL"
        elif composite >= 20.0:
            risk_level = "MODERATE"
            classification = "NORMAL"
        else:
            risk_level = "LOW"
            classification = "NORMAL"

        def _layer(
            name: str,
            source: str,
            confidence: float,
            evidence_count: int,
            summary: str,
        ) -> LayerScore:
            note = (
                ""
                if availability[name]
                else "Layer unavailable: treated as missing, weight redistributed."
            )
            return LayerScore(
                source=source,
                score=scores[name],
                confidence=confidence,
                weight=self.weights[name],
                model_version="1.0.0",
                evidence_count=evidence_count,
                summary=summary,
                available=availability[name],
                effective_weight=round(effective_weights[name], 4),
                contribution=contributions[name],
                note=note,
            )

        layer_scores = {
            "temporal": _layer(
                "temporal",
                "Temporal Analysis (Rules + Transformer)",
                0.92,
                sum(1 for e in all_evidence if "TEMPORAL" in str(e.source_type)),
                f"Temporal score: {scores['temporal']}/100",
            ),
            "behavioral": _layer(
                "behavioral",
                "Behavioral Outlier (Isolation Forest)",
                0.91,
                sum(1 for e in all_evidence if "BEHAVIORAL" in str(e.source_type)),
                f"Behavioral score: {scores['behavioral']}/100",
            ),
            "graph": _layer(
                "graph",
                "Graph Topology (NetworkX)",
                0.94,
                sum(1 for e in all_evidence if "GRAPH" in str(e.source_type)),
                f"Network score: {scores['graph']}/100",
            ),
            "threat_memory": _layer(
                "historical",
                "Historical Threat Memory",
                0.95,
                len(t_matches),
                f"Historical match score: {scores['historical']}/100",
            ),
            "contextual": _layer(
                "contextual",
                "Contextual / Entity Risk",
                0.90,
                0,
                f"Contextual score: {scores['contextual']}/100",
            ),
        }

        calibrated_prob: float | None = None
        prob_calibrated = False
        score_type = "UNVALIDATED_RISK_INDEX"
        calibration_status = "UNAVAILABLE"
        calibration_reason = (
            "Runtime scoring returns an evidence-weighted 0-100 risk index; "
            "no held-out production prevalence calibration model is attached."
        )
        calibration_note = (
            "The composite score is an evidence-weighted risk index. "
            "No calibrated fraud probability is claimed."
        )

        if calibrator is not None and hasattr(calibrator, "predict"):
            pred = float(calibrator.predict([composite])[0])
            calibrated_prob = round(min(1.0, max(0.0, pred)), 6)
            prob_calibrated = True
            score_type = "CALIBRATED_PROBABILITY"
            calibration_status = "CALIBRATED"
            method = getattr(calibrator, "method", "fitted")
            calibration_reason = (
                f"Calibrated via validation-fitted {method} probability map."
            )
            calibration_note = (
                f"Calibrated fraud probability estimated via {method} on held-out validation data."
            )

        return UnifiedRiskProfile(
            account_id=account_id,
            composite_score=composite,
            risk_level=risk_level,
            classification=classification,
            confidence=derived_confidence,
            confidence_factors=confidence_factors,
            confidence_explanation=conf_exp,
            layer_scores=layer_scores,
            evidence_items=all_evidence,
            shap_contributions=shap_contributions,
            verification_status=verification_status,
            threat_memory_matches=t_matches,
            raw_weighted_score=raw_weighted,
            layer_coverage=coverage,
            missing_layers=missing_names,
            engine_disagreement=disagreement,
            layer_contributions=contributions,
            probability_calibrated=prob_calibrated,
            calibrated_fraud_probability=calibrated_prob,
            score_type=score_type,
            calibration_status=calibration_status,
            calibration_reason=calibration_reason,
            calibration_note=calibration_note,
        )
