"""Shared temporal splitting, downcasting, and Pandera validation helpers."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pandera.pandas as pa


@dataclass(frozen=True)
class TemporalSplit:
    train: pd.DataFrame
    val: pd.DataFrame
    test: pd.DataFrame


def downcast_numeric_and_cats(
    df: pd.DataFrame,
    cat_cols: Iterable[str] = (),
    exclude_cols: Iterable[str] = (),
) -> pd.DataFrame:
    """Downcast float64->float32, int64->int32 where safe, and low-card objects->category."""
    excluded = set(exclude_cols)
    cat_set = set(cat_cols)
    for col in df.columns:
        if col in excluded:
            continue
        dt = df[col].dtype
        if pd.api.types.is_float_dtype(dt):
            df[col] = df[col].astype(np.float32)
        elif pd.api.types.is_integer_dtype(dt):
            cmin, cmax = df[col].min(), df[col].max()
            if cmin >= -2_147_483_648 and cmax <= 2_147_483_647:
                df[col] = df[col].astype(np.int32)
        elif col in cat_set and (pd.api.types.is_object_dtype(dt) or pd.api.types.is_string_dtype(dt)):
            df[col] = df[col].astype("category")
    return df


def chronological_split(
    df: pd.DataFrame,
    time_col: str,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
) -> TemporalSplit:
    """Strictly time-ordered train/val/test split with non-overlapping boundaries."""
    if time_col not in df.columns:
        raise KeyError(f"Missing time column '{time_col}' for chronological split")
    ordered = df.sort_values(time_col, kind="mergesort").reset_index(drop=True)
    n = len(ordered)
    if n < 10:
        raise ValueError(f"Too few rows ({n}) for temporal split")

    t_vals = ordered[time_col].to_numpy()
    raw_train_end = int(n * train_frac)
    raw_val_end = int(n * (train_frac + val_frac))

    # Advance split boundary across identical timestamps so no timestamp straddles splits.
    t1 = t_vals[raw_train_end]
    train_end = int(np.searchsorted(t_vals, t1, side="left"))
    if train_end == 0:
        train_end = int(np.searchsorted(t_vals, t1, side="right"))

    t2 = t_vals[min(raw_val_end, n - 1)]
    val_end = int(np.searchsorted(t_vals, t2, side="left"))
    if val_end <= train_end:
        val_end = int(np.searchsorted(t_vals, t2, side="right"))
    if val_end >= n:
        val_end = max(train_end + 1, int(n * 0.85))

    train_df = ordered.iloc[:train_end].reset_index(drop=True)
    val_df = ordered.iloc[train_end:val_end].reset_index(drop=True)
    test_df = ordered.iloc[val_end:].reset_index(drop=True)
    assert_no_temporal_leakage(train_df, val_df, test_df, time_col)
    return TemporalSplit(train=train_df, val=val_df, test=test_df)


def assert_no_temporal_leakage(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
    time_col: str,
) -> None:
    """Assert strict chronological ordering across splits."""
    if not train_df.empty and not val_df.empty and train_df[time_col].max() > val_df[time_col].min():
        raise AssertionError("Temporal leakage detected: train max > val min")
    if not val_df.empty and not test_df.empty and val_df[time_col].max() > test_df[time_col].min():
        raise AssertionError("Temporal leakage detected: val max > test min")


def validate_dataframe(df: pd.DataFrame, schema: pa.DataFrameSchema) -> pd.DataFrame:
    """Validate DataFrame against a Pandera schema."""
    return schema.validate(df, lazy=True)
