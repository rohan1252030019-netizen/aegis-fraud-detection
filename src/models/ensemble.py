"""Calibrated stacked ensemble combining tabular and graph risk scores."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from src.evaluation.metrics import (
    compute_classification_metrics,
    select_threshold_by_cost,
)


def fit_calibrated_stacker(
    val_scores: dict[str, np.ndarray],
    y_val: np.ndarray,
    test_scores: dict[str, np.ndarray],
    y_test: np.ndarray,
    *,
    missed_fraud_cost: float = 15.0,
    false_alert_cost: float = 1.0,
    artifact_path: Path | None = None,
) -> dict[str, Any]:
    """Fit a logistic meta-learner + isotonic calibrator on validation predictions only."""
    model_keys = sorted(val_scores.keys())
    x_val = np.column_stack([np.asarray(val_scores[k], dtype=np.float64) for k in model_keys])
    x_test = np.column_stack([np.asarray(test_scores[k], dtype=np.float64) for k in model_keys])

    meta = LogisticRegression(max_iter=300, class_weight="balanced")
    meta.fit(x_val, y_val)

    raw_val = meta.predict_proba(x_val)[:, 1]
    calibrator = IsotonicRegression(out_of_bounds="clip")
    if len(np.unique(y_val)) >= 2:
        calibrator.fit(raw_val, y_val)
        val_prob = np.clip(calibrator.predict(raw_val), 0.0, 1.0)
    else:
        val_prob = raw_val

    thresh, val_cost = select_threshold_by_cost(
        y_val,
        val_prob,
        missed_fraud_cost=missed_fraud_cost,
        false_alert_cost=false_alert_cost,
    )
    raw_test = meta.predict_proba(x_test)[:, 1]
    test_prob = (
        np.clip(calibrator.predict(raw_test), 0.0, 1.0)
        if len(np.unique(y_val)) >= 2
        else raw_test
    )

    val_metrics = compute_classification_metrics(y_val, val_prob, threshold=thresh)
    test_metrics = compute_classification_metrics(y_test, test_prob, threshold=thresh)
    weights = {k: round(float(w), 4) for k, w in zip(model_keys, meta.coef_[0], strict=True)}

    if artifact_path is not None:
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "model_keys": model_keys,
                "meta_learner": meta,
                "calibrator": calibrator,
                "threshold": thresh,
                "weights": weights,
            },
            artifact_path,
            compress=3,
        )

    return {
        "model_keys": model_keys,
        "weights": weights,
        "threshold": thresh,
        "val_expected_cost": val_cost,
        "val": val_metrics,
        "test": test_metrics,
    }
