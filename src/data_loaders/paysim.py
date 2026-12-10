"""Typed, Pandera-validated loader for PaySim with leaky balance/flag columns dropped."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.data_loaders.base import downcast_numeric_and_cats, validate_dataframe
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.data_loaders.paysim")

# Only non-leaky raw columns are loaded; oldbalance*/newbalance* and isFlaggedFraud are dropped.
PAYSIM_SAFE_COLS: tuple[str, ...] = (
    "step",
    "type",
    "amount",
    "nameOrig",
    "nameDest",
    "isFraud",
)

PAYSIM_SCHEMA = pa.DataFrameSchema(
    {
        "step": pa.Column(int, checks=pa.Check.ge(1), coerce=True),
        "type": pa.Column(str, coerce=True),
        "amount": pa.Column(float, checks=pa.Check.ge(0.0), coerce=True),
        "nameOrig": pa.Column(str, coerce=True),
        "nameDest": pa.Column(str, coerce=True),
        "isFraud": pa.Column(int, checks=pa.Check.isin([0, 1]), coerce=True),
    },
    strict=False,
)


def load_paysim(
    raw_dir: Path = Path("data/raw/paysim"),
    cache_dir: Path | None = Path("cache/paysim"),
    *,
    validate: bool = True,
) -> pd.DataFrame:
    """Load PaySim CSV (or cached parquet), dropping leaky balance and flag columns."""
    cache_path = cache_dir / "paysim_safe.parquet" if cache_dir is not None else None
    if cache_path is not None and cache_path.is_file():
        df = pd.read_parquet(cache_path)
        return validate_dataframe(df, PAYSIM_SCHEMA) if validate else df

    csv_files = sorted(raw_dir.glob("PS_*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"No PaySim PS_*.csv found under {raw_dir}")

    df = pd.read_csv(
        csv_files[0],
        usecols=list(PAYSIM_SAFE_COLS),
        dtype={
            "step": "int32",
            "type": "category",
            "amount": "float32",
            "nameOrig": "string",
            "nameDest": "string",
            "isFraud": "int8",
        },
    )
    df = downcast_numeric_and_cats(df, cat_cols=("type",), exclude_cols=("isFraud", "step"))
    if validate:
        df = validate_dataframe(df, PAYSIM_SCHEMA)

    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache_path, index=False)
        logger.info("Cached PaySim safe dataset to %s (%d rows)", cache_path, len(df))
    return df
