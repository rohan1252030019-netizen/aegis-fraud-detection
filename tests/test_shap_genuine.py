"""Regression tests that require genuine SHAP execution, not the fallback."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector  # noqa: E402
from ml.explainability.engine import (  # noqa: E402
    ADDITIVITY_TOLERANCE,
    HEURISTIC_FALLBACK,
    TREE_EXPLAINER,
    SHAPExplainabilityEngine,
    _single_scalar,
)


@pytest.fixture(scope="module")
def detector() -> BehavioralAnomalyDetector:
    det = BehavioralAnomalyDetector()
    if not det.is_trained:
        pytest.skip("No verified Isolation Forest artifact is available")
    return det


@pytest.fixture(scope="module")
def sample_frame() -> pd.DataFrame:
    path = ROOT / "data" / "sample" / "transactions.csv"
    if not path.exists():
        pytest.skip("Sample transactions are not available")
    return pd.read_csv(path)


def test_single_scalar_accepts_only_one_value():
    assert _single_scalar(np.array([11.37]), "expected_value") == pytest.approx(11.37)
    assert _single_scalar(np.float64(2.5), "expected_value") == pytest.approx(2.5)
    with pytest.raises(ValueError):
        _single_scalar(np.array([1.0, 2.0]), "expected_value")


def test_shap_executes_genuinely_and_is_additive(detector, sample_frame):
    account = sample_frame["sender_account_id"].value_counts().index[0]
    engine = SHAPExplainabilityEngine(detector)
    explanation = engine.explain_account(account, sample_frame)

    assert explanation.model_used == TREE_EXPLAINER, explanation.fallback_reason
    assert explanation.explanation_status == "VERIFIED"
    assert explanation.additivity_verified is True
    assert explanation.additivity_error is not None
    assert explanation.additivity_error <= ADDITIVITY_TOLERANCE
    assert explanation.raw_model_output is not None
    assert explanation.decision_function is not None

    # Feature ordering must match the trained feature schema.
    assert explanation.feature_order == BEHAVIORAL_FEATURES
    assert len(explanation.contributions) == len(BEHAVIORAL_FEATURES)
    returned = {c.feature for c in explanation.contributions}
    assert returned == set(BEHAVIORAL_FEATURES)

    # The raw SHAP values must reconstruct the explained path length and the
    # model's raw score_samples output.
    raw_sum = sum(c.raw_shap_value for c in explanation.contributions)
    explained_path = explanation.base_value + raw_sum
    from ml.explainability.engine import _average_path_length_max_samples

    norm = _average_path_length_max_samples(detector.model)
    reconstructed = -2.0 ** (-explained_path / norm)
    assert reconstructed == pytest.approx(explanation.raw_model_output, abs=1e-5)

    # Risk-facing contributions are the sign-inverted raw SHAP values.
    for contribution in explanation.contributions:
        assert contribution.contribution == pytest.approx(
            -contribution.raw_shap_value, abs=1e-4
        )
        expected_direction = (
            "INCREASES_RISK"
            if contribution.contribution > 0
            else "DECREASES_RISK"
        )
        assert contribution.direction == expected_direction


def test_explanation_is_explicitly_labeled_when_model_missing(tmp_path):
    # A detector with no artifact must fall back and say so.
    det = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    assert det.is_trained is False
    engine = SHAPExplainabilityEngine(det)
    frame = pd.DataFrame(
        [
            {
                "transaction_id": f"TX_{i}",
                "sender_account_id": "ACC_X",
                "receiver_account_id": f"ACC_{i}",
                "amount": 1000.0 + i,
                "timestamp": "2026-01-01T00:00:00Z",
            }
            for i in range(12)
        ]
    )
    explanation = engine.explain_account("ACC_X", frame)
    assert explanation.model_used == HEURISTIC_FALLBACK
    assert explanation.explanation_status == HEURISTIC_FALLBACK
    assert explanation.fallback_reason
    assert "heuristic fallback" in explanation.narrative.lower()
    assert explanation.additivity_verified is None
