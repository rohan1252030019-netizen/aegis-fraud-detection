"""AEGIS - Scientific Explainability (XAI) Fidelity & Stability Verification (Phase 7).

Evaluates whether SHAP feature attributions accurately reflect the IsolationForest
detector behavior:
1. Deletion faithfulness: masking top positive drivers toward background median
   reduces anomaly score / raises decision_function safety.
2. Insertion faithfulness: adding top positive drivers to a neutral baseline vector
   increases anomaly risk.
3. Perturbation stability: rank/cosine stability under small Gaussian perturbations.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector
from ml.explainability.engine import ExplanationResult


def _background_median(background_df: pd.DataFrame | None) -> dict[str, float]:
    defaults = {
        "tx_count": 3.0,
        "avg_amount": 5000.0,
        "amount_std": 500.0,
        "send_recv_ratio": 0.5,
        "unique_counterparties": 2.0,
        "tx_velocity_per_day": 0.5,
        "max_amount_ratio": 1.5,
        "weekend_tx_ratio": 0.1,
    }
    if background_df is not None and not background_df.empty:
        for col in BEHAVIORAL_FEATURES:
            if col in background_df.columns:
                defaults[col] = float(background_df[col].median())
    return defaults


def _score_vector(detector: BehavioralAnomalyDetector, feat_vec: dict[str, float]) -> float:
    frame = pd.DataFrame([{f: float(feat_vec[f]) for f in BEHAVIORAL_FEATURES}])[BEHAVIORAL_FEATURES]
    return float(detector.model.decision_function(frame)[0])


def evaluate_xai_fidelity(
    detector: BehavioralAnomalyDetector,
    account_id: str,
    df: pd.DataFrame,
    explanation: ExplanationResult,
    *,
    background_features_df: pd.DataFrame | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute deletion curve, insertion curve, and perturbation stability metrics."""
    if not detector.is_trained or detector.degraded:
        return {
            "status": "DEGRADED",
            "reason": "Behavioral detector is degraded or untrained; XAI fidelity unavailable.",
            "additivity_verified": explanation.additivity_verified,
        }

    baseline = _background_median(background_features_df)
    current = detector.extract_features(account_id, df)
    ranked = sorted(
        explanation.contributions,
        key=lambda c: c.contribution,
        reverse=True,
    )
    risk_drivers = [c.feature for c in ranked if c.contribution > 0]
    if not risk_drivers:
        risk_drivers = [c.feature for c in ranked]

    orig_decision = _score_vector(detector, current)
    base_decision = _score_vector(detector, baseline)

    # Deletion: replace top-k risk drivers with background baseline values
    del_vec = dict(current)
    deletion_decisions = [orig_decision]
    for feat in risk_drivers[:4]:
        del_vec[feat] = baseline[feat]
        deletion_decisions.append(_score_vector(detector, del_vec))

    # Insertion: start from baseline and inject top-k risk drivers from target account
    ins_vec = dict(baseline)
    insertion_decisions = [base_decision]
    for feat in risk_drivers[:4]:
        ins_vec[feat] = current[feat]
        insertion_decisions.append(_score_vector(detector, ins_vec))

    # Lower decision_function => higher anomaly risk in sklearn IsolationForest
    deletion_risk_drop = round(float(deletion_decisions[-1] - orig_decision), 6)
    insertion_risk_gain = round(float(base_decision - insertion_decisions[-1]), 6)

    # Perturbation stability (3 noisy copies at +/- 0.5% relative jitter)
    rng = np.random.default_rng(seed)
    base_contribs = {c.feature: float(c.raw_shap_value) for c in explanation.contributions}
    base_arr = np.asarray([base_contribs[f] for f in BEHAVIORAL_FEATURES], dtype=float)
    base_norm = float(np.linalg.norm(base_arr))

    cosines: list[float] = []
    if explanation.explanation_status == "VERIFIED" and hasattr(detector, "model"):
        from ml.explainability.engine import SHAPExplainabilityEngine

        explainer = SHAPExplainabilityEngine()
        for _ in range(3):
            noisy_feat = {
                f: max(0.0, float(current[f]) * (1.0 + float(rng.normal(0.0, 0.005))))
                for f in BEHAVIORAL_FEATURES
            }
            # Evaluate directly on perturbed feature vector via synthetic 1-row explainer path
            perturbed_res = explainer.explain_from_features(
                account_id=account_id,
                feat_dict=noisy_feat,
                detector=detector,
            )
            p_map = {c.feature: float(c.raw_shap_value) for c in perturbed_res.contributions}
            p_arr = np.asarray([p_map[f] for f in BEHAVIORAL_FEATURES], dtype=float)
            p_norm = float(np.linalg.norm(p_arr))
            if base_norm > 0 and p_norm > 0:
                cosines.append(float(np.dot(base_arr, p_arr) / (base_norm * p_norm)))

    return {
        "status": "MEASURED",
        "model_version": explanation.model_used,
        "additivity_verified": explanation.additivity_verified,
        "additivity_error": explanation.additivity_error,
        "original_decision_function": round(orig_decision, 6),
        "baseline_decision_function": round(base_decision, 6),
        "deletion_decision_curve": [round(x, 6) for x in deletion_decisions],
        "insertion_decision_curve": [round(x, 6) for x in insertion_decisions],
        "deletion_safety_gain": deletion_risk_drop,
        "insertion_risk_gain": insertion_risk_gain,
        "perturbation_mean_cosine": round(float(np.mean(cosines)), 6) if cosines else None,
        "top_drivers_evaluated": risk_drivers[:4],
    }
