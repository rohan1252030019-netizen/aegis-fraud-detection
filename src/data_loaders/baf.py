"""Typed, Pandera-validated loader for the NeurIPS 2022 Bank Account Fraud (BAF) suite."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.data_loaders.base import downcast_numeric_and_cats, validate_dataframe
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.data_loaders.baf")

BAF_COMMON_COLS: tuple[str, ...] = (
    "fraud_bool",
    "income",
    "name_email_similarity",
    "prev_address_months_count",
    "current_address_months_count",
    "customer_age",
    "days_since_request",
    "intended_balcon_amount",
    "payment_type",
    "zip_count_4w",
    "velocity_6h",
    "velocity_24h",
    "velocity_4w",
    "bank_branch_count_8w",
    "date_of_birth_distinct_emails_4w",
    "employment_status",
    "credit_risk_score",
    "email_is_free",
    "housing_status",
    "phone_home_valid",
    "phone_mobile_valid",
    "bank_months_count",
    "has_other_cards",
    "proposed_credit_limit",
    "foreign_request",
    "source",
    "session_length_in_minutes",
    "device_os",
    "keep_alive_session",
    "device_distinct_emails_8w",
    "device_fraud_count",
    "month",
)

BAF_CATEGORICAL_COLS: tuple[str, ...] = (
    "payment_type",
    "employment_status",
    "housing_status",
    "source",
    "device_os",
)

BAF_SCHEMA = pa.DataFrameSchema(
    {
        "fraud_bool": pa.Column(int, checks=pa.Check.isin([0, 1]), coerce=True),
        "income": pa.Column(float, checks=pa.Check.ge(0.0), coerce=True),
        "customer_age": pa.Column(int, checks=pa.Check.ge(0), coerce=True),
        "proposed_credit_limit": pa.Column(float, coerce=True),
        "velocity_6h": pa.Column(float, coerce=True),
        "velocity_24h": pa.Column(float, coerce=True),
        "velocity_4w": pa.Column(float, coerce=True),
        "payment_type": pa.Column(str, coerce=True),
        "employment_status": pa.Column(str, coerce=True),
        "housing_status": pa.Column(str, coerce=True),
        "source": pa.Column(str, coerce=True),
        "device_os": pa.Column(str, coerce=True),
        "month": pa.Column(int, checks=pa.Check.in_range(0, 12), coerce=True),
    },
    strict=False,
)


def load_baf_variant(
    variant: str = "Base",
    raw_dir: Path = Path("data/raw/baf"),
    cache_dir: Path | None = Path("cache/baf"),
    *,
    validate: bool = True,
) -> pd.DataFrame:
    """Load a BAF variant CSV (or parquet cache) with downcasting and schema validation."""
    safe_key = variant.lower().replace(" ", "_")
    cache_path = cache_dir / f"{safe_key}.parquet" if cache_dir is not None else None
    if cache_path is not None and cache_path.is_file():
        df = pd.read_parquet(cache_path)
        return validate_dataframe(df, BAF_SCHEMA) if validate else df

    csv_path = raw_dir / f"{variant}.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(f"BAF variant file not found: {csv_path}")

    # Load common 32 columns so Base and Variants I-V (incl. 34-col III & V) align cleanly.
    df = pd.read_csv(csv_path, usecols=list(BAF_COMMON_COLS))
    df = downcast_numeric_and_cats(
        df,
        cat_cols=BAF_CATEGORICAL_COLS,
        exclude_cols=("fraud_bool", "month"),
    )
    if validate:
        df = validate_dataframe(df, BAF_SCHEMA)

    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache_path, index=False)
        logger.info("Cached BAF %s to %s (%d rows)", variant, cache_path, len(df))
    return df
