"""AEGIS - Dataset provenance, split integrity & anti-leakage verification (Phase 4)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pandas as pd


def compute_file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_temporal_entity_split(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
    *,
    time_col: str = "timestamp",
    id_col: str = "transaction_id",
    sender_col: str = "sender_account_id",
    receiver_col: str = "receiver_account_id",
) -> dict[str, Any]:
    """Verify strict chronological split ordering and zero transaction overlap across splits."""
    errors: list[str] = []

    def _bounds(df: pd.DataFrame) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
        if df.empty or time_col not in df.columns:
            return None, None
        ts = pd.to_datetime(df[time_col], errors="coerce", utc=True).dropna()
        if ts.empty:
            return None, None
        return ts.min(), ts.max()

    tr_min, tr_max = _bounds(train_df)
    va_min, va_max = _bounds(val_df)
    te_min, te_max = _bounds(test_df)

    if tr_max is not None and va_min is not None and tr_max > va_min:
        errors.append(f"Train max timestamp ({tr_max}) exceeds validation min ({va_min}).")
    if va_max is not None and te_min is not None and va_max > te_min:
        errors.append(f"Validation max timestamp ({va_max}) exceeds test min ({te_min}).")

    tr_ids = set(train_df[id_col].astype(str)) if id_col in train_df.columns else set()
    va_ids = set(val_df[id_col].astype(str)) if id_col in val_df.columns else set()
    te_ids = set(test_df[id_col].astype(str)) if id_col in test_df.columns else set()
    tx_overlap = len(tr_ids & va_ids) + len(va_ids & te_ids) + len(tr_ids & te_ids)
    if tx_overlap > 0:
        errors.append(f"Found {tx_overlap} duplicate transaction_ids across splits.")

    def _entities(df: pd.DataFrame) -> set[str]:
        s = set()
        if sender_col in df.columns:
            s.update(df[sender_col].astype(str))
        if receiver_col in df.columns:
            s.update(df[receiver_col].astype(str))
        return s

    tr_ent, va_ent, te_ent = _entities(train_df), _entities(val_df), _entities(test_df)
    return {
        "valid": not errors,
        "errors": errors,
        "row_counts": {
            "train": int(len(train_df)),
            "validation": int(len(val_df)),
            "test": int(len(test_df)),
        },
        "windows": {
            "train": [tr_min.isoformat() if tr_min else None, tr_max.isoformat() if tr_max else None],
            "validation": [va_min.isoformat() if va_min else None, va_max.isoformat() if va_max else None],
            "test": [te_min.isoformat() if te_min else None, te_max.isoformat() if te_max else None],
        },
        "transaction_overlap_count": tx_overlap,
        "entity_overlap_train_test": len(tr_ent & te_ent),
        "entity_overlap_val_test": len(va_ent & te_ent),
    }


def dataset_file_manifest(name: str, path: str | Path, license_note: str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {
            "name": name,
            "path": str(p),
            "status": "NOT_PRESENT",
            "sha256": None,
            "size_bytes": 0,
            "license_note": license_note,
        }
    return {
        "name": name,
        "path": str(p),
        "status": "PRESENT",
        "sha256": compute_file_sha256(p),
        "size_bytes": p.stat().st_size,
        "license_note": license_note,
    }
