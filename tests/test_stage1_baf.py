"""Stage 1 tests: BAF schema validation, feature engineering, and leakage-free pipeline."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.data_loaders.baf import BAF_CATEGORICAL_COLS, BAF_COMMON_COLS, BAF_SCHEMA
from src.data_loaders.base import validate_dataframe
from src.features.baf_features import add_baf_features


def _make_synthetic_baf(n: int = 40) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    data = {}
    for col in BAF_COMMON_COLS:
        if col == "fraud_bool":
            data[col] = rng.choice([0, 1], size=n, p=[0.85, 0.15])
        elif col == "month":
            data[col] = np.repeat(np.arange(8), n // 8)
        elif col in BAF_CATEGORICAL_COLS:
            data[col] = rng.choice(["A", "B", "C"], size=n)
        elif col == "income":
            data[col] = rng.uniform(0.1, 0.9, size=n)
        elif col == "customer_age":
            data[col] = rng.integers(18, 80, size=n)
        else:
            data[col] = rng.uniform(0.0, 100.0, size=n)
    return pd.DataFrame(data)


def test_baf_schema_and_features():
    df = _make_synthetic_baf(40)
    validated = validate_dataframe(df, BAF_SCHEMA)
    feat_df, num_cols, cat_cols = add_baf_features(validated)
    assert "customer_age" in num_cols
    assert "income" in num_cols
    assert "velocity_burst_6h_24h" in num_cols
    assert "credit_to_income_ratio" in num_cols
    assert "fraud_bool" not in num_cols
    assert "month" not in num_cols
    assert set(cat_cols) == set(BAF_CATEGORICAL_COLS)
    assert feat_df[num_cols].notna().all().all()
