"""Stage 2 tests: PaySim loader leakage-column exclusion and point-in-time features."""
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
            "nameDest": ["C1", "C2", "C9", "M1"],
            "isFraud": [0, 1, 1, 0],
        }
    )
    validated = validate_dataframe(df, PAYSIM_SCHEMA)
    feat_df, num_cols, cat_cols = add_paysim_features(validated)
    assert "oldbalanceOrg" not in feat_df.columns
    assert "isFlaggedFraud" not in feat_df.columns
    assert cat_cols == ["type"]
    assert len(num_cols) == 15
    # Row 0 (step 1) has zero prior inbound/outbound activity.
    assert feat_df.loc[0, "orig_prior_tx_count"] == 0.0
    assert feat_df.loc[0, "orig_prior_inbound_sum"] == 0.0
    # Row 1 (C1 at step 2) received 1000 from C0 at step 1 -> prior_inbound_sum == 1000, rapid passthrough == 1.
    assert feat_df.loc[1, "orig_prior_inbound_sum"] == 1000.0
    assert feat_df.loc[1, "rapid_passthrough_flag"] == 1.0
