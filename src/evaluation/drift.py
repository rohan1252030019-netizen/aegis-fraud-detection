"""Population Stability Index (PSI) and Kolmogorov-Smirnov (KS) feature drift."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp


def compute_psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Compute Population Stability Index between reference and later window."""
    exp = expected[np.isfinite(expected)]
    act = actual[np.isfinite(actual)]
    if len(exp) < 20 or len(act) < 20:
        return 0.0
    quantiles = np.linspace(0.0, 1.0, bins + 1)
    edges = np.unique(np.quantile(exp, quantiles))
    if len(edges) < 3:
        return 0.0
    edges[0] = -np.inf
    edges[-1] = np.inf
    exp_counts, _ = np.histogram(exp, bins=edges)
    act_counts, _ = np.histogram(act, bins=edges)
    exp_pct = np.clip(exp_counts / max(1, len(exp)), 1e-6, None)
    act_pct = np.clip(act_counts / max(1, len(act)), 1e-6, None)
    return float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))


def compute_drift_report(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    numeric_cols: list[str],
    max_sample: int = 100_000,
) -> list[dict[str, Any]]:
    """Compute PSI + KS drift metrics for numeric features between train and test."""
    ref = train_df if len(train_df) <= max_sample else train_df.sample(max_sample, random_state=42)
    cur = test_df if len(test_df) <= max_sample else test_df.sample(max_sample, random_state=42)
    rows: list[dict[str, Any]] = []
    for col in numeric_cols:
        if col not in ref.columns or col not in cur.columns:
            continue
        r_vals = ref[col].to_numpy(dtype=np.float64, copy=False)
        c_vals = cur[col].to_numpy(dtype=np.float64, copy=False)
        r_fin = r_vals[np.isfinite(r_vals)]
        c_fin = c_vals[np.isfinite(c_vals)]
        if len(r_fin) < 20 or len(c_fin) < 20:
            continue
        psi = compute_psi(r_fin, c_fin)
        ks_stat, ks_p = ks_2samp(r_fin, c_fin)
        severity = "HIGH" if psi >= 0.25 else ("MODERATE" if psi >= 0.10 else "STABLE")
        rows.append(
            {
                "feature": col,
                "psi": round(float(psi), 4),
                "ks_stat": round(float(ks_stat), 4),
                "ks_pvalue": round(float(ks_p), 6),
                "severity": severity,
            }
        )
    rows.sort(key=lambda x: x["psi"], reverse=True)
    return rows
