"""Empirical Phase 6 (Cross-Generator Robustness & OOD Abstention) & Phase 7 (GNN Calibration) Study.

Evaluates strictly with zero test leakage:
1. GNN raw vs validation-calibrated (Platt / Isotonic / Temperature) ECE & Brier for GCN, GAT, GraphSAGE.
2. V4 -> V3.1 zero-shot transfer: Baseline 52 features vs Scale-Robust Feature Subset (dropping V4 timing/amount scale shortcuts).
3. Unsupervised Training-Envelope OOD Detection & Uncertainty Abstention (NEEDS_HUMAN_REVIEW).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.preprocessing import RobustScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.evaluation.calibration import expected_calibration_error, fit_calibrator  # noqa: E402
from ml.evaluation.generator_v3_1 import STRUCTURING_NO_TOPOLOGY  # noqa: E402
from ml.evaluation.metrics import select_threshold_for_fpr  # noqa: E402
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2  # noqa: E402
from ml.graph.gnn_model import build_causal_graph_tensors, train_and_evaluate_gnn  # noqa: E402
from run_cross_generator_validation import _make_split as _cg_make_split  # noqa: E402

SCALE_SHORTCUT_FEATURES = {
    "inter_tx_median_sec",
    "inter_tx_min_sec",
    "active_duration_hrs",
    "avg_amount",
    "median_amount",
    "max_amount",
    "total_sent",
    "total_recv",
    "net_flow",
    "log_amount_mean",
    "rolling_max_1h_sum",
    "rolling_max_24h_sum",
    "weighted_in_degree",
    "weighted_out_degree",
}
ROBUST_FEATURES = [f for f in FEATURE_NAMES_V2 if f not in SCALE_SHORTCUT_FEATURES]


def _make_split(family: str, seed: int, *, num_legit: int, num_mule: int, end_time: datetime, ns: str, only_seen: bool):
    return _cg_make_split(
        family, seed, num_legit=num_legit, num_mule=num_mule, end_time=end_time,
        namespace=ns, heldout_archetype=STRUCTURING_NO_TOPOLOGY, only_seen=only_seen,
    )


def _eval_probs(y_va: np.ndarray, p_va: np.ndarray, y_te: np.ndarray, p_te: np.ndarray) -> dict[str, Any]:
    val_truth_map = {str(i): bool(y_va[i]) for i in range(len(y_va))}
    va_score_map = {str(i): float(p_va[i]) for i in range(len(y_va))}
    thr = float(select_threshold_for_fpr(val_truth_map, va_score_map, target_fpr=0.05))
    pred = (p_te >= thr).astype(int)
    return {
        "roc_auc": round(float(roc_auc_score(y_te, p_te)), 4) if len(np.unique(y_te)) > 1 else 0.0,
        "pr_auc": round(float(average_precision_score(y_te, p_te)), 4) if len(np.unique(y_te)) > 1 else 0.0,
        "ece": round(float(expected_calibration_error(y_te, p_te)), 4),
        "brier": round(float(np.mean((p_te - y_te) ** 2)), 4),
        "precision": round(float(precision_score(y_te, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_te, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_te, pred, zero_division=0)), 4),
        "accuracy": round(float(np.mean(pred == y_te)), 4),
        "threshold": round(thr, 4),
    }


def _evaluate_gnn_calibration(seeds: list[int]) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    report: dict[str, Any] = {}
    for fam in ("v3_1", "v4"):
        fam_runs: dict[str, list[dict[str, Any]]] = {"gcn": [], "graphsage": [], "gat": []}
        for seed in seeds:
            tr_df, tr_t, _ = _make_split(fam, seed, num_legit=180, num_mule=45, end_time=base_end - timedelta(days=14), ns=f"GN_TR_{fam}_{seed}", only_seen=True)
            va_df, va_t, _ = _make_split(fam, seed + 1000, num_legit=90, num_mule=22, end_time=base_end - timedelta(days=7), ns=f"GN_VA_{fam}_{seed}", only_seen=True)
            te_df, te_t, _ = _make_split(fam, seed + 2000, num_legit=90, num_mule=22, end_time=base_end, ns=f"GN_TE_{fam}_{seed}", only_seen=False)
            tr_a, va_a, te_a = sorted(tr_t), sorted(va_t), sorted(te_t)
            X_tr_g, adj_tr, y_tr_g, sc, _ = build_causal_graph_tensors(tr_df, tr_a, tr_t, fit_scaler=True)
            X_va_g, adj_va, y_va_g, _, _ = build_causal_graph_tensors(va_df, va_a, va_t, scaler=sc, fit_scaler=False)
            X_te_g, adj_te, y_te_g, _, _ = build_causal_graph_tensors(te_df, te_a, te_t, scaler=sc, fit_scaler=False)
            tensors = (X_tr_g, adj_tr, y_tr_g, X_va_g, adj_va, y_va_g, X_te_g, adj_te, y_te_g)
            for arch in ("gcn", "graphsage", "gat"):
                res = train_and_evaluate_gnn(arch, tr_df, tr_t, va_df, va_t, te_df, te_t, precomputed_tensors=tensors, seed=seed, epochs=60)
                cal = res["calibration"]
                fam_runs[arch].append({
                    "roc_auc": res["test_roc_auc"],
                    "pr_auc": res["test_pr_auc"],
                    **cal,
                })
        report[fam] = {
            arch: {
                "method_modes": [r["method"] for r in runs],
                "roc_auc_mean": round(float(np.mean([r["roc_auc"] for r in runs])), 4),
                "pr_auc_mean": round(float(np.mean([r["pr_auc"] for r in runs])), 4),
                "raw_test_ece_mean": round(float(np.mean([r["raw_test_ece"] for r in runs])), 4),
                "calibrated_test_ece_mean": round(float(np.mean([r["calibrated_test_ece"] for r in runs])), 4),
                "temp_test_ece_mean": round(float(np.mean([r["temp_test_ece"] for r in runs])), 4),
                "platt_test_ece_mean": round(float(np.mean([r["platt_test_ece"] for r in runs])), 4),
                "raw_test_brier_mean": round(float(np.mean([r["raw_test_brier"] for r in runs])), 4),
                "calibrated_test_brier_mean": round(float(np.mean([r["calibrated_test_brier"] for r in runs])), 4),
            }
            for arch, runs in fam_runs.items()
        }
    return report


def _evaluate_cross_gen_robustness_and_ood(seeds: list[int]) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    baseline_runs = []
    robust_runs = []
    ood_runs = []

    for seed in seeds:
        tr_df, tr_t, _ = _make_split("v4", seed, num_legit=180, num_mule=45, end_time=base_end - timedelta(days=14), ns=f"CG_TR_{seed}", only_seen=True)
        va_df, va_t, _ = _make_split("v4", seed + 1000, num_legit=90, num_mule=22, end_time=base_end - timedelta(days=7), ns=f"CG_VA_{seed}", only_seen=True)
        te_df, te_t, _ = _make_split("v3_1", seed + 2000, num_legit=100, num_mule=25, end_time=base_end, ns=f"CG_TE_{seed}", only_seen=False)

        tr_a, va_a, te_a = sorted(tr_t), sorted(va_t), sorted(te_t)
        X_tr_df = FeatureExtractorV2.extract_batch(tr_df, tr_a).set_index("account_id").reindex(tr_a).fillna(0.0)
        X_va_df = FeatureExtractorV2.extract_batch(va_df, va_a).set_index("account_id").reindex(va_a).fillna(0.0)
        X_te_df = FeatureExtractorV2.extract_batch(te_df, te_a).set_index("account_id").reindex(te_a).fillna(0.0)
        y_tr = np.asarray([int(tr_t[a]) for a in tr_a], dtype=int)
        y_va = np.asarray([int(va_t[a]) for a in va_a], dtype=int)
        y_te = np.asarray([int(te_t[a]) for a in te_a], dtype=int)

        # 1. Baseline: V4 all 52 features (RF d12)
        X_tr_52 = X_tr_df[list(FEATURE_NAMES_V2)].to_numpy(dtype=float)
        X_va_52 = X_va_df[list(FEATURE_NAMES_V2)].to_numpy(dtype=float)
        X_te_52 = X_te_df[list(FEATURE_NAMES_V2)].to_numpy(dtype=float)
        rf52 = RandomForestClassifier(n_estimators=200, max_depth=12, class_weight="balanced_subsample", random_state=seed, n_jobs=1)
        rf52.fit(X_tr_52, y_tr)
        cal52 = fit_calibrator(rf52.predict_proba(X_va_52)[:, 1], y_va, method="platt", seed=seed)
        p_va_52 = cal52.predict(rf52.predict_proba(X_va_52)[:, 1])
        p_te_52 = cal52.predict(rf52.predict_proba(X_te_52)[:, 1])
        baseline_runs.append(_eval_probs(y_va, p_va_52, y_te, p_te_52))

        # 2. Scale-Robust Subset (dropping V4 absolute magnitude/timing shortcuts) + Regularized Logistic & Shallow RF
        X_tr_rb = X_tr_df[ROBUST_FEATURES].to_numpy(dtype=float)
        X_va_rb = X_va_df[ROBUST_FEATURES].to_numpy(dtype=float)
        X_te_rb = X_te_df[ROBUST_FEATURES].to_numpy(dtype=float)
        sc = RobustScaler()
        X_tr_s = np.clip(sc.fit_transform(X_tr_rb), -8.0, 8.0)
        X_va_s = np.clip(sc.transform(X_va_rb), -8.0, 8.0)
        X_te_s = np.clip(sc.transform(X_te_rb), -8.0, 8.0)

        lr_rb = LogisticRegression(C=0.1, class_weight="balanced", max_iter=1000, random_state=seed)
        lr_rb.fit(X_tr_s, y_tr)
        cal_lr = fit_calibrator(lr_rb.predict_proba(X_va_s)[:, 1], y_va, method="platt", seed=seed)
        p_va_lr = cal_lr.predict(lr_rb.predict_proba(X_va_s)[:, 1])
        p_te_lr = cal_lr.predict(lr_rb.predict_proba(X_te_s)[:, 1])

        rf_rb = RandomForestClassifier(n_estimators=200, max_depth=5, min_samples_leaf=5, class_weight="balanced_subsample", random_state=seed, n_jobs=1)
        rf_rb.fit(X_tr_rb, y_tr)
        cal_rfrb = fit_calibrator(rf_rb.predict_proba(X_va_rb)[:, 1], y_va, method="platt", seed=seed)
        p_va_rf = cal_rfrb.predict(rf_rb.predict_proba(X_va_rb)[:, 1])
        p_te_rf = cal_rfrb.predict(rf_rb.predict_proba(X_te_rb)[:, 1])

        robust_runs.append({
            "lr_scale_robust": _eval_probs(y_va, p_va_lr, y_te, p_te_lr),
            "rf_d5_scale_robust": _eval_probs(y_va, p_va_rf, y_te, p_te_rf),
        })

        # 3. Unsupervised OOD Detection on V4 Train feature envelope + Uncertainty Abstention
        mean_tr = np.mean(X_tr_52, axis=0)
        std_tr = np.maximum(np.std(X_tr_52, axis=0), 1e-3)
        z_va = np.mean(np.abs((X_va_52 - mean_tr) / std_tr) > 2.5, axis=1)
        ood_cutoff = float(max(0.15, np.quantile(z_va, 0.95)))  # fitted strictly on V4 val

        z_te = np.mean(np.abs((X_te_52 - mean_tr) / std_tr) > 2.5, axis=1)
        thr_52 = baseline_runs[-1]["threshold"]
        margin_uncertain = np.abs(p_te_52 - thr_52) <= 0.12
        abstain_mask = (z_te > ood_cutoff) | margin_uncertain
        kept_mask = ~abstain_mask
        pred_52 = (p_te_52 >= thr_52).astype(int)

        ood_runs.append({
            "ood_cutoff_from_val": round(ood_cutoff, 4),
            "in_domain_val_ood_rate": round(float(np.mean(z_va > ood_cutoff)), 4),
            "cross_domain_ood_rate": round(float(np.mean(z_te > ood_cutoff)), 4),
            "total_abstention_rate": round(float(np.mean(abstain_mask)), 4),
            "overall_error_rate": round(float(np.mean(pred_52 != y_te)), 4),
            "accepted_error_rate": round(float(np.mean(pred_52[kept_mask] != y_te[kept_mask])), 4) if np.any(kept_mask) else None,
            "accepted_count": int(np.sum(kept_mask)),
            "abstained_count": int(np.sum(abstain_mask)),
        })

    return {
        "n_robust_features": len(ROBUST_FEATURES),
        "excluded_scale_shortcut_features": sorted(SCALE_SHORTCUT_FEATURES),
        "baseline_52_v4_to_v31_mean": {
            k: round(float(np.mean([r[k] for r in baseline_runs])), 4)
            for k in ("roc_auc", "pr_auc", "ece", "brier", "f1", "accuracy")
        },
        "robust_lr_v4_to_v31_mean": {
            k: round(float(np.mean([r["lr_scale_robust"][k] for r in robust_runs])), 4)
            for k in ("roc_auc", "pr_auc", "ece", "brier", "f1", "accuracy")
        },
        "robust_rf_d5_v4_to_v31_mean": {
            k: round(float(np.mean([r["rf_d5_scale_robust"][k] for r in robust_runs])), 4)
            for k in ("roc_auc", "pr_auc", "ece", "brier", "f1", "accuracy")
        },
        "ood_abstention_summary": {
            "in_domain_val_ood_rate_mean": round(float(np.mean([r["in_domain_val_ood_rate"] for r in ood_runs])), 4),
            "cross_domain_ood_rate_mean": round(float(np.mean([r["cross_domain_ood_rate"] for r in ood_runs])), 4),
            "total_abstention_rate_mean": round(float(np.mean([r["total_abstention_rate"] for r in ood_runs])), 4),
            "overall_error_rate_mean": round(float(np.mean([r["overall_error_rate"] for r in ood_runs])), 4),
            "accepted_error_rate_mean": round(float(np.mean([r["accepted_error_rate"] for r in ood_runs if r["accepted_error_rate"] is not None])), 4),
        },
        "per_seed": {
            "baseline": baseline_runs,
            "robust": robust_runs,
            "ood": ood_runs,
        },
    }


def main() -> int:
    seeds = [20260101, 20260102, 20260103]
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seeds": seeds,
        "gnn_posthoc_calibration": _evaluate_gnn_calibration(seeds),
        "v4_to_v31_generalization_and_ood": _evaluate_cross_gen_robustness_and_ood(seeds),
    }
    target = ROOT / "ml" / "models" / "phase6_phase7_study_report.json"
    target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "gnn_posthoc_calibration": out["gnn_posthoc_calibration"],
        "v4_to_v31_generalization_and_ood": {
            k: v for k, v in out["v4_to_v31_generalization_and_ood"].items() if k != "per_seed"
        },
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
