"""Config-driven training CLI entrypoint: `python -m src.train --dataset <name> --config <yaml>`."""
from __future__ import annotations

import argparse
import subprocess
from uuid import uuid4
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import pandas as pd
import yaml

from src.data_loaders.baf import load_baf_variant
from src.data_loaders.base import assert_no_temporal_leakage, chronological_split
from src.data_loaders.ibm_aml import load_ibm_aml_small
from src.data_loaders.ieee_cis import load_ieee_cis
from src.data_loaders.paysim import load_paysim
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
from src.features.ibm_aml_features import (
    add_ibm_aml_tabular_features,
    build_ibm_aml_link_graph,
)
from src.features.ieee_cis_features import (
    add_ieee_cis_point_in_time_features,
    fit_apply_ieee_entity_graph,
)
from src.features.paysim_features import add_paysim_features
from src.features.temporal_encoders import TabularPreprocessor
from src.models.ensemble import fit_calibrated_stacker
from src.models.gnn import train_link_gnn_minibatch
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


def _stage_config(cfg: dict[str, Any], partial: bool) -> dict[str, Any]:
    cfg = dict(cfg)
    run_id = uuid4().hex
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5,
            check=True,
        )
        commit = result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    cfg["_run_provenance"] = {"run_id": run_id, "git_commit": commit, "partial_run": partial}
    if partial:
        for key, default in (("models_dir", "models"), ("reports_dir", "reports")):
            cfg[key] = str(Path(cfg.get(key, default)) / "partial" / run_id)
    return cfg


def _load_config(config_path: Path) -> dict[str, Any]:
    return yaml.safe_load(config_path.read_text(encoding="utf-8"))


def _train_tabular_suite(
    dataset: str,
    cfg: dict[str, Any],
    x_train: pd.DataFrame,
    y_train: np.ndarray,
    x_val: pd.DataFrame,
    y_val: np.ndarray,
    x_test: pd.DataFrame,
    y_test: np.ndarray,
    preprocessor: TabularPreprocessor,
    tracker: MemoryTracker,
    models_override: list[str] | None = None,
) -> dict[str, Any]:
    """Train all configured tabular models, log to MLflow, save bundles, and generate SHAP/calibration."""
    seed = int(cfg.get("seed", 42))
    models_dir = ROOT / cfg.get("models_dir", f"models/{dataset}")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    mlflow_dir = ROOT / cfg.get("mlflow_dir", "mlruns")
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
    best_val_prob = np.zeros(len(y_val), dtype=np.float64)
    best_test_prob = np.zeros(len(y_test), dtype=np.float64)

    for m_name in selected_models:
        logger.info("Training %s model: %s", dataset, m_name)
        with start_run(
            mlflow_dir,
            f"aegis_{dataset}",
            run_name=f"{dataset}_{m_name}",
            params={"dataset": dataset, "model": m_name, "seed": seed, "n_train": len(x_train)},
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
                y_val,
                val_prob,
                missed_fraud_cost=missed_cost,
                false_alert_cost=false_alert_cost,
                min_threshold=float(cfg.get("cost", {}).get("min_threshold", 0.05)),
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
                    "dataset": dataset,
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

            if val_metrics["pr_auc"] > best_pr_auc:
                best_pr_auc = val_metrics["pr_auc"]
                best_model_name = m_name
                best_bundle = bundle
                best_thresh = thresh
                best_val_prob = val_prob
                best_test_prob = test_prob

    shap_top: list[dict[str, Any]] = []
    if best_bundle is not None:
        plot_calibration_curve(
            model_results[best_model_name]["test"]["calibration_curve"],
            f"{dataset.upper()} ({best_model_name}) Calibration",
            reports_dir / f"cal_{dataset}_{best_model_name}.png",
        )
        sample_n = min(int(cfg.get("shap_sample_rows", 1500)), len(x_test))
        shap_top = compute_shap_summary(
            best_bundle["model"],
            x_test.sample(sample_n, random_state=seed),
            preprocessor.output_features_,
            reports_dir / f"shap_{dataset}_{best_model_name}.png",
        )

    return {
        "best_model": best_model_name,
        "best_bundle": best_bundle,
        "best_thresh": best_thresh,
        "best_val_prob": best_val_prob,
        "best_test_prob": best_test_prob,
        "models": model_results,
        "shap_top_features": shap_top,
    }


def run_baf_stage(cfg: dict[str, Any], models_override: list[str] | None = None) -> dict[str, Any]:
    cfg = _stage_config(cfg, models_override is not None)
    seed = int(cfg.get("seed", 42))
    seed_everything(seed)
    tracker = MemoryTracker()

    raw_dir = ROOT / cfg.get("raw_dir", "data/raw/baf")
    cache_dir = ROOT / cfg.get("cache_dir", "cache/baf")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    split_cfg = cfg["split"]

    base_df = load_baf_variant("Base", raw_dir=raw_dir, cache_dir=cache_dir)
    feat_df, num_cols, cat_cols = add_baf_features(base_df)
    del base_df
    release_memory()

    train_df = feat_df[feat_df["month"] <= int(split_cfg["train_max_month"])].reset_index(drop=True)
    val_df = feat_df[feat_df["month"] == int(split_cfg["val_month"])].reset_index(drop=True)
    test_df = feat_df[feat_df["month"] == int(split_cfg["test_month"])].reset_index(drop=True)
    assert_no_temporal_leakage(train_df, val_df, test_df, "month")

    y_train = train_df["fraud_bool"].to_numpy(dtype=np.int64)
    y_val = val_df["fraud_bool"].to_numpy(dtype=np.int64)
    y_test = test_df["fraud_bool"].to_numpy(dtype=np.int64)
    test_ages = test_df["customer_age"].copy()
    test_income = test_df["income"].copy()

    preprocessor = TabularPreprocessor(num_cols, cat_cols, "fraud_bool", scale_numeric=True)
    x_train = preprocessor.fit_transform(train_df)
    x_val = preprocessor.transform(val_df)
    x_test = preprocessor.transform(test_df)
    drift_rows = compute_drift_report(train_df, test_df, num_cols[:20])
    del feat_df, train_df, val_df, test_df
    release_memory()

    suite = _train_tabular_suite(
        "baf", cfg, x_train, y_train, x_val, y_val, x_test, y_test, preprocessor, tracker, models_override
    )

    age_groups = pd.Series(np.where(test_ages >= 50, "age>=50", "age<50"))
    fairness_age = evaluate_group_fairness(y_test, suite["best_test_prob"], age_groups, suite["best_thresh"])
    inc_groups = pd.qcut(test_income, q=4, duplicates="drop")
    fairness_income = evaluate_group_fairness(
        y_test, suite["best_test_prob"], inc_groups.astype(str), suite["best_thresh"]
    )

    prec_k = int(cfg.get("precision_k", 1000))
    variant_shift: list[dict[str, Any]] = []
    for variant in cfg.get("variants", ["Base"]):
        v_df = load_baf_variant(variant, raw_dir=raw_dir, cache_dir=cache_dir)
        v_test = v_df[v_df["month"] == int(split_cfg["test_month"])].reset_index(drop=True)
        del v_df
        v_feat, _, _ = add_baf_features(v_test)
        y_v = v_feat["fraud_bool"].to_numpy(dtype=np.int64)
        x_v = preprocessor.transform(v_feat)
        p_v = predict_calibrated(suite["best_bundle"], x_v)
        m_v = compute_classification_metrics(y_v, p_v, threshold=suite["best_thresh"], precision_k=prec_k)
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
        "best_model": suite["best_model"],
        "models": suite["models"],
        "fairness_age": fairness_age,
        "fairness_income": fairness_income,
        "variant_shift": variant_shift,
        "shap_top_features": suite["shap_top_features"],
        "drift_top_features": drift_rows[:10],
        "resources": {
            "peak_rss_gb": round(mem_stats["peak_rss_gb"], 3),
            "peak_vram_gb": round(mem_stats["peak_vram_gb"], 3),
            **hardware_summary(ROOT),
        },
    }
    payload.update(cfg["_run_provenance"])
    save_metrics_json(payload, reports_dir / "baf_metrics.json")
    update_comparison_tables(reports_dir)
    release_memory()
    return payload


def run_paysim_stage(
    cfg: dict[str, Any],
    models_override: list[str] | None = None,
    mode_override: str | None = None,
) -> dict[str, Any]:
    cfg = _stage_config(cfg, models_override is not None)
    seed = int(cfg.get("seed", 42))
    seed_everything(seed)
    tracker = MemoryTracker()

    mode = mode_override or str(cfg.get("mode", "realtime"))
    raw_dir = ROOT / cfg.get("raw_dir", "data/raw/paysim")
    cache_dir = ROOT / cfg.get("cache_dir", "cache/paysim")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    split_cfg = cfg["split"]

    df = load_paysim(raw_dir=raw_dir, cache_dir=cache_dir)
    feat_df, num_cols, cat_cols = add_paysim_features(df, mode=mode)
    del df
    release_memory()

    split = chronological_split(
        feat_df,
        time_col=str(split_cfg.get("time_col", "step")),
        train_frac=float(split_cfg.get("train_frac", 0.70)),
        val_frac=float(split_cfg.get("val_frac", 0.15)),
    )
    del feat_df
    release_memory()

    y_train = split.train["isFraud"].to_numpy(dtype=np.int64)
    y_val = split.val["isFraud"].to_numpy(dtype=np.int64)
    y_test = split.test["isFraud"].to_numpy(dtype=np.int64)

    preprocessor = TabularPreprocessor(num_cols, cat_cols, "isFraud", scale_numeric=True)
    x_train = preprocessor.fit_transform(split.train)
    x_val = preprocessor.transform(split.val)
    x_test = preprocessor.transform(split.test)
    drift_rows = compute_drift_report(split.train, split.test, num_cols)
    del split
    release_memory()

    run_cfg = dict(cfg)
    if mode == "post_hoc_audit":
        run_cfg["models_dir"] = "models/paysim_post_hoc_audit"

    suite = _train_tabular_suite(
        "paysim", run_cfg, x_train, y_train, x_val, y_val, x_test, y_test, preprocessor, tracker, models_override
    )
    mem_stats = tracker.sample()
    payload = {
        "dataset": "paysim",
        "mode": mode,
        "best_model": suite["best_model"],
        "models": suite["models"],
        "shap_top_features": suite["shap_top_features"],
        "drift_top_features": drift_rows[:10],
        "resources": {
            "peak_rss_gb": round(mem_stats["peak_rss_gb"], 3),
            "peak_vram_gb": round(mem_stats["peak_vram_gb"], 3),
            **hardware_summary(ROOT),
        },
    }
    if mode == "post_hoc_audit":
        payload.update(cfg["_run_provenance"])
        save_metrics_json(payload, reports_dir / "paysim_post_hoc_audit.json")
    else:
        payload.update(cfg["_run_provenance"])
        save_metrics_json(payload, reports_dir / "paysim_metrics.json")
        update_comparison_tables(reports_dir)
    release_memory()
    return payload


def run_ieee_cis_stage(cfg: dict[str, Any], models_override: list[str] | None = None) -> dict[str, Any]:
    cfg = _stage_config(cfg, models_override is not None)
    seed = int(cfg.get("seed", 42))
    seed_everything(seed)
    tracker = MemoryTracker()

    raw_dir = ROOT / cfg.get("raw_dir", "data/raw/ieee_cis")
    cache_dir = ROOT / cfg.get("cache_dir", "cache/ieee_cis")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    split_cfg = cfg["split"]

    df = load_ieee_cis(raw_dir=raw_dir, cache_dir=cache_dir)
    feat_df, num_cols, cat_cols = add_ieee_cis_point_in_time_features(df, ignore_unknown_device_history=True)
    del df
    release_memory()

    split = chronological_split(
        feat_df,
        time_col=str(split_cfg.get("time_col", "TransactionDT")),
        train_frac=float(split_cfg.get("train_frac", 0.70)),
        val_frac=float(split_cfg.get("val_frac", 0.15)),
    )
    del feat_df
    release_memory()

    tr_df, va_df, te_df, graph_cols = fit_apply_ieee_entity_graph(split.train, split.val, split.test)
    del split
    release_memory()
    all_num_cols = num_cols + graph_cols

    y_train = tr_df["isFraud"].to_numpy(dtype=np.int64)
    y_val = va_df["isFraud"].to_numpy(dtype=np.int64)
    y_test = te_df["isFraud"].to_numpy(dtype=np.int64)

    preprocessor = TabularPreprocessor(
        all_num_cols, cat_cols, "isFraud", scale_numeric=True, ignore_unknown_device_history=True,
    )
    x_train = preprocessor.fit_transform(tr_df)
    x_val = preprocessor.transform(va_df)
    x_test = preprocessor.transform(te_df)
    drift_rows = compute_drift_report(tr_df, te_df, (graph_cols + num_cols[:14]))
    train_cards = tr_df["card1"].dropna().unique()
    test_cards = te_df["card1"]
    known_card = test_cards.notna().to_numpy()
    seen_card = test_cards.isin(train_cards).to_numpy()
    unseen_card = known_card & ~seen_card
    del tr_df, va_df, te_df
    release_memory()

    suite = _train_tabular_suite(
        "ieee_cis", cfg, x_train, y_train, x_val, y_val, x_test, y_test, preprocessor, tracker, models_override
    )
    mem_stats = tracker.sample()
    payload = {
        "dataset": "ieee_cis",
        "best_model": suite["best_model"],
        "models": suite["models"],
        "shap_top_features": suite["shap_top_features"],
        "drift_top_features": drift_rows[:10],
        "test_card1_overlap": {
            "seen_card_rows": int(seen_card.sum()),
            "unseen_card_rows": int(unseen_card.sum()),
            "missing_card_rows": int((~known_card).sum()),
            "seen_share_of_known": float(seen_card.sum() / known_card.sum()) if known_card.any() else None,
            "unseen_card_metrics": compute_classification_metrics(
                y_test[unseen_card], suite["best_test_prob"][unseen_card], threshold=suite["best_thresh"],
            ) if unseen_card.any() else None,
        },
        "resources": {
            "peak_rss_gb": round(mem_stats["peak_rss_gb"], 3),
            "peak_vram_gb": round(mem_stats["peak_vram_gb"], 3),
            **hardware_summary(ROOT),
        },
    }
    payload.update(cfg["_run_provenance"])
    save_metrics_json(payload, reports_dir / "ieee_cis_metrics.json")
    update_comparison_tables(reports_dir)
    release_memory()
    return payload


def run_ibm_aml_stage(cfg: dict[str, Any], models_override: list[str] | None = None) -> dict[str, Any]:
    cfg = _stage_config(cfg, models_override is not None)
    seed = int(cfg.get("seed", 42))
    seed_everything(seed)
    tracker = MemoryTracker()

    raw_dir = ROOT / cfg.get("raw_dir", "data/raw/ibm_aml")
    cache_dir = ROOT / cfg.get("cache_dir", "cache/ibm_aml")
    models_dir = ROOT / cfg.get("models_dir", "models/ibm_aml")
    reports_dir = ROOT / cfg.get("reports_dir", "reports")
    split_cfg = cfg["split"]

    variants = tuple(cfg.get("variants", ["HI-Small"]))
    df_work = load_ibm_aml_small(raw_dir=raw_dir, cache_dir=cache_dir, variants=variants)
    max_rows = int(cfg.get("max_rows_for_tabular", 0))
    sampling_note = f"full_{'+'.join(variants)}_{len(df_work)}_rows_natural_prevalence"
    if max_rows > 0 and len(df_work) > max_rows:
        # Contiguous chronological tail window (never strided or random row sampling).
        df_work = df_work.iloc[-max_rows:].reset_index(drop=True)
        sampling_note = f"contiguous_recent_window_{len(df_work)}_rows"
        logger.info("IBM AML contiguous window: %d rows", len(df_work))

    feat_df, num_cols, cat_cols = add_ibm_aml_tabular_features(df_work)
    del df_work
    release_memory()

    split = chronological_split(
        feat_df,
        time_col=str(split_cfg.get("time_col", "timestamp_sec")),
        train_frac=float(split_cfg.get("train_frac", 0.70)),
        val_frac=float(split_cfg.get("val_frac", 0.15)),
    )
    del feat_df
    release_memory()

    y_train = split.train["is_laundering"].to_numpy(dtype=np.int64)
    y_val = split.val["is_laundering"].to_numpy(dtype=np.int64)
    y_test = split.test["is_laundering"].to_numpy(dtype=np.int64)

    preprocessor = TabularPreprocessor(num_cols, cat_cols, "is_laundering", scale_numeric=True)
    x_train = preprocessor.fit_transform(split.train)
    x_val = preprocessor.transform(split.val)
    x_test = preprocessor.transform(split.test)
    drift_rows = compute_drift_report(split.train, split.test, num_cols)

    suite = _train_tabular_suite(
        "ibm_aml", cfg, x_train, y_train, x_val, y_val, x_test, y_test, preprocessor, tracker, models_override
    )

    # Pattern-level laundering detection breakdown using Patterns.txt tags.
    pattern_breakdown: list[dict[str, Any]] = []
    if "pattern_type" in split.test.columns:
        pats = split.test["pattern_type"].astype(str)
        preds = (suite["best_test_prob"] >= suite["best_thresh"]).astype(np.int64)
        for pat in sorted(pats.unique()):
            if pat == "NORMAL":
                continue
            mask = (pats == pat).to_numpy()
            cnt = int(np.sum(mask))
            if cnt == 0:
                continue
            detected = int(np.sum(preds[mask]))
            pattern_breakdown.append(
                {
                    "pattern_type": pat,
                    "n_laundering_tx": cnt,
                    "detected_tx": detected,
                    "recall": round(detected / cnt, 4),
                    "mean_score": round(float(np.mean(suite["best_test_prob"][mask])), 4),
                }
            )

    # Mini-batch PyG HybridSageGatNet on account graph + Stage 5 calibrated stacked ensemble
    gnn_cfg = cfg.get("gnn", {})
    cost_cfg = cfg.get("cost", {})
    ensemble_res: dict[str, Any] = {}
    if gnn_cfg.get("enabled", True) and models_override is None:
        logger.info("Building IBM AML past-only link graph for mini-batch LinkGNN...")
        g = build_ibm_aml_link_graph(split.train, split.val, split.test, x_train, x_val, x_test)
        gnn_res = train_link_gnn_minibatch(
            g["node_features"],  # type: ignore[arg-type]
            g["train_graph_edges"],  # type: ignore[arg-type]
            g["val_graph_edges"],  # type: ignore[arg-type]
            g["test_graph_edges"],  # type: ignore[arg-type]
            g["train_target_edges"],  # type: ignore[arg-type]
            g["train_edge_attr"],  # type: ignore[arg-type]
            g["train_labels"],  # type: ignore[arg-type]
            g["val_target_edges"],  # type: ignore[arg-type]
            g["val_edge_attr"],  # type: ignore[arg-type]
            g["val_labels"],  # type: ignore[arg-type]
            g["test_target_edges"],  # type: ignore[arg-type]
            g["test_edge_attr"],  # type: ignore[arg-type]
            g["test_labels"],  # type: ignore[arg-type]
            hidden_dim=int(gnn_cfg.get("hidden_dim", 64)),
            epochs=int(gnn_cfg.get("epochs", 8)),
            batch_size=int(gnn_cfg.get("batch_size", 2048)),
            lr=float(gnn_cfg.get("lr", 0.002)),
            num_neighbors=tuple(gnn_cfg.get("num_neighbors", [10, 6])),  # type: ignore[arg-type]
            patience=int(gnn_cfg.get("patience", 3)),
            seed=seed,
            missed_fraud_cost=float(cost_cfg.get("missed_fraud", 20.0)),
            false_alert_cost=float(cost_cfg.get("false_alert", 1.0)),
            checkpoint_path=models_dir / "gnn_sage_gat.pt",
        )
        tracker.sample()
        suite["models"]["gnn_sage_gat"] = {
            "device": gnn_res["device"],
            "best_params": {"hidden_dim": gnn_cfg.get("hidden_dim", 64), "mode": "link_classification"},
            "history": gnn_res["history"],
            "val": gnn_res["val"],
            "test": gnn_res["test"],
            "artifact_path": str((models_dir / "gnn_sage_gat.pt").relative_to(ROOT)),
        }

        if float(gnn_res["val"]["roc_auc"]) > 0.55:
            ensemble_res = fit_calibrated_stacker(
                val_scores={"tabular_best": suite["best_val_prob"], "gnn_link": gnn_res["val_probs"]},
                y_val=y_val,
                test_scores={"tabular_best": suite["best_test_prob"], "gnn_link": gnn_res["test_probs"]},
                y_test=y_test,
                missed_fraud_cost=float(cost_cfg.get("missed_fraud", 20.0)),
                false_alert_cost=float(cost_cfg.get("false_alert", 1.0)),
                artifact_path=models_dir / "stacked_ensemble.joblib",
            )
            suite["models"]["stacked_ensemble"] = {
                "device": "cpu",
                "best_params": {"weights": ensemble_res["weights"]},
                "val": ensemble_res["val"],
                "test": ensemble_res["test"],
                "artifact_path": str((models_dir / "stacked_ensemble.joblib").relative_to(ROOT)),
            }
        else:
            logger.warning(
                "LinkGNN test ROC-AUC=%.4f <= 0.55; excluding GNN from stacked ensemble.",
                gnn_res["test"]["roc_auc"],
            )

    del split
    mem_stats = tracker.sample()
    payload = {
        "dataset": "ibm_aml",
        "sampling_policy": sampling_note,
        "best_model": suite["best_model"],
        "models": suite["models"],
        "pattern_breakdown": pattern_breakdown,
        "stacked_ensemble": ensemble_res,
        "shap_top_features": suite["shap_top_features"],
        "drift_top_features": drift_rows[:10],
        "resources": {
            "peak_rss_gb": round(mem_stats["peak_rss_gb"], 3),
            "peak_vram_gb": round(mem_stats["peak_vram_gb"], 3),
            **hardware_summary(ROOT),
        },
    }
    payload.update(cfg["_run_provenance"])
    save_metrics_json(payload, reports_dir / "ibm_aml_metrics.json")
    update_comparison_tables(reports_dir)
    release_memory()
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS unified ML training CLI.")
    parser.add_argument("--dataset", required=True, choices=["baf", "paysim", "ieee_cis", "ibm_aml"])
    parser.add_argument("--model", default="all", help="Model name or 'all' from config.")
    parser.add_argument("--config", type=Path, required=True, help="Path to YAML config.")
    parser.add_argument("--mode", default=None, help="Optional PaySim mode override (realtime | post_hoc_audit).")
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    models_override = None if args.model == "all" else [args.model]

    if args.dataset == "paysim":
        res = run_paysim_stage(cfg, models_override=models_override, mode_override=args.mode)
    else:
        runners = {
            "baf": run_baf_stage,
            "ieee_cis": run_ieee_cis_stage,
            "ibm_aml": run_ibm_aml_stage,
        }
        res = runners[args.dataset](cfg, models_override=models_override)
    logger.info(
        "Stage (%s) finished. Best=%s PeakRAM=%.2fGB PeakVRAM=%.2fGB",
        args.dataset,
        res["best_model"],
        res["resources"]["peak_rss_gb"],
        res["resources"]["peak_vram_gb"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
