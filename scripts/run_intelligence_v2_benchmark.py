"""
AEGIS — Unified Scientific Evaluation & Intelligence Engine V2 Benchmark

Evaluates ALL comparable models under one strictly unified, leak-free chronological protocol:
- Disjoint time windows: Train [-21d..-14d], Validation [-14d..-7d], Test [-7d..0d]
- Disjoint accounts across splits verified via `verify_temporal_entity_split`
- Prediction unit: Account-level across both `generator_v3_1` (for exact Before-vs-After
  comparison against V1) and `generator_v4` (scaled overlapping stress test).
- Models benchmarked fairly on IDENTICAL splits & labels:
  * Legacy V1 baselines: Temporal V1, Behavioral IF V1, Graph V1, Static Fusion V1
  * Primary Supervised V2: LogisticRegression, RandomForest, XGBoost, HistGradientBoosting
  * Temporal V2: TransformerV2, GRU, LSTM, 1D-TCN
  * Graph V2 & GNNs: GraphIntelligenceV2, GCN, GraphSAGE, GAT
  * All 8 Evidence Fusion V2 paradigms + Missing-Layer Dropout Robustness
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector  # noqa: E402
from ml.evaluation.generator_v3 import STRUCTURING_NO_TOPOLOGY  # noqa: E402
from ml.evaluation.generator_v3_1 import generate_v31_dataset  # noqa: E402
from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.evaluation.metrics import select_threshold_for_fpr  # noqa: E402
from ml.evaluation.provenance import verify_temporal_entity_split  # noqa: E402
from ml.features.extractor_v2 import (  # noqa: E402
    FEATURE_NAMES_V2,
    FEATURE_SCHEMA_VERSION,
    FeatureExtractorV2,
    feature_schema_digest,
)
from ml.fusion.engine_v2 import FusionStudyMethods  # noqa: E402
from ml.graph.engine import FinancialGraphEngine  # noqa: E402
from ml.graph.gnn_model import build_causal_graph_tensors, train_and_evaluate_gnn  # noqa: E402
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.supervised.champion import compute_full_metrics, train_and_select_champion  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402
from ml.temporal.models_v2 import build_sequence_tensors_v2, train_and_evaluate_sequence_model  # noqa: E402


def _eval_array(y_val: np.ndarray, val_scores: np.ndarray, y_test: np.ndarray, test_scores: np.ndarray) -> dict[str, Any]:
    val_truth = {str(i): bool(y_val[i] == 1) for i in range(len(y_val))}
    val_map = {str(i): float(val_scores[i]) for i in range(len(y_val))}
    thr = float(select_threshold_for_fpr(val_truth, val_map, target_fpr=0.05))
    return compute_full_metrics(y_test, test_scores, thr)


def _df_sha256(df: pd.DataFrame) -> str:
    return hashlib.sha256(
        pd.util.hash_pandas_object(df[["transaction_id", "sender_account_id", "receiver_account_id", "amount"]], index=False).values.tobytes()
    ).hexdigest()[:16]


def run_seed_suite(
    *,
    dataset_family: str,
    seed: int,
    num_legit: int,
    num_mule: int,
    unseen_holdout: str = STRUCTURING_NO_TOPOLOGY,
) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    if dataset_family == "v3_1":
        seen_archs = ("fanin_sweep", "cycle_ring", "fanout_dispersal", "rapid_passthrough", "velocity_no_topology")
        tr_df, tr_truth, _ = generate_v31_dataset(
            num_legit=num_legit, num_mule=num_mule, seed=seed,
            end_time=base_end - timedelta(days=14), namespace=f"TR31_{seed}", lookback_days=6.5,
            archetypes=[a for a in seen_archs if a != unseen_holdout],
        )
        va_df, va_truth, _ = generate_v31_dataset(
            num_legit=max(60, num_legit // 2), num_mule=max(15, num_mule // 2), seed=seed + 1000,
            end_time=base_end - timedelta(days=7), namespace=f"VA31_{seed}", lookback_days=6.5,
            archetypes=[a for a in seen_archs if a != unseen_holdout],
        )
        te_df, te_truth, te_meta = generate_v31_dataset(
            num_legit=max(60, num_legit // 2), num_mule=max(15, num_mule // 2), seed=seed + 2000,
            end_time=base_end, namespace=f"TE31_{seed}", lookback_days=6.5,
            force_archetype=unseen_holdout, heldout_archetype=unseen_holdout,
        )
    else:  # v4
        tr_df, tr_truth, _ = generate_v4_dataset(
            num_legit=num_legit, num_mule=num_mule, seed=seed,
            end_time=base_end - timedelta(days=14), namespace=f"TR4_{seed}", lookback_days=6.5,
            heldout_archetype=unseen_holdout, only_seen=True,
        )
        va_df, va_truth, _ = generate_v4_dataset(
            num_legit=max(80, num_legit // 2), num_mule=max(20, num_mule // 2), seed=seed + 1000,
            end_time=base_end - timedelta(days=7), namespace=f"VA4_{seed}", lookback_days=6.5,
            heldout_archetype=unseen_holdout, only_seen=True,
        )
        te_df, te_truth, te_meta = generate_v4_dataset(
            num_legit=max(80, num_legit // 2), num_mule=max(20, num_mule // 2), seed=seed + 2000,
            end_time=base_end, namespace=f"TE4_{seed}", lookback_days=6.5,
            heldout_archetype=unseen_holdout, only_seen=False, force_archetype=unseen_holdout,
        )

    split_audit = verify_temporal_entity_split(tr_df, va_df, te_df)
    if not split_audit["valid"]:
        raise AssertionError(f"Split leakage detected: {split_audit['errors']}")

    tr_acc = sorted(tr_truth)
    va_acc = sorted(va_truth)
    te_acc = sorted(te_truth)
    y_tr = np.asarray([1 if tr_truth[a] else 0 for a in tr_acc], dtype=int)
    y_va = np.asarray([1 if va_truth[a] else 0 for a in va_acc], dtype=int)
    y_te = np.asarray([1 if te_truth[a] else 0 for a in te_acc], dtype=int)

    # 1. Causal Feature Engineering V2
    t_feat0 = time.monotonic()
    X_tr_v2 = FeatureExtractorV2.extract_batch(tr_df, tr_acc)
    X_va_v2 = FeatureExtractorV2.extract_batch(va_df, va_acc)
    X_te_v2 = FeatureExtractorV2.extract_batch(te_df, te_acc)
    feat_ms = round((time.monotonic() - t_feat0) * 1000.0, 2)

    # 2. Primary Supervised Champion/Challenger Suite
    sup_res = train_and_select_champion(
        X_tr_v2, y_tr, X_va_v2, y_va, X_te_v2, y_te,
        seed=seed, dataset_name=f"synthetic_{dataset_family}", persist_artifact=False,
    )
    p_sup_va = sup_res["val_probs"]
    p_sup_te = sup_res["test_probs"]

    # 3. Legacy V1 Engine Scores (Exact Apples-to-Apples Baseline Comparison)
    from sklearn.ensemble import IsolationForest
    beh_v1 = BehavioralAnomalyDetector(model_dir=None)
    beh_v1.model = IsolationForest(n_estimators=100, contamination=0.15, random_state=seed, n_jobs=1)
    beh_v1.model.fit(X_tr_v2[list(BEHAVIORAL_FEATURES)].to_numpy(dtype=float))
    beh_v1.is_trained = True
    beh_v1.degraded = False
    temp_v1 = TemporalAnalysisEngine()
    graph_v1 = FinancialGraphEngine()
    gv1_va_ctx = graph_v1.build_context(va_df)
    gv1_te_ctx = graph_v1.build_context(te_df)

    # Graph V2 structural intelligence
    graph_v2 = GraphIntelligenceV2()
    gv2_va_ctx = graph_v2.build_context(va_df)
    gv2_te_ctx = graph_v2.build_context(te_df)

    t_va_v1 = np.asarray([float(temp_v1.analyze_rules(a, va_df)[0]) for a in va_acc])
    b_va_v1 = np.asarray([float(beh_v1.assess_account(a, va_df).behavioral_score) for a in va_acc])
    g_va_v1 = np.asarray([float(graph_v1.analyze_account(a, va_df, context=gv1_va_ctx).network_risk_score) for a in va_acc])
    gv2_va_res = [graph_v2.analyze_account(a, va_df, v2_context=gv2_va_ctx) for a in va_acc]
    g_va_v2 = np.asarray([r.graph_risk_score for r in gv2_va_res])
    g_inf_va = np.asarray([1.0 if r.topology_informative else 0.0 for r in gv2_va_res])

    t_te_v1 = np.asarray([float(temp_v1.analyze_rules(a, te_df)[0]) for a in te_acc])
    b_te_v1 = np.asarray([float(beh_v1.assess_account(a, te_df).behavioral_score) for a in te_acc])
    g_te_v1 = np.asarray([float(graph_v1.analyze_account(a, te_df, context=gv1_te_ctx).network_risk_score) for a in te_acc])
    gv2_te_res = [graph_v2.analyze_account(a, te_df, v2_context=gv2_te_ctx) for a in te_acc]
    g_te_v2 = np.asarray([r.graph_risk_score for r in gv2_te_res])
    g_inf_te = np.asarray([1.0 if r.topology_informative else 0.0 for r in gv2_te_res])

    # 4. Graph Neural Networks (Precompute tensors once per cohort, zero leak)
    X_tr_g, adj_tr_g, y_tr_g, g_scaler, _ = build_causal_graph_tensors(
        tr_df, tr_acc, tr_truth, feature_df=X_tr_v2, fit_scaler=True
    )
    X_va_g, adj_va_g, y_va_g, _, _ = build_causal_graph_tensors(
        va_df, va_acc, va_truth, feature_df=X_va_v2, scaler=g_scaler, fit_scaler=False
    )
    X_te_g, adj_te_g, y_te_g, _, _ = build_causal_graph_tensors(
        te_df, te_acc, te_truth, feature_df=X_te_v2, scaler=g_scaler, fit_scaler=False
    )
    gnn_tensors = (X_tr_g, adj_tr_g, y_tr_g, X_va_g, adj_va_g, y_va_g, X_te_g, adj_te_g, y_te_g)

    gnn_results: dict[str, dict[str, Any]] = {}
    for g_arch in ("gcn", "graphsage", "gat"):
        gr = train_and_evaluate_gnn(
            g_arch, tr_df, tr_truth, va_df, va_truth, te_df, te_truth,
            precomputed_tensors=gnn_tensors, seed=seed, epochs=60,
        )
        va_p = np.asarray([gr["val_probs"][a] for a in va_acc])
        te_p = np.asarray([gr["test_probs"][a] for a in te_acc])
        gnn_results[f"gnn_{g_arch}"] = {
            **_eval_array(y_va, va_p, y_te, te_p),
            "train_duration_ms": gr["train_duration_ms"],
            "device": gr["device"],
        }
        if g_arch == "graphsage":
            p_gnn_va, p_gnn_te = va_p, te_p

    # 5. Temporal Sequence Modeling V2 (Precompute tensors once per cohort)
    X_tr_s, m_tr_s, y_tr_s = build_sequence_tensors_v2(tr_df, tr_acc, tr_truth)
    X_va_s, m_va_s, y_va_s = build_sequence_tensors_v2(va_df, va_acc, va_truth)
    X_te_s, m_te_s, y_te_s = build_sequence_tensors_v2(te_df, te_acc, te_truth)
    seq_tensors = (X_tr_s, m_tr_s, y_tr_s, X_va_s, m_va_s, y_va_s, X_te_s, m_te_s, y_te_s)

    seq_results: dict[str, dict[str, Any]] = {}
    for s_arch in ("transformer_v2", "gru", "lstm", "tcn"):
        sr = train_and_evaluate_sequence_model(
            s_arch, tr_df, tr_truth, va_df, va_truth, te_df, te_truth,
            precomputed_tensors=seq_tensors, seed=seed, epochs=35,
        )
        va_p = np.asarray([sr["val_probs"][a] for a in va_acc])
        te_p = np.asarray([sr["test_probs"][a] for a in te_acc])
        seq_results[f"temporal_{s_arch}"] = {
            **_eval_array(y_va, va_p, y_te, te_p),
            "train_duration_ms": sr["train_duration_ms"],
            "device": sr["device"],
        }
        if s_arch == "gru":
            p_seq_va, p_seq_te = va_p, te_p

    # 6. All 8 Fusion V2 Paradigms
    static_va = FusionStudyMethods.static_weighted(t_va_v1, b_va_v1, g_va_v1) / 100.0
    static_te = FusionStudyMethods.static_weighted(t_te_v1, b_te_v1, g_te_v1) / 100.0

    # Val-weighted simplex over Champion, Seq-GRU, GraphSAGE, GraphV2
    sig_va = {"champion": p_sup_va, "seq_gru": p_seq_va, "gnn_sage": p_gnn_va, "graph_v2": g_va_v2 / 100.0}
    sig_te = {"champion": p_sup_te, "seq_gru": p_seq_te, "gnn_sage": p_gnn_te, "graph_v2": g_te_v2 / 100.0}
    val_weights = FusionStudyMethods.fit_validation_weighted(sig_va, y_va)
    vw_va = FusionStudyMethods.apply_weighted({k: v * 100.0 for k, v in sig_va.items()}, val_weights) / 100.0
    vw_te = FusionStudyMethods.apply_weighted({k: v * 100.0 for k, v in sig_te.items()}, val_weights) / 100.0

    rel_va = FusionStudyMethods.reliability_adaptive(p_sup_va, p_seq_va, g_va_v2, g_inf_va) / 100.0
    rel_te = FusionStudyMethods.reliability_adaptive(p_sup_te, p_seq_te, g_te_v2, g_inf_te) / 100.0

    X_meta_va = np.column_stack([p_sup_va, p_seq_va, p_gnn_va, g_va_v2 / 100.0, g_inf_va])
    X_meta_te = np.column_stack([p_sup_te, p_seq_te, p_gnn_te, g_te_v2 / 100.0, g_inf_te])
    oof_clf = FusionStudyMethods.fit_oof_stacking(X_meta_va, y_va, seed=seed)
    oof_va = oof_clf.predict_proba(X_meta_va)[:, 1]
    oof_te = oof_clf.predict_proba(X_meta_te)[:, 1]

    moe = FusionStudyMethods.fit_gated_moe(p_sup_va, p_seq_va, p_gnn_va, g_inf_va, y_va, seed=seed)
    moe_va = FusionStudyMethods.apply_gated_moe(moe, p_sup_va, p_seq_va, p_gnn_va, g_inf_va) / 100.0
    moe_te = FusionStudyMethods.apply_gated_moe(moe, p_sup_te, p_seq_te, p_gnn_te, g_inf_te) / 100.0

    res_alpha = FusionStudyMethods.fit_graph_residual(p_sup_va, p_gnn_va, g_inf_va, y_va)
    res_va = FusionStudyMethods.apply_graph_residual(p_sup_va, p_gnn_va, g_inf_va, res_alpha) / 100.0
    res_te = FusionStudyMethods.apply_graph_residual(p_sup_te, p_gnn_te, g_inf_te, res_alpha) / 100.0

    # Missing-Evidence-Aware Fusion (champion preserved + bounded residual only when graph informative)
    mea_te = FusionStudyMethods.apply_graph_residual(p_sup_te, g_va_v2[: len(te_acc)] * 0.0 + p_gnn_te, g_inf_te, min(0.10, res_alpha)) / 100.0
    # Wait: ensure mea_va uses va arrays cleanly without any mismatch
    mea_va = FusionStudyMethods.apply_graph_residual(p_sup_va, p_gnn_va, g_inf_va, min(0.10, res_alpha)) / 100.0

    # Simulated Missing-Graph Dropout Stress Test (100% graph signal dropped!)
    mea_no_graph_te = FusionStudyMethods.apply_graph_residual(p_sup_te, np.zeros_like(p_gnn_te), np.zeros_like(g_inf_te), min(0.10, res_alpha)) / 100.0
    static_no_graph_te = FusionStudyMethods.static_weighted(t_te_v1, b_te_v1, np.zeros_like(g_te_v1)) / 100.0

    fusion_results = {
        "fusion_1_primary_champion_only": _eval_array(y_va, p_sup_va, y_te, p_sup_te),
        "fusion_2_legacy_static_v1": _eval_array(y_va, static_va, y_te, static_te),
        "fusion_3_validation_weighted": _eval_array(y_va, vw_va, y_te, vw_te),
        "fusion_4_reliability_adaptive": _eval_array(y_va, rel_va, y_te, rel_te),
        "fusion_5_oof_stacking": _eval_array(y_va, oof_va, y_te, oof_te),
        "fusion_6_gated_moe": _eval_array(y_va, moe_va, y_te, moe_te),
        "fusion_7_graph_assisted_residual": _eval_array(y_va, res_va, y_te, res_te),
        "fusion_8_missing_evidence_aware": _eval_array(y_va, mea_va, y_te, mea_te),
        "stress_no_graph_missing_aware": _eval_array(y_va, mea_va, y_te, mea_no_graph_te),
        "stress_no_graph_static_v1": _eval_array(y_va, static_va, y_te, static_no_graph_te),
    }

    # Combine all individual models
    legacy_baselines = {
        "v1_temporal_rules": _eval_array(y_va, t_va_v1 / 100.0, y_te, t_te_v1 / 100.0),
        "v1_behavioral_iforest": _eval_array(y_va, b_va_v1 / 100.0, y_te, b_te_v1 / 100.0),
        "v1_graph_rules": _eval_array(y_va, g_va_v1 / 100.0, y_te, g_te_v1 / 100.0),
        "v2_graph_intelligence_rules": _eval_array(y_va, g_va_v2 / 100.0, y_te, g_te_v2 / 100.0),
    }

    sup_models = {
        f"sup_{k}": {
            **v["test"],
            "train_duration_ms": v["train_duration_ms"],
            "inference_batch_ms": v["inference_batch_ms"],
        }
        for k, v in sup_res["candidates"].items()
    }

    # Feature Ablation on Champion Estimator (Without Graph Features vs Without Temporal Features)
    non_graph_cols = [c for c in FEATURE_NAMES_V2 if not c.startswith("graph_") and c not in {"pagerank", "local_clustering", "cycle_3plus_count", "cycle_2_reciprocal_count", "avg_neighbor_degree", "degree_asymmetry", "weighted_in_degree", "weighted_out_degree", "in_repeat_ratio", "out_repeat_ratio"}]
    non_temp_cols = [c for c in FEATURE_NAMES_V2 if "velocity" not in c and "inter_tx" not in c and "rolling_" not in c and "burst_" not in c and "weekend" not in c and "night" not in c]

    from sklearn.ensemble import RandomForestClassifier
    rf_nograph = RandomForestClassifier(n_estimators=200, max_depth=8, class_weight="balanced", random_state=seed, n_jobs=1)
    rf_nograph.fit(X_tr_v2[non_graph_cols].to_numpy(float), y_tr)
    ablation_nograph = _eval_array(
        y_va, rf_nograph.predict_proba(X_va_v2[non_graph_cols].to_numpy(float))[:, 1],
        y_te, rf_nograph.predict_proba(X_te_v2[non_graph_cols].to_numpy(float))[:, 1],
    )

    rf_notemp = RandomForestClassifier(n_estimators=200, max_depth=8, class_weight="balanced", random_state=seed, n_jobs=1)
    rf_notemp.fit(X_tr_v2[non_temp_cols].to_numpy(float), y_tr)
    ablation_notemp = _eval_array(
        y_va, rf_notemp.predict_proba(X_va_v2[non_temp_cols].to_numpy(float))[:, 1],
        y_te, rf_notemp.predict_proba(X_te_v2[non_temp_cols].to_numpy(float))[:, 1],
    )

    return {
        "seed": seed,
        "dataset_family": dataset_family,
        "split_verification": split_audit,
        "checksums": {
            "train_df_sha256": _df_sha256(tr_df),
            "val_df_sha256": _df_sha256(va_df),
            "test_df_sha256": _df_sha256(te_df),
        },
        "feature_extraction_ms": feat_ms,
        "champion_selected_on_val": sup_res["champion_name"],
        "residual_alpha_fitted": res_alpha,
        "models": {
            **legacy_baselines,
            **sup_models,
            **gnn_results,
            **seq_results,
            **fusion_results,
            "ablation_rf_without_graph_features": ablation_nograph,
            "ablation_rf_without_temporal_features": ablation_notemp,
        },
    }


def _aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    model_names = list(runs[0]["models"].keys())
    summary: dict[str, Any] = {}
    metrics_to_agg = ("roc_auc", "pr_auc", "f1", "precision", "recall", "mcc", "brier", "ece", "recall_at_p80", "precision_at_10")
    for m in model_names:
        summary[m] = {}
        for k in metrics_to_agg:
            vals = [float(r["models"][m][k]) for r in runs]
            mean_v = float(np.mean(vals))
            std_v = float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0
            ci_half = 1.96 * (std_v / np.sqrt(len(vals))) if len(vals) > 1 else 0.0
            summary[m][f"{k}_mean"] = round(mean_v, 4)
            summary[m][f"{k}_std"] = round(std_v, 4)
            summary[m][f"{k}_ci95"] = [round(max(0.0, mean_v - ci_half), 4), round(min(1.0, mean_v + ci_half), 4)]
        if "train_duration_ms" in runs[0]["models"][m]:
            summary[m]["train_duration_ms_mean"] = round(
                float(np.mean([r["models"][m]["train_duration_ms"] for r in runs])), 2
            )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS Intelligence V2 Unified Scientific Benchmark")
    parser.add_argument("--seeds", nargs="+", type=int, default=[20260101, 20260102, 20260103])
    parser.add_argument("--output", default=str(ROOT / "ml" / "models" / "intelligence_v2_benchmark.json"))
    args = parser.parse_args()

    t_all = time.monotonic()
    hardware = {
        "cuda_available": torch.cuda.is_available(),
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "pytorch_version": torch.__version__,
    }
    print(f"AEGIS Unified Scientific Benchmark | Hardware: {hardware}")

    v31_runs = []
    v4_runs = []
    for seed in args.seeds:
        print(f"Running V3.1 benchmark seed={seed}...", flush=True)
        v31_runs.append(run_seed_suite(dataset_family="v3_1", seed=seed, num_legit=120, num_mule=30))
        print(f"Running V4 benchmark seed={seed}...", flush=True)
        v4_runs.append(run_seed_suite(dataset_family="v4", seed=seed, num_legit=180, num_mule=45))

    # Persist the Production Champion artifact cleanly from V4 larger cohort (seed 20260101)
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = generate_v4_dataset(
        num_legit=280, num_mule=70, seed=202609, end_time=base_end - timedelta(days=14),
        namespace="PROD_TR", lookback_days=6.5, only_seen=True,
    )
    va_df, va_truth, _ = generate_v4_dataset(
        num_legit=120, num_mule=30, seed=202610, end_time=base_end - timedelta(days=7),
        namespace="PROD_VA", lookback_days=6.5, only_seen=True,
    )
    te_df, te_truth, _ = generate_v4_dataset(
        num_legit=120, num_mule=30, seed=202611, end_time=base_end,
        namespace="PROD_TE", lookback_days=6.5, only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
    )
    tr_acc, va_acc, te_acc = sorted(tr_truth), sorted(va_truth), sorted(te_truth)
    X_tr = FeatureExtractorV2.extract_batch(tr_df, tr_acc)
    X_va = FeatureExtractorV2.extract_batch(va_df, va_acc)
    X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)
    y_tr = np.asarray([1 if tr_truth[a] else 0 for a in tr_acc], dtype=int)
    y_va = np.asarray([1 if va_truth[a] else 0 for a in va_acc], dtype=int)
    y_te = np.asarray([1 if te_truth[a] else 0 for a in te_acc], dtype=int)

    champ_res = train_and_select_champion(
        X_tr, y_tr, X_va, y_va, X_te, y_te,
        seed=202609, dataset_name="synthetic_v4_chronological", persist_artifact=True,
    )
    print(f"Persisted Champion Artifact: {champ_res['champion_name']} (promoted={champ_res['promoted']})")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_runtime_sec": round(time.monotonic() - t_all, 2),
        "disclosure": "SYNTHETIC BENCHMARK ARTIFACT ONLY (V3.1 & V4). Real banking accuracy requires licensed datasets placed in data/.",
        "hardware": hardware,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_schema_digest": feature_schema_digest(),
        "seeds": args.seeds,
        "persisted_champion": {
            "champion_name": champ_res["champion_name"],
            "promoted": champ_res["promoted"],
            "artifact": champ_res["artifact"],
            "test_metrics": champ_res["candidates"][champ_res["champion_name"]]["test"],
        },
        "v3_1_summary": _aggregate(v31_runs),
        "v4_summary": _aggregate(v4_runs),
        "v3_1_runs": v31_runs,
        "v4_runs": v4_runs,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote benchmark report to {out_path}")

    print("\n=== V3.1 Summary (Mean +/- Std across 3 seeds) ===")
    for m, stats in report["v3_1_summary"].items():
        print(f"  {m:38s} ROC={stats['roc_auc_mean']:.4f}+/-{stats['roc_auc_std']:.4f} | PR={stats['pr_auc_mean']:.4f}+/-{stats['pr_auc_std']:.4f} | F1={stats['f1_mean']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
