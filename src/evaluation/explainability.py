"""SHAP explainability and calibration/drift plotting saved to reports/."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap

from src.utils.logging_utils import get_logger

logger = get_logger("aegis.explainability")


def compute_shap_summary(
    estimator: Any,
    x_sample: pd.DataFrame,
    feature_names: list[str],
    out_png: Path,
    top_n: int = 15,
) -> list[dict[str, Any]]:
    """Compute TreeSHAP (or Linear/Kernel fallback) global importances and save plot."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    x_mat = x_sample[feature_names].to_numpy(dtype=np.float32, copy=False)
    try:
        explainer = shap.TreeExplainer(estimator)
        shap_vals = explainer.shap_values(x_mat)
    except (RuntimeError, TypeError, ValueError):
        try:
            explainer = shap.Explainer(estimator, x_mat[: min(200, len(x_mat))])
            shap_vals = explainer(x_mat).values
        except (RuntimeError, TypeError, ValueError) as exc:
            logger.warning("SHAP summary skipped for %s: %s", type(estimator).__name__, exc)
            return []

    if isinstance(shap_vals, list):
        arr = np.asarray(shap_vals[-1], dtype=np.float64)
    elif getattr(shap_vals, "ndim", 2) == 3:
        arr = np.asarray(shap_vals[:, :, -1], dtype=np.float64)
    else:
        arr = np.asarray(shap_vals, dtype=np.float64)

    mean_abs = np.mean(np.abs(arr), axis=0)
    order = np.argsort(-mean_abs)[:top_n]
    top_rows = [
        {"feature": feature_names[i], "mean_abs_shap": round(float(mean_abs[i]), 6)}
        for i in order
    ]

    fig, ax = plt.subplots(figsize=(8, max(4, 0.35 * len(order))))
    names_rev = [feature_names[i] for i in reversed(order)]
    vals_rev = [float(mean_abs[i]) for i in reversed(order)]
    ax.barh(names_rev, vals_rev, color="#1ca38d")
    ax.set_xlabel("Mean |SHAP value|")
    ax.set_title(f"Top Feature Attribution ({out_png.stem})")
    fig.tight_layout()
    fig.savefig(out_png, dpi=140)
    plt.close(fig)
    return top_rows


def plot_calibration_curve(
    calibration_data: dict[str, list[float]],
    title: str,
    out_png: Path,
) -> None:
    """Save calibration reliability diagram to reports/."""
    prob_true = calibration_data.get("prob_true") or []
    prob_pred = calibration_data.get("prob_pred") or []
    if not prob_true or not prob_pred:
        return
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(5.5, 5.0))
    ax.plot([0, 1], [0, 1], "k--", lw=1, label="Perfect calibration")
    ax.plot(prob_pred, prob_true, "o-", color="#ee6f3e", label="Model")
    ax.set_xlabel("Mean predicted probability")
    ax.set_ylabel("Observed positive fraction")
    ax.set_title(title)
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def build_tree_explainer(estimator: Any) -> Any | None:
    """Construct a reusable SHAP TreeExplainer once at model load time."""
    try:
        return shap.TreeExplainer(estimator)
    except (RuntimeError, TypeError, ValueError):
        return None


def top_reasons_for_row(
    estimator: Any,
    row_df: pd.DataFrame,
    feature_names: list[str],
    top_k: int = 5,
    explainer: Any | None = None,
) -> list[dict[str, Any]]:
    """Return per-prediction top positive/negative feature attributions."""
    x_mat = row_df[feature_names].to_numpy(dtype=np.float32, copy=False)
    try:
        exp = explainer if explainer is not None else shap.TreeExplainer(estimator)
        sv = exp.shap_values(x_mat)
        if isinstance(sv, list):
            vec = np.asarray(sv[-1][0], dtype=np.float64)
        elif getattr(sv, "ndim", 2) == 3:
            vec = np.asarray(sv[0, :, -1], dtype=np.float64)
        else:
            vec = np.asarray(sv[0], dtype=np.float64)
    except (RuntimeError, TypeError, ValueError):
        # Linear / fallback coefficient * standardized magnitude approximation
        if hasattr(estimator, "coef_"):
            vec = np.asarray(estimator.coef_[0], dtype=np.float64) * x_mat[0]
        elif hasattr(estimator, "feature_importances_"):
            vec = np.asarray(estimator.feature_importances_, dtype=np.float64) * np.sign(x_mat[0])
        else:
            return []

    idx = np.argsort(-np.abs(vec))[:top_k]
    return [
        {
            "feature": feature_names[i],
            "value": round(float(x_mat[0, i]), 4),
            "shap_impact": round(float(vec[i]), 5),
        }
        for i in idx
    ]
