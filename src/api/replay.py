"""Replay feature store for point-in-time consistent scoring on cached test splits."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from src.data_loaders.base import chronological_split
from src.features.baf_features import add_baf_features
from src.features.ibm_aml_features import add_ibm_aml_tabular_features
from src.features.ieee_cis_features import (
    add_ieee_cis_point_in_time_features,
    fit_apply_ieee_entity_graph,
)
from src.features.paysim_features import add_paysim_features

ROOT = Path(__file__).resolve().parents[2]

LABEL_COL_BY_DATASET: dict[str, str] = {
    "baf": "fraud_bool",
    "ieee_cis": "isFraud",
    "paysim": "isFraud",
    "ibm_aml": "is_laundering",
}


def _to_python_scalar(val: Any) -> Any:
    if pd.isna(val):
        return None
    if hasattr(val, "item"):
        return val.item()
    return val


def _build_test_replay_df(dataset: str, cache_root: Path) -> pd.DataFrame:
    if dataset == "baf":
        df = pd.read_parquet(cache_root / "baf" / "base.parquet")
        test_df = df[df["month"] >= 7].reset_index(drop=True)
        feat_df, _, _ = add_baf_features(test_df)
        feat_df["replay_tx_id"] = [str(i) for i in range(len(feat_df))]
        return feat_df

    if dataset == "paysim":
        df = pd.read_parquet(cache_root / "paysim" / "paysim_safe.parquet")
        df = df.sort_values("step", kind="mergesort").reset_index(drop=True)
        feat_df, _, _ = add_paysim_features(df, mode="realtime")
        split = chronological_split(feat_df, "step", 0.70, 0.15)
        test_df = split.test.reset_index(drop=True)
        test_df["replay_tx_id"] = [str(i) for i in range(len(test_df))]
        return test_df

    if dataset == "ieee_cis":
        df = pd.read_parquet(cache_root / "ieee_cis" / "ieee_cis.parquet")
        df = df.sort_values("TransactionDT", kind="mergesort").reset_index(drop=True)
        feat_df, _, _ = add_ieee_cis_point_in_time_features(df)
        split = chronological_split(feat_df, "TransactionDT", 0.70, 0.15)
        _, _, te_df, _ = fit_apply_ieee_entity_graph(split.train, split.val, split.test)
        te_df = te_df.reset_index(drop=True)
        if "TransactionID" in te_df.columns:
            te_df["replay_tx_id"] = te_df["TransactionID"].astype(str)
        else:
            te_df["replay_tx_id"] = [str(i) for i in range(len(te_df))]
        return te_df

    if dataset == "ibm_aml":
        df = pd.read_parquet(cache_root / "ibm_aml" / "ibm_aml_hi_small.parquet")
        df = df.sort_values("timestamp_sec", kind="mergesort").reset_index(drop=True)
        feat_df, _, _ = add_ibm_aml_tabular_features(df)
        split = chronological_split(feat_df, "timestamp_sec", 0.70, 0.15)
        test_df = split.test.reset_index(drop=True)
        test_df["replay_tx_id"] = [str(i) for i in range(len(test_df))]
        return test_df

    raise ValueError(f"Unsupported replay dataset: {dataset}")


class ReplayFeatureStore:
    """Lazy-loading store of precomputed point-in-time test-split feature rows."""

    def __init__(self, cache_root: Path | None = None) -> None:
        self.cache_root = cache_root or (ROOT / "cache")
        self._frames: dict[str, pd.DataFrame] = {}
        self._index_maps: dict[str, dict[str, int]] = {}

    def _replay_parquet_path(self, dataset: str) -> Path:
        return self.cache_root / dataset / "replay_test.parquet"

    def get_frame(self, dataset: str) -> pd.DataFrame:
        if dataset in self._frames:
            return self._frames[dataset]

        pq_path = self._replay_parquet_path(dataset)
        if pq_path.is_file():
            df = pd.read_parquet(pq_path)
        else:
            df = _build_test_replay_df(dataset, self.cache_root)
            pq_path.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(pq_path, index=False)

        self._frames[dataset] = df
        if "replay_tx_id" in df.columns:
            self._index_maps[dataset] = {
                str(tx_id): pos for pos, tx_id in enumerate(df["replay_tx_id"].tolist())
            }
        else:
            self._index_maps[dataset] = {str(i): i for i in range(len(df))}
        return df

    def lookup_row(
        self,
        dataset: str,
        transaction_id: str | int | None = None,
        entity_key: str | None = None,
    ) -> dict[str, Any] | None:
        df = self.get_frame(dataset)
        if transaction_id is not None:
            key = str(transaction_id)
            pos = self._index_maps[dataset].get(key)
            if pos is None and key.isdigit() and int(key) < len(df):
                pos = int(key)
            if pos is not None:
                row = df.iloc[pos]
                return {k: _to_python_scalar(v) for k, v in row.to_dict().items()}

        if entity_key:
            for col in ("card1", "nameOrig", "from_account", "account_id"):
                if col in df.columns:
                    matches = df[df[col].astype(str) == str(entity_key)]
                    if not matches.empty:
                        row = matches.iloc[0]
                        return {k: _to_python_scalar(v) for k, v in row.to_dict().items()}
        return None

    def list_samples(self, dataset: str, limit: int = 8) -> list[dict[str, Any]]:
        df = self.get_frame(dataset)
        label_col = LABEL_COL_BY_DATASET.get(dataset)
        half = max(1, limit // 2)
        if label_col and label_col in df.columns:
            pos_rows = df[df[label_col] == 1].head(half)
            neg_rows = df[df[label_col] == 0].head(limit - len(pos_rows))
            sample_df = pd.concat([pos_rows, neg_rows], axis=0)
        else:
            sample_df = df.head(limit)

        out: list[dict[str, Any]] = []
        for idx, row in sample_df.iterrows():
            tx_id = str(row.get("replay_tx_id", idx))
            label = int(row[label_col]) if label_col and label_col in row else 0
            amount = None
            for amt_col in ("TransactionAmt", "amount", "amount_paid", "intended_balcon_amount"):
                if amt_col in row and pd.notna(row[amt_col]):
                    amount = float(row[amt_col])
                    break
            out.append(
                {
                    "transaction_id": tx_id,
                    "dataset": dataset,
                    "ground_truth_label": label,
                    "amount": amount,
                }
            )
        return out


@lru_cache(maxsize=1)
def get_replay_store() -> ReplayFeatureStore:
    return ReplayFeatureStore()
