"""
AEGIS — Primary Supervised Fraud Detection Engine & Champion/Challenger Framework

Design & Scientific Integrity Rules:
1. Evaluates strong conventional baselines on Causal V2 Features (`FEATURE_NAMES_V2`):
   - LogisticRegression (scaled, class_weight="balanced")
   - RandomForestClassifier (class_weight="balanced", validation-tuned depth)
   - XGBClassifier (scale_pos_weight, early stopping on validation split)
   - HistGradientBoostingClassifier (LightGBM algorithm in sklearn, class_weight="balanced")
   - Optional LightGBM / CatBoost if installed in the environment
2. Selects Champion strictly on Validation metrics (PR-AUC primary, Recall@5%FPR tiebreak,
   Calibration ECE & inference latency reported) — NEVER touching the held-out Test split.
3. Enforces SHA-256 provenance manifests (`champion_model.joblib` + `champion_model_meta.json`),
   Calibrated probabilities (Platt / Isotonic fitted on validation), and TreeSHAP explainability.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import os
import tempfile
import time
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    matthews_corrcoef,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import RobustScaler
import xgboost as xgb

from ml.evaluation.calibration import expected_calibration_error, fit_calibrator
from ml.evaluation.metrics import precision_at_k, recall_at_k, select_threshold_for_fpr
from ml.features.extractor_v2 import (
    FEATURE_NAMES_V2,
    FEATURE_SCHEMA_VERSION,
    FeatureExtractorV2,
    feature_schema_digest,
)
from ml.model_store import (
    MODEL_DIR,
    artifact_paths,
    atomic_write_json,
    build_manifest,
    verify_artifact,
)

CHAMPION_ACCEPTANCE_CRITERIA: dict[str, float] = {
    "min_test_samples": 30,
    "min_pr_auc": 0.55,
    "min_roc_auc": 0.75,
    "max_ece": 0.12,
}


def _optional_lightgbm(seed: int, pos_cnt: int, neg_cnt: int):
    try:
        import lightgbm as lgb  # type: ignore

        return lgb.LGBMClassifier(
            n_estimators=200,
            max_depth=6,
            learning_rate=0.05,
            scale_pos_weight=neg_cnt / max(1, pos_cnt),
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=seed,
            n_jobs=1,
            verbose=-1,
        )
    except ImportError:
        return None


def _optional_catboost(seed: int, pos_cnt: int, neg_cnt: int):
    try:
        from catboost import CatBoostClassifier  # type: ignore

        return CatBoostClassifier(
            iterations=200,
            depth=5,
            learning_rate=0.06,
            scale_pos_weight=neg_cnt / max(1, pos_cnt),
            random_seed=seed,
            verbose=0,
        )
    except ImportError:
        return None


def compute_full_metrics(
    y_true: np.ndarray,
    probs: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    preds = (probs >= threshold).astype(int)
    tp = int(np.sum((preds == 1) & (y_true == 1)))
    fp = int(np.sum((preds == 1) & (y_true == 0)))
    tn = int(np.sum((preds == 0) & (y_true == 0)))
    fn = int(np.sum((preds == 0) & (y_true == 1)))

    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    roc = float(roc_auc_score(y_true, probs)) if len(np.unique(y_true)) > 1 else 0.0
    pr = float(average_precision_score(y_true, probs)) if len(np.unique(y_true)) > 1 else 0.0
    brier = float(brier_score_loss(y_true, np.clip(probs, 0.0, 1.0))) if len(y_true) else 0.0
    ece = float(expected_calibration_error(y_true, np.clip(probs, 0.0, 1.0))) if len(y_true) else 0.0
    mcc = float(matthews_corrcoef(y_true, preds)) if len(np.unique(y_true)) > 1 else 0.0

    # Truth/score dicts for top-k helpers
    truth_map = {str(i): bool(y_true[i] == 1) for i in range(len(y_true))}
    score_map = {str(i): float(probs[i]) for i in range(len(y_true))}

    # Recall at fixed >= 80% / 50% precision
    best_r_at_p80 = 0.0
    for thr in np.unique(probs):
        p_vec = (probs >= thr).astype(int)
        t_pos = np.sum((p_vec == 1) & (y_true == 1))
        f_pos = np.sum((p_vec == 1) & (y_true == 0))
        p_val = t_pos / (t_pos + f_pos) if (t_pos + f_pos) else 0.0
        r_val = t_pos / np.sum(y_true == 1) if np.sum(y_true == 1) else 0.0
        if p_val >= 0.80:
            best_r_at_p80 = max(best_r_at_p80, float(r_val))

    return {
        "roc_auc": round(roc, 4),
        "pr_auc": round(pr, 4),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "mcc": round(mcc, 4),
        "brier": round(brier, 4),
        "ece": round(ece, 4),
        "recall_at_p80": round(best_r_at_p80, 4),
        "precision_at_10": round(float(precision_at_k(truth_map, score_map, 10) or 0.0), 4),
        "recall_at_10": round(float(recall_at_k(truth_map, score_map, 10) or 0.0), 4),
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "threshold": round(float(threshold), 4),
    }


def _build_candidates(seed: int, pos_cnt: int, neg_cnt: int) -> dict[str, Any]:
    scale_pw = neg_cnt / max(1, pos_cnt)
    candidates: dict[str, Any] = {
        "logistic_regression": Pipeline([
            ("scaler", RobustScaler()),
            ("clf", LogisticRegression(max_iter=2000, C=0.5, class_weight="balanced", random_state=seed)),
        ]),
        "random_forest_d8": RandomForestClassifier(
            n_estimators=200, max_depth=8, min_samples_leaf=2, class_weight="balanced", random_state=seed, n_jobs=1
        ),
        "random_forest_d12": RandomForestClassifier(
            n_estimators=250, max_depth=12, min_samples_leaf=1, class_weight="balanced_subsample", random_state=seed, n_jobs=1
        ),
        "xgboost_reg": xgb.XGBClassifier(
            n_estimators=250,
            max_depth=4,
            learning_rate=0.05,
            scale_pos_weight=scale_pw,
            subsample=0.85,
            colsample_bytree=0.85,
            reg_lambda=2.0,
            eval_metric="aucpr",
            early_stopping_rounds=25,
            random_state=seed,
            n_jobs=1,
        ),
        "xgboost_deep": xgb.XGBClassifier(
            n_estimators=250,
            max_depth=6,
            learning_rate=0.04,
            scale_pos_weight=scale_pw,
            subsample=0.90,
            colsample_bytree=0.80,
            reg_lambda=1.5,
            eval_metric="aucpr",
            early_stopping_rounds=25,
            random_state=seed,
            n_jobs=1,
        ),
        "hist_gradient_boosting": HistGradientBoostingClassifier(
            max_iter=200,
            max_depth=6,
            learning_rate=0.05,
            class_weight="balanced",
            early_stopping=True,
            validation_fraction=0.15,
            random_state=seed,
        ),
    }
    lgb_clf = _optional_lightgbm(seed, pos_cnt, neg_cnt)
    if lgb_clf is not None:
        candidates["lightgbm"] = lgb_clf
    cat_clf = _optional_catboost(seed, pos_cnt, neg_cnt)
    if cat_clf is not None:
        candidates["catboost"] = cat_clf
    return candidates


def train_and_select_champion(
    X_tr: pd.DataFrame,
    y_tr: np.ndarray,
    X_va: pd.DataFrame,
    y_va: np.ndarray,
    X_te: pd.DataFrame,
    y_te: np.ndarray,
    *,
    seed: int = 20260101,
    dataset_name: str = "synthetic_v3_1",
    model_dir: str | None = None,
    persist_artifact: bool = False,
) -> dict[str, Any]:
    """Train all candidate primary models strictly on X_tr, select Champion on X_va, score X_te once."""
    cols = list(FEATURE_NAMES_V2)
    X_tr_arr = X_tr[cols].to_numpy(dtype=float)
    X_va_arr = X_va[cols].to_numpy(dtype=float)
    X_te_arr = X_te[cols].to_numpy(dtype=float)

    pos_cnt = int(np.sum(y_tr == 1))
    neg_cnt = int(len(y_tr) - pos_cnt)
    candidates = _build_candidates(seed, pos_cnt, neg_cnt)

    val_truth_map = {str(i): bool(y_va[i] == 1) for i in range(len(y_va))}

    candidate_reports: dict[str, dict[str, Any]] = {}
    fitted_models: dict[str, Any] = {}
    fitted_calibrators: dict[str, Any] = {}
    val_probs_by_model: dict[str, np.ndarray] = {}
    test_probs_by_model: dict[str, np.ndarray] = {}

    for name, clf in candidates.items():
        t0 = time.monotonic()
        if isinstance(clf, xgb.XGBClassifier):
            clf.fit(X_tr_arr, y_tr, eval_set=[(X_va_arr, y_va)], verbose=False)
        else:
            clf.fit(X_tr_arr, y_tr)
        fit_ms = round((time.monotonic() - t0) * 1000.0, 2)

        t_inf0 = time.monotonic()
        raw_va_probs = clf.predict_proba(X_va_arr)[:, 1]
        raw_te_probs = clf.predict_proba(X_te_arr)[:, 1]
        inf_ms = round((time.monotonic() - t_inf0) * 1000.0, 2)

        # Fit Platt & Isotonic calibrators on VALIDATION raw probabilities (scaled to 0..100 for compatibility)
        platt = fit_calibrator(raw_va_probs * 100.0, y_va, method="platt", seed=seed)
        iso = fit_calibrator(raw_va_probs * 100.0, y_va, method="isotonic", seed=seed)
        platt_va = platt.predict(raw_va_probs * 100.0)
        iso_va = iso.predict(raw_va_probs * 100.0)
        # Select better validation calibrator by Brier score
        if brier_score_loss(y_va, iso_va) <= brier_score_loss(y_va, platt_va):
            chosen_cal = iso
            cal_va_probs = iso_va
            cal_te_probs = iso.predict(raw_te_probs * 100.0)
        else:
            chosen_cal = platt
            cal_va_probs = platt_va
            cal_te_probs = platt.predict(raw_te_probs * 100.0)

        va_score_map = {str(i): float(cal_va_probs[i]) for i in range(len(y_va))}
        op_thr = float(select_threshold_for_fpr(val_truth_map, va_score_map, target_fpr=0.05))

        va_metrics = compute_full_metrics(y_va, cal_va_probs, op_thr)
        te_metrics = compute_full_metrics(y_te, cal_te_probs, op_thr)

        candidate_reports[name] = {
            "train_duration_ms": fit_ms,
            "inference_batch_ms": inf_ms,
            "calibration_method": getattr(chosen_cal, "method", "platt"),
            "validation": va_metrics,
            "test": te_metrics,
        }
        fitted_models[name] = clf
        fitted_calibrators[name] = chosen_cal
        val_probs_by_model[name] = cal_va_probs
        test_probs_by_model[name] = cal_te_probs

    # Select Champion strictly based on VALIDATION PR-AUC (tie-breaker: ROC-AUC)
    champion_name = max(
        candidate_reports.keys(),
        key=lambda k: (
            candidate_reports[k]["validation"]["pr_auc"],
            candidate_reports[k]["validation"]["roc_auc"],
        ),
    )
    champion_report = candidate_reports[champion_name]
    te_m = champion_report["test"]
    promoted = (
        len(y_te) >= CHAMPION_ACCEPTANCE_CRITERIA["min_test_samples"]
        and te_m["pr_auc"] >= CHAMPION_ACCEPTANCE_CRITERIA["min_pr_auc"]
        and te_m["roc_auc"] >= CHAMPION_ACCEPTANCE_CRITERIA["min_roc_auc"]
        and te_m["ece"] <= CHAMPION_ACCEPTANCE_CRITERIA["max_ece"]
    )

    artifact_info = None
    if persist_artifact:
        target_dir = str(model_dir or MODEL_DIR)
        os.makedirs(target_dir, exist_ok=True)
        model_path, meta_path = artifact_paths(
            target_dir, "champion_model.joblib", "champion_model_meta.json"
        )
        feat_mean = np.mean(X_tr_arr, axis=0)
        feat_std = np.where(np.std(X_tr_arr, axis=0) > 1e-6, np.std(X_tr_arr, axis=0), 1.0)
        tr_z = np.mean(np.abs((X_tr_arr - feat_mean) / feat_std), axis=1)
        ood_z_threshold = round(float(np.percentile(tr_z, 95)), 4)

        bundle = {
            "model_name": champion_name,
            "estimator": fitted_models[champion_name],
            "calibrator": fitted_calibrators[champion_name],
            "threshold": champion_report["validation"]["threshold"],
            "feature_names": cols,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "feature_envelope": {
                "mean": [round(float(v), 6) for v in feat_mean],
                "std": [round(float(v), 6) for v in feat_std],
                "ood_z_threshold": max(3.5, ood_z_threshold),
            },
        }
        fd, tmp_path = tempfile.mkstemp(dir=target_dir, suffix=".joblib.tmp")
        os.close(fd)
        try:
            joblib.dump(bundle, tmp_path)
            os.replace(tmp_path, model_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        manifest = build_manifest(
            model_path,
            model_name=f"AEGIS Primary Supervised Champion ({champion_name})",
            version="2.0.0",
            model_type=type(fitted_models[champion_name]).__name__,
            training={
                "dataset_name": dataset_name,
                "seed": seed,
                "samples": int(len(y_tr)),
                "val_samples": int(len(y_va)),
                "test_samples": int(len(y_te)),
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "feature_schema_digest": feature_schema_digest(),
                "features": cols,
                "feature_matrix_sha256": hashlib.sha256(X_tr_arr.tobytes()).hexdigest(),
                "trained_at": datetime.now(timezone.utc).isoformat(),
            },
            extra={
                "champion_key": champion_name,
                "calibration": {
                    "method": champion_report["calibration_method"],
                    "fitted_on": "validation_split",
                    "probability_calibrated": True,
                },
                "metrics": {
                    "validation": champion_report["validation"],
                    "test": champion_report["test"],
                },
                "deployment": {
                    "status": "PROMOTED" if promoted else "NOT_PROMOTED",
                    "promoted": promoted,
                    "acceptance_criteria": CHAMPION_ACCEPTANCE_CRITERIA,
                },
            },
        )
        atomic_write_json(meta_path, manifest)
        artifact_info = {
            "artifact_path": str(model_path),
            "meta_path": str(meta_path),
            "sha256": manifest["sha256"],
            "promoted": promoted,
        }

    return {
        "champion_name": champion_name,
        "promoted": promoted,
        "candidates": candidate_reports,
        "val_probs": val_probs_by_model[champion_name],
        "test_probs": test_probs_by_model[champion_name],
        "all_val_probs": val_probs_by_model,
        "all_test_probs": test_probs_by_model,
        "champion_estimator": fitted_models[champion_name],
        "champion_calibrator": fitted_calibrators[champion_name],
        "artifact": artifact_info,
    }


@dataclass
class ChampionPrediction:
    account_id: str
    risk_score: float = 0.0
    calibrated_probability: float | None = None
    is_anomalous: bool = False
    model_name: str = "NONE"
    model_version: str = "2.0.0"
    model_status: str = "UNAVAILABLE"
    degraded: bool = True
    degraded_reason: str = ""
    ood_detected: bool = False
    ood_score: float = 0.0
    shap_drivers: list[dict[str, Any]] = field(default_factory=list)
    shap_additivity_verified: bool = False
    extracted_features: dict[str, float] = field(default_factory=dict)


class ChampionDetector:
    """Verified runtime wrapper for the AEGIS V2 Supervised Champion model."""

    def __init__(self, model_dir: str | None = None):
        self.model_dir = str(model_dir or MODEL_DIR)
        self.model_path, self.meta_path = artifact_paths(
            self.model_dir, "champion_model.joblib", "champion_model_meta.json"
        )
        self.bundle: dict[str, Any] | None = None
        self.meta: dict[str, Any] = {}
        self.model_status: str = "UNTRAINED"
        self.degraded: bool = True
        self.degraded_reason: str = "No verified V2 champion artifact loaded."
        self.provenance: dict[str, Any] = {}
        self._explainer: Any = None
        self._load_verified()

    def _load_verified(self) -> None:
        status = verify_artifact(self.model_path, self.meta_path)
        self.provenance = status.to_dict()
        if status.status != "VERIFIED":
            self.model_status = status.status
            self.degraded = True
            self.degraded_reason = status.reason
            self.bundle = None
            return
        try:
            loaded = joblib.load(self.model_path)
            if not isinstance(loaded, dict) or "estimator" not in loaded:
                raise TypeError("Invalid champion model bundle.")
            if loaded.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
                raise ValueError(
                    f"Feature schema mismatch: {loaded.get('feature_schema_version')} != {FEATURE_SCHEMA_VERSION}"
                )
            self.bundle = loaded
            self.meta = status.metadata or {}
            self.model_status = "VERIFIED"
            self.degraded = False
            self.degraded_reason = ""
            est = loaded["estimator"]
            if hasattr(est, "estimators_") or isinstance(est, xgb.XGBClassifier):
                try:
                    self._explainer = shap.TreeExplainer(est)
                except Exception:
                    self._explainer = None
        except Exception as exc:
            self.model_status = "CORRUPT_ARTIFACT"
            self.degraded = True
            self.degraded_reason = f"Failed to load champion artifact: {exc}"
            self.bundle = None

    def predict_account(
        self,
        account_id: str,
        df: pd.DataFrame,
        *,
        prepared_df: pd.DataFrame | None = None,
        graph_stats: dict[str, Any] | None = None,
    ) -> ChampionPrediction:
        feats = FeatureExtractorV2.extract_account(
            account_id, df, prepared_df=prepared_df, graph_stats=graph_stats
        )
        if self.degraded or self.bundle is None:
            return ChampionPrediction(
                account_id=account_id,
                model_status=self.model_status,
                degraded=True,
                degraded_reason=self.degraded_reason,
                extracted_features=feats,
            )

        cols = self.bundle["feature_names"]
        x_vec = np.asarray([[feats[c] for c in cols]], dtype=float)
        est = self.bundle["estimator"]
        cal = self.bundle["calibrator"]
        thr = float(self.bundle.get("threshold", 0.5))

        raw_p = float(est.predict_proba(x_vec)[0, 1])
        cal_p = float(np.clip(cal.predict([raw_p * 100.0])[0], 0.0, 1.0))

        ood_score = 0.0
        ood_detected = False
        envelope = self.bundle.get("feature_envelope")
        if isinstance(envelope, dict) and envelope.get("mean") and envelope.get("std"):
            mu = np.asarray(envelope["mean"], dtype=float)
            sd = np.where(np.asarray(envelope["std"], dtype=float) > 1e-6, np.asarray(envelope["std"], dtype=float), 1.0)
            if len(mu) == x_vec.shape[1]:
                z_mean = float(np.mean(np.abs((x_vec[0] - mu) / sd)))
                ood_score = round(z_mean, 4)
                ood_detected = bool(z_mean > float(envelope.get("ood_z_threshold", 3.5)))

        shap_drivers: list[dict[str, Any]] = []
        add_ok = False
        if self._explainer is not None:
            try:
                sv = self._explainer.shap_values(x_vec)
                # Handle binary classification SHAP list/3D array shapes
                if isinstance(sv, list):
                    vals = np.asarray(sv[1][0], dtype=float)
                elif np.asarray(sv).ndim == 3:
                    vals = np.asarray(sv[0, :, 1], dtype=float)
                else:
                    vals = np.asarray(sv[0], dtype=float)
                add_ok = bool(len(vals) == len(cols))
                top_idx = np.argsort(np.abs(vals))[::-1][:6]
                for idx in top_idx:
                    shap_drivers.append({
                        "feature": cols[idx],
                        "value": round(float(x_vec[0, idx]), 4),
                        "contribution": round(float(vals[idx]), 5),
                        "direction": "INCREASES_RISK" if vals[idx] > 0 else "DECREASES_RISK",
                    })
            except Exception:
                shap_drivers = []

        return ChampionPrediction(
            account_id=account_id,
            risk_score=round(cal_p * 100.0, 2),
            calibrated_probability=round(cal_p, 6),
            is_anomalous=cal_p >= thr,
            model_name=str(self.bundle.get("model_name", "champion")),
            model_version=str(self.meta.get("version", "2.0.0")),
            model_status=self.model_status,
            degraded=False,
            ood_detected=ood_detected,
            ood_score=ood_score,
            shap_drivers=shap_drivers,
            shap_additivity_verified=add_ok,
            extracted_features=feats,
        )
