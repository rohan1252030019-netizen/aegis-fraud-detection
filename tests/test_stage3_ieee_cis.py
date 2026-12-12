"""Stage 3 tests: IEEE-CIS loader schema, point-in-time velocity, and train-only graph."""
from __future__ import annotations

import pandas as pd

from src.data_loaders.base import validate_dataframe
from src.data_loaders.ieee_cis import IEEE_SCHEMA
from src.features.ieee_cis_features import (
    add_ieee_cis_point_in_time_features,
    fit_apply_ieee_entity_graph,
)


def test_new_device_policy_does_not_accumulate_unknown_device_history():
    raw = pd.DataFrame({
        "TransactionDT": [1, 2, 3, 4], "TransactionAmt": [10, 11, 12, 13],
        "DeviceType": [None, None, "mobile", "mobile"],
        "DeviceInfo": [None, None, "known", "known"],
    })
    legacy, _, _ = add_ieee_cis_point_in_time_features(raw)
    updated, _, _ = add_ieee_cis_point_in_time_features(raw, ignore_unknown_device_history=True)
    assert legacy.loc[1, "device_prior_tx_count"] == 1
    assert updated["device_prior_tx_count"].iloc[:2].isna().all()
    assert updated["device_prior_tx_count"].iloc[2:].tolist() == [0, 1]


def test_ieee_cis_features_and_train_only_graph():
    df = pd.DataFrame(
        {
            "TransactionID": [1, 2, 3, 4, 5, 6],
            "isFraud": [0, 1, 0, 0, 1, 0],
            "TransactionDT": [100, 3700, 7300, 10900, 14500, 18100],
            "TransactionAmt": [50.0, 200.0, 60.0, 90.0, 300.0, 40.0],
            "ProductCD": ["W", "H", "W", "W", "C", "W"],
            "card1": [1001, 1001, 2002, 1001, 9999, 2002],
            "card2": [100, 100, 200, 100, 999, 200],
            "addr1": [300, 300, 400, 300, 999, 400],
            "addr2": [87, 87, 87, 87, 87, 87],
            "DeviceType": ["desktop", "desktop", "mobile", "desktop", "mobile", "mobile"],
            "DeviceInfo": ["Win10", "Win10", "iOS", "Win10", "AndroidNew", "iOS"],
            "P_emaildomain": ["gmail.com", "gmail.com", "yahoo.com", "gmail.com", "evil.ru", "yahoo.com"],
        }
    )
    validated = validate_dataframe(df, IEEE_SCHEMA)
    feat_df, num_cols, _ = add_ieee_cis_point_in_time_features(validated)
    assert "tx_amt_log1p" in num_cols
    assert feat_df.loc[0, "card_prior_tx_count"] == 0.0
    assert feat_df.loc[1, "card_prior_tx_count"] == 1.0

    tr, va, te, gcols = fit_apply_ieee_entity_graph(
        feat_df.iloc[:4], feat_df.iloc[4:5], feat_df.iloc[5:]
    )
    assert len(gcols) == 6
    # Unseen card 9999 in val gets 0.0 (no leakage from val/test into graph)
    assert float(va["graph_card_degree"].iloc[0]) == 0.0
    # Seen card 2002 in test gets its train-fitted degree > 0
    assert float(te["graph_card_degree"].iloc[0]) > 0.0
    assert float(tr["graph_card_pagerank"].iloc[0]) > 0.0
