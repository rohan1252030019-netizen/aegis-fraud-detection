"""Point-in-time tabular features and account graph builder for IBM AML Small."""
from __future__ import annotations

import numpy as np
import pandas as pd


def add_ibm_aml_tabular_features(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Compute strictly past-only transaction velocity, currency, and pass-through features."""
    out = df.sort_values("timestamp_sec", kind="mergesort").reset_index(drop=True)
    amt_paid = out["amount_paid"].to_numpy(dtype=np.float32)
    amt_recv = out["amount_received"].to_numpy(dtype=np.float32)
    ts = out["timestamp_sec"].to_numpy(dtype=np.float64)

    out["amount_paid_log1p"] = np.log1p(np.maximum(amt_paid, 0.0)).astype(np.float32)
    out["amount_recv_log1p"] = np.log1p(np.maximum(amt_recv, 0.0)).astype(np.float32)
    out["recv_to_paid_ratio"] = np.clip(amt_recv / (amt_paid + 1e-3), 0.0, 100.0).astype(np.float32)
    out["currency_mismatch_flag"] = (
        out["payment_currency"].astype(str) != out["receiving_currency"].astype(str)
    ).astype(np.float32)
    out["hour_of_day"] = ((ts / 3600.0) % 24.0).astype(np.float32)

    from_grp = out.groupby("from_account", sort=False, observed=False)
    from_cnt = from_grp.cumcount().to_numpy(dtype=np.float32)
    from_sum = from_grp["amount_paid"].cumsum().to_numpy(dtype=np.float64) - amt_paid
    from_prev_ts = from_grp["timestamp_sec"].shift(1).to_numpy(dtype=np.float64)
    from_mean = np.where(from_cnt > 0, from_sum / np.maximum(from_cnt, 1.0), amt_paid)

    out["from_prior_tx_count"] = from_cnt
    out["from_prior_amt_sum"] = from_sum.astype(np.float32)
    out["from_hours_since_last_tx"] = np.where(
        np.isnan(from_prev_ts), -1.0, (ts - from_prev_ts) / 3600.0
    ).astype(np.float32)
    out["from_amt_to_prior_mean"] = (amt_paid / (from_mean + 1.0)).astype(np.float32)

    to_grp = out.groupby("to_account", sort=False, observed=False)
    out["to_prior_in_count"] = to_grp.cumcount().to_numpy(dtype=np.float32)
    out["to_prior_in_sum"] = (to_grp["amount_received"].cumsum().to_numpy(dtype=np.float64) - amt_recv).astype(
        np.float32
    )

    num_cols = [
        "amount_paid",
        "amount_received",
        "amount_paid_log1p",
        "amount_recv_log1p",
        "recv_to_paid_ratio",
        "currency_mismatch_flag",
        "hour_of_day",
        "from_prior_tx_count",
        "from_prior_amt_sum",
        "from_hours_since_last_tx",
        "from_amt_to_prior_mean",
        "to_prior_in_count",
        "to_prior_in_sum",
    ]
    cat_cols = ["payment_format", "payment_currency", "receiving_currency", "variant"]
    return out, num_cols, cat_cols


def build_ibm_aml_account_graph(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
) -> dict[str, object]:
    """Build account graph with train-only node statistics and disjoint temporal masks."""
    all_accts = pd.Index(
        pd.concat(
            [
                train_df["from_account"].astype(str),
                train_df["to_account"].astype(str),
                val_df["from_account"].astype(str),
                val_df["to_account"].astype(str),
                test_df["from_account"].astype(str),
                test_df["to_account"].astype(str),
            ],
            ignore_index=True,
        ).unique()
    )
    n_nodes = len(all_accts)

    def _encode_edges(df_part: pd.DataFrame) -> np.ndarray:
        src = all_accts.get_indexer(df_part["from_account"].astype(str))
        dst = all_accts.get_indexer(df_part["to_account"].astype(str))
        return np.vstack([src.astype(np.int64), dst.astype(np.int64)])

    edge_train = _encode_edges(train_df)
    edge_all = np.hstack([edge_train, _encode_edges(val_df), _encode_edges(test_df)])

    # Node features computed STRICTLY from train_df only (zero future leakage).
    x = np.zeros((n_nodes, 8), dtype=np.float32)
    tr_src = edge_train[0]
    tr_dst = edge_train[1]
    tr_amt = train_df["amount_paid"].to_numpy(dtype=np.float32)

    out_deg = np.bincount(tr_src, minlength=n_nodes).astype(np.float32)
    in_deg = np.bincount(tr_dst, minlength=n_nodes).astype(np.float32)
    out_sum = np.bincount(tr_src, weights=tr_amt, minlength=n_nodes).astype(np.float32)
    in_sum = np.bincount(tr_dst, weights=tr_amt, minlength=n_nodes).astype(np.float32)

    x[:, 0] = np.log1p(out_deg)
    x[:, 1] = np.log1p(in_deg)
    x[:, 2] = np.log1p(np.maximum(out_sum, 0.0))
    x[:, 3] = np.log1p(np.maximum(in_sum, 0.0))
    x[:, 4] = np.clip(out_sum / (in_sum + 1.0), 0.0, 20.0)
    x[:, 5] = np.clip(in_deg / (out_deg + 1.0), 0.0, 20.0)
    x[:, 6] = np.log1p(np.abs(out_sum - in_sum))
    x[:, 7] = ((out_deg > 0) & (in_deg > 0)).astype(np.float32)

    # Disjoint account masks by first appearance split, labels from respective split.
    def _split_accts(df_part: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        s_idx = all_accts.get_indexer(df_part["from_account"].astype(str))
        d_idx = all_accts.get_indexer(df_part["to_account"].astype(str))
        present = np.zeros(n_nodes, dtype=bool)
        present[s_idx] = True
        present[d_idx] = True
        pos = np.zeros(n_nodes, dtype=np.int64)
        l_mask = df_part["is_laundering"].to_numpy(dtype=np.int64) == 1
        if np.any(l_mask):
            pos[s_idx[l_mask]] = 1
            pos[d_idx[l_mask]] = 1
        return present, pos

    tr_present, tr_pos = _split_accts(train_df)
    va_present, va_pos = _split_accts(val_df)
    te_present, te_pos = _split_accts(test_df)

    train_mask = tr_present
    val_mask = va_present & ~train_mask
    test_mask = te_present & ~train_mask & ~val_mask

    node_labels = np.zeros(n_nodes, dtype=np.int64)
    node_labels[train_mask] = tr_pos[train_mask]
    node_labels[val_mask] = va_pos[val_mask]
    node_labels[test_mask] = te_pos[test_mask]

    return {
        "node_features": x,
        "edge_index": edge_all,
        "edge_index_train": edge_train,
        "node_labels": node_labels,
        "train_mask": train_mask,
        "val_mask": val_mask,
        "test_mask": test_mask,
        "accounts": all_accts,
    }
