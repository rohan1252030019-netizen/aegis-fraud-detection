"""Typed, Pandera-validated loader for IBM AML (HI-Small + LI-Small only) and Patterns.txt."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import pandera.pandas as pa

from src.data_loaders.base import downcast_numeric_and_cats, validate_dataframe
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.data_loaders.ibm_aml")

PATTERN_HEADER_RE = re.compile(r"^BEGIN LAUNDERING ATTEMPT\s*-\s*([^:]+)")

IBM_AML_SCHEMA = pa.DataFrameSchema(
    {
        "timestamp_sec": pa.Column(int, checks=pa.Check.ge(0), coerce=True),
        "from_account": pa.Column(str, coerce=True),
        "to_account": pa.Column(str, coerce=True),
        "amount_paid": pa.Column(float, checks=pa.Check.ge(0.0), coerce=True),
        "payment_format": pa.Column(str, coerce=True),
        "is_laundering": pa.Column(int, checks=pa.Check.isin([0, 1]), coerce=True),
    },
    strict=False,
)


def parse_patterns_file(path: Path) -> dict[tuple[str, str, str, str], str]:
    """Parse HI-Small_Patterns.txt / LI-Small_Patterns.txt into a laundering pattern lookup."""
    if not path.is_file():
        return {}
    mapping: dict[tuple[str, str, str, str], str] = {}
    current_pattern = "UNKNOWN"
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            m = PATTERN_HEADER_RE.match(line)
            if m:
                current_pattern = m.group(1).strip().upper()
                continue
            if line.startswith("END LAUNDERING ATTEMPT"):
                current_pattern = "UNKNOWN"
                continue
            parts = line.split(",")
            if len(parts) >= 11:
                ts = parts[0].strip()
                from_acct = f"{parts[1].strip()}_{parts[2].strip()}"
                to_acct = f"{parts[3].strip()}_{parts[4].strip()}"
                amt_paid = parts[7].strip()
                mapping[(ts, from_acct, to_acct, amt_paid)] = current_pattern
    return mapping


def load_ibm_aml_small(
    raw_dir: Path = Path("data/raw/ibm_aml"),
    cache_dir: Path | None = Path("cache/ibm_aml"),
    *,
    variants: tuple[str, ...] = ("HI-Small", "LI-Small"),
    max_rows: int | None = None,
    validate: bool = True,
) -> pd.DataFrame:
    """Load IBM AML Small transactions + pattern labels (never Medium/Large)."""
    cache_key = "_".join(v.lower().replace("-", "_") for v in variants)
    cache_path = cache_dir / f"ibm_aml_{cache_key}.parquet" if cache_dir is not None else None
    if cache_path is not None and cache_path.is_file():
        df = pd.read_parquet(cache_path)
        if max_rows and len(df) > max_rows:
            df = df.iloc[:max_rows].reset_index(drop=True)
        return validate_dataframe(df, IBM_AML_SCHEMA) if validate else df

    frames: list[pd.DataFrame] = []
    for prefix in variants:
        trans_path = raw_dir / f"{prefix}_Trans.csv"
        pat_path = raw_dir / f"{prefix}_Patterns.txt"
        if not trans_path.is_file():
            raise FileNotFoundError(f"Missing IBM AML Small file: {trans_path}")

        pat_map = parse_patterns_file(pat_path)
        df_part = pd.read_csv(
            trans_path,
            dtype={
                "From Bank": "string",
                "Account": "string",
                "To Bank": "string",
                "Account.1": "string",
                "Amount Received": "float32",
                "Receiving Currency": "category",
                "Amount Paid": "float32",
                "Payment Currency": "category",
                "Payment Format": "category",
                "Is Laundering": "int8",
            },
        )
        ts_str = df_part["Timestamp"].astype(str).str.strip()
        ts_dt = pd.to_datetime(ts_dt_raw := ts_str, format="%Y/%m/%d %H:%M", errors="coerce")
        fallback_mask = ts_dt.isna()
        if fallback_mask.any():
            ts_dt = ts_dt.fillna(pd.to_datetime(ts_dt_raw, errors="coerce"))
        ts_sec = (ts_dt.astype("int64") // 10**9).astype(np.int64)

        from_acct = (df_part["From Bank"].astype(str) + "_" + df_part["Account"].astype(str)).astype(str)
        to_acct = (df_part["To Bank"].astype(str) + "_" + df_part["Account.1"].astype(str)).astype(str)

        # Match Patterns.txt for laundering rows without allocating dicts for all 12M normal rows.
        pattern_col = np.full(len(df_part), "NORMAL", dtype=object)
        laund_idx = np.where(df_part["Is Laundering"].to_numpy() == 1)[0]
        if len(laund_idx) > 0 and pat_map:
            amt_strs = df_part["Amount Paid"].iloc[laund_idx].map(lambda v: f"{float(v):.2f}")
            for i_pos, amt_s in zip(laund_idx, amt_strs, strict=False):
                key = (ts_str.iat[i_pos], from_acct.iat[i_pos], to_acct.iat[i_pos], amt_s)
                pattern_col[i_pos] = pat_map.get(key, "UNLISTED_LAUNDERING")
        elif len(laund_idx) > 0:
            pattern_col[laund_idx] = "UNLISTED_LAUNDERING"

        clean = pd.DataFrame(
            {
                "timestamp_sec": ts_sec,
                "from_account": pd.Series(from_acct, dtype="string"),
                "to_account": pd.Series(to_acct, dtype="string"),
                "amount_received": df_part["Amount Received"].astype(np.float32),
                "amount_paid": df_part["Amount Paid"].astype(np.float32),
                "receiving_currency": df_part["Receiving Currency"].astype("category"),
                "payment_currency": df_part["Payment Currency"].astype("category"),
                "payment_format": df_part["Payment Format"].astype("category"),
                "is_laundering": df_part["Is Laundering"].astype(np.int8),
                "variant": pd.Series(prefix, index=df_part.index, dtype="category"),
                "pattern_type": pd.Series(pattern_col, dtype="category"),
            }
        )
        frames.append(clean)
        del df_part

    df = pd.concat(frames, ignore_index=True).sort_values("timestamp_sec", kind="mergesort").reset_index(drop=True)
    df = downcast_numeric_and_cats(
        df,
        cat_cols=("receiving_currency", "payment_currency", "payment_format", "variant", "pattern_type"),
        exclude_cols=("timestamp_sec", "is_laundering"),
    )
    if validate:
        df = validate_dataframe(df, IBM_AML_SCHEMA)

    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache_path, index=False)
        logger.info("Cached IBM AML Small to %s (%d rows)", cache_path, len(df))

    if max_rows and len(df) > max_rows:
        df = df.iloc[:max_rows].reset_index(drop=True)
    return df
