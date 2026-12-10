"""Typed, Pandera-validated loader for IEEE-CIS Fraud Detection (train split only)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.data_loaders.base import downcast_numeric_and_cats, validate_dataframe
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.data_loaders.ieee_cis")

IEEE_CATEGORICAL_COLS: tuple[str, ...] = (
    "ProductCD",
    "card4",
    "card6",
    "P_emaildomain",
    "R_emaildomain",
    "DeviceType",
    "DeviceInfo",
    "M1",
    "M2",
    "M3",
    "M4",
    "M5",
    "M6",
    "M7",
    "M8",
    "M9",
    "id_12",
    "id_15",
    "id_16",
    "id_23",
    "id_27",
    "id_28",
    "id_29",
    "id_30",
    "id_31",
    "id_33",
    "id_34",
    "id_35",
    "id_36",
    "id_37",
    "id_38",
)

IEEE_SCHEMA = pa.DataFrameSchema(
    {
        "TransactionID": pa.Column(int, checks=pa.Check.ge(1), coerce=True),
        "isFraud": pa.Column(int, checks=pa.Check.isin([0, 1]), coerce=True),
        "TransactionDT": pa.Column(int, checks=pa.Check.ge(0), coerce=True),
        "TransactionAmt": pa.Column(float, checks=pa.Check.ge(0.0), coerce=True),
    },
    strict=False,
)


def load_ieee_cis(
    raw_dir: Path = Path("data/raw/ieee_cis"),
    cache_dir: Path | None = Path("cache/ieee_cis"),
    *,
    validate: bool = True,
) -> pd.DataFrame:
    """Load and left-join train_transaction + train_identity with float32 downcasting."""
    cache_path = cache_dir / "ieee_cis.parquet" if cache_dir is not None else None
    if cache_path is not None and cache_path.is_file():
        df = pd.read_parquet(cache_path)
        return validate_dataframe(df, IEEE_SCHEMA) if validate else df

    tx_path = raw_dir / "train_transaction.csv"
    id_path = raw_dir / "train_identity.csv"
    if not tx_path.is_file() or not id_path.is_file():
        raise FileNotFoundError(f"IEEE-CIS files missing in {raw_dir}")

    tx = pd.read_csv(tx_path)
    idn = pd.read_csv(id_path)
    df = tx.merge(idn, on="TransactionID", how="left")
    del tx, idn

    obj_cols = [c for c in df.columns if df[c].dtype == object or str(df[c].dtype) == "string"]
    cat_cols = sorted(set(IEEE_CATEGORICAL_COLS).intersection(df.columns).union(obj_cols))
    df = downcast_numeric_and_cats(
        df,
        cat_cols=cat_cols,
        exclude_cols=("TransactionID", "isFraud", "TransactionDT"),
    )
    if validate:
        df = validate_dataframe(df, IEEE_SCHEMA)

    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache_path, index=False)
        logger.info("Cached IEEE-CIS to %s (%d rows, %d cols)", cache_path, len(df), df.shape[1])
    return df
