"""AEGIS - Behavioral feature drift & distribution monitoring (PSI + KS test)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ml.behavioral.detector import BEHAVIORAL_FEATURES


def population_stability_index(
    expected: np.ndarray | list[float],
    actual: np.ndarray | list[float],
    *,
    bins: int = 10,
    eps: float = 1e-4,
) -> float:
    """Compute Population Stability Index (PSI) using quantile bins from ``expected``."""
    exp_arr = np.asarray(expected, dtype=float)
    act_arr = np.asarray(actual, dtype=float)
    exp_arr = exp_arr[np.isfinite(exp_arr)]
    act_arr = act_arr[np.isfinite(act_arr)]
    if exp_arr.size < 2 or act_arr.size < 2:
        return 0.0

    quantiles = np.linspace(0.0, 1.0, max(3, min(int(bins), max(3, exp_arr.size // 20))) + 1)
    edges = np.unique(np.quantile(exp_arr, quantiles))
    if len(edges) < 3:
        return 0.0
    edges[0] = -np.inf
    edges[-1] = np.inf

    exp_counts, _ = np.histogram(exp_arr, bins=edges)
    act_counts, _ = np.histogram(act_arr, bins=edges)

    exp_pct = np.clip(exp_counts / max(1, exp_counts.sum()), eps, 1.0)
    act_pct = np.clip(act_counts / max(1, act_counts.sum()), eps, 1.0)
    psi = float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))
    return round(max(0.0, psi), 6)


def two_sample_ks_statistic(
    expected: np.ndarray | list[float],
    actual: np.ndarray | list[float],
) -> float:
    """Compute Kolmogorov-Smirnov D statistic between two continuous samples."""
    exp_arr = np.sort(np.asarray(expected, dtype=float))
    act_arr = np.sort(np.asarray(actual, dtype=float))
    exp_arr = exp_arr[np.isfinite(exp_arr)]
    act_arr = act_arr[np.isfinite(act_arr)]
    if exp_arr.size == 0 or act_arr.size == 0:
        return 0.0
    grid = np.sort(np.concatenate([exp_arr, act_arr]))
    cdf_exp = np.searchsorted(exp_arr, grid, side="right") / exp_arr.size
    cdf_act = np.searchsorted(act_arr, grid, side="right") / act_arr.size
    return round(float(np.max(np.abs(cdf_exp - cdf_act))), 6)


def assess_feature_drift(
    baseline_df: pd.DataFrame,
    current_df: pd.DataFrame,
    *,
    features: list[str] | None = None,
    psi_warning: float = 0.10,
    psi_critical: float = 0.25,
) -> dict[str, Any]:
    """Compare baseline vs live account feature frames with PSI and KS metrics."""
    cols = [c for c in (features or list(BEHAVIORAL_FEATURES)) if c in baseline_df.columns and c in current_df.columns]
    if len(baseline_df) < 10 or len(current_df) < 10 or not cols:
        return {
            "status": "INSUFFICIENT_DATA",
            "baseline_samples": int(len(baseline_df)),
            "current_samples": int(len(current_df)),
            "features": {},
            "alerts": [],
            "reason": "At least 10 samples in both baseline and current windows are required for drift estimation.",
        }

    feature_report: dict[str, Any] = {}
    alerts: list[dict[str, Any]] = []
    worst_psi = 0.0

    for col in cols:
        exp_vals = baseline_df[col].to_numpy(dtype=float)
        cur_vals = current_df[col].to_numpy(dtype=float)
        psi = population_stability_index(exp_vals, cur_vals)
        ks = two_sample_ks_statistic(exp_vals, cur_vals)
        worst_psi = max(worst_psi, psi)
        severity = "CRITICAL" if psi >= psi_critical else ("WARNING" if psi >= psi_warning else "STABLE")
        feature_report[col] = {
            "psi": psi,
            "ks_statistic": ks,
            "baseline_mean": round(float(np.nanmean(exp_vals)), 4),
            "current_mean": round(float(np.nanmean(cur_vals)), 4),
            "severity": severity,
        }
        if severity != "STABLE":
            alerts.append({"feature": col, "severity": severity, "psi": psi, "ks_statistic": ks})

    overall = (
        "DRIFT_DETECTED"
        if any(a["severity"] == "CRITICAL" for a in alerts)
        else ("WARNING" if alerts else "STABLE")
    )
    return {
        "status": overall,
        "baseline_samples": int(len(baseline_df)),
        "current_samples": int(len(current_df)),
        "max_psi": worst_psi,
        "features": feature_report,
        "alerts": alerts,
    }
