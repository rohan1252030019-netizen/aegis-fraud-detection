"""Stage 0 tests: temporal split leakage, train-only preprocessing, metrics, and drift."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.data_loaders.base import assert_no_temporal_leakage, chronological_split
from src.evaluation.drift import compute_psi
from src.evaluation.metrics import (
    compute_classification_metrics,
    select_threshold_by_cost,
)
from src.features.temporal_encoders import TabularPreprocessor


def test_training_target_encoding_uses_only_prior_labels():
    train = pd.DataFrame({"cat": ["a", "a", "b", "a"], "y": [1, 0, 1, 0]})
    changed = train.assign(y=[1, 0, 0, 1])
    encoder = TabularPreprocessor([], ["cat"], "y", scale_numeric=False)
    original = encoder.fit_transform(train)
    modified = encoder.fit_transform(changed)
    np.testing.assert_array_equal(original["cat__te"][:3], modified["cat__te"][:3])
    assert original["cat__te"].iloc[3] != modified["cat__te"].iloc[3]
    assert encoder.transform(pd.DataFrame({"cat": ["unseen"]}))["cat__te"].iloc[0] == 0.5


def test_chronological_split_has_no_future_leakage():
    df = pd.DataFrame(
        {
            "step": [10, 2, 1, 5, 8, 3, 9, 4, 6, 7, 11, 12],
            "amount": np.linspace(10, 120, 12),
            "label": [0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0],
        }
    )
    split = chronological_split(df, time_col="step", train_frac=0.6, val_frac=0.2)
    assert split.train["step"].max() < split.val["step"].min()
    assert split.val["step"].max() < split.test["step"].min()
    assert_no_temporal_leakage(split.train, split.val, split.test, "step")

    with pytest.raises(AssertionError):
        assert_no_temporal_leakage(split.val, split.train, split.test, "step")


def test_preprocessor_fits_only_on_train():
    train_df = pd.DataFrame({"amt": [10.0, 20.0, 30.0], "cat": ["a", "a", "b"], "y": [0, 1, 0]})
    test_df = pd.DataFrame({"amt": [1000.0, np.nan], "cat": ["unseen", "a"], "y": [1, 0]})
    prep = TabularPreprocessor(numeric_cols=["amt"], categorical_cols=["cat"], target_col="y")
    x_tr = prep.fit_transform(train_df)
    x_te = prep.transform(test_df)
    assert list(x_tr.columns) == ["amt", "cat__freq", "cat__te"]
    assert prep.medians_["amt"] == 20.0
    assert np.isfinite(x_te.to_numpy()).all()


def test_metrics_cost_threshold_and_psi():
    y = np.array([0, 0, 0, 0, 1, 1, 0, 0, 1, 0])
    p = np.array([0.05, 0.1, 0.12, 0.2, 0.85, 0.9, 0.15, 0.08, 0.72, 0.3])
    thresh, _ = select_threshold_by_cost(y, p, missed_fraud_cost=10.0, false_alert_cost=1.0)
    m = compute_classification_metrics(y, p, threshold=thresh, precision_k=3)
    assert m["pr_auc"] > 0.9
    assert m["roc_auc"] > 0.9
    assert m["recall_at_1pct_fpr"] >= 0.99
    assert m["confusion_matrix"]["tp"] == 3

    psi_same = compute_psi(np.linspace(0, 1, 200), np.linspace(0, 1, 200))
    psi_shift = compute_psi(np.linspace(0, 1, 200), np.linspace(5, 10, 200))
    assert psi_same < 0.05
    assert psi_shift > 0.25
