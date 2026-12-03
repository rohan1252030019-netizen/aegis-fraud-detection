"""Scientific ML, Calibration, XAI Fidelity, Drift & MLOps Integrity Tests (Phases 4-8)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import uuid

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector  # noqa: E402
from ml.drift import assess_feature_drift, population_stability_index, two_sample_ks_statistic  # noqa: E402
from ml.evaluation.calibration import expected_calibration_error, fit_calibrator  # noqa: E402
from ml.evaluation.provenance import verify_temporal_entity_split  # noqa: E402
from ml.evaluation.scientific_validation import run_single_seed_experiment  # noqa: E402
from ml.explainability.engine import SHAPExplainabilityEngine  # noqa: E402
from ml.explainability.fidelity import evaluate_xai_fidelity  # noqa: E402
from ml.fusion.engine import EvidenceFusionEngine  # noqa: E402
from ml.lifecycle import activate_model_version, approve_model_version, sync_registry_records  # noqa: E402
from ml.registry import ModelRegistry  # noqa: E402


def test_temporal_entity_split_verifier_catches_leakage():
    now = datetime(2026, 9, 10, tzinfo=timezone.utc)
    tr = pd.DataFrame([{"transaction_id": "T1", "sender_account_id": "A1", "receiver_account_id": "B1", "timestamp": now}])
    va = pd.DataFrame([{"transaction_id": "T2", "sender_account_id": "A2", "receiver_account_id": "B2", "timestamp": now + timedelta(days=2)}])
    te = pd.DataFrame([{"transaction_id": "T3", "sender_account_id": "A3", "receiver_account_id": "B3", "timestamp": now + timedelta(days=5)}])
    ok = verify_temporal_entity_split(tr, va, te)
    assert ok["valid"] is True

    # Overlapping transaction timestamp triggers leakage rejection
    bad_va = pd.DataFrame([{"transaction_id": "T1", "sender_account_id": "A2", "receiver_account_id": "B2", "timestamp": now - timedelta(hours=1)}])
    bad = verify_temporal_entity_split(tr, bad_va, te)
    assert bad["valid"] is False
    assert len(bad["errors"]) >= 2


def test_fusion_calibration_contract_unvalidated_vs_fitted():
    engine = EvidenceFusionEngine()
    uncal = engine.fuse("ACC_1", temporal_score=75.0, behavioral_score=80.0, graph_score=70.0)
    d = uncal.to_dict()
    assert d["score_type"] == "UNVALIDATED_RISK_INDEX"
    assert d["calibration_status"] == "UNAVAILABLE"
    assert d["probability_calibrated"] is False
    assert d["calibrated_fraud_probability"] is None
    assert "risk index" in d["calibration_reason"].lower()

    # With validation-fitted calibrator
    rng = np.random.default_rng(7)
    s = np.linspace(5.0, 95.0, 60)
    y = (s + rng.normal(0.0, 8.0, size=60) > 55.0).astype(int)
    cal = fit_calibrator(s, y, method="platt", seed=7)
    probs = cal.predict(s)
    ece = expected_calibration_error(y, probs)
    assert 0.0 <= ece <= 0.35

    cal_profile = engine.fuse(
        "ACC_1", temporal_score=75.0, behavioral_score=80.0, graph_score=70.0, calibrator=cal
    ).to_dict()
    assert cal_profile["score_type"] == "CALIBRATED_PROBABILITY"
    assert cal_profile["calibration_status"] == "CALIBRATED"
    assert cal_profile["probability_calibrated"] is True
    assert 0.0 <= cal_profile["calibrated_fraud_probability"] <= 1.0


def test_xai_additivity_deletion_insertion_and_stability():
    detector = BehavioralAnomalyDetector()
    df = pd.read_csv(ROOT / "data" / "sample" / "transactions.csv")
    accounts = list(df["sender_account_id"].unique())
    bg_rows = [detector.extract_features(a, df) for a in accounts]
    bg_df = pd.DataFrame(bg_rows)[BEHAVIORAL_FEATURES]

    explainer = SHAPExplainabilityEngine(behavioral_detector=detector)
    exp = explainer.explain_account(accounts[0], df)
    assert exp.model_version == detector.version
    assert exp.additivity_verified is True

    fidelity = evaluate_xai_fidelity(detector, accounts[0], df, exp, background_features_df=bg_df)
    assert fidelity["status"] == "MEASURED"
    assert fidelity["additivity_verified"] is True
    assert len(fidelity["deletion_decision_curve"]) >= 2
    assert len(fidelity["insertion_decision_curve"]) >= 2
    if fidelity["perturbation_mean_cosine"] is not None:
        assert fidelity["perturbation_mean_cosine"] > 0.85


def test_drift_detection_and_mlops_integrity_gate(tmp_path: Path):
    rng = np.random.default_rng(11)
    base_df = pd.DataFrame({f: rng.normal(10.0, 2.0, size=400) for f in BEHAVIORAL_FEATURES})
    same_df = pd.DataFrame({f: rng.normal(10.0, 2.0, size=400) for f in BEHAVIORAL_FEATURES})
    shifted_df = pd.DataFrame({f: rng.normal(25.0, 4.0, size=400) for f in BEHAVIORAL_FEATURES})

    stable = assess_feature_drift(base_df, same_df)
    drifted = assess_feature_drift(base_df, shifted_df)
    assert stable["status"] in {"STABLE", "WARNING"}
    assert drifted["status"] == "DRIFT_DETECTED"
    assert population_stability_index(base_df["tx_count"], shifted_df["tx_count"]) > 0.25
    assert two_sample_ks_statistic(base_df["tx_count"], shifted_df["tx_count"]) > 0.5

    # MLOps lifecycle must refuse unverified artifact (temporal_transformer has MISSING_METADATA)
    db_file = tmp_path / f"mlops_{uuid.uuid4().hex[:6]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init_and_check():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
        reg = ModelRegistry()
        async with factory() as db:
            synced = await sync_registry_records(db, reg)
            assert any(r["model_key"] == "behavioral_isolation_forest" and r["is_active"] for r in synced)
            # Refuses approving/activating unverified temporal_transformer
            with pytest.raises(ValueError, match="artifact integrity"):
                await approve_model_version(
                    db, "temporal_transformer", "1.0.0", actor_email="admin@test", registry=reg
                )
            # Verified behavioral model approves & activates cleanly
            rec = await approve_model_version(
                db, "behavioral_isolation_forest", "1.0.0", actor_email="admin@test", registry=reg
            )
            assert rec.stage in {"APPROVED", "ACTIVE"}
            act = await activate_model_version(
                db, "behavioral_isolation_forest", "1.0.0", actor_email="admin@test", registry=reg
            )
            assert act.is_active is True

    asyncio.run(_init_and_check())
    asyncio.run(eng.dispose())


def test_single_seed_scientific_validation_runs_end_to_end():
    report = run_single_seed_experiment(seed=20260199, num_legit=45, num_mule=15)
    assert report["split_verification"]["valid"] is True
    assert "baseline_xgboost" in report["models"]
    assert "aegis_full_fusion" in report["models"]
    assert report["calibration"]["platt_validation_fitted"]["brier"] >= 0.0
    assert report["xai_fidelity"]["additivity_verified"] is True


def test_evaluate_public_missing_files_honestly_reported_not_run(tmp_path: Path, monkeypatch):
    import json
    from scripts import evaluate_public

    out_json = tmp_path / "public.json"
    out_md = tmp_path / "PUBLIC.md"
    empty_data = tmp_path / "empty_data"
    empty_data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(evaluate_public, "DATA_DIR", empty_data)
    monkeypatch.setattr(
        sys,
        "argv",
        ["evaluate_public.py", "--output", str(out_json), "--report", str(out_md), "--max-rows", "100"],
    )
    assert evaluate_public.main() == 0
    summary = json.loads(out_json.read_text(encoding="utf-8"))
    assert "ibm_aml_hi_small" in summary and "paysim" in summary
    for ds_report in summary.values():
        assert ds_report["status"] == "not run"
        assert "absent" in ds_report["reason"].lower() or ds_report["present"] is False
