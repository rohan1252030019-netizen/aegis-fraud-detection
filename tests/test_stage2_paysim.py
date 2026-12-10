"""Stage 2 tests: PaySim loader, balance-mismatch features, and point-in-time passthrough."""
from __future__ import annotations

import pandas as pd

from src.data_loaders.base import validate_dataframe
from src.data_loaders.paysim import PAYSIM_SCHEMA
from src.features.paysim_features import add_paysim_features


def test_paysim_schema_and_point_in_time_passthrough():
    df = pd.DataFrame(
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
    validated = validate_dataframe(df, PAYSIM_SCHEMA)
    feat_df, num_cols, cat_cols = add_paysim_features(validated)
    assert "isFlaggedFraud" not in feat_df.columns
    assert cat_cols == ["type"]
    assert len(num_cols) == 18
    assert feat_df.loc[0, "orig_prior_tx_count"] == 0.0
    assert feat_df.loc[0, "orig_prior_inbound_sum"] == 0.0
    assert feat_df.loc[1, "orig_prior_inbound_sum"] == 1000.0
    assert feat_df.loc[1, "rapid_passthrough_flag"] == 1.0
    assert feat_df.loc[1, "full_drain_flag"] == 1.0
    assert feat_df.loc[1, "dest_balance_mismatch"] == 950.0
