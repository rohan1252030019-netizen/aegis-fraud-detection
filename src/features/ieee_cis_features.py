"""Point-in-time velocity and entity-graph features for IEEE-CIS Fraud Detection."""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd


def _entity_keys(df: pd.DataFrame) -> pd.DataFrame:
    keys = pd.DataFrame(index=df.index)
    c1 = df["card1"].astype("string").fillna("?") if "card1" in df.columns else pd.Series("?", index=df.index)
    c2 = df["card2"].astype("string").fillna("?") if "card2" in df.columns else pd.Series("?", index=df.index)
    a1 = df["addr1"].astype("string").fillna("?") if "addr1" in df.columns else pd.Series("?", index=df.index)
    a2 = df["addr2"].astype("string").fillna("?") if "addr2" in df.columns else pd.Series("?", index=df.index)
    dt = df["DeviceType"].astype("string").fillna("?") if "DeviceType" in df.columns else pd.Series("?", index=df.index)
    di = df["DeviceInfo"].astype("string").fillna("?") if "DeviceInfo" in df.columns else pd.Series("?", index=df.index)
    em = df["P_emaildomain"].astype("string").fillna("?") if "P_emaildomain" in df.columns else pd.Series("?", index=df.index)

    keys["card_entity"] = ("C:" + c1 + "_" + c2).astype(str)
    keys["addr_entity"] = ("A:" + a1 + "_" + a2).astype(str)
    keys["device_entity"] = ("D:" + dt + "_" + di).astype(str)
    keys["email_entity"] = ("E:" + em).astype(str)
    return keys


def unknown_device_mask(df: pd.DataFrame) -> pd.Series:
    missing = []
    for field in ("DeviceType", "DeviceInfo"):
        if field in df:
            missing.append(df[field].isna() | df[field].isin(["", "?", "__MISSING__"]))
        else:
            missing.append(pd.Series(True, index=df.index))
    if not any(field in df for field in ("DeviceType", "DeviceInfo")) and "device_entity" in df:
        return df["device_entity"].eq("D:?_?")
    return missing[0] & missing[1]


def add_ieee_cis_point_in_time_features(
    df: pd.DataFrame, *, ignore_unknown_device_history: bool = False
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Compute strictly past-only card/device velocity features along TransactionDT."""
    out = df.sort_values("TransactionDT", kind="mergesort").reset_index(drop=True)
    keys = _entity_keys(out)
    for col in keys.columns:
        out[col] = keys[col]

    amt = out["TransactionAmt"].to_numpy(dtype=np.float32)
    dt = out["TransactionDT"].to_numpy(dtype=np.float32)
    out["tx_amt_log1p"] = np.log1p(np.maximum(amt, 0.0)).astype(np.float32)
    out["tx_hour_of_day"] = ((dt / 3600.0) % 24.0).astype(np.float32)

    grp = out.groupby("card_entity", sort=False, observed=False)
    prior_cnt = grp.cumcount().to_numpy(dtype=np.float32)
    prior_sum = grp["TransactionAmt"].cumsum().to_numpy(dtype=np.float64) - amt
    prev_dt = grp["TransactionDT"].shift(1).to_numpy(dtype=np.float32)
    prior_mean = np.where(prior_cnt > 0, prior_sum / np.maximum(prior_cnt, 1.0), amt)

    out["card_prior_tx_count"] = prior_cnt
    out["card_hours_since_last_tx"] = np.where(
        np.isnan(prev_dt), -1.0, (dt - prev_dt) / 3600.0
    ).astype(np.float32)
    out["card_amt_to_prior_mean"] = (amt / (prior_mean + 1.0)).astype(np.float32)

    dev_grp = out.groupby("device_entity", sort=False, observed=False)
    out["device_prior_tx_count"] = dev_grp.cumcount().to_numpy(dtype=np.float32)
    if ignore_unknown_device_history:
        out.loc[unknown_device_mask(out), "device_prior_tx_count"] = np.nan

    exclude = {
        "TransactionID",
        "isFraud",
        "TransactionDT",
        "card_entity",
        "addr_entity",
        "device_entity",
        "email_entity",
    }
    cat_cols = [
        c for c in out.columns if c not in exclude and str(out[c].dtype) in ("category", "object", "string", "str")
    ]
    num_cols = [c for c in out.columns if c not in exclude and c not in cat_cols]
    return out, num_cols, cat_cols


def fit_apply_ieee_entity_graph(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[str]]:
    """Build sparse entity graph ONLY on train split and map graph metrics to train/val/test."""
    graph = nx.Graph()
    card_s = train_df["card_entity"].astype(str)
    addr_s = train_df["addr_entity"].astype(str)
    dev_s = train_df["device_entity"].astype(str)
    em_s = train_df["email_entity"].astype(str)

    for c, a, d, e in zip(card_s, addr_s, dev_s, em_s, strict=False):
        if not a.endswith("?_?"):
            graph.add_edge(c, a)
        if not d.endswith("?_?"):
            graph.add_edge(c, d)
        if not e.endswith("?"):
            graph.add_edge(c, e)

    deg = dict(graph.degree())
    if graph.number_of_edges() > 0:
        try:
            pr = nx.pagerank(graph, max_iter=150, tol=1e-3)
        except nx.PowerIterationFailedConvergence:
            total_deg = max(1, sum(deg.values()))
            pr = {k: v / total_deg for k, v in deg.items()}
    else:
        pr = {}
    comp_size: dict[str, int] = {}
    for comp in nx.connected_components(graph):
        sz = len(comp)
        for node in comp:
            comp_size[node] = sz

    # Approximate betweenness on bounded high-degree nodes when graph is large
    btw: dict[str, float] = {}
    if graph.number_of_nodes() > 0:
        k_approx = min(64, graph.number_of_nodes())
        btw = nx.betweenness_centrality(graph, k=k_approx, seed=42)

    graph_cols = [
        "graph_card_degree",
        "graph_card_pagerank",
        "graph_card_comp_size",
        "graph_card_betweenness",
        "graph_device_degree",
        "graph_addr_degree",
    ]

    def _map_split(split_df: pd.DataFrame) -> pd.DataFrame:
        res = split_df.copy()
        res["graph_card_degree"] = res["card_entity"].map(deg).fillna(0.0).astype(np.float32)
        res["graph_card_pagerank"] = res["card_entity"].map(pr).fillna(0.0).astype(np.float32)
        res["graph_card_comp_size"] = res["card_entity"].map(comp_size).fillna(0.0).astype(np.float32)
        res["graph_card_betweenness"] = res["card_entity"].map(btw).fillna(0.0).astype(np.float32)
        res["graph_device_degree"] = res["device_entity"].map(deg).fillna(0.0).astype(np.float32)
        res["graph_addr_degree"] = res["addr_entity"].map(deg).fillna(0.0).astype(np.float32)
        return res

    return _map_split(train_df), _map_split(val_df), _map_split(test_df), graph_cols
