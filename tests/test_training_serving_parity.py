"""Training-serving parity tests for row-level models (BAF and PaySim single-row features)."""
from __future__ import annotations

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from src.api.predict import FraudPredictor
from src.features.baf_features import add_baf_features
from src.models.tabular import predict_calibrated

ROOT = Path(__file__).resolve().parents[1]


def test_baf_training_serving_parity_on_test_rows():
    model_path = ROOT / "models" / "baf" / "xgboost.joblib"
    cache_path = ROOT / "cache" / "baf" / "base.parquet"
    if not model_path.is_file() or not cache_path.is_file():
        pytest.skip("BAF model or cache parquet not present in workspace")

    df = pd.read_parquet(cache_path)
    test_df = df[df["month"] >= 7].reset_index(drop=True)
    pos_idx = test_df.index[test_df["fraud_bool"] == 1][:10].tolist()
    neg_idx = test_df.index[test_df["fraud_bool"] == 0][:10].tolist()
    sample_raw = test_df.iloc[pos_idx + neg_idx].reset_index(drop=True)

    payload = joblib.load(model_path)
    prep = payload["preprocessor"]
    bundle = payload["bundle"]

    feat_df, _, _ = add_baf_features(sample_raw.copy())
    for col in prep.numeric_cols:
        if col not in feat_df.columns:
            feat_df[col] = prep.medians_.get(col, 0.0)
    for col in prep.categorical_cols:
        if col not in feat_df.columns:
            feat_df[col] = "__MISSING__"
    off_probs = np.clip(predict_calibrated(bundle, prep.transform(feat_df)), 0.0, 1.0)

    predictor = FraudPredictor(model_path)
    srv_probs = []
    for _, row in sample_raw.iterrows():
        rec = {
            k: (None if pd.isna(v) else (v.item() if hasattr(v, "item") else v))
            for k, v in row.to_dict().items()
        }
        srv_probs.append(float(predictor.score(rec, top_k=1)["fraud_score"]))

    max_diff = float(np.max(np.abs(off_probs - np.array(srv_probs))))
    assert max_diff < 1e-5
