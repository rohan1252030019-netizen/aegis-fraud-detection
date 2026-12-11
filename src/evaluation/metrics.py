"""Evaluation metrics, cost-based thresholding, calibration, and fairness analysis."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)


def recall_at_fpr(y_true: np.ndarray, y_prob: np.ndarray, max_fpr: float = 0.01) -> float:
    """Compute maximum recall achievable at or below ``max_fpr``."""
    if len(np.unique(y_true)) < 2:
        return 0.0
    fpr, tpr, _ = roc_curve(y_true, y_prob)
    mask = fpr <= max_fpr
    if not np.any(mask):
        return 0.0
    return float(np.max(tpr[mask]))


def precision_at_k(y_true: np.ndarray, y_prob: np.ndarray, k: int = 1000) -> float:
    """Precision in the top-k highest-risk predictions."""
    n = len(y_true)
    if n == 0:
        return 0.0
    k_eff = min(k, n)
    order = np.argsort(-y_prob)[:k_eff]
    return float(np.mean(y_true[order]))


def expected_calibration_error(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = 10,
) -> float:
    """Compute binned Expected Calibration Error (ECE)."""
    y_prob = np.clip(np.asarray(y_prob, dtype=np.float64), 0.0, 1.0)
    y_true = np.asarray(y_true, dtype=np.float64)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    total = len(y_true)
    if total == 0:
        return 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        if i == n_bins - 1:
            mask = (y_prob >= lo) & (y_prob <= hi)
        else:
            mask = (y_prob >= lo) & (y_prob < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        acc = float(np.mean(y_true[mask]))
        conf = float(np.mean(y_prob[mask]))
        ece += (cnt / total) * abs(acc - conf)
    return float(ece)


def select_threshold_by_cost(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    missed_fraud_cost: float = 10.0,
    false_alert_cost: float = 1.0,
    min_threshold: float = 0.05,
    max_threshold: float = 0.99,
) -> tuple[float, float]:
    """Select probability threshold minimizing expected business cost on validation split."""
    y_true = np.asarray(y_true, dtype=np.int64)
    y_prob = np.asarray(y_prob, dtype=np.float64)
    quantiles = np.concatenate(
        [np.linspace(0.01, 0.99, 100), np.linspace(0.99, 0.9999, 50)]
    )
    raw_candidates = np.concatenate(
        [np.quantile(y_prob, quantiles), np.linspace(min_threshold, max_threshold, 50)]
    )
    candidates = np.unique(np.clip(raw_candidates, min_threshold, max_threshold))
    best_thresh = max(min_threshold, 0.5)
    best_cost = float("inf")
    for thresh in candidates:
        preds = (y_prob >= thresh).astype(np.int64)
        fp = int(np.sum((preds == 1) & (y_true == 0)))
        fn = int(np.sum((preds == 0) & (y_true == 1)))
        cost = missed_fraud_cost * fn + false_alert_cost * fp
        if cost < best_cost:
            best_cost = cost
            best_thresh = float(thresh)
    return float(max(min_threshold, min(max_threshold, best_thresh))), float(best_cost)


def compute_classification_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float = 0.5,
    precision_k: int = 1000,
) -> dict[str, Any]:
    """Compute full suite of imbalanced fraud detection & calibration metrics."""
    y_true = np.asarray(y_true, dtype=np.int64)
    y_prob = np.clip(np.asarray(y_prob, dtype=np.float64), 0.0, 1.0)
    preds = (y_prob >= threshold).astype(np.int64)
    has_two = len(np.unique(y_true)) >= 2

    tn, fp, fn, tp = confusion_matrix(y_true, preds, labels=[0, 1]).ravel()
    prob_true, prob_pred = (
        calibration_curve(y_true, y_prob, n_bins=10, strategy="uniform")
        if has_two
        else (np.array([]), np.array([]))
    )

    return {
        "n_samples": len(y_true),
        "n_positives": int(np.sum(y_true)),
        "positive_rate": float(np.mean(y_true)) if len(y_true) else 0.0,
        "pr_auc": float(average_precision_score(y_true, y_prob)) if has_two else 0.0,
        "roc_auc": float(roc_auc_score(y_true, y_prob)) if has_two else 0.0,
        "recall_at_1pct_fpr": recall_at_fpr(y_true, y_prob, max_fpr=0.01),
        f"precision_at_{precision_k}": precision_at_k(y_true, y_prob, k=precision_k),
        "threshold": float(threshold),
        "f1": float(f1_score(y_true, preds, zero_division=0)),
        "precision": float(precision_score(y_true, preds, zero_division=0)),
        "recall": float(recall_score(y_true, preds, zero_division=0)),
        "brier": float(brier_score_loss(y_true, y_prob)),
        "ece": expected_calibration_error(y_true, y_prob, n_bins=10),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "calibration_curve": {
            "prob_true": [round(float(x), 5) for x in prob_true],
            "prob_pred": [round(float(x), 5) for x in prob_pred],
        },
    }


def evaluate_group_fairness(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    groups: pd.Series,
    threshold: float,
) -> list[dict[str, Any]]:
    """Evaluate TPR, FPR, PR-AUC, and flagged rate across protected subgroups."""
    rows: list[dict[str, Any]] = []
    y_true_arr = np.asarray(y_true, dtype=np.int64)
    y_prob_arr = np.asarray(y_prob, dtype=np.float64)
    preds = (y_prob_arr >= threshold).astype(np.int64)
    group_vals = groups.astype(str).fillna("missing")

    for grp in sorted(group_vals.unique()):
        mask = (group_vals == grp).to_numpy()
        yt = y_true_arr[mask]
        yp = y_prob_arr[mask]
        yd = preds[mask]
        if len(yt) == 0:
            continue
        tn, fp, fn, tp = confusion_matrix(yt, yd, labels=[0, 1]).ravel()
        tpr = tp / max(1, tp + fn)
        fpr = fp / max(1, fp + tn)
        pr_auc = float(average_precision_score(yt, yp)) if len(np.unique(yt)) >= 2 else 0.0
        rows.append(
            {
                "group": grp,
                "n_samples": len(yt),
                "n_positives": int(np.sum(yt)),
                "tpr": round(float(tpr), 4),
                "fpr": round(float(fpr), 4),
                "pr_auc": round(pr_auc, 4),
                "flagged_rate": round(float(np.mean(yd)), 4),
            }
        )
    return rows


def save_metrics_json(payload: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
