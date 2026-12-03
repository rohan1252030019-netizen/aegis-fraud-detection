"""
AEGIS - SHAP-Based Explainability Engine
Requirement: VIT FF No. 180 Section 2.4 / Patent Cl. 5
Calculates exact feature contributions to the behavioral anomaly score using SHAP TreeExplainer.
Outputs:
- Top contributing features
- Positive vs negative contributions
- Feature values and baseline comparison
- Natural language explanation of driving factors

Honesty rules:
- A genuine TreeExplainer result is only reported when the SHAP matrix has the
  expected feature dimension and its values are additive for the model output
  that SHAP actually explains (the Isolation Forest raw path-length score).
- SHAP for IsolationForest explains the raw path-length score, NOT the
  transformed 0-100 risk score. The transform is exposed explicitly.
- If genuine SHAP cannot be produced, the engine returns a heuristic fallback
  that is labelled as such, with the reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
import pandas as pd
import shap

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector


TREE_EXPLAINER = "IsolationForest_TreeExplainer"
HEURISTIC_FALLBACK = "HEURISTIC_FALLBACK"
ADDITIVITY_TOLERANCE = 1e-5


@dataclass
class FeatureContribution:
    feature: str
    feature_value: float
    contribution: float  # SHAP value, sign inverted so positive = increases risk
    direction: str       # "INCREASES_RISK" or "DECREASES_RISK"
    description: str
    raw_shap_value: float = 0.0


@dataclass
class ExplanationResult:
    account_id: str
    base_value: float
    contributions: list[FeatureContribution] = field(default_factory=list)
    top_risk_drivers: list[str] = field(default_factory=list)
    narrative: str = ""
    model_used: str = TREE_EXPLAINER
    model_version: str = "1.0.0"
    feature_order: list[str] = field(default_factory=lambda: list(BEHAVIORAL_FEATURES))
    raw_model_output: Optional[float] = None
    decision_function: Optional[float] = None
    risk_score_transform: str = (
        "IsolationForest decision_function is mapped to 0-100 with "
        "(0.3 - decision) / 0.6. SHAP values explain the raw path-length "
        "score, not the 0-100 risk score."
    )
    additivity_error: Optional[float] = None
    additivity_verified: Optional[bool] = None
    explanation_status: str = HEURISTIC_FALLBACK
    fallback_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "base_value": self.base_value,
            "contributions": [
                {
                    "feature": c.feature,
                    "value": c.feature_value,
                    "contribution": c.contribution,
                    "raw_shap_value": c.raw_shap_value,
                    "direction": c.direction,
                    "description": c.description,
                }
                for c in self.contributions
            ],
            "top_risk_drivers": self.top_risk_drivers,
            "narrative": self.narrative,
            "model_used": self.model_used,
            "model_version": self.model_version,
            "feature_order": self.feature_order,
            "raw_model_output": self.raw_model_output,
            "decision_function": self.decision_function,
            "risk_score_transform": self.risk_score_transform,
            "additivity_error": self.additivity_error,
            "additivity_verified": self.additivity_verified,
            "explanation_status": self.explanation_status,
            "fallback_reason": self.fallback_reason,
        }


def _single_scalar(value: Any, label: str) -> float:
    """Convert an expected value to a scalar only when it contains one value.

    SHAP returns ``expected_value`` as a 0-d array, a 1-element array or a
    Python float depending on the model and SHAP version. Anything else is a
    contract violation and must not be silently truncated.
    """
    array = np.asarray(value, dtype=float).ravel()
    if array.size != 1:
        raise ValueError(
            f"{label} must contain exactly one scalar; got shape "
            f"{np.asarray(value).shape} with {array.size} values"
        )
    scalar = float(array[0])
    if not np.isfinite(scalar):
        raise ValueError(f"{label} is not finite: {scalar!r}")
    return scalar


def _average_path_length_max_samples(model: Any) -> float:
    """Normalisation constant used by IsolationForest's score transform."""
    max_samples = getattr(model, "max_samples_", None)
    if max_samples is None:
        max_samples = getattr(model, "max_samples", 256)
    max_samples = float(max_samples)
    try:
        from sklearn.ensemble._iforest import _average_path_length

        return float(_average_path_length([max_samples])[0])
    except Exception:
        if max_samples <= 1:
            return 1.0
        if max_samples == 2:
            return 1.0
        return (
            2.0 * (np.log(max_samples - 1.0) + 0.5772156649015329)
            - 2.0 * (max_samples - 1.0) / max_samples
        )


class SHAPExplainabilityEngine:
    def __init__(self, behavioral_detector: Optional[BehavioralAnomalyDetector] = None):
        self.detector = behavioral_detector or BehavioralAnomalyDetector()
        self.explainer: Optional[shap.TreeExplainer] = None
        self.explainer_error: str = ""

    def _ensure_explainer(self) -> None:
        # Never train on the scoring batch. If no verified model is loaded,
        # explain_account falls back to heuristic attributions below.
        if self.explainer is not None or not self.detector.is_trained:
            return
        try:
            self.explainer = shap.TreeExplainer(self.detector.model)
        except Exception as exc:
            self.explainer = None
            self.explainer_error = f"{type(exc).__name__}: {exc}"

    def explain_account(self, account_id: str, df: pd.DataFrame) -> ExplanationResult:
        feat_dict = self.detector.extract_features(account_id, df)
        return self.explain_from_features(account_id=account_id, feat_dict=feat_dict)

    def explain_from_features(
        self,
        *,
        account_id: str,
        feat_dict: dict[str, float],
        detector: Optional[BehavioralAnomalyDetector] = None,
    ) -> ExplanationResult:
        active_detector = detector or self.detector
        if active_detector is not self.detector and active_detector.is_trained:
            explainer = shap.TreeExplainer(active_detector.model)
            explainer_error = ""
        else:
            self._ensure_explainer()
            explainer = self.explainer
            explainer_error = self.explainer_error

        vector = np.array([[feat_dict[f] for f in BEHAVIORAL_FEATURES]], dtype=float)

        contributions: list[FeatureContribution] = []
        base_val = 0.0
        used_tree_explainer = False
        raw_output: Optional[float] = None
        decision: Optional[float] = None
        additivity_error: Optional[float] = None
        additivity_verified: Optional[bool] = None
        explanation_status = HEURISTIC_FALLBACK
        fallback_reason = explainer_error

        if explainer is not None:
            try:
                shap_vals = np.asarray(explainer.shap_values(vector), dtype=float)
                if shap_vals.ndim == 2 and shap_vals.shape[0] == 1:
                    shap_vals = shap_vals[0]
                if shap_vals.ndim != 1:
                    raise ValueError(
                        f"SHAP values must be one-dimensional after batch squeeze; "
                        f"got shape {shap_vals.shape}"
                    )
                if shap_vals.shape[0] != len(BEHAVIORAL_FEATURES):
                    raise ValueError(
                        f"SHAP feature count {shap_vals.shape[0]} does not match "
                        f"BEHAVIORAL_FEATURES ({len(BEHAVIORAL_FEATURES)})"
                    )

                base_val = _single_scalar(explainer.expected_value, "expected_value")

                # IsolationForest TreeExplainer explains the raw path-length
                # score. Reconstruct score_samples and verify additivity.
                explained_path_length = base_val + float(shap_vals.sum())
                norm = _average_path_length_max_samples(active_detector.model)
                reconstructed_score = -2.0 ** (-explained_path_length / norm)
                raw_output = float(active_detector.model.score_samples(vector)[0])
                decision = float(active_detector.model.decision_function(vector)[0])
                additivity_error = abs(reconstructed_score - raw_output)
                additivity_verified = bool(additivity_error <= ADDITIVITY_TOLERANCE)

                for i, feat in enumerate(BEHAVIORAL_FEATURES):
                    raw_shap = float(shap_vals[i])
                    # In Isolation Forest SHAP, lower prediction value means
                    # anomalous, so negative SHAP increases fraud anomaly risk.
                    # Invert for intuitive risk reporting.
                    risk_contrib = round(-raw_shap, 4)
                    direction = "INCREASES_RISK" if risk_contrib > 0 else "DECREASES_RISK"
                    val = float(feat_dict[feat])
                    desc = (
                        f"{feat.replace('_', ' ').title()}: observed {val} "
                        f"(SHAP contribution {risk_contrib:+0.3f})"
                    )
                    contributions.append(
                        FeatureContribution(
                            feature=feat,
                            feature_value=val,
                            contribution=risk_contrib,
                            direction=direction,
                            description=desc,
                            raw_shap_value=round(raw_shap, 4),
                        )
                    )

                used_tree_explainer = bool(contributions)
                if additivity_verified:
                    explanation_status = "VERIFIED"
                    fallback_reason = ""
                else:
                    explanation_status = "ADDITIVITY_MISMATCH"
                    fallback_reason = (
                        f"SHAP additivity error {additivity_error:.6g} exceeds "
                        f"tolerance {ADDITIVITY_TOLERANCE:g}"
                    )
            except Exception as exc:
                contributions = []
                used_tree_explainer = False
                explanation_status = HEURISTIC_FALLBACK
                fallback_reason = f"{type(exc).__name__}: {exc}"

        # Fallback if SHAP is unavailable or fails validation.
        if not contributions:
            for feat in BEHAVIORAL_FEATURES:
                val = float(feat_dict[feat])
                heuristic_contrib = (
                    0.15
                    if (feat == "tx_velocity_per_day" and val > 2.0)
                    or (feat == "send_recv_ratio" and 0.8 <= val <= 1.2)
                    else 0.01
                )
                contributions.append(
                    FeatureContribution(
                        feature=feat,
                        feature_value=val,
                        contribution=heuristic_contrib,
                        direction=(
                            "INCREASES_RISK" if heuristic_contrib > 0.05 else "NEUTRAL"
                        ),
                        description=f"{feat}: {val} (heuristic fallback, not SHAP)",
                        raw_shap_value=0.0,
                    )
                )
            used_tree_explainer = False
            explanation_status = HEURISTIC_FALLBACK
            base_val = 0.0
            if not fallback_reason:
                fallback_reason = "No verified behavioral model or SHAP explainer available."

        # Sort by absolute risk contribution.
        contributions.sort(key=lambda c: abs(c.contribution), reverse=True)
        top_drivers = [
            c.feature for c in contributions if c.direction == "INCREASES_RISK"
        ][:3]

        narrative = (
            f"Account {account_id}'s anomaly score is primarily driven by: "
            + ", ".join(
                [
                    f"{c.feature} (value={c.feature_value}, impact={c.contribution:+0.2f})"
                    for c in contributions[:2]
                ]
            )
            + "."
        )
        if not used_tree_explainer:
            narrative += " Explanation source: heuristic fallback, not SHAP."

        return ExplanationResult(
            account_id=account_id,
            base_value=round(base_val, 6),
            contributions=contributions,
            top_risk_drivers=top_drivers,
            narrative=narrative,
            model_used=TREE_EXPLAINER if used_tree_explainer else HEURISTIC_FALLBACK,
            model_version=str(getattr(active_detector, "version", "1.0.0")),
            feature_order=list(BEHAVIORAL_FEATURES),
            raw_model_output=round(raw_output, 6) if raw_output is not None else None,
            decision_function=round(decision, 6) if decision is not None else None,
            additivity_error=(
                round(additivity_error, 12) if additivity_error is not None else None
            ),
            additivity_verified=additivity_verified,
            explanation_status=explanation_status,
            fallback_reason=fallback_reason,
        )
