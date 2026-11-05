"""Measurement utilities for AEGIS account-level evaluation.

Everything in this package is measurement-only. Nothing here fits a deployed
model, and nothing here is allowed to read the test window before the operating
point has been fixed on the validation window.
"""
from ml.evaluation.metrics import (  # noqa: F401
    alert_budget_metrics,
    alert_to_case_ratio,
    average_precision,
    binary_metrics,
    bootstrap_intervals,
    compute_metrics,
    confusion_counts,
    mcnemar_test,
    paired_bootstrap_difference,
    paired_recall_difference,
    precision_at_k,
    precision_at_recall,
    prevalence_adjusted_average_precision,
    prevalence_adjusted_precision,
    recall_at_fpr,
    recall_at_k,
    recall_at_precision,
    select_threshold_for_fpr,
    tpr_fpr_at_threshold,
    wilson_interval,
)
from ml.evaluation.calibration import (  # noqa: F401
    ScoreCalibrator,
    fit_calibrator,
    select_operating_point_by_budget,
    select_operating_threshold,
    thresholds_for_alert_rates,
    top_k_predictions,
)
