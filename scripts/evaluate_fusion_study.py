"""AEGIS - Scientific Fusion Comparison & Empirical Benchmark Study (Task 5).

Compares:
1. Static Weighted Fusion
2. Graph-Aware Conditional Fusion
3. Reliability-Aware Softmax Fusion
4. Disjunctive Max-Signal Fusion
5. Supervised Out-of-Fold Stacking
6. Supervised Baselines (Random Forest & XGBoost)
Across multiple deterministic seeds.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.evaluation.scientific_validation import run_single_seed_experiment  # noqa: E402
from ml.fusion.advanced import (  # noqa: E402
    SupervisedStackingFusion,
    cost_sensitive_threshold_optimization,
    disjunctive_max_signal_fusion,
    graph_aware_adaptive_fusion,
    reliability_aware_adaptive_fusion,
    static_weighted_fusion,
)


def evaluate_advanced_fusion_on_seed(seed: int = 20260101) -> dict[str, Any]:
    # Run base pipeline to get disjoint train, val, and test data + layer scores
    exp = run_single_seed_experiment(seed=seed)
    
    # We reconstruct the raw layer scores for val and test
    models = exp["models"]
    unseen_archetype = exp["unseen_test_archetype"]

    # Re-run single experiment with score extraction
    from ml.behavioral.detector import BehavioralAnomalyDetector
    from ml.evaluation.generator_v3_1 import generate_v31_dataset
    from ml.evaluation.scientific_validation import _extract_feature_matrix, _fit_in_memory_iforest, _score_aegis_layers
    from datetime import datetime, timedelta, timezone

    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = generate_v31_dataset(
        num_legit=120, num_mule=30, seed=seed,
        end_time=base_end - timedelta(days=14), namespace=f"TR{seed}", lookback_days=6.5,
        archetypes=[a for a in ("fanin_sweep", "cycle_ring", "fanout_dispersal", "rapid_passthrough", "velocity_no_topology") if a != unseen_archetype],
    )
    va_df, va_truth, _ = generate_v31_dataset(
        num_legit=60, num_mule=15, seed=seed + 1000,
        end_time=base_end - timedelta(days=7), namespace=f"VA{seed}", lookback_days=6.5,
        archetypes=[a for a in ("fanin_sweep", "cycle_ring", "fanout_dispersal", "rapid_passthrough", "velocity_no_topology") if a != unseen_archetype],
    )
    te_df, te_truth, _ = generate_v31_dataset(
        num_legit=60, num_mule=15, seed=seed + 2000,
        end_time=base_end, namespace=f"TE{seed}", lookback_days=6.5,
        force_archetype=unseen_archetype, heldout_archetype=unseen_archetype,
    )

    tr_acc = sorted(tr_truth)
    va_acc = sorted(va_truth)
    te_acc = sorted(te_truth)

    raw_extractor = BehavioralAnomalyDetector(model_dir=None)
    X_tr_df = _extract_feature_matrix(tr_df, tr_acc, raw_extractor)

    iforest_det = _fit_in_memory_iforest(X_tr_df, seed)

    val_layers = _score_aegis_layers(va_df, va_acc, iforest_det)
    test_layers = _score_aegis_layers(te_df, te_acc, iforest_det)

    # Arrays for evaluation
    y_val = np.asarray([1 if va_truth[a] else 0 for a in va_acc], dtype=int)
    y_test = np.asarray([1 if te_truth[a] else 0 for a in te_acc], dtype=int)

    val_t = np.asarray([val_layers["temporal_only"][a] for a in va_acc])
    val_b = np.asarray([val_layers["behavioral_only"][a] for a in va_acc])
    val_g = np.asarray([val_layers["graph_only"][a] for a in va_acc])

    test_t = np.asarray([test_layers["temporal_only"][a] for a in te_acc])
    test_b = np.asarray([test_layers["behavioral_only"][a] for a in te_acc])
    test_g = np.asarray([test_layers["graph_only"][a] for a in te_acc])

    # Method 1: Static Baseline
    test_static = np.asarray([static_weighted_fusion(t, b, g) for t, b, g in zip(test_t, test_b, test_g)])

    # Method 2: Graph-Aware Conditional Gating
    test_graph_aware = np.asarray([graph_aware_adaptive_fusion(t, b, g)[0] for t, b, g in zip(test_t, test_b, test_g)])

    # Method 3: Reliability-Aware Softmax Weighting
    test_reliability = np.asarray([reliability_aware_adaptive_fusion(t, b, g)[0] for t, b, g in zip(test_t, test_b, test_g)])

    # Method 4: Disjunctive Max Signal
    test_disjunctive = np.asarray([disjunctive_max_signal_fusion(t, b, g) for t, b, g in zip(test_t, test_b, test_g)])

    # Method 5: Supervised Out-of-Fold Stacking Meta-Classifier (trained on val, evaluated on test)
    stacker = SupervisedStackingFusion(random_state=seed)
    stacker.fit_cv(val_t, val_b, val_g, y_val, n_splits=4)
    test_stacking = stacker.predict_risk(test_t, test_b, test_g)

    # Cost-sensitive optimization on stacking
    cost_analysis = cost_sensitive_threshold_optimization(y_test, test_stacking)

    def _calc_metrics(scores: np.ndarray) -> dict[str, float]:
        roc = float(roc_auc_score(y_test, scores)) if len(np.unique(y_test)) > 1 else 0.0
        pr = float(average_precision_score(y_test, scores)) if len(np.unique(y_test)) > 1 else 0.0
        return {"roc_auc": round(roc, 4), "pr_auc": round(pr, 4)}

    methods_result = {
        "fusion_static_weighted": _calc_metrics(test_static),
        "fusion_graph_aware_adaptive": _calc_metrics(test_graph_aware),
        "fusion_reliability_adaptive": _calc_metrics(test_reliability),
        "fusion_disjunctive_max_signal": _calc_metrics(test_disjunctive),
        "fusion_supervised_stacking": _calc_metrics(test_stacking),
        "baseline_random_forest": {
            "roc_auc": models["baseline_random_forest"]["roc_auc"],
            "pr_auc": models["baseline_random_forest"]["pr_auc"],
        },
        "baseline_xgboost": {
            "roc_auc": models["baseline_xgboost"]["roc_auc"],
            "pr_auc": models["baseline_xgboost"]["pr_auc"],
        },
        "behavioral_only": {
            "roc_auc": models["behavioral_only"]["roc_auc"],
            "pr_auc": models["behavioral_only"]["pr_auc"],
        },
    }

    return {
        "seed": seed,
        "results": methods_result,
        "cost_optimization": cost_analysis,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS Evidence Fusion Research Study")
    parser.add_argument("--seeds", nargs="+", type=int, default=[20260101, 20260102, 20260103])
    parser.add_argument(
        "--output",
        default=str(ROOT / "ml" / "models" / "fusion_study_report.json"),
    )
    args = parser.parse_args()

    all_seed_results = []
    print(f"Running Fusion Study across seeds: {args.seeds}")
    for s in args.seeds:
        res = evaluate_advanced_fusion_on_seed(s)
        all_seed_results.append(res)
        print(f"Seed {s}:")
        for m, met in res["results"].items():
            print(f"  {m:32s} ROC-AUC: {met['roc_auc']:.4f}  PR-AUC: {met['pr_auc']:.4f}")

    # Aggregate
    agg = {}
    methods = list(all_seed_results[0]["results"].keys())
    for m in methods:
        rocs = [r["results"][m]["roc_auc"] for r in all_seed_results]
        prs = [r["results"][m]["pr_auc"] for r in all_seed_results]
        agg[m] = {
            "roc_auc_mean": round(float(np.mean(rocs)), 4),
            "roc_auc_std": round(float(np.std(rocs)), 4),
            "pr_auc_mean": round(float(np.mean(prs)), 4),
            "pr_auc_std": round(float(np.std(prs)), 4),
        }

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seeds": args.seeds,
        "summary": agg,
        "individual_runs": all_seed_results,
    }
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote full fusion benchmark study report to {args.output}")
    print("\nSummary Across Seeds (Mean +/- Std):")
    for m, stat in agg.items():
        print(f"  {m:32s} ROC-AUC: {stat['roc_auc_mean']:.4f} +/- {stat['roc_auc_std']:.4f}  PR-AUC: {stat['pr_auc_mean']:.4f} +/- {stat['pr_auc_std']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
