"""Temporal transformer workflow: splits, calibration, gate and integrity."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.temporal.transformer import (  # noqa: E402
    ACCEPTANCE_CRITERIA,
    FEATURE_SCHEMA,
    TemporalTransformerEngine,
)


def _frame(accounts: int = 20, txs_per_account: int = 12) -> pd.DataFrame:
    rows = []
    for a in range(accounts):
        for t in range(txs_per_account):
            rows.append(
                {
                    "transaction_id": f"TX_{a:03d}_{t:03d}",
                    "sender_account_id": f"ACC_{a:03d}",
                    "receiver_account_id": f"ACC_{(a + 1) % accounts:03d}",
                    "amount": 100.0 + 50.0 * a + t,
                    "currency": "INR",
                    "transaction_type": "TRANSFER",
                    "timestamp": f"2026-02-{1 + (t % 27):02d}T{8 + (t % 10):02d}:00:00Z",
                }
            )
    return pd.DataFrame(rows)


def _labels(accounts: int = 20) -> dict[str, float]:
    return {f"ACC_{a:03d}": 1.0 if a % 2 == 0 else 0.0 for a in range(accounts)}


def test_training_records_splits_metrics_calibration_and_gate(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    manifest = engine.train_baseline(
        _frame(20),
        labels=_labels(20),
        epochs=3,
        dataset_name="unit_test",
        seed=7,
    )

    assert manifest["training"]["label_source"] == "explicit_labels"
    assert manifest["training"]["split"]["strategy"] == "account_level"
    assert manifest["training"]["split"]["seed"] == 7
    assert manifest["training"]["split"]["test"] >= 1
    assert manifest["training"]["history"]
    assert manifest["calibration"]["method"] == "temperature_scaling"
    assert 0.5 <= manifest["calibration"]["temperature"] <= 3.0
    assert 0.0 < manifest["calibration"]["threshold"] < 1.0
    assert set(manifest["metrics"]) == {"validation", "test"}
    assert manifest["deployment"]["acceptance_criteria"] == ACCEPTANCE_CRITERIA
    assert manifest["deployment"]["status"] in {"PROMOTED", "NOT_PROMOTED"}
    assert manifest["experimental"] is True
    assert manifest["used_in_fused_score"] is False
    assert len(manifest["sha256"]) == 64

    assert (tmp_path / "temporal_transformer.pt").exists()
    assert (tmp_path / "temporal_transformer_meta.json").exists()


def test_reload_uses_manifest_architecture_and_reports_gate(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    manifest = engine.train_baseline(_frame(12), labels=_labels(12), epochs=1)

    reloaded = TemporalTransformerEngine(model_dir=str(tmp_path))
    assert reloaded.model_status == "VERIFIED"
    assert reloaded.architecture["d_model"] == 64
    assert reloaded.deployment_status == manifest["deployment"]["status"]
    assert reloaded.threshold == pytest.approx(manifest["calibration"]["threshold"])
    assert reloaded.fusion_eligible is False

    prediction = reloaded.predict_account("ACC_000", _frame(12))
    assert prediction["degraded"] is False
    assert 0.0 <= prediction["temporal_transformer_score"] <= 100.0
    assert prediction["calibration"]["method"] == "temperature_scaling"
    assert prediction["used_in_fused_score"] is False


def test_sequence_padding_is_masked_not_fabricated(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    frame = _frame(4, txs_per_account=5)
    features, mask, length = engine.extract_sequence_features("ACC_000", frame)

    assert features.shape == (1, 50, len(FEATURE_SCHEMA))
    # ACC_000 sends 5 and receives 5 (from the ring), so it has 10 events.
    assert length == 10
    assert mask.shape == (1, 50)
    assert mask[0, :10].sum() == 0  # real timesteps are not masked
    assert mask[0, 10:].all()  # padding is masked
    assert np.allclose(features[0, 10:], 0.0)


def test_tampered_transformer_is_refused(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    engine.train_baseline(_frame(12), labels=_labels(12), epochs=1)
    artifact = tmp_path / "temporal_transformer.pt"
    artifact.write_bytes(artifact.read_bytes() + b"tampered")

    reloaded = TemporalTransformerEngine(model_dir=str(tmp_path))
    assert reloaded.model_status == "HASH_MISMATCH"
    assert reloaded.is_degraded is True
    prediction = reloaded.predict_account("ACC_000", _frame(12))
    assert prediction["temporal_transformer_score"] == 0.0
    assert prediction["degraded"] is True


def test_no_labels_never_creates_a_checkpoint(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    result = engine.train_baseline(_frame(12))
    assert result["status"] == "SKIPPED"
    assert not (tmp_path / "temporal_transformer.pt").exists()
    assert not (tmp_path / "temporal_transformer_meta.json").exists()
