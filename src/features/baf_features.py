"""Leakage-free feature engineering for Bank Account Fraud (BAF)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.data_loaders.baf import BAF_CATEGORICAL_COLS, BAF_COMMON_COLS

BAF_EXCLUDE_FROM_FEATURES = {"fraud_bool", "month"}


def add_baf_features(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Compute point-in-time row-level velocity/stability ratios for BAF.

    Protected attributes (`customer_age`, `income`) are retained in the DataFrame
    so fairness evaluation can slice predictions by subgroup without silently
    dropping them.
    """
    out = df.copy()
    v6 = np.maximum(out["velocity_6h"].to_numpy(dtype=np.float32), 0.0)
    v24 = np.maximum(out["velocity_24h"].to_numpy(dtype=np.float32), 0.0)
    v4w = np.maximum(out["velocity_4w"].to_numpy(dtype=np.float32), 0.0)
    inc = np.maximum(out["income"].to_numpy(dtype=np.float32), 1e-3)
    cred = np.maximum(out["proposed_credit_limit"].to_numpy(dtype=np.float32), 0.0)
    curr_addr = np.maximum(out["current_address_months_count"].to_numpy(dtype=np.float32), 0.0)
    prev_addr = np.maximum(out["prev_address_months_count"].to_numpy(dtype=np.float32), 0.0)

    out["velocity_burst_6h_24h"] = (v6 / (v24 + 1e-3)).astype(np.float32)
    out["velocity_burst_24h_4w"] = (v24 / (v4w + 1e-3)).astype(np.float32)
    out["credit_to_income_ratio"] = (cred / inc).astype(np.float32)
    out["address_stability_ratio"] = (curr_addr / (prev_addr + 1.0)).astype(np.float32)
    out["missing_prev_address_flag"] = (
        out["prev_address_months_count"].to_numpy(dtype=np.float32) < 0
    ).astype(np.float32)

    cat_cols = [c for c in BAF_CATEGORICAL_COLS if c in out.columns]
    base_num = [
        c for c in BAF_COMMON_COLS if c not in BAF_EXCLUDE_FROM_FEATURES and c not in cat_cols
    ]
    engineered = [
        "velocity_burst_6h_24h",
        "velocity_burst_24h_4w",
        "credit_to_income_ratio",
        "address_stability_ratio",
        "missing_prev_address_flag",
    ]
    return out, base_num + engineered, cat_cols
