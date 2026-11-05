"""Unit tests for account-level evaluation metrics."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluation.metrics import (  # noqa: E402
    alert_budget_metrics,
    alert_to_case_ratio,
    average_precision,
    binary_metrics,
    bootstrap_intervals,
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


def test_confusion_counts_and_binary_metrics():
    truth = {"A": True, "B": True, "C": False, "D": False}
    preds = {"A": True, "B": False, "C": True, "D": False}
    assert confusion_counts(truth, preds) == {"TP": 1, "FP": 1, "TN": 1, "FN": 1}
    metrics = binary_metrics(truth, preds)
    assert metrics["Precision"] == 0.5
    assert metrics["Recall"] == 0.5
    assert metrics["F1"] == 0.5
    assert metrics["FPR"] == 0.5
    assert metrics["Alerts"] == 2


def test_average_precision_and_precision_at_k_use_ranking():
    truth = {"A": True, "B": False, "C": True, "D": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.1}
    assert average_precision(truth, scores) == pytest.approx(0.5 + 0.5 * (2 / 3))
    assert precision_at_k(truth, scores, 1) == 1.0
    assert precision_at_k(truth, scores, 2) == 0.5
    assert precision_at_k(truth, scores, 0) == 0.0


def test_recall_at_k_and_tie_break_are_deterministic():
    truth = {"B": True, "A": True, "C": False, "D": False}
    scores = {"A": 5.0, "B": 5.0, "C": 5.0, "D": 1.0}
    # Ties are broken by account id, so A and B are selected, not A and C.
    assert precision_at_k(truth, scores, 2) == 1.0
    assert recall_at_k(truth, scores, 2) == 1.0
    assert recall_at_k(truth, scores, 1) == 0.5
    assert recall_at_k(truth, scores, 0) == 0.0


def test_paired_recall_difference_uses_frozen_decisions():
    truth = {f"A{i}": i < 5 for i in range(20)}
    pred_a = {f"A{i}": i < 5 for i in range(20)}
    pred_b = {f"A{i}": i < 3 for i in range(20)}
    result = paired_recall_difference(truth, pred_a, pred_b, iterations=50, seed=2)
    assert result["observed_difference"] == pytest.approx(0.4)
    low, high = result["ci"]
    assert low is not None and high is not None
    assert low <= high
    assert 0.0 <= result["p_value"] <= 1.0


def test_tpr_fpr_at_threshold_is_inclusive():
    truth = {"A": True, "B": False, "C": True}
    scores = {"A": 10.0, "B": 10.0, "C": 0.0}
    tpr, fpr, alerts = tpr_fpr_at_threshold(truth, scores, 10.0)
    assert tpr == 0.5
    assert fpr == 1.0
    assert alerts == 2


def test_select_threshold_for_fpr_respects_target_and_is_validation_only():
    y_val = {f"A{i}": i < 5 for i in range(20)}
    s_val = {f"A{i}": 100.0 - i for i in range(20)}
    threshold = select_threshold_for_fpr(y_val, s_val, target_fpr=0.0)
    assert threshold >= 96.0
    _, fpr, _ = tpr_fpr_at_threshold(y_val, s_val, threshold)
    assert fpr <= 0.0 + 1e-12


def test_recall_at_fpr_freezes_threshold_on_validation():
    y_val = {f"V{i}": i < 5 for i in range(20)}
    s_val = {f"V{i}": 20.0 - i for i in range(20)}
    y_test = {f"T{i}": i < 4 for i in range(16)}
    s_test = {f"T{i}": 16.0 - i for i in range(16)}
    result = recall_at_fpr(y_val, s_val, y_test, s_test, target_fpr=0.1)
    expected = select_threshold_for_fpr(y_val, s_val, 0.1)
    assert result["threshold"] == pytest.approx(expected)
    assert result["selected_on"] == "validation"
    assert 0.0 <= result["test_recall"] <= 1.0


def test_prevalence_adjustment_matches_closed_form():
    assert prevalence_adjusted_precision(1.0, 0.0, 0.01) == 1.0
    expected = (0.01 * 0.5) / (0.01 * 0.5 + 0.99 * 0.01)
    assert prevalence_adjusted_precision(0.5, 0.01, 0.01) == pytest.approx(expected)
    assert prevalence_adjusted_precision(0.0, 0.0, 0.01) is None
    with pytest.raises(ValueError):
        prevalence_adjusted_precision(0.5, 0.01, 1.5)


def test_alert_to_case_ratio():
    assert alert_to_case_ratio(1.0) == 1.0
    assert alert_to_case_ratio(0.2) == 5.0
    assert alert_to_case_ratio(0.0) is None
    assert alert_to_case_ratio(None) is None


def test_prevalence_adjusted_average_precision_perfect_ranking_is_one():
    truth = {"A": True, "B": True, "C": False, "D": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.2, "D": 0.1}
    assert prevalence_adjusted_average_precision(truth, scores, 0.01) == pytest.approx(1.0)
    reversed_scores = {"A": 0.1, "B": 0.2, "C": 0.8, "D": 0.9}
    assert prevalence_adjusted_average_precision(
        truth, reversed_scores, 0.01
    ) < prevalence_adjusted_average_precision(truth, scores, 0.01)


def test_wilson_interval_bounds_and_symmetry():
    low, high = wilson_interval(50, 100)
    assert low < 0.5 < high
    assert 0.0 <= low <= high <= 1.0
    assert wilson_interval(0, 0) == (0.0, 0.0)
    assert wilson_interval(10, 10)[1] == pytest.approx(1.0)


def test_bootstrap_intervals_are_deterministic_and_include_prevalence_keys():
    truth = {f"A{i}": i < 5 for i in range(20)}
    scores = {f"A{i}": 20.0 - i for i in range(20)}
    preds = {f"A{i}": i < 4 for i in range(20)}
    first = bootstrap_intervals(
        truth,
        scores,
        preds=preds,
        prevalences=[0.25, 0.01],
        iterations=100,
        seed=11,
    )
    second = bootstrap_intervals(
        truth,
        scores,
        preds=preds,
        prevalences=[0.25, 0.01],
        iterations=100,
        seed=11,
    )
    assert first == second
    for metric in ("AP", "Precision", "Recall", "F1", "FPR"):
        low, high = first[metric]
        assert 0.0 <= low <= high <= 1.0
    assert "PPV@0.01" in first
    assert "AlertsPerCase@0.01" in first


def test_paired_bootstrap_difference_of_identical_scores_is_zero():
    truth = {f"A{i}": i < 5 for i in range(20)}
    scores = {f"A{i}": 20.0 - i for i in range(20)}
    result = paired_bootstrap_difference(
        truth, scores, dict(scores), metric="AP", iterations=100, seed=3
    )
    assert result["observed_difference"] == pytest.approx(0.0)
    assert result["p_value"] == pytest.approx(1.0)


def test_mcnemar_counts_disagreements_exactly():
    truth = {"A": True, "B": True, "C": False, "D": False}
    pred_a = {"A": True, "B": False, "C": False, "D": False}
    pred_b = {"A": True, "B": True, "C": False, "D": True}
    result = mcnemar_test(truth, pred_a, pred_b)
    assert result["b"] == 1  # A correct, B wrong: account D
    assert result["c"] == 1  # A wrong, B correct: account B
    assert result["method"] == "exact_binomial"
    assert 0.0 <= result["p_value"] <= 1.0


def test_precision_at_recall_reports_alert_count_and_wilson_interval():
    truth = {"A": True, "B": True, "C": False, "D": False, "E": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.2, "E": 0.1}
    entry = precision_at_recall(truth, scores, 0.5)
    assert entry["alerts"] == 1
    assert entry["precision"] == 1.0
    assert entry["tp"] == 1
    assert entry["fp"] == 0
    low, high = entry["precision_wilson_95"]
    assert 0.0 <= low <= high <= 1.0
    full = precision_at_recall(truth, scores, 1.0)
    assert full["alerts"] == 2
    assert full["precision"] == 1.0


def test_recall_at_precision_reports_the_best_feasible_prefix():
    truth = {"A": True, "B": True, "C": False, "D": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.1}
    entry = recall_at_precision(truth, scores, 0.90)
    assert entry["achieved_precision"] == 1.0
    assert entry["recall"] == 1.0
    assert entry["alerts"] == 2
    impossible = recall_at_precision(truth, scores, 1.0)
    assert impossible["recall"] == 1.0
    assert impossible["alerts"] == 2


def test_alert_budget_metrics_are_prevalence_matched():
    truth = {f"A{i}": i < 5 for i in range(20)}
    scores = {f"A{i}": 20.0 - i for i in range(20)}
    entry = alert_budget_metrics(truth, scores, 0.25)
    assert entry["alerts"] == 5
    assert entry["tp"] == 5
    assert entry["precision"] == 1.0
    assert entry["expected_precision_at_matched_prevalence"] == 0.25
    assert entry["recall"] == 1.0
    low, high = entry["precision_wilson_95"]
    assert 0.0 <= low <= high <= 1.0
