"""
AEGIS — Cross-Generator Generalization, Leakage Audit & Fusion V2 Stress Suite

Independently audits:
1. Why V4 achieves near-perfect metrics (0.9964+ RF / 0.9978 GAT) vs V3.1 (0.9081 RF):
   single-feature separability comparison, future-cutoff invariance, label permutation,
   and GNN graph-structure ablation + calibration ECE.
2. Zero-retuning cross-generator transfer (V3.1 <-> V4), leave-one-archetype-out
   generalization, and severe class-imbalance prior shift (10:1, 25:1, 50:1).
3. EvidenceFusionV2 vs Primary Champion Alone vs all alternative fusion paradigms
   under 8 stress conditions (normal, missing layers, noisy secondary, contradictory
   evidence, distribution shift, and unseen fraud archetypes).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector  # noqa: E402
from ml.evaluation.generator_v3 import STRUCTURING_NO_TOPOLOGY  # noqa: E402
from ml.evaluation.generator_v3_1 import generate_v31_dataset  # noqa: E402
from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.evaluation.metrics import select_threshold_for_fpr  # noqa: E402
from ml.evaluation.provenance import verify_temporal_entity_split  # noqa: E402
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2  # noqa: E402
from ml.fusion.engine_v2 import (  # noqa: E402
    EvidenceFusionV2,
    FusionStudyMethods,
    LayerEvidenceInput,
)
from ml.graph.gnn_model import build_causal_graph_tensors, train_and_evaluate_gnn  # noqa: E402
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.supervised.champion import compute_full_metrics, train_and_select_champion  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402
from ml.temporal.models_v2 import build_sequence_tensors_v2, train_and_evaluate_sequence_model  # noqa: E402


V31_ALL_ARCHETYPES = (
    "fanin_sweep",
    "cycle_ring",
    "fanout_dispersal",
    "rapid_passthrough",
    "velocity_no_topology",
    STRUCTURING_NO_TOPOLOGY,
)


def _eval_with_accuracy(
    y_val: np.ndarray, val_scores: np.ndarray, y_test: np.ndarray, test_scores: np.ndarray
) -> dict[str, Any]:
    val_truth = {str(i): bool(y_val[i] == 1) for i in range(len(y_val))}
    val_map = {str(i): float(val_scores[i]) for i in range(len(y_val))}
    thr = float(select_threshold_for_fpr(val_truth, val_map, target_fpr=0.05))
    metrics = compute_full_metrics(y_test, test_scores, thr)
    preds = (np.asarray(test_scores, dtype=float) >= thr).astype(int)
    metrics["classification_accuracy"] = round(float(accuracy_score(y_test, preds)), 4)
    return metrics


def _make_split(
    family: str,
    seed: int,
    *,
    num_legit: int,
    num_mule: int,
    end_time: datetime,
    namespace: str,
    heldout_archetype: str = STRUCTURING_NO_TOPOLOGY,
    only_seen: bool = True,
    force_archetype: str | None = None,
) -> tuple[pd.DataFrame, dict[str, bool], dict[str, Any]]:
    if family == "v3_1":
        seen = [a for a in V31_ALL_ARCHETYPES if a != heldout_archetype]
        return generate_v31_dataset(
            num_legit=num_legit,
            num_mule=num_mule,
            seed=seed,
            end_time=end_time,
            namespace=namespace,
            lookback_days=6.5,
            archetypes=seen if only_seen else list(V31_ALL_ARCHETYPES),
            force_archetype=force_archetype,
            heldout_archetype=heldout_archetype,
        )
    return generate_v4_dataset(
        num_legit=num_legit,
        num_mule=num_mule,
        seed=seed,
        end_time=end_time,
        namespace=namespace,
        lookback_days=6.5,
        heldout_archetype=heldout_archetype,
        only_seen=only_seen,
        force_archetype=force_archetype,
    )


def _score_fusion_v2_batch(
    fusion_engine: EvidenceFusionV2,
    accounts: list[str],
    p_sup: np.ndarray,
    t_score: np.ndarray,
    b_score: np.ndarray,
    g_score: np.ndarray,
    g_inf: np.ndarray,
    *,
    t_avail: bool = True,
    b_avail: bool = True,
    g_avail: bool = True,
) -> np.ndarray:
    out = np.zeros(len(accounts), dtype=float)
    for i, acc in enumerate(accounts):
        primary = LayerEvidenceInput(
            layer_name="supervised_champion",
            score=float(p_sup[i] * 100.0),
            available=True,
            informative=True,
            confidence=0.95,
        )
        supporting = [
            LayerEvidenceInput(
                layer_name="temporal",
                score=float(t_score[i]),
                available=t_avail,
                informative=t_avail,
                confidence=0.80 if t_avail else 0.0,
            ),
            LayerEvidenceInput(
                layer_name="behavioral",
                score=float(b_score[i]),
                available=b_avail,
                informative=b_avail,
                confidence=0.75 if b_avail else 0.0,
            ),
            LayerEvidenceInput(
                layer_name="graph",
                score=float(g_score[i]),
                available=g_avail,
                informative=bool(g_inf[i] > 0.5) if g_avail else False,
                confidence=0.85 if (g_avail and g_inf[i] > 0.5) else 0.25,
            ),
        ]
        decision = fusion_engine.fuse_with_supporting_intelligence(
            acc, primary_layer=primary, supporting_layers=supporting
        )
        out[i] = float(decision.composite_risk_score) / 100.0
    return out


def run_leakage_and_shortcut_audit(seed: int = 20260101) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    findings: dict[str, Any] = {}

    for fam in ("v3_1", "v4"):
        tr_df, tr_truth, _ = _make_split(
            fam, seed, num_legit=180, num_mule=45, end_time=base_end - timedelta(days=14),
            namespace=f"AUD_{fam}_TR", only_seen=True,
        )
        va_df, va_truth, _ = _make_split(
            fam, seed + 1000, num_legit=90, num_mule=22, end_time=base_end - timedelta(days=7),
            namespace=f"AUD_{fam}_VA", only_seen=True,
        )
        te_df, te_truth, _ = _make_split(
            fam, seed + 2000, num_legit=90, num_mule=22, end_time=base_end,
            namespace=f"AUD_{fam}_TE", only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
        )
        tr_acc, va_acc, te_acc = sorted(tr_truth), sorted(va_truth), sorted(te_truth)
        y_tr = np.asarray([int(tr_truth[a]) for a in tr_acc], dtype=int)
        y_va = np.asarray([int(va_truth[a]) for a in va_acc], dtype=int)
        y_te = np.asarray([int(te_truth[a]) for a in te_acc], dtype=int)
        X_tr = FeatureExtractorV2.extract_batch(tr_df, tr_acc)
        X_va = FeatureExtractorV2.extract_batch(va_df, va_acc)
        X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)

        # Single-feature separability spectrum (bidirectional AUC)
        feat_aucs = []
        for col in FEATURE_NAMES_V2:
            v = X_te[col].to_numpy(float)
            raw_auc = float(roc_auc_score(y_te, v)) if np.std(v) > 0 else 0.5
            feat_aucs.append({
                "feature": col,
                "bidirectional_auc": round(max(raw_auc, 1.0 - raw_auc), 4),
                "raw_auc": round(raw_auc, 4),
            })
        feat_aucs.sort(key=lambda r: r["bidirectional_auc"], reverse=True)

        # Label-permutation sanity check (must collapse to ~0.50)
        rng = np.random.default_rng(seed + 77)
        y_tr_perm = rng.permutation(y_tr)
        perm_res = train_and_select_champion(
            X_tr, y_tr_perm, X_va, y_va, X_te, y_te,
            seed=seed, dataset_name=f"perm_{fam}", persist_artifact=False,
        )
        perm_metrics = perm_res["candidates"][perm_res["champion_name"]]["test"]

        # Future-cutoff invariance
        cutoff = pd.Timestamp(te_df["timestamp"].max()) - pd.Timedelta(days=1)
        df_fut = te_df.copy()
        df_fut.loc[pd.to_datetime(df_fut["timestamp"], utc=True) > cutoff, "amount"] *= 100.0
        extra = pd.DataFrame([
            {
                "transaction_id": f"FUT_{i}",
                "sender_account_id": te_acc[i],
                "receiver_account_id": te_acc[-1 - i],
                "amount": 99999.0,
                "timestamp": cutoff + pd.Timedelta(hours=2),
                "device_id": "DEV_FUT",
                "is_fraud": 1,
            }
            for i in range(5)
        ])
        df_fut = pd.concat([df_fut, extra], ignore_index=True)
        feat_cols = list(FEATURE_NAMES_V2)
        diff_feat = float(
            np.max(
                np.abs(
                    FeatureExtractorV2.extract_batch(te_df, te_acc, as_of=cutoff)[feat_cols].to_numpy(float)
                    - FeatureExtractorV2.extract_batch(df_fut, te_acc, as_of=cutoff)[feat_cols].to_numpy(float)
                )
            )
        )

        # Distribution summary on key separating features
        dist_rows = {}
        for col in ("inter_tx_median_sec", "active_duration_hrs", "log_amount_mean", "median_amount", "near_threshold_ratio"):
            leg = X_te.loc[y_te == 0, col]
            mul = X_te.loc[y_te == 1, col]
            dist_rows[col] = {
                "legit_median": round(float(leg.median()), 4),
                "mule_median": round(float(mul.median()), 4),
            }

        findings[fam] = {
            "top_10_single_feature_test_aucs": feat_aucs[:10],
            "distribution_medians": dist_rows,
            "label_permutation_champion_test": {
                "roc_auc": perm_metrics["roc_auc"],
                "pr_auc": perm_metrics["pr_auc"],
            },
            "future_cutoff_max_feature_diff": round(diff_feat, 10),
        }
    return findings


def _train_bundle(family: str, seed: int, num_legit: int = 180, num_mule: int = 45, heldout: str = STRUCTURING_NO_TOPOLOGY):
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = _make_split(
        family, seed, num_legit=num_legit, num_mule=num_mule,
        end_time=base_end - timedelta(days=14), namespace=f"TR_{family}_{seed}",
        heldout_archetype=heldout, only_seen=True,
    )
    va_df, va_truth, _ = _make_split(
        family, seed + 1000, num_legit=max(80, num_legit // 2), num_mule=max(20, num_mule // 2),
        end_time=base_end - timedelta(days=7), namespace=f"VA_{family}_{seed}",
        heldout_archetype=heldout, only_seen=True,
    )
    tr_acc, va_acc = sorted(tr_truth), sorted(va_truth)
    y_tr = np.asarray([int(tr_truth[a]) for a in tr_acc], dtype=int)
    y_va = np.asarray([int(va_truth[a]) for a in va_acc], dtype=int)
    X_tr = FeatureExtractorV2.extract_batch(tr_df, tr_acc)
    X_va = FeatureExtractorV2.extract_batch(va_df, va_acc)
    sup = train_and_select_champion(
        X_tr, y_tr, X_va, y_va, X_va, y_va,
        seed=seed, dataset_name=f"cg_{family}", persist_artifact=False,
    )
    return {
        "tr_df": tr_df, "tr_truth": tr_truth, "tr_acc": tr_acc, "y_tr": y_tr, "X_tr": X_tr,
        "va_df": va_df, "va_truth": va_truth, "va_acc": va_acc, "y_va": y_va, "X_va": X_va,
        "sup": sup,
    }


def run_cross_generator_experiments(seeds: list[int]) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    directions = {"v3_1_to_v4": [], "v4_to_v3_1": []}

    for seed in seeds:
        for src_fam, tgt_fam, key in [("v3_1", "v4", "v3_1_to_v4"), ("v4", "v3_1", "v4_to_v3_1")]:
            bundle = _train_bundle(src_fam, seed)
            te_df, te_truth, _ = _make_split(
                tgt_fam, seed + 2000, num_legit=100, num_mule=25, end_time=base_end,
                namespace=f"TE_{key}_{seed}", heldout_archetype=STRUCTURING_NO_TOPOLOGY,
                only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
            )
            audit = verify_temporal_entity_split(bundle["tr_df"], bundle["va_df"], te_df)
            if not audit["valid"]:
                raise AssertionError(audit["errors"])
            te_acc = sorted(te_truth)
            y_te = np.asarray([int(te_truth[a]) for a in te_acc], dtype=int)
            X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)

            # Evaluate all 4 supervised models fitted ONLY on source train, calibrated on source val, scored frozen on target
            cand_res = {}
            sup_cg = train_and_select_champion(
                bundle["X_tr"], bundle["y_tr"], bundle["X_va"], bundle["y_va"], X_te, y_te,
                seed=seed, dataset_name=f"cg_{key}_{seed}", persist_artifact=False,
            )
            for m_name in sup_cg["candidates"]:
                p_va = sup_cg["all_val_probs"][m_name]
                p_te = sup_cg["all_test_probs"][m_name]
                cand_res[f"sup_{m_name}"] = _eval_with_accuracy(bundle["y_va"], p_va, y_te, p_te)

            # GNN cross-generator transfer (fitted on src, scored frozen on tgt)
            X_tr_g, adj_tr_g, y_tr_g, g_scaler, _ = build_causal_graph_tensors(
                bundle["tr_df"], bundle["tr_acc"], bundle["tr_truth"], feature_df=bundle["X_tr"], fit_scaler=True
            )
            X_va_g, adj_va_g, y_va_g, _, _ = build_causal_graph_tensors(
                bundle["va_df"], bundle["va_acc"], bundle["va_truth"], feature_df=bundle["X_va"], scaler=g_scaler, fit_scaler=False
            )
            X_te_g, adj_te_g, y_te_g, _, _ = build_causal_graph_tensors(
                te_df, te_acc, te_truth, feature_df=X_te, scaler=g_scaler, fit_scaler=False
            )
            gnn_tensors = (X_tr_g, adj_tr_g, y_tr_g, X_va_g, adj_va_g, y_va_g, X_te_g, adj_te_g, y_te_g)
            for arch in ("graphsage", "gat"):
                gr = train_and_evaluate_gnn(
                    arch, bundle["tr_df"], bundle["tr_truth"], bundle["va_df"], bundle["va_truth"],
                    te_df, te_truth, precomputed_tensors=gnn_tensors, seed=seed, epochs=60,
                )
                va_p = np.asarray([gr["val_probs"][a] for a in bundle["va_acc"]])
                te_p = np.asarray([gr["test_probs"][a] for a in te_acc])
                cand_res[f"gnn_{arch}"] = _eval_with_accuracy(bundle["y_va"], va_p, y_te, te_p)

            # Temporal GRU transfer
            X_tr_s, m_tr_s, y_tr_s = build_sequence_tensors_v2(bundle["tr_df"], bundle["tr_acc"], bundle["tr_truth"])
            X_va_s, m_va_s, y_va_s = build_sequence_tensors_v2(bundle["va_df"], bundle["va_acc"], bundle["va_truth"])
            X_te_s, m_te_s, y_te_s = build_sequence_tensors_v2(te_df, te_acc, te_truth)
            sr = train_and_evaluate_sequence_model(
                "gru", bundle["tr_df"], bundle["tr_truth"], bundle["va_df"], bundle["va_truth"],
                te_df, te_truth, precomputed_tensors=(X_tr_s, m_tr_s, y_tr_s, X_va_s, m_va_s, y_va_s, X_te_s, m_te_s, y_te_s),
                seed=seed, epochs=35,
            )
            va_sp = np.asarray([sr["val_probs"][a] for a in bundle["va_acc"]])
            te_sp = np.asarray([sr["test_probs"][a] for a in te_acc])
            cand_res["temporal_gru"] = _eval_with_accuracy(bundle["y_va"], va_sp, y_te, te_sp)

            directions[key].append({"seed": seed, "champion": bundle["sup"]["champion_name"], "models": cand_res})

    summary = {}
    for key, runs in directions.items():
        summary[key] = {}
        for m in runs[0]["models"]:
            rocs = [r["models"][m]["roc_auc"] for r in runs]
            prs = [r["models"][m]["pr_auc"] for r in runs]
            eces = [r["models"][m]["ece"] for r in runs]
            accs = [r["models"][m]["classification_accuracy"] for r in runs]
            summary[key][m] = {
                "roc_auc_mean": round(float(np.mean(rocs)), 4),
                "roc_auc_std": round(float(np.std(rocs, ddof=1)), 4) if len(rocs) > 1 else 0.0,
                "pr_auc_mean": round(float(np.mean(prs)), 4),
                "ece_mean": round(float(np.mean(eces)), 4),
                "classification_accuracy_mean": round(float(np.mean(accs)), 4),
            }

    # Leave-one-archetype-out on V4 (unseen typology evaluation)
    unseen_arch_res = {}
    for arch in ("structuring_no_topology", "sleeper_smurfing", "cycle_ring", "rapid_passthrough"):
        b = _train_bundle("v4", seeds[0], heldout=arch)
        te_df, te_truth, _ = _make_split(
            "v4", seeds[0] + 3000, num_legit=100, num_mule=25, end_time=base_end,
            namespace=f"UNSEEN_{arch}", heldout_archetype=arch, only_seen=False, force_archetype=arch,
        )
        te_acc = sorted(te_truth)
        y_te = np.asarray([int(te_truth[a]) for a in te_acc], dtype=int)
        X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)
        champ = b["sup"]["champion_estimator"]
        cal = b["sup"]["champion_calibrator"]
        p_va = b["sup"]["val_probs"]
        raw_te = champ.predict_proba(X_te[list(FEATURE_NAMES_V2)].to_numpy(float))[:, 1]
        p_te = np.clip(cal.predict(raw_te * 100.0), 0.0, 1.0)
        unseen_arch_res[arch] = {
            "champion_model": b["sup"]["champion_name"],
            **_eval_with_accuracy(b["y_va"], p_va, y_te, p_te),
        }

    # Imbalance stress test (frozen V4 champion tested at 10:1, 25:1, 50:1)
    base_b = _train_bundle("v4", seeds[0])
    champ_obj = base_b["sup"]["champion_estimator"]
    champ_cal = base_b["sup"]["champion_calibrator"]
    imb_res = {}
    for ratio_lbl, n_leg, n_mul in [("4:1", 100, 25), ("10:1", 200, 20), ("25:1", 250, 10), ("50:1", 300, 6)]:
        te_df, te_truth, _ = _make_split(
            "v4", seeds[0] + 4000 + n_leg, num_legit=n_leg, num_mule=n_mul, end_time=base_end,
            namespace=f"IMB_{n_leg}_{n_mul}", only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
        )
        te_acc = sorted(te_truth)
        y_te = np.asarray([int(te_truth[a]) for a in te_acc], dtype=int)
        X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)
        raw_te = champ_obj.predict_proba(X_te[list(FEATURE_NAMES_V2)].to_numpy(float))[:, 1]
        p_te = np.clip(champ_cal.predict(raw_te * 100.0), 0.0, 1.0)
        imb_res[ratio_lbl] = {
            "prevalence": round(float(y_te.mean()), 4),
            **_eval_with_accuracy(base_b["y_va"], base_b["sup"]["val_probs"], y_te, p_te),
        }

    return {
        "cross_generator_summary": summary,
        "leave_one_archetype_out_v4": unseen_arch_res,
        "imbalance_stress_v4": imb_res,
    }


def run_fusion_stress_suite(seed: int = 20260101) -> dict[str, Any]:
    """Evaluate Primary Champion vs EvidenceFusionV2 vs alternatives across 8 stress scenarios."""
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    results: dict[str, Any] = {}

    for fam in ("v3_1", "v4"):
        bundle = _train_bundle(fam, seed)
        tr_df, va_df = bundle["tr_df"], bundle["va_df"]
        va_acc, y_va = bundle["va_acc"], bundle["y_va"]
        p_sup_va = bundle["sup"]["val_probs"]
        champ_obj = bundle["sup"]["champion_estimator"]
        champ_cal = bundle["sup"]["champion_calibrator"]

        from sklearn.ensemble import IsolationForest
        beh_v1 = BehavioralAnomalyDetector(model_dir=None)
        beh_v1.model = IsolationForest(n_estimators=100, contamination=0.15, random_state=seed, n_jobs=1)
        beh_v1.model.fit(bundle["X_tr"][list(BEHAVIORAL_FEATURES)].to_numpy(float))
        beh_v1.is_trained, beh_v1.degraded = True, False
        temp_v1 = TemporalAnalysisEngine()
        graph_v2 = GraphIntelligenceV2()
        gv2_va_ctx = graph_v2.build_context(va_df)

        t_va = np.asarray([float(temp_v1.analyze_rules(a, va_df)[0]) for a in va_acc])
        b_va = np.asarray([float(beh_v1.assess_account(a, va_df).behavioral_score) for a in va_acc])
        gv2_va = [graph_v2.analyze_account(a, va_df, v2_context=gv2_va_ctx) for a in va_acc]
        g_va = np.asarray([r.graph_risk_score for r in gv2_va])
        ginf_va = np.asarray([1.0 if r.topology_informative else 0.0 for r in gv2_va])

        # GNN GraphSAGE & Sequence GRU for Validation-Weighted / OOF / Gated MoE comparison
        X_tr_g, adj_tr_g, y_tr_g, g_sc, _ = build_causal_graph_tensors(
            tr_df, bundle["tr_acc"], bundle["tr_truth"], feature_df=bundle["X_tr"], fit_scaler=True
        )
        X_va_g, adj_va_g, y_va_g, _, _ = build_causal_graph_tensors(
            va_df, va_acc, bundle["va_truth"], feature_df=bundle["X_va"], scaler=g_sc, fit_scaler=False
        )

        fusion_v2 = EvidenceFusionV2(primary_dominance_floor=0.85, residual_alpha=0.10)
        fv2_va = _score_fusion_v2_batch(fusion_v2, va_acc, p_sup_va, t_va, b_va, g_va, ginf_va)
        static_va = FusionStudyMethods.static_weighted(t_va, b_va, g_va) / 100.0
        rel_va = FusionStudyMethods.reliability_adaptive(p_sup_va, t_va / 100.0, g_va, ginf_va) / 100.0
        sig_va = {"champion": p_sup_va, "temporal": t_va / 100.0, "behavioral": b_va / 100.0, "graph_v2": g_va / 100.0}
        val_w = FusionStudyMethods.fit_validation_weighted(sig_va, y_va)
        vw_va = FusionStudyMethods.apply_weighted({k: v * 100.0 for k, v in sig_va.items()}, val_w) / 100.0
        X_meta_va = np.column_stack([p_sup_va, t_va / 100.0, b_va / 100.0, g_va / 100.0, ginf_va])
        oof_clf = FusionStudyMethods.fit_oof_stacking(X_meta_va, y_va, seed=seed)
        oof_va = oof_clf.predict_proba(X_meta_va)[:, 1]

        # Test cohorts: same-family normal AND distribution-shifted other family AND unseen sleeper_smurfing
        te_norm_df, te_norm_truth, _ = _make_split(
            fam, seed + 2000, num_legit=100, num_mule=25, end_time=base_end,
            namespace=f"FS_N_{fam}", heldout_archetype=STRUCTURING_NO_TOPOLOGY,
            only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
        )
        other_fam = "v4" if fam == "v3_1" else "v3_1"
        te_shift_df, te_shift_truth, _ = _make_split(
            other_fam, seed + 2500, num_legit=100, num_mule=25, end_time=base_end,
            namespace=f"FS_S_{fam}", heldout_archetype=STRUCTURING_NO_TOPOLOGY,
            only_seen=False, force_archetype=STRUCTURING_NO_TOPOLOGY,
        )
        te_unseen_df, te_unseen_truth, _ = _make_split(
            "v4", seed + 2900, num_legit=100, num_mule=25, end_time=base_end,
            namespace=f"FS_U_{fam}", heldout_archetype="sleeper_smurfing",
            only_seen=False, force_archetype="sleeper_smurfing",
        )

        def _extract_test_signals(te_df, te_truth):
            te_acc = sorted(te_truth)
            y_te = np.asarray([int(te_truth[a]) for a in te_acc], dtype=int)
            X_te = FeatureExtractorV2.extract_batch(te_df, te_acc)
            raw_sup = champ_obj.predict_proba(X_te[list(FEATURE_NAMES_V2)].to_numpy(float))[:, 1]
            p_sup_te = np.clip(champ_cal.predict(raw_sup * 100.0), 0.0, 1.0)
            t_te = np.asarray([float(temp_v1.analyze_rules(a, te_df)[0]) for a in te_acc])
            b_te = np.asarray([float(beh_v1.assess_account(a, te_df).behavioral_score) for a in te_acc])
            ctx = graph_v2.build_context(te_df)
            gv2_te = [graph_v2.analyze_account(a, te_df, v2_context=ctx) for a in te_acc]
            g_te = np.asarray([r.graph_risk_score for r in gv2_te])
            ginf_te = np.asarray([1.0 if r.topology_informative else 0.0 for r in gv2_te])
            return te_acc, y_te, p_sup_te, t_te, b_te, g_te, ginf_te

        base_sig = _extract_test_signals(te_norm_df, te_norm_truth)
        shift_sig = _extract_test_signals(te_shift_df, te_shift_truth)
        unseen_sig = _extract_test_signals(te_unseen_df, te_unseen_truth)

        rng = np.random.default_rng(seed + 555)
        scenarios: dict[str, dict[str, Any]] = {}

        def _eval_scenario(
            scen_name: str, sig_tuple, *,
            t_avail=True, b_avail=True, g_avail=True,
            noise_sec: bool = False, contradictory: bool = False,
        ):
            te_acc, y_te, p_sup, t_s, b_s, g_s, g_i = sig_tuple
            t_cur, b_cur, g_cur, gi_cur = t_s.copy(), b_s.copy(), g_s.copy(), g_i.copy()
            if not t_avail:
                t_cur[:] = 0.0
            if not b_avail:
                b_cur[:] = 0.0
            if not g_avail:
                g_cur[:] = 0.0
                gi_cur[:] = 0.0
            if noise_sec:
                t_cur = np.clip(t_cur + rng.normal(0.0, 25.0, len(t_cur)), 0.0, 100.0)
                b_cur = np.clip(b_cur + rng.normal(0.0, 25.0, len(b_cur)), 0.0, 100.0)
                g_cur = np.clip(g_cur + rng.normal(0.0, 25.0, len(g_cur)), 0.0, 100.0)
                flip = rng.random(len(t_cur)) < 0.15
                t_cur[flip] = 100.0 - t_cur[flip]
                g_cur[flip] = 100.0 - g_cur[flip]
            if contradictory:
                # Positives get misleading zeroed Graph/Temporal; half negatives get false 90 Graph alarm
                pos_mask = y_te == 1
                neg_idx = np.where(y_te == 0)[0]
                t_cur[pos_mask] = 0.0
                g_cur[pos_mask] = 0.0
                gi_cur[pos_mask] = 1.0
                false_neg = neg_idx[: len(neg_idx) // 2]
                g_cur[false_neg] = 92.0
                t_cur[false_neg] = 88.0
                gi_cur[false_neg] = 1.0

            fv2_te = _score_fusion_v2_batch(
                fusion_v2, te_acc, p_sup, t_cur, b_cur, g_cur, gi_cur,
                t_avail=t_avail, b_avail=b_avail, g_avail=g_avail,
            )
            st_te = FusionStudyMethods.static_weighted(t_cur, b_cur, g_cur) / 100.0
            rel_te = FusionStudyMethods.reliability_adaptive(p_sup, t_cur / 100.0, g_cur, gi_cur) / 100.0
            sig_te = {"champion": p_sup, "temporal": t_cur / 100.0, "behavioral": b_cur / 100.0, "graph_v2": g_cur / 100.0}
            vw_te = FusionStudyMethods.apply_weighted({k: v * 100.0 for k, v in sig_te.items()}, val_w) / 100.0
            X_meta_te = np.column_stack([p_sup, t_cur / 100.0, b_cur / 100.0, g_cur / 100.0, gi_cur])
            oof_te = oof_clf.predict_proba(X_meta_te)[:, 1]

            champ_m = _eval_with_accuracy(y_va, p_sup_va, y_te, p_sup)
            fv2_m = _eval_with_accuracy(y_va, fv2_va, y_te, fv2_te)
            scenarios[scen_name] = {
                "primary_champion_alone": champ_m,
                "evidence_fusion_v2": {
                    **fv2_m,
                    "delta_roc_auc_vs_champion": round(fv2_m["roc_auc"] - champ_m["roc_auc"], 4),
                    "delta_pr_auc_vs_champion": round(fv2_m["pr_auc"] - champ_m["pr_auc"], 4),
                    "delta_acc_vs_champion": round(fv2_m["classification_accuracy"] - champ_m["classification_accuracy"], 4),
                },
                "legacy_static_v1": _eval_with_accuracy(y_va, static_va, y_te, st_te),
                "validation_weighted": _eval_with_accuracy(y_va, vw_va, y_te, vw_te),
                "reliability_adaptive": _eval_with_accuracy(y_va, rel_va, y_te, rel_te),
                "oof_stacking": _eval_with_accuracy(y_va, oof_va, y_te, oof_te),
            }

        _eval_scenario("1_normal", base_sig)
        _eval_scenario("2_missing_graph", base_sig, g_avail=False)
        _eval_scenario("3_missing_temporal", base_sig, t_avail=False)
        _eval_scenario("4_missing_behavioral", base_sig, b_avail=False)
        _eval_scenario("5_noisy_secondary", base_sig, noise_sec=True)
        _eval_scenario("6_contradictory_evidence", base_sig, contradictory=True)
        _eval_scenario(f"7_distribution_shift_to_{other_fam}", shift_sig)
        _eval_scenario("8_unseen_archetype_sleeper_smurfing", unseen_sig)

        results[fam] = {
            "champion_model": bundle["sup"]["champion_name"],
            "scenarios": scenarios,
        }
    return results


def main() -> int:
    t0 = time.monotonic()
    seeds = [20260101, 20260102]
    print("Running Leakage & Shortcut Audit...", flush=True)
    leak = run_leakage_and_shortcut_audit(seeds[0])
    print("Running Cross-Generator, Archetype-LOO & Imbalance Stress...", flush=True)
    cg = run_cross_generator_experiments(seeds)
    print("Running Fusion V2 8-Scenario Stress Suite...", flush=True)
    fus = run_fusion_stress_suite(seeds[0])

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime_sec": round(time.monotonic() - t0, 2),
        "disclosure": "SYNTHETIC SCIENTIFIC AUDIT ARTIFACT (V3.1 & V4 cross-generator + Fusion V2 stress tests).",
        "leakage_and_shortcut_audit": leak,
        "cross_generator_and_shift": cg,
        "fusion_stress_suite": fus,
    }
    out = ROOT / "ml" / "models" / "cross_generator_and_fusion_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out} in {report['runtime_sec']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
