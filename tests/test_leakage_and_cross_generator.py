"""Automated Regression Tests for Scientific Leakage Prevention & Cross-Generator Generalization."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

from ml.evaluation.generator_v3 import STRUCTURING_NO_TOPOLOGY
from ml.evaluation.generator_v3_1 import generate_v31_dataset
from ml.evaluation.generator_v4 import generate_v4_dataset
from ml.evaluation.provenance import verify_temporal_entity_split
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2
from ml.fusion.engine_v2 import EvidenceFusionV2, LayerEvidenceInput
from ml.graph.gnn_model import build_causal_graph_tensors
from ml.supervised.champion import train_and_select_champion


def test_counterfactual_future_modification_zero_leakage():
    """Altering or inserting transactions after as_of must cause zero change to V2 features or GNN adjacency."""
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    df, truth, _ = generate_v4_dataset(
        num_legit=40, num_mule=10, seed=77, end_time=base_end, namespace="LEAK_CHK", lookback_days=6.5,
    )
    accs = sorted(truth)
    cutoff = pd.Timestamp(df["timestamp"].max()) - pd.Timedelta(days=1)

    feat_cols = list(FEATURE_NAMES_V2)
    X_orig = FeatureExtractorV2.extract_batch(df, accs, as_of=cutoff)[feat_cols].to_numpy(float)

    df_mut = df.copy()
    after_mask = pd.to_datetime(df_mut["timestamp"], utc=True) > cutoff
    df_mut.loc[after_mask, "amount"] *= 200.0
    extra = pd.DataFrame([
        {
            "transaction_id": f"FUT_E_{i}",
            "sender_account_id": accs[i],
            "receiver_account_id": accs[-1 - i],
            "amount": 50000.0,
            "timestamp": cutoff + pd.Timedelta(hours=1),
            "device_id": "DEV_LEAK_TEST",
            "is_fraud": 1,
        }
        for i in range(6)
    ])
    df_mut = pd.concat([df_mut, extra], ignore_index=True)
    X_mut = FeatureExtractorV2.extract_batch(df_mut, accs, as_of=cutoff)[feat_cols].to_numpy(float)
    assert np.allclose(X_orig, X_mut, atol=1e-12)

    df_pre_orig = df[pd.to_datetime(df["timestamp"], utc=True) <= cutoff]
    df_pre_mut = df_mut[pd.to_datetime(df_mut["timestamp"], utc=True) <= cutoff]
    _, adj1, _, sc, _ = build_causal_graph_tensors(df_pre_orig, accs, truth, fit_scaler=True)
    _, adj2, _, _, _ = build_causal_graph_tensors(df_pre_mut, accs, truth, scaler=sc, fit_scaler=False)
    assert float((adj1 - adj2).abs().max().item()) == 0.0


def test_cross_generator_disjoint_split_and_label_permutation_sanity():
    """Verify V3.1<->V4 split isolation holds and permuted training labels destroy Champion AUC."""
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = generate_v31_dataset(
        num_legit=60, num_mule=15, seed=901, end_time=base_end - timedelta(days=14), namespace="TR_PERM", lookback_days=6.5,
    )
    va_df, va_truth, _ = generate_v31_dataset(
        num_legit=30, num_mule=8, seed=902, end_time=base_end - timedelta(days=7), namespace="VA_PERM", lookback_days=6.5,
    )
    te_df, te_truth, _ = generate_v4_dataset(
        num_legit=30, num_mule=8, seed=903, end_time=base_end, namespace="TE_PERM", lookback_days=6.5,
        heldout_archetype=STRUCTURING_NO_TOPOLOGY, only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
    )
    audit = verify_temporal_entity_split(tr_df, va_df, te_df)
    assert audit["valid"] is True

    tr_acc, va_acc, te_acc = sorted(tr_truth), sorted(va_truth), sorted(te_truth)
    X_tr = FeatureExtractorV2.extract_batch(tr_df, tr_acc)
    X_va = FeatureExtractorV2.extract_batch(va_df, va_acc)
    X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)
    rng = np.random.default_rng(1234)
    y_tr_perm = rng.permutation(np.asarray([int(tr_truth[a]) for a in tr_acc]))
    y_va = np.asarray([int(va_truth[a]) for a in va_acc])
    y_te = np.asarray([int(te_truth[a]) for a in te_acc])

    perm_res = train_and_select_champion(
        X_tr, y_tr_perm, X_va, y_va, X_te, y_te, seed=11, dataset_name="perm_sanity", persist_artifact=False
    )
    roc = perm_res["candidates"][perm_res["champion_name"]]["test"]["roc_auc"]
    assert roc < 0.72, f"Expected near-chance AUC under shuffled labels, got {roc}"


def test_fusion_v2_missing_and_contradictory_evidence_bounds():
    """Verify EvidenceFusionV2 bounds secondary layer distortion cleanly when missing or contradicting primary."""
    fusion = EvidenceFusionV2(primary_dominance_floor=0.85, residual_alpha=0.10)
    primary = LayerEvidenceInput(layer_name="supervised_champion", score=92.0, available=True, informative=True, confidence=0.95)
    # Missing graph must NOT dilute high primary risk score
    dec_missing = fusion.fuse_with_supporting_intelligence(
        "ACC_MISS",
        primary_layer=primary,
        supporting_layers=[
            LayerEvidenceInput(layer_name="graph", score=0.0, available=False, informative=False, confidence=0.0),
            LayerEvidenceInput(layer_name="temporal", score=0.0, available=False, informative=False, confidence=0.0),
        ],
    )
    assert dec_missing.composite_risk_score == 92.0
    assert dec_missing.missing_layers == ["graph", "temporal"]

    # Contradictory low-score supporting layers are bounded by residual_alpha (max drop <= 10 pts)
    dec_contra = fusion.fuse_with_supporting_intelligence(
        "ACC_CONTRA",
        primary_layer=primary,
        supporting_layers=[
            LayerEvidenceInput(layer_name="graph", score=0.0, available=True, informative=True, confidence=0.85),
            LayerEvidenceInput(layer_name="temporal", score=0.0, available=True, informative=True, confidence=0.85),
        ],
    )
    assert dec_contra.composite_risk_score >= 92.0 - 10.0 - 1e-6
