"""Tests for batch CSV scoring (/schema, /score-batch), column mapping, chunking, and 4-dataset parity."""
from __future__ import annotations

import io
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.api import batch as batch_mod
from src.api.app import PREFERRED_BY_DATASET, create_inference_app
from src.features.baf_features import add_baf_features
from src.features.ibm_aml_features import add_ibm_aml_tabular_features
from src.features.ieee_cis_features import (
    add_ieee_cis_point_in_time_features,
    fit_apply_ieee_entity_graph,
)
from src.features.paysim_features import add_paysim_features
from src.models.tabular import predict_calibrated

ROOT = Path(__file__).resolve().parents[1]


def _single_model_app(dataset: str):
    model_path = next(
        (ROOT / "models" / dataset / m for m in PREFERRED_BY_DATASET[dataset] if (ROOT / "models" / dataset / m).is_file()),
        None,
    )
    if model_path is None:
        pytest.skip(f"Model artifact missing for {dataset}")
    return create_inference_app(model_path=model_path), model_path


def test_schema_endpoint_and_wrong_schema_422():
    app, _ = _single_model_app("paysim")
    with TestClient(app) as client:
        r_ok = client.get("/schema?dataset=paysim")
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert "step" in body["required_columns"]
        assert body["max_rows"] == 500_000

        r_bad_ds = client.get("/schema?dataset=unknown")
        assert r_bad_ds.status_code == 400

        wrong_csv = "foo,bar,baz\n1,2,3\n4,5,6\n"
        r_422 = client.post(
            "/score-batch?dataset=paysim",
            files={"file": ("wrong.csv", wrong_csv.encode("utf-8"), "text/csv")},
        )
        assert r_422.status_code == 422
        detail = r_422.json()["detail"]
        assert "missing_columns" in detail
        assert "step" in detail["missing_columns"]
        assert "unknown_columns" in detail
        assert "expected_schema" in detail


def test_batch_column_mapping_and_chunked_processing(monkeypatch: pytest.MonkeyPatch):
    app, _ = _single_model_app("paysim")
    monkeypatch.setattr(batch_mod, "CHUNK_SIZE", 2)

    mapped_csv = (
        "tx_step,tx_type,tx_amt,src_acct,src_bal,dst_acct,dst_bal,isFraud\n"
        "1,PAYMENT,50.0,C1,500.0,M1,100.0,0\n"
        "2,TRANSFER,1000.0,C2,1000.0,C3,0.0,1\n"
        "3,TRANSFER,200.0,C1,450.0,C4,0.0,0\n"
        "4,CASH_OUT,1000.0,C3,1000.0,C5,0.0,1\n"
        "5,PAYMENT,25.0,C6,300.0,M2,50.0,0\n"
    )
    mapping = {
        "tx_step": "step",
        "tx_type": "type",
        "tx_amt": "amount",
        "src_acct": "nameOrig",
        "src_bal": "oldbalanceOrg",
        "dst_acct": "nameDest",
        "dst_bal": "oldbalanceDest",
    }
    with TestClient(app) as client:
        resp = client.post(
            "/score-batch?dataset=paysim",
            files={"file": ("mapped.csv", mapped_csv.encode("utf-8"), "text/csv")},
            data={"column_mapping": json.dumps(mapping)},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["summary"]["row_count"] == 5
        assert body["summary"]["flagged_count"] >= 2
        assert len(body["summary"]["warnings"]) >= 1
        scored_df = pd.read_csv(io.StringIO(body["scored_csv"]))
        assert len(scored_df) == 5
        assert {"score", "risk_band", "flagged", "top_reason_1"}.issubset(scored_df.columns)


@pytest.mark.parametrize("dataset", ["baf", "ieee_cis", "paysim", "ibm_aml"])
def test_score_batch_parity_with_offline_pipeline(dataset: str):
    sample_csv = ROOT / "data" / "sample" / f"{dataset}_sample.csv"
    if not sample_csv.is_file():
        pytest.skip(f"Sample CSV missing: {sample_csv}")

    app, model_path = _single_model_app(dataset)
    payload = joblib.load(model_path)
    prep = payload["preprocessor"]
    bundle = payload["bundle"]

    raw_df = pd.read_csv(sample_csv, low_memory=False)
    raw_df["_orig_idx"] = np.arange(len(raw_df))
    if dataset == "baf":
        work = raw_df.sort_values("month", kind="mergesort").reset_index(drop=True)
        for c in prep.numeric_cols:
            if c not in work.columns:
                work[c] = prep.medians_.get(c, 0.0)
        for c in prep.categorical_cols:
            if c not in work.columns:
                work[c] = "__MISSING__"
        feat, _, _ = add_baf_features(work)
    elif dataset == "paysim":
        work = raw_df.sort_values("step", kind="mergesort").reset_index(drop=True)
        feat, _, _ = add_paysim_features(work, mode="realtime")
    elif dataset == "ieee_cis":
        work = raw_df.sort_values("TransactionDT", kind="mergesort").reset_index(drop=True)
        for c in prep.numeric_cols:
            if c not in work.columns:
                work[c] = prep.medians_.get(c, 0.0)
        for c in prep.categorical_cols:
            if c not in work.columns:
                work[c] = "__MISSING__"
        feat, _, _ = add_ieee_cis_point_in_time_features(work)
        feat, _, _, _ = fit_apply_ieee_entity_graph(feat, feat.iloc[:0], feat.iloc[:0])
    else:
        work = raw_df.sort_values("timestamp_sec", kind="mergesort").reset_index(drop=True)
        feat, _, _ = add_ibm_aml_tabular_features(work)

    for c in prep.numeric_cols:
        if c not in feat.columns:
            feat[c] = prep.medians_.get(c, 0.0)
    for c in prep.categorical_cols:
        if c not in feat.columns:
            feat[c] = "__MISSING__"

    off_probs_sorted = np.clip(predict_calibrated(bundle, prep.transform(feat)), 0.0, 1.0)
    order_back = np.argsort(work["_orig_idx"].to_numpy())
    off_probs = off_probs_sorted[order_back]

    with TestClient(app) as client:
        resp = client.post(
            f"/score-batch?dataset={dataset}",
            files={"file": (sample_csv.name, sample_csv.read_bytes(), "text/csv")},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["summary"]["metrics"] is not None
        scored_df = pd.read_csv(io.StringIO(body["scored_csv"]))

    api_probs = scored_df["score"].to_numpy(dtype=np.float64)
    max_diff = float(np.max(np.abs(off_probs - api_probs)))
    assert max_diff < 1e-4
