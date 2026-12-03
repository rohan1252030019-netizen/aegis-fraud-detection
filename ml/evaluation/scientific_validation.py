"""AEGIS - Scientific ML Validation, Baseline Comparison, Calibration & XAI Benchmark (Phases 5-7).

All evaluations obey strict anti-leakage rules:
- Chronological split: train window precedes validation window, which precedes test window.
- Supervised models & unsupervised IsolationForest refit ONLY on train data.
- Probability calibrators & operating thresholds fit ONLY on validation data.
- Test metrics are computed in a single frozen forward pass.
- Synthetic generator provenance (`generator_v3_1`) is always labelled explicitly;
  zero real-world banking accuracy is claimed when public/bank datasets are absent.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, roc_auc_score
from sklearn.preprocessing import StandardScaler
import xgboost as xgb

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector
from ml.evaluation.calibration import expected_calibration_error, fit_calibrator
from ml.evaluation.generator_v3 import STRUCTURING_NO_TOPOLOGY
from ml.evaluation.generator_v3_1 import generate_v31_dataset
from ml.evaluation.metrics import precision_at_k, recall_at_k, select_threshold_for_fpr
from ml.evaluation.provenance import verify_temporal_entity_split
from ml.explainability.engine import SHAPExplainabilityEngine
from ml.explainability.fidelity import evaluate_xai_fidelity
from ml.fusion.engine import EvidenceFusionEngine
from ml.graph.engine import FinancialGraphEngine
from ml.temporal.engine import TemporalAnalysisEngine


def _extract_feature_matrix(
    df: pd.DataFrame, accounts: list[str], detector: BehavioralAnomalyDetector
) -> pd.DataFrame:
    rows = []
    for acc in accounts:
        feat = detector.extract_features(acc, df)
        rows.append({"account_id": acc, **{f: float(feat[f]) for f in BEHAVIORAL_FEATURES}})
    return pd.DataFrame(rows)


def _score_aegis_layers(
    df: pd.DataFrame,
    accounts: list[str],
    beh_detector: BehavioralAnomalyDetector,
) -> dict[str, dict[str, float]]:
    temp_engine = TemporalAnalysisEngine()
    graph_engine = FinancialGraphEngine()
    fusion = EvidenceFusionEngine()
    ctx = graph_engine.build_context(df)

    scores: dict[str, dict[str, float]] = {
        "temporal_only": {},
        "behavioral_only": {},
        "graph_only": {},
        "temporal_behavioral": {},
        "temporal_graph": {},
        "behavioral_graph": {},
        "aegis_full_fusion": {},
    }
    for acc in accounts:
        t_res = temp_engine.analyze_rules(acc, df)
        t_score = float(t_res[0])
        b_ev = beh_detector.assess_account(acc, df)
        b_score = float(b_ev.behavioral_score)
        g_ev = graph_engine.analyze_account(acc, df, context=ctx)
        g_score = float(g_ev.network_risk_score)

        scores["temporal_only"][acc] = t_score
        scores["behavioral_only"][acc] = b_score
        scores["graph_only"][acc] = g_score
        scores["temporal_behavioral"][acc] = float(
            fusion.fuse(
                acc,
                temporal_score=t_score,
                behavioral_score=b_score,
                available_layers={
                    "temporal": True,
                    "behavioral": True,
                    "graph": False,
                    "historical": False,
                    "contextual": False,
                },
            ).composite_score
        )
        scores["temporal_graph"][acc] = float(
            fusion.fuse(
                acc,
                temporal_score=t_score,
                graph_score=g_score,
                available_layers={
                    "temporal": True,
                    "behavioral": False,
                    "graph": True,
                    "historical": False,
                    "contextual": False,
                },
            ).composite_score
        )
        scores["behavioral_graph"][acc] = float(
            fusion.fuse(
                acc,
                behavioral_score=b_score,
                graph_score=g_score,
                available_layers={
                    "temporal": False,
                    "behavioral": True,
                    "graph": True,
                    "historical": False,
                    "contextual": False,
                },
            ).composite_score
        )
        scores["aegis_full_fusion"][acc] = float(
            fusion.fuse(
                acc,
                temporal_score=t_score,
                behavioral_score=b_score,
                graph_score=g_score,
                available_layers={
                    "temporal": True,
                    "behavioral": True,
                    "graph": True,
                    "historical": False,
                    "contextual": False,
                },
            ).composite_score
        )
    return scores


def _eval_binary(
    y_true: dict[str, bool],
    val_scores: dict[str, float],
    test_scores: dict[str, float],
    val_truth: dict[str, bool],
) -> dict[str, Any]:
    accounts = sorted(y_true)
    y_arr = np.asarray([1 if y_true[a] else 0 for a in accounts], dtype=int)
    s_arr = np.asarray([float(test_scores[a]) for a in accounts], dtype=float)
    roc = float(roc_auc_score(y_arr, s_arr)) if len(np.unique(y_arr)) > 1 else 0.0
    pr = float(average_precision_score(y_arr, s_arr)) if len(np.unique(y_arr)) > 1 else 0.0
    threshold = float(select_threshold_for_fpr(val_truth, val_scores, target_fpr=0.05))
    preds = (s_arr >= threshold).astype(int)
    tp = int(np.sum((preds == 1) & (y_arr == 1)))
    fp = int(np.sum((preds == 1) & (y_arr == 0)))
    pos = int(y_arr.sum())
    neg = int(len(y_arr) - pos)
    return {
        "roc_auc": round(roc, 4),
        "pr_auc": round(pr, 4),
        "f1_at_val_5pct_fpr": round(float(f1_score(y_arr, preds, zero_division=0)), 4),
        "recall_at_val_5pct_fpr": round(tp / pos if pos else 0.0, 4),
        "fpr_realized": round(fp / neg if neg else 0.0, 4),
        "precision_at_10": round(float(precision_at_k(y_true, test_scores, 10) or 0.0), 4),
        "recall_at_10": round(float(recall_at_k(y_true, test_scores, 10) or 0.0), 4),
    }


def _fit_in_memory_iforest(train_feat: pd.DataFrame, seed: int) -> BehavioralAnomalyDetector:
    det = BehavioralAnomalyDetector(model_dir=None)
    det.model = IsolationForest(n_estimators=100, contamination=0.15, random_state=seed, n_jobs=1)
    det.model.fit(train_feat[BEHAVIORAL_FEATURES].to_numpy(dtype=float))
    det.is_trained = True
    det.degraded = False
    det.model_status = "VALIDATION_REFIT_IN_MEMORY"
    return det


def run_single_seed_experiment(
    *,
    seed: int = 20260101,
    num_legit: int = 120,
    num_mule: int = 30,
    unseen_holdout: str | None = STRUCTURING_NO_TOPOLOGY,
) -> dict[str, Any]:
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    # Disjoint chronological windows: train [-21d..-14d], val [-14d..-7d], test [-7d..0d]
    tr_df, tr_truth, _ = generate_v31_dataset(
        num_legit=num_legit,
        num_mule=num_mule,
        seed=seed,
        end_time=base_end - timedelta(days=14),
        namespace=f"TR{seed}",
        lookback_days=6.5,
        archetypes=[a for a in ("fanin_sweep", "cycle_ring", "fanout_dispersal", "rapid_passthrough", "velocity_no_topology") if a != unseen_holdout],
    )
    va_df, va_truth, _ = generate_v31_dataset(
        num_legit=max(60, num_legit // 2),
        num_mule=max(15, num_mule // 2),
        seed=seed + 1000,
        end_time=base_end - timedelta(days=7),
        namespace=f"VA{seed}",
        lookback_days=6.5,
        archetypes=[a for a in ("fanin_sweep", "cycle_ring", "fanout_dispersal", "rapid_passthrough", "velocity_no_topology") if a != unseen_holdout],
    )
    te_df, te_truth, te_meta = generate_v31_dataset(
        num_legit=max(60, num_legit // 2),
        num_mule=max(15, num_mule // 2),
        seed=seed + 2000,
        end_time=base_end,
        namespace=f"TE{seed}",
        lookback_days=6.5,
        force_archetype=unseen_holdout,
        heldout_archetype=unseen_holdout,
    )

    split_audit = verify_temporal_entity_split(tr_df, va_df, te_df)
    if not split_audit["valid"]:
        raise AssertionError(f"Temporal/entity split violation: {split_audit['errors']}")

    tr_acc = sorted(tr_truth)
    va_acc = sorted(va_truth)
    te_acc = sorted(te_truth)

    raw_extractor = BehavioralAnomalyDetector(model_dir=None)
    X_tr_df = _extract_feature_matrix(tr_df, tr_acc, raw_extractor)
    X_va_df = _extract_feature_matrix(va_df, va_acc, raw_extractor)
    X_te_df = _extract_feature_matrix(te_df, te_acc, raw_extractor)

    iforest_det = _fit_in_memory_iforest(X_tr_df, seed)

    val_aegis = _score_aegis_layers(va_df, va_acc, iforest_det)
    te_aegis = _score_aegis_layers(te_df, te_acc, iforest_det)

    # Train supervised baselines STRICTLY on train feature matrix
    X_tr = X_tr_df[BEHAVIORAL_FEATURES].to_numpy(dtype=float)
    y_tr = np.asarray([1 if tr_truth[a] else 0 for a in tr_acc], dtype=int)
    X_va = X_va_df[BEHAVIORAL_FEATURES].to_numpy(dtype=float)
    X_te = X_te_df[BEHAVIORAL_FEATURES].to_numpy(dtype=float)

    scaler = StandardScaler()
    X_tr_sc = scaler.fit_transform(X_tr)
    X_va_sc = scaler.transform(X_va)
    X_te_sc = scaler.transform(X_te)

    lr = LogisticRegression(max_iter=2000, class_weight="balanced", random_state=seed)
    lr.fit(X_tr_sc, y_tr)
    rf = RandomForestClassifier(
        n_estimators=120, max_depth=8, class_weight="balanced", random_state=seed, n_jobs=1
    )
    rf.fit(X_tr, y_tr)
    pos_cnt = max(1, int(y_tr.sum()))
    neg_cnt = max(1, int(len(y_tr) - pos_cnt))
    xgb_clf = xgb.XGBClassifier(
        n_estimators=120,
        max_depth=4,
        learning_rate=0.08,
        scale_pos_weight=neg_cnt / pos_cnt,
        subsample=0.9,
        colsample_bytree=0.9,
        eval_metric="logloss",
        random_state=seed,
        n_jobs=1,
    )
    xgb_clf.fit(X_tr, y_tr)

    model_scores_val = {
        **val_aegis,
        "baseline_logistic_regression": {
            a: float(p) for a, p in zip(va_acc, lr.predict_proba(X_va_sc)[:, 1])
        },
        "baseline_random_forest": {
            a: float(p) for a, p in zip(va_acc, rf.predict_proba(X_va)[:, 1])
        },
        "baseline_xgboost": {
            a: float(p) for a, p in zip(va_acc, xgb_clf.predict_proba(X_va)[:, 1])
        },
    }
    model_scores_test = {
        **te_aegis,
        "baseline_logistic_regression": {
            a: float(p) for a, p in zip(te_acc, lr.predict_proba(X_te_sc)[:, 1])
        },
        "baseline_random_forest": {
            a: float(p) for a, p in zip(te_acc, rf.predict_proba(X_te)[:, 1])
        },
        "baseline_xgboost": {
            a: float(p) for a, p in zip(te_acc, xgb_clf.predict_proba(X_te)[:, 1])
        },
    }

    metrics_table = {
        name: _eval_binary(te_truth, model_scores_val[name], model_scores_test[name], va_truth)
        for name in model_scores_test
    }

    # Probability calibration evaluation (validation-only Platt & Isotonic vs raw index / 100)
    va_y_arr = np.asarray([1 if va_truth[a] else 0 for a in va_acc], dtype=int)
    te_y_arr = np.asarray([1 if te_truth[a] else 0 for a in te_acc], dtype=int)
    va_raw = np.asarray([val_aegis["aegis_full_fusion"][a] for a in va_acc], dtype=float)
    te_raw = np.asarray([te_aegis["aegis_full_fusion"][a] for a in te_acc], dtype=float)
    te_uncal_prob = np.clip(te_raw / 100.0, 0.0, 1.0)

    platt = fit_calibrator(va_raw, va_y_arr, method="platt", seed=seed)
    iso = fit_calibrator(va_raw, va_y_arr, method="isotonic", seed=seed)
    te_platt_prob = platt.predict(te_raw)
    te_iso_prob = iso.predict(te_raw)

    calibration_report = {
        "uncalibrated_index_div_100": {
            "brier": round(float(np.mean((te_uncal_prob - te_y_arr) ** 2)), 6),
            "ece": expected_calibration_error(te_y_arr, te_uncal_prob),
        },
        "platt_validation_fitted": {
            "brier": round(float(np.mean((te_platt_prob - te_y_arr) ** 2)), 6),
            "ece": expected_calibration_error(te_y_arr, te_platt_prob),
        },
        "isotonic_validation_fitted": {
            "brier": round(float(np.mean((te_iso_prob - te_y_arr) ** 2)), 6),
            "ece": expected_calibration_error(te_y_arr, te_iso_prob),
        },
    }

    # XAI fidelity check on top-risk test mule
    top_mule = max(
        [a for a in te_acc if te_truth[a]],
        key=lambda a: te_aegis["aegis_full_fusion"][a],
    )
    shap_engine = SHAPExplainabilityEngine(behavioral_detector=iforest_det)
    exp = shap_engine.explain_account(top_mule, te_df)
    xai_fidelity = evaluate_xai_fidelity(
        iforest_det, top_mule, te_df, exp, background_features_df=X_tr_df, seed=seed
    )

    return {
        "seed": seed,
        "dataset": "synthetic_generator_v3_1",
        "unseen_test_archetype": unseen_holdout,
        "split_verification": split_audit,
        "test_positives": int(te_y_arr.sum()),
        "test_total": int(len(te_y_arr)),
        "models": metrics_table,
        "calibration": calibration_report,
        "xai_fidelity": xai_fidelity,
        "unseen_count": len(te_meta.get("unseen_accounts", ())),
    }


def run_multi_seed_validation(
    seeds: list[int] | None = None,
    *,
    num_legit: int = 120,
    num_mule: int = 30,
    output_json: Path | None = None,
) -> dict[str, Any]:
    chosen_seeds = seeds or [20260101, 20260102, 20260103]
    runs = [
        run_single_seed_experiment(seed=s, num_legit=num_legit, num_mule=num_mule)
        for s in chosen_seeds
    ]
    model_names = list(runs[0]["models"].keys())
    summary: dict[str, Any] = {}
    for m in model_names:
        rocs = [r["models"][m]["roc_auc"] for r in runs]
        prs = [r["models"][m]["pr_auc"] for r in runs]
        f1s = [r["models"][m]["f1_at_val_5pct_fpr"] for r in runs]
        recs = [r["models"][m]["recall_at_val_5pct_fpr"] for r in runs]
        p10s = [r["models"][m]["precision_at_10"] for r in runs]
        summary[m] = {
            "roc_auc_mean": round(float(np.mean(rocs)), 4),
            "roc_auc_std": round(float(np.std(rocs)), 4),
            "pr_auc_mean": round(float(np.mean(prs)), 4),
            "pr_auc_std": round(float(np.std(prs)), 4),
            "f1_mean": round(float(np.mean(f1s)), 4),
            "recall_at_5pct_fpr_mean": round(float(np.mean(recs)), 4),
            "precision_at_10_mean": round(float(np.mean(p10s)), 4),
        }

    cal_summary = {}
    for cal_key in ("uncalibrated_index_div_100", "platt_validation_fitted", "isotonic_validation_fitted"):
        briers = [r["calibration"][cal_key]["brier"] for r in runs]
        eces = [r["calibration"][cal_key]["ece"] for r in runs]
        cal_summary[cal_key] = {
            "brier_mean": round(float(np.mean(briers)), 6),
            "ece_mean": round(float(np.mean(eces)), 6),
        }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "warning": (
            "Executed on synthetic generator V3.1 cohorts ONLY. Real bank / licensed public datasets "
            "(IBM AML, PaySim, Elliptic) are not present locally; real-world performance is UNVERIFIED."
        ),
        "seeds": chosen_seeds,
        "summary_by_model": summary,
        "calibration_summary": cal_summary,
        "runs": runs,
    }
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload
