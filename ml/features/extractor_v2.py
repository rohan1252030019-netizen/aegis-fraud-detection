"""
AEGIS — Causal Feature Engineering Pipeline V2

Guarantees:
1. Strict Causality (No Future Leakage):
   When `as_of` is supplied (either globally or per-account), ONLY transactions with
   `timestamp <= as_of` are used for transaction, temporal, account, and graph features.
2. Training-Serving Parity:
   Both batch (`extract_batch`) and single-account (`extract_account`) paths execute
   identical pure-array feature functions.
3. No Forbidden Features:
   Excludes account/tx/device raw identifiers, post-tx simulator balance columns,
   and dataset generation tags.
4. Versioned Schema (`FEATURE_SCHEMA_VERSION = "2.0.0"`).
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import hashlib
import json
from typing import Any, Mapping, Sequence

import networkx as nx
import numpy as np
import pandas as pd

from ml.features.p0_signals import (
    FEATURE_NAMES_V2_1_EXTRA,
    OPTIONAL_TELEMETRY_COLUMNS,
    P0Config,
    build_shared_ip_context,
    compute_account_p0_signals,
)
from ml.features.p1_p2_signals import (
    FEATURE_NAMES_P1_P2,
    build_p1_p2_batch_context,
    compute_account_p1_p2_signals,
)

FEATURE_SCHEMA_VERSION = "2.0.0"
FEATURE_SCHEMA_VERSION_V2_1 = "2.1.0"
FEATURE_SCHEMA_VERSION_V2_2 = "2.2.0"

# Excluded columns that must never enter model feature vectors
FORBIDDEN_FEATURE_COLUMNS = frozenset({
    "transaction_id",
    "sender_account_id",
    "receiver_account_id",
    "device_id",
    "oldbalanceOrg",
    "newbalanceOrig",
    "oldbalanceDest",
    "newbalanceDest",
    "isFraud",
    "is_fraud",
    "is_laundering",
    "isFlaggedFraud",
    "archetype",
    "label",
})

FEATURE_NAMES_V2: tuple[str, ...] = (
    # 1. Transaction & Amount Distribution (14)
    "tx_count",
    "send_count",
    "recv_count",
    "avg_amount",
    "median_amount",
    "amount_std",
    "amount_cv",
    "iqr_amount",
    "max_amount",
    "max_amount_ratio",
    "log_amount_mean",
    "round_amount_ratio",
    "near_threshold_ratio",
    "repeated_amount_ratio",
    # 2. Account-Level & Passthrough Structure (14)
    "total_sent",
    "total_recv",
    "net_flow",
    "send_recv_ratio",
    "passthrough_closeness",
    "rapid_passthrough_1h_count",
    "rapid_passthrough_24h_count",
    "unique_senders",
    "unique_receivers",
    "unique_counterparties",
    "counterparty_hhi",
    "reciprocity_ratio",
    "active_duration_hrs",
    "shared_device_accounts",
    # 3. Temporal Rolling Windows & Burstiness (12)
    "tx_velocity_per_day",
    "tx_velocity_per_hour",
    "inter_tx_min_sec",
    "inter_tx_median_sec",
    "inter_tx_cv",
    "rolling_max_1h_count",
    "rolling_max_24h_count",
    "rolling_max_1h_sum",
    "rolling_max_24h_sum",
    "burst_concentration_1h",
    "weekend_tx_ratio",
    "night_tx_ratio",
    # 4. Graph & Structural Features (12)
    "graph_in_degree",
    "graph_out_degree",
    "degree_asymmetry",
    "weighted_in_degree",
    "weighted_out_degree",
    "in_repeat_ratio",
    "out_repeat_ratio",
    "pagerank",
    "local_clustering",
    "cycle_3plus_count",
    "cycle_2_reciprocal_count",
    "avg_neighbor_degree",
)

FEATURE_NAMES_V2_1: tuple[str, ...] = FEATURE_NAMES_V2 + FEATURE_NAMES_V2_1_EXTRA
FEATURE_NAMES_V2_2: tuple[str, ...] = FEATURE_NAMES_V2_1 + FEATURE_NAMES_P1_P2

# Common internal reporting / review tiers (used strictly as proximity ratio, never binary truth)
_REPORTING_TIERS = np.array(
    [5_000.0, 10_000.0, 20_000.0, 25_000.0, 40_000.0, 50_000.0, 60_000.0, 100_000.0],
    dtype=float,
)


def feature_schema_digest() -> str:
    payload = json.dumps(
        {"version": FEATURE_SCHEMA_VERSION, "features": list(FEATURE_NAMES_V2)},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def v2_1_feature_schema_digest() -> str:
    payload = json.dumps(
        {"version": FEATURE_SCHEMA_VERSION_V2_1, "features": list(FEATURE_NAMES_V2_1)},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _rolling_max_window(ts_sec: np.ndarray, values: np.ndarray, window_sec: float) -> tuple[int, float]:
    """O(N) two-pointer sliding window maximum count & amount sum over sorted unix timestamps."""
    n = len(ts_sec)
    if n == 0:
        return 0, 0.0
    best_cnt = 1
    best_sum = float(values[0])
    cur_sum = 0.0
    left = 0
    for right in range(n):
        cur_sum += float(values[right])
        while ts_sec[right] - ts_sec[left] > window_sec:
            cur_sum -= float(values[left])
            left += 1
        cnt = right - left + 1
        if cnt > best_cnt:
            best_cnt = cnt
        if cur_sum > best_sum:
            best_sum = cur_sum
    return best_cnt, best_sum


def _rapid_passthrough_matches(
    recv_ts: np.ndarray,
    recv_amt: np.ndarray,
    send_ts: np.ndarray,
    send_amt: np.ndarray,
    max_gap_sec: float,
) -> int:
    """Count inbound transfers followed within `max_gap_sec` by an outbound transfer of similar magnitude."""
    if len(recv_ts) == 0 or len(send_ts) == 0:
        return 0
    matches = 0
    j = 0
    for i in range(len(recv_ts)):
        r_t = recv_ts[i]
        r_a = max(1e-6, recv_amt[i])
        while j < len(send_ts) and send_ts[j] < r_t:
            j += 1
        k = j
        while k < len(send_ts) and (send_ts[k] - r_t) <= max_gap_sec:
            ratio = send_amt[k] / r_a
            if 0.65 <= ratio <= 1.15:
                matches += 1
                break
            k += 1
    return matches


def _count_cycles_3plus(graph: nx.DiGraph, node: str, max_len: int = 5, budget: int = 200) -> int:
    """Count simple directed cycles of length >= 3 (explicitly ignoring 2-node reciprocal A<->B pairs)."""
    if node not in graph or graph.out_degree(node) == 0 or graph.in_degree(node) == 0:
        return 0
    found = 0
    expansions = 0

    def _dfs(curr: str, depth: int, visited: set[str]) -> None:
        nonlocal found, expansions
        if found >= 3 or expansions >= budget:
            return
        for nbr in graph.successors(curr):
            expansions += 1
            if expansions >= budget or found >= 3:
                return
            if nbr == node and depth >= 3:
                found += 1
            elif nbr not in visited and depth < max_len:
                visited.add(nbr)
                _dfs(nbr, depth + 1, visited)
                visited.remove(nbr)

    _dfs(node, 1, {node})
    return found


def _prepare_causal_frame(
    df: pd.DataFrame,
    as_of: datetime | None = None,
) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(
            columns=[
                "transaction_id",
                "sender_account_id",
                "receiver_account_id",
                "amount",
                "timestamp",
                *OPTIONAL_TELEMETRY_COLUMNS,
            ]
        )
    clean = df.copy()
    clean["ts"] = pd.to_datetime(clean["timestamp"], errors="coerce", utc=True)
    clean = clean.dropna(subset=["ts", "sender_account_id", "receiver_account_id"])
    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        clean = clean[clean["ts"] <= cutoff]
    clean["sender_account_id"] = clean["sender_account_id"].astype(str)
    clean["receiver_account_id"] = clean["receiver_account_id"].astype(str)
    clean["amount"] = pd.to_numeric(clean["amount"], errors="coerce").fillna(0.0).clip(lower=0.0)
    if "device_id" not in clean.columns:
        clean["device_id"] = ""
    else:
        clean["device_id"] = clean["device_id"].where(clean["device_id"].notna(), "").astype(str)
        clean.loc[clean["device_id"].str.lower().isin({"nan", "none", "null", "unknown"}), "device_id"] = ""
    if "transaction_id" not in clean.columns:
        clean["transaction_id"] = [f"ROW_{i}" for i in range(len(clean))]
    else:
        clean["transaction_id"] = clean["transaction_id"].astype(str)
    return clean.sort_values("ts", kind="mergesort").reset_index(drop=True)


def _build_causal_graph_stats(clean: pd.DataFrame) -> dict[str, Any]:
    """Build directed graph and precompute global centrality metrics once per causal snapshot."""
    G = nx.DiGraph()
    account_devices: dict[str, set[str]] = {}
    device_accounts: dict[str, set[str]] = {}

    if clean.empty:
        return {
            "graph": G,
            "pagerank": {},
            "clustering": {},
            "account_devices": account_devices,
            "device_accounts": device_accounts,
        }

    for row in clean.itertuples(index=False):
        u = row.sender_account_id
        v = row.receiver_account_id
        amt = float(row.amount)
        dev = row.device_id
        if G.has_edge(u, v):
            G[u][v]["weight"] += amt
            G[u][v]["count"] += 1
        else:
            G.add_edge(u, v, weight=amt, count=1)
        if dev:
            account_devices.setdefault(u, set()).add(dev)
            device_accounts.setdefault(dev, set()).add(u)

    try:
        pr = nx.pagerank(G, alpha=0.85, max_iter=50) if G.number_of_nodes() > 0 else {}
    except Exception:
        pr = {}
    try:
        clust = nx.clustering(G.to_undirected()) if G.number_of_nodes() > 0 else {}
    except Exception:
        clust = {}

    return {
        "graph": G,
        "pagerank": pr,
        "clustering": clust,
        "account_devices": account_devices,
        "device_accounts": device_accounts,
    }


def _compute_single_account(
    account_id: str,
    send_rows: pd.DataFrame,
    recv_rows: pd.DataFrame,
    graph_stats: dict[str, Any],
) -> dict[str, float]:
    """Pure computation of all 52 causal V2 features for one account."""
    if send_rows.empty and recv_rows.empty:
        return {name: 0.0 for name in FEATURE_NAMES_V2}

    acc_txs = pd.concat([send_rows, recv_rows], ignore_index=True).drop_duplicates(
        subset=["transaction_id"]
    )
    acc_txs = acc_txs.sort_values("ts", kind="mergesort")

    amounts = acc_txs["amount"].to_numpy(dtype=float)
    ts_series = acc_txs["ts"]
    ts_sec = (ts_series.astype("int64") // 10**9).to_numpy(dtype=float)

    n_total = len(acc_txs)
    n_send = len(send_rows)
    n_recv = len(recv_rows)

    avg_amt = float(np.mean(amounts))
    med_amt = float(np.median(amounts))
    std_amt = float(np.std(amounts, ddof=0)) if n_total > 1 else 0.0
    cv_amt = std_amt / avg_amt if avg_amt > 1e-6 else 0.0
    q75, q25 = np.percentile(amounts, [75, 25]) if n_total > 1 else (amounts[0], amounts[0])
    iqr_amt = float(q75 - q25)
    max_amt = float(np.max(amounts))
    max_ratio = max_amt / (avg_amt + 1.0)
    log_amt_mean = float(np.mean(np.log1p(amounts)))

    # Round amounts (divisible by 500 or 1000) and near-threshold proximity ratio
    round_ratio = float(np.mean((amounts >= 100.0) & ((amounts % 500.0) < 1.0)))
    # Proximity within [0.88, 0.999] below any reporting tier
    ratios_to_tiers = amounts[:, None] / _REPORTING_TIERS[None, :]
    near_tier_mask = np.any((ratios_to_tiers >= 0.88) & (ratios_to_tiers < 1.0), axis=1)
    near_threshold_ratio = float(np.mean(near_tier_mask))

    # Repeated exact or near-exact ($10 rounded bucket) amounts
    rounded_buckets = np.round(amounts / 10.0)
    bucket_counts = Counter(rounded_buckets.tolist())
    repeated_txs = sum(c for c in bucket_counts.values() if c >= 2)
    repeated_amount_ratio = float(repeated_txs / max(1, n_total))

    # Account flows
    s_amt = send_rows["amount"].to_numpy(dtype=float) if not send_rows.empty else np.empty(0)
    r_amt = recv_rows["amount"].to_numpy(dtype=float) if not recv_rows.empty else np.empty(0)
    s_ts = (send_rows["ts"].astype("int64") // 10**9).to_numpy(dtype=float) if not send_rows.empty else np.empty(0)
    r_ts = (recv_rows["ts"].astype("int64") // 10**9).to_numpy(dtype=float) if not recv_rows.empty else np.empty(0)

    total_sent = float(np.sum(s_amt))
    total_recv = float(np.sum(r_amt))
    net_flow = total_recv - total_sent
    send_recv_ratio = total_sent / (total_recv + 1.0)
    passthrough_closeness = (
        max(0.0, 1.0 - abs(total_sent - total_recv) / (total_sent + total_recv + 1.0))
        if (total_sent > 0 and total_recv > 0)
        else 0.0
    )

    rapid_1h = _rapid_passthrough_matches(r_ts, r_amt, s_ts, s_amt, 3600.0)
    rapid_24h = _rapid_passthrough_matches(r_ts, r_amt, s_ts, s_amt, 86400.0)

    senders_set = set(recv_rows["sender_account_id"].tolist()) if not recv_rows.empty else set()
    receivers_set = set(send_rows["receiver_account_id"].tolist()) if not send_rows.empty else set()
    senders_set.discard(account_id)
    receivers_set.discard(account_id)
    all_cp = senders_set.union(receivers_set)
    mutual_cp = senders_set.intersection(receivers_set)
    reciprocity_ratio = float(len(mutual_cp) / len(all_cp)) if all_cp else 0.0

    # Counterparty concentration (Herfindahl-Hirschman Index across counterparties)
    cp_list = (
        (recv_rows["sender_account_id"].tolist() if not recv_rows.empty else [])
        + (send_rows["receiver_account_id"].tolist() if not send_rows.empty else [])
    )
    cp_counts = Counter(cp for cp in cp_list if cp != account_id)
    total_cp_edges = sum(cp_counts.values())
    counterparty_hhi = (
        float(sum((c / total_cp_edges) ** 2 for c in cp_counts.values()))
        if total_cp_edges > 0
        else 0.0
    )

    duration_sec = max(60.0, float(ts_sec[-1] - ts_sec[0])) if n_total > 1 else 3600.0
    active_hrs = duration_sec / 3600.0
    vel_day = n_total / max(1.0 / 24.0, duration_sec / 86400.0)
    vel_hr = n_total / max(1.0, active_hrs)

    if n_total > 1:
        diffs = np.diff(ts_sec)
        inter_min = float(np.min(diffs))
        inter_med = float(np.median(diffs))
        inter_mean = float(np.mean(diffs))
        inter_std = float(np.std(diffs))
        inter_cv = inter_std / inter_mean if inter_mean > 1e-6 else 0.0
    else:
        inter_min = inter_med = inter_cv = 0.0

    max_1h_cnt, max_1h_sum = _rolling_max_window(ts_sec, amounts, 3600.0)
    max_24h_cnt, max_24h_sum = _rolling_max_window(ts_sec, amounts, 86400.0)
    burst_conc_1h = float(max_1h_cnt / max(1, n_total))

    weekdays = ts_series.dt.weekday.to_numpy()
    hours = ts_series.dt.hour.to_numpy()
    weekend_ratio = float(np.mean(weekdays >= 5))
    night_ratio = float(np.mean((hours >= 22) | (hours <= 5)))

    # Shared devices
    account_devices = graph_stats["account_devices"]
    device_accounts = graph_stats["device_accounts"]
    shared_accs: set[str] = set()
    for dev in account_devices.get(account_id, set()):
        shared_accs.update(device_accounts.get(dev, set()))
    shared_accs.discard(account_id)

    # Graph structural metrics
    G: nx.DiGraph = graph_stats["graph"]
    if account_id in G:
        in_edges = list(G.in_edges(account_id, data=True))
        out_edges = list(G.out_edges(account_id, data=True))
        g_in_deg = len(in_edges)
        g_out_deg = len(out_edges)
        deg_asym = (g_out_deg - g_in_deg) / (g_out_deg + g_in_deg + 1.0)
        w_in = float(sum(float(d.get("weight", 0.0)) for _, _, d in in_edges))
        w_out = float(sum(float(d.get("weight", 0.0)) for _, _, d in out_edges))
        in_txs = sum(int(d.get("count", 0)) for _, _, d in in_edges)
        out_txs = sum(int(d.get("count", 0)) for _, _, d in out_edges)
        in_rep = 1.0 - (g_in_deg / in_txs) if in_txs > 0 else 0.0
        out_rep = 1.0 - (g_out_deg / out_txs) if out_txs > 0 else 0.0
        pagerank_val = float(graph_stats["pagerank"].get(account_id, 0.0))
        clust_val = float(graph_stats["clustering"].get(account_id, 0.0))
        cycles_3plus = float(_count_cycles_3plus(G, account_id))
        cycle_2_recip = float(len(mutual_cp))
        neighbors = set(G.predecessors(account_id)).union(set(G.successors(account_id)))
        avg_nbr_deg = (
            float(np.mean([G.degree(n) for n in neighbors]))
            if neighbors
            else 0.0
        )
    else:
        g_in_deg = g_out_deg = 0
        deg_asym = w_in = w_out = in_rep = out_rep = 0.0
        pagerank_val = clust_val = cycles_3plus = cycle_2_recip = avg_nbr_deg = 0.0

    return {
        "tx_count": float(n_total),
        "send_count": float(n_send),
        "recv_count": float(n_recv),
        "avg_amount": round(avg_amt, 4),
        "median_amount": round(med_amt, 4),
        "amount_std": round(std_amt, 4),
        "amount_cv": round(cv_amt, 4),
        "iqr_amount": round(iqr_amt, 4),
        "max_amount": round(max_amt, 4),
        "max_amount_ratio": round(max_ratio, 4),
        "log_amount_mean": round(log_amt_mean, 4),
        "round_amount_ratio": round(round_ratio, 4),
        "near_threshold_ratio": round(near_threshold_ratio, 4),
        "repeated_amount_ratio": round(repeated_amount_ratio, 4),
        "total_sent": round(total_sent, 4),
        "total_recv": round(total_recv, 4),
        "net_flow": round(net_flow, 4),
        "send_recv_ratio": round(send_recv_ratio, 4),
        "passthrough_closeness": round(passthrough_closeness, 4),
        "rapid_passthrough_1h_count": float(rapid_1h),
        "rapid_passthrough_24h_count": float(rapid_24h),
        "unique_senders": float(len(senders_set)),
        "unique_receivers": float(len(receivers_set)),
        "unique_counterparties": float(len(all_cp)),
        "counterparty_hhi": round(counterparty_hhi, 4),
        "reciprocity_ratio": round(reciprocity_ratio, 4),
        "active_duration_hrs": round(active_hrs, 4),
        "shared_device_accounts": float(len(shared_accs)),
        "tx_velocity_per_day": round(vel_day, 4),
        "tx_velocity_per_hour": round(vel_hr, 4),
        "inter_tx_min_sec": round(inter_min, 2),
        "inter_tx_median_sec": round(inter_med, 2),
        "inter_tx_cv": round(inter_cv, 4),
        "rolling_max_1h_count": float(max_1h_cnt),
        "rolling_max_24h_count": float(max_24h_cnt),
        "rolling_max_1h_sum": round(max_1h_sum, 4),
        "rolling_max_24h_sum": round(max_24h_sum, 4),
        "burst_concentration_1h": round(burst_conc_1h, 4),
        "weekend_tx_ratio": round(weekend_ratio, 4),
        "night_tx_ratio": round(night_ratio, 4),
        "graph_in_degree": float(g_in_deg),
        "graph_out_degree": float(g_out_deg),
        "degree_asymmetry": round(deg_asym, 4),
        "weighted_in_degree": round(w_in, 4),
        "weighted_out_degree": round(w_out, 4),
        "in_repeat_ratio": round(in_rep, 4),
        "out_repeat_ratio": round(out_rep, 4),
        "pagerank": round(pagerank_val, 6),
        "local_clustering": round(clust_val, 4),
        "cycle_3plus_count": float(cycles_3plus),
        "cycle_2_reciprocal_count": float(cycle_2_recip),
        "avg_neighbor_degree": round(avg_nbr_deg, 4),
    }


class FeatureExtractorV2:
    """Reproducible, strictly causal Feature Engineering V2 pipeline."""

    schema_version = FEATURE_SCHEMA_VERSION
    feature_names = list(FEATURE_NAMES_V2)

    @staticmethod
    def extract_account(
        account_id: str,
        df: pd.DataFrame,
        *,
        as_of: datetime | None = None,
        prepared_df: pd.DataFrame | None = None,
        graph_stats: dict[str, Any] | None = None,
        include_v2_1: bool = False,
        include_p1_p2: bool = False,
        p0_config: P0Config | None = None,
        shared_ip_context: dict[str, tuple[int, int]] | None = None,
        p1_p2_context: dict[str, Any] | None = None,
    ) -> dict[str, float]:
        clean = prepared_df if prepared_df is not None else _prepare_causal_frame(df, as_of=as_of)
        if clean.empty:
            base_names = (
                FEATURE_NAMES_V2_2
                if include_p1_p2
                else (FEATURE_NAMES_V2_1 if include_v2_1 else FEATURE_NAMES_V2)
            )
            empty_feats = {name: 0.0 for name in base_names}
            if include_v2_1 or include_p1_p2:
                empty_feats["is_cold_start"] = 1.0
                empty_feats["probe_then_spike_ratio"] = 1.0
            return empty_feats
        stats = graph_stats if graph_stats is not None else _build_causal_graph_stats(clean)
        send_rows = clean[clean["sender_account_id"] == account_id]
        recv_rows = clean[clean["receiver_account_id"] == account_id]
        feats = _compute_single_account(account_id, send_rows, recv_rows, stats)
        acc_txs = None
        if include_v2_1 or include_p1_p2:
            cfg = p0_config or P0Config()
            ip_ctx = (
                shared_ip_context
                if shared_ip_context is not None
                else build_shared_ip_context(clean, cfg=cfg)
            )
            acc_txs = clean[
                (clean["sender_account_id"] == account_id)
                | (clean["receiver_account_id"] == account_id)
            ]
            p0 = compute_account_p0_signals(
                account_id,
                acc_txs,
                send_rows,
                recv_rows,
                as_of=as_of,
                cfg=cfg,
                shared_ip_stats=ip_ctx.get(account_id),
            )
            feats.update(p0["features"])
        if include_p1_p2:
            if acc_txs is None:
                acc_txs = clean[
                    (clean["sender_account_id"] == account_id)
                    | (clean["receiver_account_id"] == account_id)
                ]
            p1_ctx = (
                p1_p2_context
                if p1_p2_context is not None
                else build_p1_p2_batch_context(clean)
            )
            p1p2 = compute_account_p1_p2_signals(
                account_id,
                acc_txs,
                send_rows,
                recv_rows,
                as_of=as_of,
                batch_ctx=p1_ctx,
            )
            feats.update(p1p2["features"])
        return feats

    @staticmethod
    def extract_batch(
        df: pd.DataFrame,
        accounts: Sequence[str],
        *,
        as_of: datetime | None = None,
        per_account_cutoff: Mapping[str, datetime] | None = None,
        include_v2_1: bool = False,
        include_p1_p2: bool = False,
        p0_config: P0Config | None = None,
    ) -> pd.DataFrame:
        """Compute exact V2 (or V2.1 P0 / V2.2 P1-P2) features for a batch of accounts.

        If `per_account_cutoff` is provided, each account is strictly isolated to transactions
        at or before its own cutoff timestamp (eliminating cross-account future leaks).
        """
        cfg = p0_config or P0Config()
        want_v21 = bool(include_v2_1 or include_p1_p2)
        if per_account_cutoff:
            rows = []
            for acc in accounts:
                cutoff = per_account_cutoff.get(acc, as_of)
                clean_acc = _prepare_causal_frame(df, as_of=cutoff)
                stats_acc = _build_causal_graph_stats(clean_acc)
                s_rows = clean_acc[clean_acc["sender_account_id"] == acc]
                r_rows = clean_acc[clean_acc["receiver_account_id"] == acc]
                feat = _compute_single_account(acc, s_rows, r_rows, stats_acc)
                acc_txs = None
                if want_v21:
                    acc_txs = clean_acc[
                        (clean_acc["sender_account_id"] == acc)
                        | (clean_acc["receiver_account_id"] == acc)
                    ]
                    ip_ctx = build_shared_ip_context(clean_acc, cfg=cfg)
                    p0 = compute_account_p0_signals(
                        acc,
                        acc_txs,
                        s_rows,
                        r_rows,
                        as_of=cutoff,
                        cfg=cfg,
                        shared_ip_stats=ip_ctx.get(acc),
                    )
                    feat.update(p0["features"])
                if include_p1_p2:
                    if acc_txs is None:
                        acc_txs = clean_acc[
                            (clean_acc["sender_account_id"] == acc)
                            | (clean_acc["receiver_account_id"] == acc)
                        ]
                    p1_ctx = build_p1_p2_batch_context(clean_acc)
                    p1p2 = compute_account_p1_p2_signals(
                        acc,
                        acc_txs,
                        s_rows,
                        r_rows,
                        as_of=cutoff,
                        batch_ctx=p1_ctx,
                    )
                    feat.update(p1p2["features"])
                rows.append({"account_id": acc, **feat})
            return pd.DataFrame(rows)

        clean = _prepare_causal_frame(df, as_of=as_of)
        stats = _build_causal_graph_stats(clean)
        ip_ctx = build_shared_ip_context(clean, cfg=cfg) if want_v21 else None
        p1_ctx = build_p1_p2_batch_context(clean) if include_p1_p2 else None
        send_groups = {k: g for k, g in clean.groupby("sender_account_id", sort=False)}
        recv_groups = {k: g for k, g in clean.groupby("receiver_account_id", sort=False)}
        empty = clean.iloc[0:0]

        rows = []
        for acc in accounts:
            s_rows = send_groups.get(acc, empty)
            r_rows = recv_groups.get(acc, empty)
            feat = _compute_single_account(acc, s_rows, r_rows, stats)
            acc_txs = None
            if want_v21:
                if s_rows.empty:
                    acc_txs = r_rows
                elif r_rows.empty:
                    acc_txs = s_rows
                else:
                    acc_txs = clean.loc[s_rows.index.union(r_rows.index)]
                p0 = compute_account_p0_signals(
                    acc,
                    acc_txs,
                    s_rows,
                    r_rows,
                    as_of=as_of,
                    cfg=cfg,
                    shared_ip_stats=ip_ctx.get(acc) if ip_ctx else None,
                )
                feat.update(p0["features"])
            if include_p1_p2:
                if acc_txs is None:
                    acc_txs = clean.loc[s_rows.index.union(r_rows.index)] if not (s_rows.empty and r_rows.empty) else empty
                p1p2 = compute_account_p1_p2_signals(
                    acc,
                    acc_txs,
                    s_rows,
                    r_rows,
                    as_of=as_of,
                    batch_ctx=p1_ctx,
                )
                feat.update(p1p2["features"])
            rows.append({"account_id": acc, **feat})
        return pd.DataFrame(rows)


class FeatureExtractorV22(FeatureExtractorV2):
    """V2.2 Full Causal Extractor (V2 52 + P0 24 + P1/P2/Adversarial 27 = 103 features)."""

    schema_version = FEATURE_SCHEMA_VERSION_V2_2
    feature_names = list(FEATURE_NAMES_V2_2)

    @staticmethod
    def extract_account(
        account_id: str,
        df: pd.DataFrame,
        *,
        as_of: datetime | None = None,
        prepared_df: pd.DataFrame | None = None,
        graph_stats: dict[str, Any] | None = None,
        include_v2_1: bool = True,
        include_p1_p2: bool = True,
        p0_config: P0Config | None = None,
        shared_ip_context: dict[str, tuple[int, int]] | None = None,
        p1_p2_context: dict[str, Any] | None = None,
    ) -> dict[str, float]:
        return FeatureExtractorV2.extract_account(
            account_id,
            df,
            as_of=as_of,
            prepared_df=prepared_df,
            graph_stats=graph_stats,
            include_v2_1=include_v2_1,
            include_p1_p2=include_p1_p2,
            p0_config=p0_config,
            shared_ip_context=shared_ip_context,
            p1_p2_context=p1_p2_context,
        )

    @staticmethod
    def extract_batch(
        df: pd.DataFrame,
        accounts: Sequence[str],
        *,
        as_of: datetime | None = None,
        per_account_cutoff: Mapping[str, datetime] | None = None,
        include_v2_1: bool = True,
        include_p1_p2: bool = True,
        p0_config: P0Config | None = None,
    ) -> pd.DataFrame:
        return FeatureExtractorV2.extract_batch(
            df,
            accounts,
            as_of=as_of,
            per_account_cutoff=per_account_cutoff,
            include_v2_1=include_v2_1,
            include_p1_p2=include_p1_p2,
            p0_config=p0_config,
        )


class FeatureExtractorV21(FeatureExtractorV2):
    """Backward-compatible V2.1 Feature Extractor (52 V2 + 24 P0 signal features = 76)."""

    schema_version = FEATURE_SCHEMA_VERSION_V2_1
    feature_names = list(FEATURE_NAMES_V2_1)

    @staticmethod
    def extract_account(
        account_id: str,
        df: pd.DataFrame,
        *,
        as_of: datetime | None = None,
        prepared_df: pd.DataFrame | None = None,
        graph_stats: dict[str, Any] | None = None,
        include_v2_1: bool = True,
        p0_config: P0Config | None = None,
        shared_ip_context: dict[str, tuple[int, int]] | None = None,
    ) -> dict[str, float]:
        return FeatureExtractorV2.extract_account(
            account_id,
            df,
            as_of=as_of,
            prepared_df=prepared_df,
            graph_stats=graph_stats,
            include_v2_1=include_v2_1,
            p0_config=p0_config,
            shared_ip_context=shared_ip_context,
        )

    @staticmethod
    def extract_batch(
        df: pd.DataFrame,
        accounts: Sequence[str],
        *,
        as_of: datetime | None = None,
        per_account_cutoff: Mapping[str, datetime] | None = None,
        include_v2_1: bool = True,
        p0_config: P0Config | None = None,
    ) -> pd.DataFrame:
        return FeatureExtractorV2.extract_batch(
            df,
            accounts,
            as_of=as_of,
            per_account_cutoff=per_account_cutoff,
            include_v2_1=include_v2_1,
            p0_config=p0_config,
        )
