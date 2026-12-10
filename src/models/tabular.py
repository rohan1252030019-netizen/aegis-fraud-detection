"""Tabular fraud/mule classifiers with GPU support, Optuna tuning, and calibration."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
import optuna
import pandas as pd
import xgboost as xgb
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

from src.utils.logging_utils import get_logger

optuna.logging.set_verbosity(optuna.logging.WARNING)
logger = get_logger("aegis.models.tabular")


def _cuda_available() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except (ImportError, RuntimeError):
        return False


def _scale_pos_weight(y: np.ndarray) -> float:
    pos = float(np.sum(y == 1))
    neg = float(np.sum(y == 0))
    return max(1.0, neg / max(1.0, pos))


def _apply_train_resampling(
    x_train: pd.DataFrame,
    y_train: np.ndarray,
    strategy: str = "class_weight",
    seed: int = 42,
) -> tuple[pd.DataFrame, np.ndarray]:
    """Optional train-only random undersampling; default keeps full train with class weights."""
    if strategy != "undersample":
        return x_train, y_train
    rng = np.random.default_rng(seed)
    pos_idx = np.where(y_train == 1)[0]
    neg_idx = np.where(y_train == 0)[0]
    if len(pos_idx) == 0 or len(neg_idx) <= len(pos_idx) * 10:
        return x_train, y_train
    keep_neg = rng.choice(neg_idx, size=min(len(neg_idx), len(pos_idx) * 10), replace=False)
    idx = np.sort(np.concatenate([pos_idx, keep_neg]))
    return x_train.iloc[idx].reset_index(drop=True), y_train[idx]


def _predict_pos_proba(model: Any, x: pd.DataFrame | np.ndarray) -> np.ndarray:
    if hasattr(model, "predict_proba"):
        return np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
    return np.asarray(model.predict(x), dtype=np.float64)


def train_tabular_model(
    model_name: str,
    x_train: pd.DataFrame,
    y_train: np.ndarray,
    x_val: pd.DataFrame,
    y_val: np.ndarray,
    *,
    seed: int = 42,
    optuna_trials: int = 0,
    optuna_timeout_sec: int = 120,
    imbalance_strategy: str = "class_weight",
    max_rf_samples: int = 300_000,
    calibrate: bool = True,
) -> dict[str, Any]:
    """Fit a tabular model on train, tune on val, and optionally calibrate on val."""
    x_tr, y_tr = _apply_train_resampling(x_train, y_train, strategy=imbalance_strategy, seed=seed)
    spw = _scale_pos_weight(y_tr)
    use_cuda = _cuda_available()
    device_used = "cpu"
    best_params: dict[str, Any] = {}

    if model_name == "logistic_regression":
        est = LogisticRegression(
            max_iter=400,
            class_weight="balanced",
            solver="lbfgs",
            C=1.0,
        )
        est.fit(x_tr, y_tr)

    elif model_name == "random_forest":
        if len(x_tr) > max_rf_samples:
            rng = np.random.default_rng(seed)
            pos_idx = np.where(y_tr == 1)[0]
            neg_idx = np.where(y_tr == 0)[0]
            n_neg = max(1, max_rf_samples - len(pos_idx))
            keep_neg = rng.choice(neg_idx, size=min(len(neg_idx), n_neg), replace=False)
            idx = np.sort(np.concatenate([pos_idx, keep_neg]))
            x_rf, y_rf = x_tr.iloc[idx], y_tr[idx]
            logger.info("Subsampled RandomForest train to %d rows for 16GB RAM budget.", len(x_rf))
        else:
            x_rf, y_rf = x_tr, y_tr
        est = RandomForestClassifier(
            n_estimators=160,
            max_depth=14,
            min_samples_leaf=5,
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=seed,
        )
        est.fit(x_rf, y_rf)

    elif model_name == "lightgbm":
        # Extreme scale_pos_weight (>50) with binary_logloss early stopping collapses LightGBM at iter ~1.
        # Optimize PR-AUC (average_precision) directly, enable bagging (subsample_freq=1), and stabilize leaves.
        base_spw = min(spw, 50.0)

        def _fit_lgb(params: dict[str, Any]) -> lgb.LGBMClassifier:
            clf = lgb.LGBMClassifier(
                n_estimators=params.get("n_estimators", 700),
                learning_rate=params.get("learning_rate", 0.04),
                num_leaves=params.get("num_leaves", 63),
                subsample=params.get("subsample", 0.8),
                subsample_freq=1,
                colsample_bytree=params.get("colsample_bytree", 0.8),
                min_child_samples=params.get("min_child_samples", 50),
                reg_lambda=params.get("reg_lambda", 2.0),
                scale_pos_weight=params.get("scale_pos_weight", base_spw),
                metric="average_precision",
                random_state=seed,
                n_jobs=-1,
                verbose=-1,
            )
            clf.fit(
                x_tr,
                y_tr,
                eval_set=[(x_val, y_val)],
                eval_metric="average_precision",
                callbacks=[lgb.early_stopping(50, verbose=False)],
            )
            return clf

        if optuna_trials > 0:
            def _obj_lgb(trial: optuna.Trial) -> float:
                p = {
                    "n_estimators": trial.suggest_int("n_estimators", 400, 900),
                    "learning_rate": trial.suggest_float("learning_rate", 0.02, 0.08, log=True),
                    "num_leaves": trial.suggest_int("num_leaves", 31, 127),
                    "subsample": trial.suggest_float("subsample", 0.70, 0.95),
                    "colsample_bytree": trial.suggest_float("colsample_bytree", 0.65, 0.95),
                    "min_child_samples": trial.suggest_int("min_child_samples", 25, 120),
                    "reg_lambda": trial.suggest_float("reg_lambda", 0.5, 10.0, log=True),
                    "scale_pos_weight": trial.suggest_float("scale_pos_weight", 1.0, max(2.0, min(spw, 60.0)), log=True),
                }
                clf = _fit_lgb(p)
                return float(average_precision_score(y_val, _predict_pos_proba(clf, x_val)))

            study = optuna.create_study(
                direction="maximize",
                sampler=optuna.samplers.TPESampler(seed=seed),
            )
            study.optimize(_obj_lgb, n_trials=optuna_trials, timeout=max(optuna_timeout_sec, 180))
            best_params = dict(study.best_params)

        est = _fit_lgb(best_params)

    elif model_name == "xgboost":
        device_used = "cuda" if use_cuda else "cpu"

        def _fit_xgb(params: dict[str, Any], dev: str) -> xgb.XGBClassifier:
            clf = xgb.XGBClassifier(
                n_estimators=params.get("n_estimators", 500),
                learning_rate=params.get("learning_rate", 0.05),
                max_depth=params.get("max_depth", 7),
                subsample=params.get("subsample", 0.8),
                colsample_bytree=params.get("colsample_bytree", 0.8),
                reg_lambda=params.get("reg_lambda", 2.0),
                scale_pos_weight=spw,
                tree_method="hist",
                device=dev,
                eval_metric="aucpr",
                early_stopping_rounds=30,
                random_state=seed,
                n_jobs=-1,
            )
            clf.fit(x_tr, y_tr, eval_set=[(x_val, y_val)], verbose=False)
            return clf

        if optuna_trials > 0:
            def _obj_xgb(trial: optuna.Trial) -> float:
                p = {
                    "n_estimators": trial.suggest_int("n_estimators", 250, 700),
                    "learning_rate": trial.suggest_float("learning_rate", 0.02, 0.12, log=True),
                    "max_depth": trial.suggest_int("max_depth", 4, 9),
                    "subsample": trial.suggest_float("subsample", 0.65, 0.95),
                    "colsample_bytree": trial.suggest_float("colsample_bytree", 0.65, 0.95),
                    "reg_lambda": trial.suggest_float("reg_lambda", 0.5, 10.0, log=True),
                }
                try:
                    clf = _fit_xgb(p, device_used)
                except (RuntimeError, ValueError):
                    clf = _fit_xgb(p, "cpu")
                return float(average_precision_score(y_val, _predict_pos_proba(clf, x_val)))

            study = optuna.create_study(
                direction="maximize",
                sampler=optuna.samplers.TPESampler(seed=seed),
            )
            study.optimize(_obj_xgb, n_trials=optuna_trials, timeout=optuna_timeout_sec)
            best_params = dict(study.best_params)

        try:
            est = _fit_xgb(best_params, device_used)
        except (RuntimeError, ValueError) as exc:
            logger.warning("XGBoost %s failed (%s); falling back to CPU.", device_used, exc)
            device_used = "cpu"
            est = _fit_xgb(best_params, "cpu")

    elif model_name == "catboost":
        from catboost import CatBoostClassifier

        device_used = "GPU" if use_cuda else "CPU"

        def _fit_cb(dev: str) -> CatBoostClassifier:
            clf = CatBoostClassifier(
                iterations=500,
                learning_rate=0.06,
                depth=7,
                scale_pos_weight=spw,
                eval_metric="PRAUC",
                task_type=dev,
                random_seed=seed,
                verbose=False,
            )
            clf.fit(x_tr, y_tr, eval_set=(x_val, y_val), early_stopping_rounds=30, verbose=False)
            return clf

        try:
            est = _fit_cb(device_used)
        except (RuntimeError, ValueError) as exc:
            logger.warning("CatBoost %s failed (%s); falling back to CPU.", device_used, exc)
            device_used = "CPU"
            est = _fit_cb("CPU")
    else:
        raise ValueError(f"Unsupported tabular model: {model_name}")

    raw_val_prob = _predict_pos_proba(est, x_val)
    calibrator: IsotonicRegression | None = None
    if calibrate and len(np.unique(y_val)) >= 2:
        calibrator = IsotonicRegression(out_of_bounds="clip")
        calibrator.fit(raw_val_prob, y_val)

    return {
        "model": est,
        "calibrator": calibrator,
        "device": device_used.lower(),
        "best_params": best_params,
        "scale_pos_weight": float(spw),
    }


def predict_calibrated(bundle_model: dict[str, Any], x: pd.DataFrame) -> np.ndarray:
    """Predict calibrated fraud probability from a trained model bundle."""
    raw = _predict_pos_proba(bundle_model["model"], x)
    cal = bundle_model.get("calibrator")
    if cal is not None:
        return np.clip(np.asarray(cal.predict(raw), dtype=np.float64), 0.0, 1.0)
    return np.clip(raw, 0.0, 1.0)


def save_model_artifact(artifact: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, out_path, compress=3)
