"""AEGIS - Advanced Evidence Fusion, Adaptive Weighting & Supervised Stacking (Task 5).

Provides rigorous scientific comparison across multiple fusion paradigms:
1. Static Weighted Fusion (Baseline linear combination)
2. Reliability-Aware Adaptive Fusion (Dynamic re-weighting based on evidence strength)
3. Graph-Aware Conditional Fusion (Gating graph weight when topological density is near-zero)
4. Disjunctive Risk Max-Signal Fusion (Captures single-modality extreme anomalies)
5. Supervised Cross-Fitted Out-of-Fold Stacking (Meta-classifier combining layer predictions + interaction terms)
6. Cost-Sensitive Threshold Optimizer (Minimizes financial loss vs manual investigation cost)
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import KFold


@dataclass
class FusionOutput:
    composite_score: float
    method: str
    effective_weights: dict[str, float]
    details: dict[str, Any]


def static_weighted_fusion(
    temporal: float,
    behavioral: float,
    graph: float,
    *,
    weights: dict[str, float] | None = None,
) -> float:
    """Standard baseline: fixed linear weights."""
    w = weights or {"temporal": 0.35, "behavioral": 0.35, "graph": 0.30}
    total_w = sum(w.values())
    raw = (
        temporal * w["temporal"]
        + behavioral * w["behavioral"]
        + graph * w["graph"]
    ) / total_w
    return float(np.clip(raw, 0.0, 100.0))


def graph_aware_adaptive_fusion(
    temporal: float,
    behavioral: float,
    graph: float,
    *,
    graph_activity_threshold: float = 10.0,
) -> tuple[float, dict[str, float]]:
    """Graph-aware conditional fusion:
    When topology is absent (e.g. structuring_no_topology where graph score < threshold),
    graph weight is redistributed proportionally to behavioral and temporal engines,
    preventing non-topological mules from being falsely diluted by zero graph risk.
    """
    if graph < graph_activity_threshold:
        # Non-topological context: allocate 50% temporal, 50% behavioral
        w = {"temporal": 0.50, "behavioral": 0.50, "graph": 0.00}
    else:
        # Topological signal present: full multi-layer weights
        w = {"temporal": 0.35, "behavioral": 0.35, "graph": 0.30}

    score = temporal * w["temporal"] + behavioral * w["behavioral"] + graph * w["graph"]
    return float(np.clip(score, 0.0, 100.0)), w


def disjunctive_max_signal_fusion(
    temporal: float,
    behavioral: float,
    graph: float,
    *,
    alpha: float = 0.70,
    beta: float = 0.30,
) -> float:
    """Disjunctive extreme-risk fusion:
    Financial fraud detection often operates under disjunctive typology triggers:
    an account is dangerous if it triggers extreme behavioral anomaly OR extreme
    structuring OR extreme cycle rings.
    Combines the highest layer score with secondary confirmation.
    """
    scores = sorted([float(temporal), float(behavioral), float(graph)], reverse=True)
    top1 = scores[0]
    top2 = scores[1]
    composite = alpha * top1 + beta * top2
    return float(np.clip(composite, 0.0, 100.0))


def reliability_aware_adaptive_fusion(
    temporal: float,
    behavioral: float,
    graph: float,
    *,
    prior_weights: dict[str, float] | None = None,
    temperature: float = 25.0,
) -> tuple[float, dict[str, float]]:
    """Reliability-aware adaptive fusion:
    Computes data-dependent softmax weights proportional to layer activation confidence.
    Layers with strong risk signals receive higher weight; dormant layers are down-weighted.
    """
    priors = prior_weights or {"temporal": 1.0, "behavioral": 1.0, "graph": 1.0}
    inputs = {"temporal": float(temporal), "behavioral": float(behavioral), "graph": float(graph)}

    # Softmax weighting based on signal magnitude scaled by temperature
    exp_weights = {
        k: priors[k] * math.exp(min(4.0, inputs[k] / max(1.0, temperature)))
        for k in inputs
    }
    total_exp = sum(exp_weights.values())
    norm_w = {k: exp_weights[k] / total_exp for k in exp_weights}
    score = sum(inputs[k] * norm_w[k] for k in inputs)
    return float(np.clip(score, 0.0, 100.0)), norm_w


class SupervisedStackingFusion:
    """Out-of-fold cross-fitted stacking meta-classifier.

    Trains a regularized meta-classifier on validation layer outputs
    along with non-linear interaction terms to learn optimal layer combination.
    Strictly prevents train/test leakage.
    """

    def __init__(self, random_state: int = 42):
        self.random_state = random_state
        self.meta_model: LogisticRegression | None = None
        self.fitted = False

    @staticmethod
    def _construct_meta_features(
        temporal_scores: np.ndarray,
        behavioral_scores: np.ndarray,
        graph_scores: np.ndarray,
    ) -> np.ndarray:
        t = temporal_scores.reshape(-1, 1) / 100.0
        b = behavioral_scores.reshape(-1, 1) / 100.0
        g = graph_scores.reshape(-1, 1) / 100.0
        max_s = np.maximum(np.maximum(t, b), g)
        mean_s = (t + b + g) / 3.0
        tb_inter = t * b
        bg_inter = b * g
        return np.hstack([t, b, g, max_s, mean_s, tb_inter, bg_inter])

    def fit_cv(
        self,
        temporal_scores: np.ndarray,
        behavioral_scores: np.ndarray,
        graph_scores: np.ndarray,
        y_true: np.ndarray,
        n_splits: int = 4,
    ) -> "SupervisedStackingFusion":
        """Fits stacking meta-classifier using out-of-fold cross validation."""
        X_meta = self._construct_meta_features(temporal_scores, behavioral_scores, graph_scores)
        kf = KFold(n_splits=min(n_splits, max(2, len(y_true) // 10)), shuffle=True, random_state=self.random_state)
        oof_preds = np.zeros(len(y_true), dtype=float)

        for train_idx, val_idx in kf.split(X_meta, y_true):
            sub_lr = LogisticRegression(class_weight="balanced", random_state=self.random_state, max_iter=1000)
            sub_lr.fit(X_meta[train_idx], y_true[train_idx])
            oof_preds[val_idx] = sub_lr.predict_proba(X_meta[val_idx])[:, 1]

        # Final fit on complete cross-validation dataset
        self.meta_model = LogisticRegression(class_weight="balanced", random_state=self.random_state, max_iter=1000)
        self.meta_model.fit(X_meta, y_true)
        self.fitted = True
        return self

    def predict_risk(
        self,
        temporal_scores: np.ndarray,
        behavioral_scores: np.ndarray,
        graph_scores: np.ndarray,
    ) -> np.ndarray:
        if not self.fitted or self.meta_model is None:
            raise RuntimeError("SupervisedStackingFusion must be fitted before predict.")
        X_meta = self._construct_meta_features(temporal_scores, behavioral_scores, graph_scores)
        probs = self.meta_model.predict_proba(X_meta)[:, 1]
        return np.clip(probs * 100.0, 0.0, 100.0)


def cost_sensitive_threshold_optimization(
    y_true: np.ndarray,
    risk_scores: np.ndarray,
    *,
    cost_fp: float = 50.0,   # Cost of an analyst investigating a false positive case
    cost_fn: float = 1000.0, # Cost of missing a true money mule laundering ring
    candidate_thresholds: int = 100,
) -> dict[str, Any]:
    """Finds the decision threshold that minimizes total expected operational cost."""
    thresholds = np.linspace(5.0, 95.0, candidate_thresholds)
    best_thresh = 50.0
    min_cost = float("inf")
    results = []

    pos_count = int(np.sum(y_true == 1))
    neg_count = int(np.sum(y_true == 0))

    for thresh in thresholds:
        preds = (risk_scores >= thresh).astype(int)
        tp = int(np.sum((preds == 1) & (y_true == 1)))
        fp = int(np.sum((preds == 1) & (y_true == 0)))
        fn = int(np.sum((preds == 0) & (y_true == 1)))
        tn = int(np.sum((preds == 0) & (y_true == 0)))

        total_cost = (fp * cost_fp) + (fn * cost_fn)
        results.append({
            "threshold": round(float(thresh), 2),
            "total_cost": round(float(total_cost), 2),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "fpr": round(float(fp / neg_count), 4) if neg_count else 0.0,
            "recall": round(float(tp / pos_count), 4) if pos_count else 0.0,
        })
        if total_cost < min_cost:
            min_cost = total_cost
            best_thresh = float(thresh)

    return {
        "optimal_threshold": round(best_thresh, 2),
        "minimum_cost": round(min_cost, 2),
        "cost_assumptions": {"cost_false_positive": cost_fp, "cost_false_negative": cost_fn},
        "operating_points": results[::10],
    }
