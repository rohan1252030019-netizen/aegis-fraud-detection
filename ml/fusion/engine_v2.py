"""
AEGIS — Evidence Fusion V2 (Missing-Evidence-Aware, Non-Diluting Fusion Framework)

Design Principle:
Weak, sparse, or unavailable secondary evidence MUST NOT automatically dilute a
stronger validated primary supervised detector.

Supports and evaluates 8 fusion architectures under one unified framework:
1. primary_supervised_only          (Champion supervised detector alone)
2. static_weighted_fusion           (Legacy fixed linear weights baseline)
3. validation_weighted_fusion       (Simplex grid-search weights fitted ONLY on validation)
4. reliability_adaptive_fusion      (Entropy/confidence adaptive weights)
5. oof_stacking_fusion              (Out-of-fold cross-fitted meta-classifier)
6. gated_mixture_of_experts         (Routes based on topological informativeness + signal spread)
7. graph_assisted_residual_scoring  (Primary logit + validation-calibrated residual when graph is informative)
8. missing_evidence_aware_fusion    (Semantic states: MISSING, UNAVAILABLE, NEUTRAL, POSITIVE, NEGATIVE, LOW_CONFIDENCE)
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold


class EvidenceState(str, Enum):
    MISSING = "MISSING"
    UNAVAILABLE = "UNAVAILABLE"
    NEUTRAL = "NEUTRAL"
    NEGATIVE = "NEGATIVE"
    POSITIVE = "POSITIVE"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"


@dataclass
class LayerEvidenceInput:
    layer_name: str
    score: float  # 0..100
    available: bool
    informative: bool = True
    confidence: float = 0.90
    reason: str = ""
    ood_detected: bool = False
    ood_score: float = 0.0

    @property
    def state(self) -> EvidenceState:
        if not self.available:
            return EvidenceState.UNAVAILABLE
        if not self.informative:
            return EvidenceState.MISSING
        if self.confidence < 0.65:
            return EvidenceState.LOW_CONFIDENCE
        if self.score >= 55.0:
            return EvidenceState.POSITIVE
        if self.score <= 20.0:
            return EvidenceState.NEGATIVE
        return EvidenceState.NEUTRAL


@dataclass
class FusionV2Decision:
    account_id: str
    composite_risk_score: float
    fusion_strategy: str
    primary_score: float
    layer_states: dict[str, str]
    layer_weights: dict[str, float]
    missing_layers: list[str]
    contradictory_evidence: bool
    disagreement_std: float
    uncertainty: float
    human_review_recommended: bool
    human_review_reason: str
    supporting_summary: str = ""
    abstention_state: str = "AUTOMATED_DECISION"


class FusionStudyMethods:
    """Implements all 8 fusion methods cleanly for unified scientific benchmarking."""

    @staticmethod
    def primary_only(p_sup: np.ndarray) -> np.ndarray:
        return np.clip(p_sup * 100.0, 0.0, 100.0)

    @staticmethod
    def static_weighted(t_rule: np.ndarray, b_if: np.ndarray, g_v1: np.ndarray) -> np.ndarray:
        return np.clip(0.3125 * t_rule + 0.3125 * b_if + 0.375 * g_v1, 0.0, 100.0)

    @staticmethod
    def fit_validation_weighted(
        signals_val: dict[str, np.ndarray],
        y_val: np.ndarray,
    ) -> dict[str, float]:
        """Search convex weights strictly on validation split maximizing PR/separability."""
        from sklearn.metrics import average_precision_score

        keys = list(signals_val.keys())
        best_w = {k: 1.0 / len(keys) for k in keys}
        best_ap = -1.0
        rng = np.random.default_rng(2026)
        # Deterministic Dirichlet simplex search (400 candidates)
        for _ in range(400):
            w_arr = rng.dirichlet(np.ones(len(keys)))
            comb = sum(w_arr[i] * signals_val[keys[i]] for i in range(len(keys)))
            ap = float(average_precision_score(y_val, comb)) if len(np.unique(y_val)) > 1 else 0.0
            if ap > best_ap:
                best_ap = ap
                best_w = {keys[i]: float(w_arr[i]) for i in range(len(keys))}
        return best_w

    @staticmethod
    def apply_weighted(signals: dict[str, np.ndarray], weights: dict[str, float]) -> np.ndarray:
        comb = sum(weights[k] * signals[k] for k in weights)
        return np.clip(comb, 0.0, 100.0)

    @staticmethod
    def reliability_adaptive(
        p_sup: np.ndarray,
        p_seq: np.ndarray,
        g_v2: np.ndarray,
        g_informative: np.ndarray,
    ) -> np.ndarray:
        out = np.zeros(len(p_sup), dtype=float)
        for i in range(len(p_sup)):
            s_sup = float(p_sup[i]) * 100.0
            s_seq = float(p_seq[i]) * 100.0
            s_grp = float(g_v2[i])
            if g_informative[i] > 0.5:
                w = np.array([
                    math.exp(min(3.5, abs(s_sup - 50.0) / 15.0 + 1.0)),
                    math.exp(min(3.0, abs(s_seq - 50.0) / 20.0)),
                    math.exp(min(3.0, abs(s_grp - 50.0) / 20.0)),
                ])
                w /= w.sum()
                out[i] = w[0] * s_sup + w[1] * s_seq + w[2] * s_grp
            else:
                # Graph uninformative: reallocate strictly to primary + temporal
                w = np.array([0.80, 0.20])
                out[i] = w[0] * s_sup + w[1] * s_seq
        return np.clip(out, 0.0, 100.0)

    @staticmethod
    def fit_oof_stacking(
        X_meta_val: np.ndarray,
        y_val: np.ndarray,
        seed: int = 42,
    ) -> LogisticRegression:
        # Strict Stratified K-Fold OOF validation regularization check
        skf = StratifiedKFold(n_splits=min(4, max(2, int(y_val.sum()))), shuffle=True, random_state=seed)
        best_c = 1.0
        best_ap = -1.0
        from sklearn.metrics import average_precision_score

        for c_val in (0.1, 0.5, 1.0, 2.0):
            oof = np.zeros(len(y_val), dtype=float)
            for tr_i, va_i in skf.split(X_meta_val, y_val):
                clf = LogisticRegression(C=c_val, class_weight="balanced", max_iter=1000, random_state=seed)
                clf.fit(X_meta_val[tr_i], y_val[tr_i])
                oof[va_i] = clf.predict_proba(X_meta_val[va_i])[:, 1]
            ap = float(average_precision_score(y_val, oof)) if len(np.unique(y_val)) > 1 else 0.0
            if ap > best_ap:
                best_ap = ap
                best_c = c_val

        final_clf = LogisticRegression(C=best_c, class_weight="balanced", max_iter=1000, random_state=seed)
        final_clf.fit(X_meta_val, y_val)
        return final_clf

    @staticmethod
    def fit_gated_moe(
        p_sup_val: np.ndarray,
        p_seq_val: np.ndarray,
        p_gnn_val: np.ndarray,
        g_inf_val: np.ndarray,
        y_val: np.ndarray,
        seed: int = 42,
    ) -> dict[str, LogisticRegression]:
        """Gated Mixture of Experts: separate experts for topological vs non-topological accounts."""
        topo_mask = g_inf_val > 0.5
        X_full = np.column_stack([p_sup_val, p_seq_val, p_gnn_val])
        X_notopo = np.column_stack([p_sup_val, p_seq_val])

        exp_topo = LogisticRegression(C=0.5, class_weight="balanced", max_iter=1000, random_state=seed)
        if np.sum(topo_mask) >= 10 and len(np.unique(y_val[topo_mask])) > 1:
            exp_topo.fit(X_full[topo_mask], y_val[topo_mask])
        else:
            exp_topo.fit(X_full, y_val)

        exp_notopo = LogisticRegression(C=0.5, class_weight="balanced", max_iter=1000, random_state=seed)
        if np.sum(~topo_mask) >= 10 and len(np.unique(y_val[~topo_mask])) > 1:
            exp_notopo.fit(X_notopo[~topo_mask], y_val[~topo_mask])
        else:
            exp_notopo.fit(X_notopo, y_val)

        return {"topo": exp_topo, "notopo": exp_notopo}

    @staticmethod
    def apply_gated_moe(
        moe: dict[str, LogisticRegression],
        p_sup: np.ndarray,
        p_seq: np.ndarray,
        p_gnn: np.ndarray,
        g_inf: np.ndarray,
    ) -> np.ndarray:
        X_full = np.column_stack([p_sup, p_seq, p_gnn])
        X_notopo = np.column_stack([p_sup, p_seq])
        out = np.zeros(len(p_sup), dtype=float)
        topo_mask = g_inf > 0.5
        if np.any(topo_mask):
            out[topo_mask] = moe["topo"].predict_proba(X_full[topo_mask])[:, 1] * 100.0
        if np.any(~topo_mask):
            out[~topo_mask] = moe["notopo"].predict_proba(X_notopo[~topo_mask])[:, 1] * 100.0
        return np.clip(out, 0.0, 100.0)

    @staticmethod
    def fit_graph_residual(
        p_sup_val: np.ndarray,
        p_gnn_val: np.ndarray,
        g_inf_val: np.ndarray,
        y_val: np.ndarray,
    ) -> float:
        """Fit bounded residual scaling alpha in [0.0, 0.25] so graph only nudges when informative & beneficial."""
        from sklearn.metrics import average_precision_score

        best_alpha = 0.0
        best_ap = float(average_precision_score(y_val, p_sup_val)) if len(np.unique(y_val)) > 1 else 0.0
        for alpha in (0.0, 0.05, 0.10, 0.15, 0.20, 0.25):
            # Only apply positive boost or informative nudge where g_inf == 1
            cand = p_sup_val + alpha * g_inf_val * (p_gnn_val - p_sup_val)
            ap = float(average_precision_score(y_val, cand)) if len(np.unique(y_val)) > 1 else 0.0
            if ap > best_ap + 1e-4:
                best_ap = ap
                best_alpha = alpha
        return best_alpha

    @staticmethod
    def apply_graph_residual(
        p_sup: np.ndarray,
        p_gnn: np.ndarray,
        g_inf: np.ndarray,
        alpha: float,
    ) -> np.ndarray:
        cand = p_sup + alpha * g_inf * (p_gnn - p_sup)
        return np.clip(cand * 100.0, 0.0, 100.0)


class EvidenceFusionV2:
    """Production-ready Missing-Evidence-Aware Fusion & Investigation Attribution Engine."""

    def __init__(self, primary_dominance_floor: float = 0.85, residual_alpha: float = 0.10):
        self.primary_dominance_floor = primary_dominance_floor
        self.residual_alpha = residual_alpha

    def fuse_with_supporting_intelligence(
        self,
        account_id: str,
        *,
        primary_layer: LayerEvidenceInput,
        supporting_layers: list[LayerEvidenceInput],
        insufficient_evidence: bool = False,
        stacker_weights: dict[str, float] | None = None,
        gnn_weight: float = 0.20,
    ) -> FusionV2Decision:
        all_layers = [primary_layer] + supporting_layers
        states = {layer.layer_name: layer.state.value for layer in all_layers}
        missing = [
            layer.layer_name
            for layer in all_layers
            if layer.state in {EvidenceState.MISSING, EvidenceState.UNAVAILABLE}
        ]

        gnn_layer = next(
            (layer for layer in supporting_layers if layer.layer_name == "gnn_hybrid_sage_gat"),
            None,
        )
        gnn_unavailable = gnn_layer is not None and not gnn_layer.available

        # Distinguish informative active supporting layers from missing/unavailable
        informative_support = [
            layer
            for layer in supporting_layers
            if layer.state not in {EvidenceState.MISSING, EvidenceState.UNAVAILABLE, EvidenceState.LOW_CONFIDENCE}
        ]

        # Compute primary non-diluted anchor score (with optional learned RF+GNN stacker or config weight)
        if primary_layer.available and primary_layer.informative:
            base = float(primary_layer.score)
            non_gnn_support = [
                layer for layer in informative_support if layer.layer_name != "gnn_hybrid_sage_gat"
            ]
            if gnn_layer is not None and gnn_layer.available and gnn_layer.informative:
                p_rf = float(np.clip(base / 100.0, 0.0, 1.0))
                p_gnn = float(np.clip(gnn_layer.score / 100.0, 0.0, 1.0))
                if (
                    isinstance(stacker_weights, dict)
                    and "intercept" in stacker_weights
                    and "rf_coef" in stacker_weights
                    and "gnn_coef" in stacker_weights
                ):
                    z = (
                        float(stacker_weights["intercept"])
                        + float(stacker_weights["rf_coef"]) * p_rf
                        + float(stacker_weights["gnn_coef"]) * p_gnn
                    )
                    z = max(-30.0, min(30.0, z))
                    stacked = (1.0 / (1.0 + math.exp(-z))) * 100.0
                    strategy = "GNN_VALIDATION_STACKER"
                    w_gnn = round(abs(float(stacker_weights["gnn_coef"])) / max(1e-6, abs(float(stacker_weights["rf_coef"])) + abs(float(stacker_weights["gnn_coef"]))), 3)
                else:
                    w_g = float(np.clip(gnn_weight, 0.0, 0.5))
                    stacked = (1.0 - w_g) * base + w_g * float(gnn_layer.score)
                    strategy = "CHAMPION_GNN_CONFIG_FUSION"
                    w_gnn = round(w_g, 3)

                if non_gnn_support and self.residual_alpha > 0:
                    sup_mean = float(np.mean([layer.score for layer in non_gnn_support]))
                    composite = stacked + self.residual_alpha * (sup_mean - stacked)
                else:
                    composite = stacked

                rem_w = max(0.0, 1.0 - (self.residual_alpha if non_gnn_support else 0.0))
                weights = {
                    primary_layer.layer_name: round(rem_w * (1.0 - w_gnn), 3),
                    "gnn_hybrid_sage_gat": round(rem_w * w_gnn, 3),
                }
                for layer in supporting_layers:
                    if layer.layer_name == "gnn_hybrid_sage_gat":
                        continue
                    weights[layer.layer_name] = (
                        round(self.residual_alpha / len(non_gnn_support), 3)
                        if layer in non_gnn_support
                        else 0.0
                    )
            else:
                if informative_support and self.residual_alpha > 0:
                    sup_mean = float(np.mean([layer.score for layer in informative_support]))
                    # Bounded non-diluting residual adjustment
                    composite = base + self.residual_alpha * (sup_mean - base)
                    strategy = "CHAMPION_WITH_SUPPORTING_RESIDUAL"
                else:
                    composite = base
                    strategy = "CHAMPION_PRIMARY_PRESERVED"
                weights = {primary_layer.layer_name: round(1.0 - (self.residual_alpha if informative_support else 0.0), 3)}
                for layer in supporting_layers:
                    weights[layer.layer_name] = (
                        round(self.residual_alpha / len(informative_support), 3)
                        if layer in informative_support
                        else 0.0
                    )
        else:
            # Degraded fallback: average only informative available supporting layers
            if informative_support:
                composite = float(np.mean([layer.score for layer in informative_support]))
                w_val = round(1.0 / len(informative_support), 3)
                weights = {layer.layer_name: (w_val if layer in informative_support else 0.0) for layer in all_layers}
                strategy = "FALLBACK_SUPPORTING_ONLY"
            else:
                composite = 0.0
                weights = {layer.layer_name: 0.0 for layer in all_layers}
                strategy = "NO_EVIDENCE_AVAILABLE"

        composite = round(float(np.clip(composite, 0.0, 100.0)), 2)

        # Measure disagreement & contradictory signals strictly among informative layers
        active_scores = [layer.score for layer in all_layers if layer.state not in {EvidenceState.MISSING, EvidenceState.UNAVAILABLE}]
        disagreement = round(float(np.std(active_scores)), 2) if len(active_scores) >= 2 else 0.0
        pos_present = any(layer.state == EvidenceState.POSITIVE for layer in all_layers)
        neg_present = any(layer.state == EvidenceState.NEGATIVE for layer in all_layers)
        rf_gnn_disagreement = bool(
            primary_layer.available
            and primary_layer.informative
            and gnn_layer is not None
            and gnn_layer.available
            and gnn_layer.informative
            and abs(float(primary_layer.score) - float(gnn_layer.score)) >= 35.0
        )
        contradictory = bool((pos_present and neg_present and disagreement >= 25.0) or rf_gnn_disagreement)

        # Quantify uncertainty from missingness, primary/GNN unavailability, OOD shift, and disagreement
        coverage_penalty = len(missing) / max(1, len(all_layers))
        ood_penalty = 0.25 * min(1.0, float(getattr(primary_layer, "ood_score", 0.0))) if getattr(primary_layer, "ood_detected", False) else 0.0
        gnn_unavailable_penalty = 0.35 if gnn_unavailable else 0.0
        rf_gnn_gap_penalty = 0.20 if rf_gnn_disagreement else 0.0
        uncertainty = round(
            float(
                np.clip(
                    0.15 * coverage_penalty
                    + 0.50 * min(1.0, disagreement / 60.0)
                    + (0.35 if not (primary_layer.available and primary_layer.informative) else 0.0)
                    + ood_penalty
                    + gnn_unavailable_penalty
                    + rf_gnn_gap_penalty,
                    0.0,
                    1.0,
                )
            ),
            3,
        )

        # Human-in-the-loop escalation triggers (missing/OOD evidence NEVER equals routine clearance)
        review_reasons = []
        if composite >= 55.0:
            review_reasons.append(f"High risk score ({composite}/100)")
        if not (primary_layer.available and primary_layer.informative):
            review_reasons.append("Primary supervised detector unavailable/uninformative (insufficient evidence for clearance)")
        if gnn_unavailable:
            review_reasons.append(f"Live GNN unavailable ({gnn_layer.reason or 'gnn_unavailable'})")
        if getattr(primary_layer, "ood_detected", False):
            review_reasons.append(
                f"Out-of-distribution feature shift (ood={getattr(primary_layer, 'ood_score', 0.0):.2f}; abstention gate triggered)"
            )
        if rf_gnn_disagreement:
            review_reasons.append(
                f"Strong RF-vs-GNN disagreement (RF={primary_layer.score:.1f} vs GNN={gnn_layer.score:.1f})"
            )
        elif contradictory:
            review_reasons.append(f"Contradictory multi-layer signals (std={disagreement})")
        if insufficient_evidence:
            review_reasons.append(
                "Cold-start / insufficient evidence (temporal and graph layers both uninformative)"
            )
        if uncertainty >= 0.45:
            review_reasons.append(f"Elevated investigation uncertainty ({uncertainty:.2f})")
        human_review = bool(review_reasons)
        abstention_state = (
            "ABSTAIN_HUMAN_REVIEW"
            if (
                insufficient_evidence
                or getattr(primary_layer, "ood_detected", False)
                or uncertainty >= 0.45
                or not (primary_layer.available and primary_layer.informative)
            )
            else ("ESCALATED_HIGH_RISK" if human_review else "AUTOMATED_DECISION")
        )

        return FusionV2Decision(
            account_id=account_id,
            composite_risk_score=composite,
            fusion_strategy=strategy,
            primary_score=round(float(primary_layer.score), 2),
            layer_states=states,
            layer_weights=weights,
            missing_layers=missing,
            contradictory_evidence=contradictory,
            disagreement_std=disagreement,
            uncertainty=uncertainty,
            human_review_recommended=human_review,
            human_review_reason="; ".join(review_reasons) if review_reasons else "Routine automated clearance",
            supporting_summary=(
                f"Primary={primary_layer.score:.1f} ({states[primary_layer.layer_name]}); "
                f"Missing={missing or 'None'}; Disagreement={disagreement:.1f}"
            ),
            abstention_state=abstention_state,
        )
