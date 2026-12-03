"""B4: model artifacts need provenance and must never train during scoring."""
from __future__ import annotations

import json

import pandas as pd

from ml.behavioral.detector import BehavioralAnomalyDetector
from ml.explainability.engine import SHAPExplainabilityEngine
from ml.model_store import build_manifest, verify_artifact
from ml.temporal.engine import TemporalAnalysisEngine
from ml.temporal.transformer import TemporalTransformerEngine


def _tx_frame(accounts: int = 12) -> pd.DataFrame:
    rows = []
    for i in range(accounts):
        rows.append({
            "transaction_id": f"TX_{i}",
            "sender_account_id": f"ACC_SRC_{i}",
            "receiver_account_id": f"ACC_DST_{i}",
            "amount": 1000.0 + i,
            "timestamp": f"2026-03-{10 + (i % 10):02d}T10:00:00Z",
        })
    return pd.DataFrame(rows)


def test_verified_artifact_round_trip(tmp_path):
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model-bytes")
    meta = tmp_path / "model_meta.json"
    meta.write_text(json.dumps(build_manifest(
        artifact,
        model_name="Test Model",
        version="1.0.0",
        model_type="test",
        training={"dataset_name": "unit_test", "samples": 1},
    )))

    status = verify_artifact(artifact, meta)
    assert status.status == "VERIFIED"
    assert status.degraded is False


def test_missing_metadata_is_refused(tmp_path):
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model-bytes")
    status = verify_artifact(artifact, tmp_path / "missing.json")
    assert status.status == "MISSING_METADATA"
    assert status.degraded is True


def test_corrupt_metadata_is_refused(tmp_path):
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model-bytes")
    meta = tmp_path / "meta.json"
    meta.write_text("{not json")
    status = verify_artifact(artifact, meta)
    assert status.status == "CORRUPT_METADATA"


def test_hash_mismatch_is_refused(tmp_path):
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model-bytes")
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"sha256": "0" * 64}))
    status = verify_artifact(artifact, meta)
    assert status.status == "HASH_MISMATCH"
    assert status.degraded is True


def test_behavioral_detector_does_not_train_on_scoring_batch(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    assert detector.is_trained is False
    assert detector.degraded is True

    evidence = detector.assess_account("ACC_SRC_0", _tx_frame())

    assert evidence.degraded is True
    assert evidence.model_status in {"MISSING_METADATA", "MISSING_ARTIFACT", "UNTRAINED"}
    assert not (tmp_path / "isolation_forest.joblib").exists()
    assert detector.is_trained is False


def test_explicit_training_writes_verified_artifact(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    result = detector.train(_tx_frame(), dataset_name="unit_test")

    assert result["status"] == "TRAINED"
    assert (tmp_path / "isolation_forest.joblib").exists()
    assert (tmp_path / "isolation_forest_meta.json").exists()

    reloaded = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    assert reloaded.is_trained is True
    assert reloaded.model_status == "VERIFIED"
    assert reloaded.degraded is False
    assert reloaded.provenance["status"] == "VERIFIED"


def test_tampered_behavioral_artifact_is_refused(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    detector.train(_tx_frame(), dataset_name="unit_test")

    artifact = tmp_path / "isolation_forest.joblib"
    artifact.write_bytes(artifact.read_bytes() + b"tampered")

    reloaded = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    assert reloaded.is_trained is False
    assert reloaded.model_status == "HASH_MISMATCH"
    assert reloaded.degraded is True


def test_transformer_without_checkpoint_is_degraded_not_random(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    result = engine.predict_account("ACC_SRC_0", _tx_frame())

    assert result["temporal_transformer_score"] == 0.0
    assert result["degraded"] is True
    assert result["experimental"] is True
    assert result["model_status"] in {"MISSING_METADATA", "MISSING_ARTIFACT", "UNTRAINED"}
    assert not (tmp_path / "temporal_transformer.pt").exists()


def test_transformer_refuses_circular_labels(tmp_path):
    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    result = engine.train_baseline(_tx_frame())

    assert result["status"] == "SKIPPED"
    assert "labels" in result["reason"].lower()
    assert not (tmp_path / "temporal_transformer.pt").exists()


def test_transformer_trains_only_with_explicit_labels(tmp_path):
    df = _tx_frame(accounts=6)
    labels = {}
    for i in range(6):
        labels[f"ACC_SRC_{i}"] = 1.0 if i < 3 else 0.0
        labels[f"ACC_DST_{i}"] = 1.0 if i < 3 else 0.0

    engine = TemporalTransformerEngine(model_dir=str(tmp_path))
    manifest = engine.train_baseline(df, labels=labels, epochs=1, dataset_name="unit_test")

    assert manifest["training"]["label_source"] == "explicit_labels"
    assert manifest["experimental"] is True
    assert manifest["used_in_fused_score"] is False
    assert len(manifest["sha256"]) == 64

    reloaded = TemporalTransformerEngine(model_dir=str(tmp_path))
    assert reloaded.is_degraded is False
    assert reloaded.is_experimental is True
    result = reloaded.predict_account("ACC_SRC_0", df)
    assert result["degraded"] is False
    assert 0.0 <= result["temporal_transformer_score"] <= 100.0


def test_shap_does_not_train_the_detector(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    shap_engine = SHAPExplainabilityEngine(detector)

    explanation = shap_engine.explain_account("ACC_SRC_0", _tx_frame())

    assert detector.is_trained is False
    assert not (tmp_path / "isolation_forest.joblib").exists()
    assert "HEURISTIC_FALLBACK" in explanation.model_used


def test_experimental_transformer_is_not_blended_into_risk():
    engine = TemporalAnalysisEngine()
    evidence = engine.blend_results("ACC_X", rule_score=40.0, detected_patterns=[], evidence_list=[], t_score=100.0)

    assert engine.transformer_engine.is_experimental is True
    assert evidence.temporal_score == 40.0
    assert evidence.transformer_score == 100.0
    assert evidence.evidence_items == []


def test_incompatible_sklearn_runtime_manifest_is_refused(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    detector.train(_tx_frame(), dataset_name="unit_test")

    meta_path = tmp_path / "isolation_forest_meta.json"
    manifest = json.loads(meta_path.read_text(encoding="utf-8"))
    manifest["dependencies"]["scikit_learn"] = "1.7.2"
    meta_path.write_text(json.dumps(manifest), encoding="utf-8")

    status = verify_artifact(tmp_path / "isolation_forest.joblib", meta_path)
    assert status.status == "INCOMPATIBLE_RUNTIME"
    assert status.degraded is True
    assert "scikit-learn" in status.reason

    reloaded = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    assert reloaded.is_trained is False
    assert reloaded.model_status == "INCOMPATIBLE_RUNTIME"
    assert reloaded.degraded is True


def test_joblib_manifest_without_dependency_provenance_is_refused(tmp_path):
    detector = BehavioralAnomalyDetector(model_dir=str(tmp_path))
    detector.train(_tx_frame(), dataset_name="unit_test")

    meta_path = tmp_path / "isolation_forest_meta.json"
    manifest = json.loads(meta_path.read_text(encoding="utf-8"))
    manifest.pop("dependencies", None)
    meta_path.write_text(json.dumps(manifest), encoding="utf-8")

    status = verify_artifact(tmp_path / "isolation_forest.joblib", meta_path)
    assert status.status == "INCOMPATIBLE_RUNTIME"
    assert status.degraded is True
    assert "dependencies.scikit_learn" in status.reason


def test_canonical_artifacts_verify_with_dependency_stamps():
    from ml.registry import build_canonical_registry
    from ml.supervised.champion import ChampionDetector

    registry = build_canonical_registry()
    for key in ("champion_supervised_v2", "behavioral_isolation_forest", "temporal_transformer"):
        entry = registry[key]
        assert entry.artifact["verification_status"] == "VERIFIED", f"{key}: {entry.artifact}"

    champ = ChampionDetector()
    assert champ.model_status == "VERIFIED"
    assert champ.degraded is False
    assert "dependencies" in champ.meta
    assert "scikit_learn" in champ.meta["dependencies"]
