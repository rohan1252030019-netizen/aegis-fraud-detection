"""Unit tests for validation-window calibration and operating points."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluation.calibration import (  # noqa: E402
    fit_calibrator,
    select_operating_point_by_budget,
    select_operating_threshold,
    threshold_sensitivity,
    thresholds_for_alert_rates,
    top_k_predictions,
)


def _separable_sample(n=40):
    labels = [0] * (n // 2) + [1] * (n // 2)
    scores = [float(i) for i in range(n)]
    return scores, labels


def test_fit_calibrator_returns_bounded_probabilities():
    scores, labels = _separable_sample()
    for method in ("auto", "platt", "isotonic"):
        calibrator = fit_calibrator(scores, labels, method=method, seed=5)
        probabilities = calibrator.predict(scores)
        assert probabilities.shape == (len(scores),)
        assert np.all(probabilities >= 0.0)
        assert np.all(probabilities <= 1.0)
        assert probabilities[-1] > probabilities[0]


def test_fit_calibrator_is_deterministic():
    scores, labels = _separable_sample()
    first = fit_calibrator(scores, labels, method="platt", seed=9)
    second = fit_calibrator(scores, labels, method="platt", seed=9)
    assert first.to_dict() == second.to_dict()
    assert np.allclose(first.predict(scores), second.predict(scores))


def test_fit_calibrator_handles_single_class():
    calibrator = fit_calibrator([0.1, 0.2, 0.3], [1, 1, 1], method="auto")
    assert calibrator.method == "constant"
    assert np.allclose(calibrator.predict([0.1, 0.2]), 1.0)


def test_top_k_predictions_selects_exactly_k_and_breaks_ties_by_id():
    scores = {"B": 5.0, "A": 5.0, "C": 5.0, "D": 1.0}
    selected = top_k_predictions(scores, 2)
    assert selected == {"A": True, "B": True, "C": False, "D": False}
    assert sum(selected.values()) == 2
    assert top_k_predictions(scores, 0) == {k: False for k in scores}


def test_operating_point_respects_alert_budget():
    truth = {f"A{i}": i < 10 for i in range(100)}
    scores = {f"A{i}": 100.0 - i for i in range(100)}
    op = select_operating_point_by_budget(
        scores,
        [1 if truth[a] else 0 for a in sorted(truth)],
        prevalence=0.01,
        alert_budget=0.01,
        rate_grid=(0.001, 0.005, 0.01, 0.02, 0.05, 0.10),
    )
    assert op["selected_on"] == "validation"
    assert op["alert_rate"] <= 0.01 + 1e-12
    assert op["k"] == int(round(op["alert_rate"] * len(scores)))
    assert op["ranking"] == "raw_score"
    assert 0.0 <= op["tpr"] <= 1.0
    assert 0.0 <= op["fpr"] <= 1.0


def test_operating_point_never_exceeds_budget_even_when_cost_prefers_more_alerts():
    # A perfect ranker would prefer a wide queue at 25% prevalence; the budget
    # is a hard operational constraint and must bind.
    truth = {f"A{i}": i < 50 for i in range(100)}
    scores = {f"A{i}": 100.0 - i for i in range(100)}
    op = select_operating_point_by_budget(
        scores,
        [1 if truth[a] else 0 for a in sorted(truth)],
        prevalence=0.25,
        alert_budget=0.02,
        rate_grid=(0.01, 0.02, 0.25),
    )
    assert op["alert_rate"] <= 0.02 + 1e-12


def test_quantile_thresholds_are_monotone_in_alert_rate():
    scores = [float(i) for i in range(1, 101)]
    rows = thresholds_for_alert_rates(scores, (0.01, 0.05, 0.10))
    thresholds = [row["threshold"] for row in rows]
    assert thresholds == sorted(thresholds, reverse=True)
    for row in rows:
        assert row["selected_on"] == "validation"
        assert row["validation_alert_rate"] <= row["target_alert_rate"] + 0.02


def test_threshold_sensitivity_reports_measured_rows():
    scores = [float(i) for i in range(1, 21)]
    labels = [0] * 15 + [1] * 5
    rows = threshold_sensitivity(scores, labels, [10.0, 20.0], prevalence=0.01)
    assert len(rows) == 2
    assert rows[0]["alerts"] == 11
    assert rows[0]["recall"] == pytest.approx(1.0)
    assert rows[1]["alerts"] == 1
    assert rows[1]["recall"] == pytest.approx(0.2)
    for row in rows:
        assert 0.0 <= row["fpr"] <= 1.0


def test_select_operating_threshold_is_kept_for_sensitivity_work():
    probabilities = [0.01, 0.02, 0.9, 0.95]
    labels = [0, 0, 1, 1]
    op = select_operating_threshold(
        probabilities, labels, prevalence=0.25, alert_budget=0.5
    )
    assert op["selected_on"] == "validation"
    assert 0.0 <= op["alert_rate"] <= 1.0
