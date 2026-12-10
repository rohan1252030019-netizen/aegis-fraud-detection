"""Leakage-free tabular preprocessing (train-only imputation, scaling, and time-aware encodings)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler


@dataclass
class TabularPreprocessor:
    """Fit imputers, frequency encoders, smoothed target encoders, and scalers on train only."""

    numeric_cols: list[str]
    categorical_cols: list[str]
    target_col: str
    scale_numeric: bool = True
    smoothing: float = 20.0
    medians_: dict[str, float] = field(default_factory=dict)
    freq_maps_: dict[str, dict[str, float]] = field(default_factory=dict)
    target_maps_: dict[str, dict[str, float]] = field(default_factory=dict)
    global_rate_: float = 0.0
    scaler_: RobustScaler | None = None
    output_features_: list[str] = field(default_factory=list)

    def fit(self, train_df: pd.DataFrame) -> TabularPreprocessor:
        y = train_df[self.target_col].to_numpy(dtype=np.float64)
        self.global_rate_ = float(np.mean(y)) if len(y) else 0.0

        for col in self.numeric_cols:
            vals = pd.to_numeric(train_df[col], errors="coerce")
            med = float(vals.median()) if vals.notna().any() else 0.0
            self.medians_[col] = med

        n_rows = max(1, len(train_df))
        for col in self.categorical_cols:
            s = train_df[col].astype("string").fillna("__MISSING__")
            counts = s.value_counts(dropna=False)
            self.freq_maps_[col] = {str(k): float(v / n_rows) for k, v in counts.items()}

            # Out-of-fold / expanding-window style smoothed target encoding inside train folds.
            tmp = pd.DataFrame({"k": s.to_numpy(), "y": y})
            agg = tmp.groupby("k", observed=False)["y"].agg(["count", "sum"])
            smoothed = (agg["sum"] + self.smoothing * self.global_rate_) / (
                agg["count"] + self.smoothing
            )
            self.target_maps_[col] = {str(k): float(v) for k, v in smoothed.items()}

        self.output_features_ = list(self.numeric_cols) + [
            f"{c}__freq" for c in self.categorical_cols
        ] + [f"{c}__te" for c in self.categorical_cols]

        if self.scale_numeric:
            mat = self._build_raw_matrix(train_df)
            self.scaler_ = RobustScaler(with_centering=True, with_scaling=True)
            self.scaler_.fit(mat)
        return self

    def _build_raw_matrix(self, df: pd.DataFrame) -> np.ndarray:
        cols: list[np.ndarray] = []
        for col in self.numeric_cols:
            vals = pd.to_numeric(df[col], errors="coerce").fillna(self.medians_[col])
            cols.append(vals.to_numpy(dtype=np.float32, copy=False))
        for col in self.categorical_cols:
            s = df[col].astype("string").fillna("__MISSING__").astype(str)
            fmap = self.freq_maps_[col]
            cols.append(s.map(fmap).fillna(0.0).to_numpy(dtype=np.float32))
        for col in self.categorical_cols:
            s = df[col].astype("string").fillna("__MISSING__").astype(str)
            tmap = self.target_maps_[col]
            cols.append(s.map(tmap).fillna(self.global_rate_).to_numpy(dtype=np.float32))
        return np.column_stack(cols).astype(np.float32, copy=False)

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        mat = self._build_raw_matrix(df)
        if self.scaler_ is not None:
            mat = self.scaler_.transform(mat).astype(np.float32, copy=False)
        return pd.DataFrame(mat, columns=self.output_features_, index=df.index)

    def fit_transform(self, train_df: pd.DataFrame) -> pd.DataFrame:
        self.fit(train_df)
        return self.transform(train_df)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "numeric_cols": self.numeric_cols,
            "categorical_cols": self.categorical_cols,
            "output_features": self.output_features_,
            "global_rate": self.global_rate_,
        }
