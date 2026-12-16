"""Training-serving parity tests for BAF realtime and 4-dataset replay mode."""
from __future__ import annotations

import gc
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.api.app import PREFERRED_BY_DATASET, create_inference_app
from src.api.predict import FraudPredictor
from src.api.replay import LABEL_COL_BY_DATASET, ReplayFeatureStore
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
        res = predictor.score(rec, explain=False)
        assert res["feature_completeness"] == 1.0
        assert res["warning"] is None
        srv_probs.append(float(res["fraud_score"]))

    max_diff = float(np.max(np.abs(off_probs - np.array(srv_probs))))
    assert max_diff < 1e-5


@pytest.mark.parametrize("dataset", ["baf", "ieee_cis", "paysim", "ibm_aml"])
def test_replay_mode_training_serving_parity(dataset: str):
    replay_pq = ROOT / "cache" / dataset / "replay_test.parquet"
    if not replay_pq.is_file():
        pytest.skip(f"Replay cache not present for {dataset}")

    model_path = next(
        (ROOT / "models" / dataset / m for m in PREFERRED_BY_DATASET[dataset] if (ROOT / "models" / dataset / m).is_file()),
        None,
    )
    if model_path is None:
        pytest.skip(f"Model artifact missing for {dataset}")

    store = ReplayFeatureStore()
    df = store.get_frame(dataset)
    label_col = LABEL_COL_BY_DATASET[dataset]
    pos_idx = df.index[df[label_col] == 1][:10].tolist()
    neg_idx = df.index[df[label_col] == 0][:10].tolist()
    sample_df = df.iloc[pos_idx + neg_idx].reset_index(drop=True)
    del df, store
    gc.collect()

    payload = joblib.load(model_path)
    prep = payload["preprocessor"]
    bundle = payload["bundle"]
    feat_copy = sample_df.copy()
    for col in prep.numeric_cols:
        if col not in feat_copy.columns:
            feat_copy[col] = prep.medians_.get(col, 0.0)
    for col in prep.categorical_cols:
        if col not in feat_copy.columns:
            feat_copy[col] = "__MISSING__"
    off_probs = np.clip(predict_calibrated(bundle, prep.transform(feat_copy)), 0.0, 1.0)

    app = create_inference_app(model_path=model_path)
    api_probs = []
    with TestClient(app) as client:
        for _, row in sample_df.iterrows():
            r = client.post(
                "/score",
                json={
                    "dataset": dataset,
                    "mode": "replay",
                    "transaction_id": str(row["replay_tx_id"]),
                    "explain": False,
                },
            )
            assert r.status_code == 200
            body = r.json()
            assert body["feature_completeness"] == 1.0
            assert body["warning"] is None
            api_probs.append(float(body["fraud_score"]))

    max_diff = float(np.max(np.abs(off_probs - np.array(api_probs))))
    assert max_diff < 1e-4

    # The app owns a replay store containing the full parquet frame. Release it
    # before the next parametrization so several datasets are not retained at
    # once on memory-constrained Windows hosts.
    del app, feat_copy, sample_df
    gc.collect()


def test_realtime_single_record_reports_completeness_warning():
    model_path = ROOT / "models" / "ieee_cis" / "lightgbm.joblib"
    if not model_path.is_file():
        pytest.skip("IEEE-CIS model not present")
    pred = FraudPredictor(model_path)
    res = pred.score({"TransactionDT": 14500000, "TransactionAmt": 250.0}, explain=False)
    assert res["feature_completeness"] == 0.0
    assert res["warning"] is not None
