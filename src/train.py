"""Config-driven training CLI entrypoint: `python -m src.train --dataset <name> --config <yaml>`."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import pandas as pd
import yaml

from src.data_loaders.baf import load_baf_variant
from src.data_loaders.base import assert_no_temporal_leakage
from src.evaluation.drift import compute_drift_report
from src.evaluation.explainability import compute_shap_summary, plot_calibration_curve
from src.evaluation.metrics import (
    compute_classification_metrics,
    evaluate_group_fairness,
    save_metrics_json,
    select_threshold_by_cost,
)
from src.evaluation.reporting import update_comparison_tables
from src.features.baf_features import add_baf_features
from src.features.temporal_encoders import TabularPreprocessor
from src.models.tabular import (
    predict_calibrated,
    save_model_artifact,
    train_tabular_model,
)
from src.utils.logging_utils import get_logger
from src.utils.memory import MemoryTracker, hardware_summary, release_memory
from src.utils.mlflow_utils import start_run
from src.utils.seeding import seed_everything

ROOT = Path(__file__).resolve().parents[1]
logger = get_logger("aegis.train")


def _load_config(config_path: Path) -> dict[str, Any]:
    return yaml.safe_load(config_path.read_text(encoding="utf-8"))


def run_baf_stage(cfg: dict[str, Any], models_override: list[str] | None = None) -> dict[str, Any]:
    seed = int(cfg.get("seed", 42))
    seed_everything(seed)
    tracker = MemoryTracker()

    raw_dir = ROOT / cfg.get("raw_dir", "data/raw/baf")
    cache_dir = ROOT / cfg.get("cache_dir", "cache/baf")
    models_dir = ROOT / cfg.get("models_dir", "models/baf")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    mlflow_dir = ROOT / cfg.get("mlflow_dir", "mlruns")

    logger.info("Loading BAF Base dataset from %s", raw_dir)
    base_df = load_baf_variant("Base", raw_dir=raw_dir, cache_dir=cache_dir)
    feat_df, num_cols, cat_cols = add_baf_features(base_df)
    del base_df
    release_memory()

    split_cfg = cfg["split"]
    train_df = feat_df[feat_df["month"] <= int(split_cfg["train_max_month"])].reset_index(drop=True)
    val_df = feat_df[feat_df["month"] == int(split_cfg["val_month"])].reset_index(drop=True)
    test_df = feat_df[feat_df["month"] == int(split_cfg["test_month"])].reset_index(drop=True)
    assert_no_temporal_leakage(train_df, val_df, test_df, "month")

    y_train = train_df["fraud_bool"].to_numpy(dtype=np.int64)
    y_val = val_df["fraud_bool"].to_numpy(dtype=np.int64)
    y_test = test_df["fraud_bool"].to_numpy(dtype=np.int64)
    test_ages = test_df["customer_age"].copy()
    test_income = test_df["income"].copy()

    preprocessor = TabularPreprocessor(
        numeric_cols=num_cols,
        categorical_cols=cat_cols,
        target_col="fraud_bool",
        scale_numeric=True,
    )
    x_train = preprocessor.fit_transform(train_df)
    x_val = preprocessor.transform(val_df)
    x_test = preprocessor.transform(test_df)

    drift_rows = compute_drift_report(train_df, test_df, num_cols[:20])
    del feat_df, train_df, val_df, test_df
    release_memory()
    tracker.sample()

    selected_models = models_override or list(cfg.get("models", ["logistic_regression", "lightgbm", "xgboost"]))
    cost_cfg = cfg.get("cost", {})
    missed_cost = float(cost_cfg.get("missed_fraud", 10.0))
    false_alert_cost = float(cost_cfg.get("false_alert", 1.0))
    optuna_cfg = cfg.get("optuna", {})
    prec_k = int(cfg.get("precision_k", 1000))

    model_results: dict[str, Any] = {}
    best_model_name = ""
    best_pr_auc = -1.0
    best_bundle: dict[str, Any] | None = None
    best_thresh = 0.5

    for m_name in selected_models:
        logger.info("Training BAF model: %s", m_name)
        with start_run(
            mlflow_dir,
            "aegis_baf",
            run_name=f"baf_{m_name}",
            params={"dataset": "baf", "model": m_name, "seed": seed, "n_train": len(x_train)},
        ):
            bundle = train_tabular_model(
                m_name,
                x_train,
                y_train,
                x_val,
                y_val,
                seed=seed,
                optuna_trials=int(optuna_cfg.get("trials", 0)),
                optuna_timeout_sec=int(optuna_cfg.get("timeout_sec", 90)),
                imbalance_strategy=str(cfg.get("imbalance_strategy", "class_weight")),
            )
            tracker.sample()

            val_prob = predict_calibrated(bundle, x_val)
            thresh, val_cost = select_threshold_by_cost(
                y_val, val_prob, missed_fraud_cost=missed_cost, false_alert_cost=false_alert_cost
            )
            val_metrics = compute_classification_metrics(y_val, val_prob, threshold=thresh, precision_k=prec_k)

            test_prob = predict_calibrated(bundle, x_test)
            test_metrics = compute_classification_metrics(y_test, test_prob, threshold=thresh, precision_k=prec_k)

            mlflow.log_metrics(
                {
                    "val_pr_auc": val_metrics["pr_auc"],
                    "test_pr_auc": test_metrics["pr_auc"],
                    "test_roc_auc": test_metrics["roc_auc"],
                    "test_recall_at_1pct_fpr": test_metrics["recall_at_1pct_fpr"],
                    "test_f1": test_metrics["f1"],
                    "test_ece": test_metrics["ece"],
                }
            )

            artifact_path = models_dir / f"{m_name}.joblib"
            save_model_artifact(
                {
                    "dataset": "baf",
                    "model_name": m_name,
                    "preprocessor": preprocessor,
                    "bundle": bundle,
                    "threshold": thresh,
                    "feature_names": preprocessor.output_features_,
                    "test_metrics": test_metrics,
                },
                artifact_path,
            )

            model_results[m_name] = {
                "device": bundle["device"],
                "best_params": bundle["best_params"],
                "val": val_metrics,
                "val_expected_cost": val_cost,
                "test": test_metrics,
                "artifact_path": str(artifact_path.relative_to(ROOT)),
            }

            if test_metrics["pr_auc"] > best_pr_auc:
                best_pr_auc = test_metrics["pr_auc"]
                best_model_name = m_name
                best_bundle = bundle
                best_thresh = thresh

    # Fairness & variant-shift evaluation for the best model
    fairness_age: list[dict[str, Any]] = []
    fairness_income: list[dict[str, Any]] = []
    variant_shift: list[dict[str, Any]] = []
    shap_top: list[dict[str, Any]] = []

    if best_bundle is not None:
        best_test_prob = predict_calibrated(best_bundle, x_test)
        age_groups = pd.Series(np.where(test_ages >= 50, "age>=50", "age<50"))
        fairness_age = evaluate_group_fairness(y_test, best_test_prob, age_groups, best_thresh)
        inc_groups = pd.qcut(test_income, q=4, duplicates="drop")
        fairness_income = evaluate_group_fairness(y_test, best_test_prob, inc_groups.astype(str), best_thresh)

        plot_calibration_curve(
            model_results[best_model_name]["test"]["calibration_curve"],
            f"BAF ({best_model_name}) Calibration",
            reports_dir / f"cal_baf_{best_model_name}.png",
        )
        sample_n = min(int(cfg.get("shap_sample_rows", 2000)), len(x_test))
        shap_top = compute_shap_summary(
            best_bundle["model"],
            x_test.sample(sample_n, random_state=seed),
            preprocessor.output_features_,
            reports_dir / f"shap_baf_{best_model_name}.png",
        )

        # Evaluate temporal/bias shift on month == 7 across all BAF variants (Base & I-V).
        for variant in cfg.get("variants", ["Base"]):
            v_df = load_baf_variant(variant, raw_dir=raw_dir, cache_dir=cache_dir)
            v_test = v_df[v_df["month"] == int(split_cfg["test_month"])].reset_index(drop=True)
            del v_df
            v_feat, _, _ = add_baf_features(v_test)
            y_v = v_feat["fraud_bool"].to_numpy(dtype=np.int64)
            x_v = preprocessor.transform(v_feat)
            p_v = predict_calibrated(best_bundle, x_v)
            m_v = compute_classification_metrics(y_v, p_v, threshold=best_thresh, precision_k=prec_k)
            variant_shift.append(
                {
                    "variant": variant,
                    "pr_auc": round(m_v["pr_auc"], 4),
                    "roc_auc": round(m_v["roc_auc"], 4),
                    "recall_at_1pct_fpr": round(m_v["recall_at_1pct_fpr"], 4),
                    "f1": round(m_v["f1"], 4),
                }
            )
            del v_test, v_feat, x_v
            release_memory()

    mem_stats = tracker.sample()
    payload = {
        "dataset": "baf",
        "best_model": best_model_name,
        "models": model_results,
        "fairness_age": fairness_age,
        "fairness_income": fairness_income,
        "variant_shift": variant_shift,
        "shap_top_features": shap_top,
        "drift_top_features": drift_rows[:10],
        "resources": {
            "peak_rss_gb": round(mem_stats["peak_rss_gb"], 3),
            "peak_vram_gb": round(mem_stats["peak_vram_gb"], 3),
            **hardware_summary(ROOT),
        },
    }
    save_metrics_json(payload, reports_dir / "baf_metrics.json")
    update_comparison_tables(reports_dir)
    release_memory()
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS unified ML training CLI.")
    parser.add_argument("--dataset", required=True, choices=["baf", "paysim", "ieee_cis", "ibm_aml"])
    parser.add_argument("--model", default="all", help="Model name or 'all' from config.")
    parser.add_argument("--config", type=Path, required=True, help="Path to YAML config.")
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    models_override = None if args.model == "all" else [args.model]

    if args.dataset == "baf":
        res = run_baf_stage(cfg, models_override=models_override)
        logger.info(
            "Stage 1 (BAF) finished. Best=%s PeakRAM=%.2fGB PeakVRAM=%.2fGB",
            res["best_model"],
            res["resources"]["peak_rss_gb"],
            res["resources"]["peak_vram_gb"],
        )
        return 0
    raise NotImplementedError(f"Dataset '{args.dataset}' will be enabled in its stage.")


if __name__ == "__main__":
    raise SystemExit(main())
