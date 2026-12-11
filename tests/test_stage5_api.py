"""Stage 5 tests: Calibrated ensemble stacking and FastAPI inference API smoke test."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from src.api.app import create_inference_app
from src.features.temporal_encoders import TabularPreprocessor
from src.models.ensemble import fit_calibrated_stacker
from src.models.tabular import save_model_artifact, train_tabular_model


def test_calibrated_ensemble_and_api_smoke(tmp_path: Path):
    rng = np.random.default_rng(12)
    n = 120
    df = pd.DataFrame(
        {
            "amt": rng.uniform(10.0, 500.0, size=n),
            "vel": rng.uniform(0.0, 20.0, size=n),
            "cat": rng.choice(["A", "B"], size=n),
            "y": np.where(rng.uniform(size=n) > 0.8, 1, 0),
        }
    )
    prep = TabularPreprocessor(["amt", "vel"], ["cat"], "y").fit(df.iloc[:80])
    x_tr = prep.transform(df.iloc[:80])
    y_tr = df["y"].iloc[:80].to_numpy()
    x_va = prep.transform(df.iloc[80:100])
    y_va = df["y"].iloc[80:100].to_numpy()
    y_te = df["y"].iloc[100:].to_numpy()

    bundle = train_tabular_model("lightgbm", x_tr, y_tr, x_va, y_va, seed=42)
    artifact_path = tmp_path / "model.joblib"
    save_model_artifact(
        {
            "dataset": "synthetic",
            "model_name": "lightgbm",
            "preprocessor": prep,
            "bundle": bundle,
            "threshold": 0.4,
            "feature_names": prep.output_features_,
        },
        artifact_path,
    )

    ens = fit_calibrated_stacker(
        {"tabular": rng.uniform(size=20), "graph": rng.uniform(size=20)},
        y_va,
        {"tabular": rng.uniform(size=20), "graph": rng.uniform(size=20)},
        y_te,
        artifact_path=tmp_path / "ensemble.joblib",
    )
    assert "pr_auc" in ens["test"]
    assert (tmp_path / "ensemble.joblib").is_file()

    app = create_inference_app(model_path=artifact_path)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        s = client.post("/score", json={"record": {"amt": 250.0, "vel": 12.0, "cat": "A"}, "top_k": 3})
        assert s.status_code == 200
        body = s.json()
        assert 0.0 <= body["fraud_score"] <= 1.0
        assert body["risk_band"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
        assert len(body["top_reasons"]) == 3
        assert "model_version" in body

        s_ds = client.post(
            "/score",
            json={"record": {"amt": 250.0, "vel": 12.0, "cat": "A"}, "dataset": "synthetic", "top_k": 2},
        )
        assert s_ds.status_code == 200
        assert s_ds.json()["dataset"] == "synthetic"

        s_no_exp = client.post(
            "/score",
            json={"record": {"amt": 250.0, "vel": 12.0, "cat": "A"}, "dataset": "synthetic", "explain": False},
        )
        assert s_no_exp.status_code == 200
        assert s_no_exp.json()["top_reasons"] == []

        s_bad = client.post(
            "/score",
            json={"record": {"amt": 250.0}, "dataset": "nonexistent_dataset"},
        )
        assert s_bad.status_code in {400, 404}

        c = client.get("/clusters?limit=2")
        assert c.status_code == 200
        c_body = c.json()
        assert "clusters" in c_body
        assert isinstance(c_body["clusters"], list)
        assert len(c_body["clusters"]) <= 2
        assert c_body.get("source") == "cached_parquet_graphs"
