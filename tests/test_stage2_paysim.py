"""Stage 2 tests: PaySim realtime (pre-decision) vs post_hoc_audit feature modes."""
from __future__ import annotations

import pandas as pd

from src.data_loaders.base import validate_dataframe
from src.data_loaders.paysim import PAYSIM_SCHEMA
from src.evaluation.metrics import select_threshold_by_cost
from src.features.paysim_features import add_paysim_features


def _sample_paysim_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "step": [1, 2, 3, 4],
            "type": ["CASH_IN", "TRANSFER", "CASH_OUT", "PAYMENT"],
            "amount": [1000.0, 950.0, 950.0, 50.0],
            "nameOrig": ["C0", "C1", "C2", "C3"],
            "oldbalanceOrg": [0.0, 950.0, 950.0, 100.0],
            "newbalanceOrig": [1000.0, 0.0, 0.0, 50.0],
            "nameDest": ["C1", "C2", "C9", "M1"],
            "oldbalanceDest": [0.0, 0.0, 0.0, 0.0],
            "newbalanceDest": [1000.0, 0.0, 950.0, 50.0],
            "isFraud": [0, 1, 1, 0],
        }
    )


def test_paysim_realtime_excludes_post_tx_balances():
    validated = validate_dataframe(_sample_paysim_df(), PAYSIM_SCHEMA)
    feat_rt, num_rt, cat_rt = add_paysim_features(validated, mode="realtime")
    assert "isFlaggedFraud" not in feat_rt.columns
    assert cat_rt == ["type"]
    assert len(num_rt) == 18
    assert "orig_balance_mismatch" not in num_rt
    assert "dest_balance_mismatch" not in num_rt
    assert "newbalanceOrig" not in num_rt
    assert "newbalanceDest" not in num_rt
    assert feat_rt.loc[1, "full_drain_flag"] == 1.0
    assert feat_rt.loc[1, "orig_prior_inbound_sum"] == 1000.0
    assert feat_rt.loc[1, "rapid_passthrough_flag"] == 1.0

    feat_audit, num_audit, _ = add_paysim_features(validated, mode="post_hoc_audit")
    assert len(num_audit) == 20
    assert "orig_balance_mismatch" in num_audit
    assert "dest_balance_mismatch" in num_audit
    assert feat_audit.loc[1, "dest_balance_mismatch"] == 950.0


def test_cost_threshold_clamps_to_min_floor():
    import numpy as np

    y_true = np.array([0] * 1000 + [1] * 2)
    y_prob = np.array([0.0] * 1000 + [0.99, 1.0])
    thresh, cost = select_threshold_by_cost(
        y_true, y_prob, missed_fraud_cost=15.0, false_alert_cost=1.0, min_threshold=0.05
    )
    assert thresh >= 0.05
    assert cost == 0.0
