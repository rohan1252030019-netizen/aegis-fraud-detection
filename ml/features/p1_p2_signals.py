"""AEGIS — P1, P2 & Adversarial Causal Signal Engine (V2.2 Extensions).

Implements:
- P1: F4 (SIM-swap night cashout), F6 (Co-beneficiary syndicate), F7 (Sub-2000 micro-smurfing),
      F8 (FX arbitrage layering), F9 (Shell merchant), F10 (Vishing ascending sequence),
      F11 (BIN brute-force), F13 (Split-hop peel chain 6h), 30d/90d slow drip,
      payroll whitelist & festival-burst downgrade.
- P2: F12 (Synchronized /24 batch drop), F14 (Wash-trading turnover/netflow),
      F15 (Refund/chargeback reversal asymmetry).
- Adversarial: Exponentially decayed inter-tx velocity resisting timestamp-jitter evasion.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import ipaddress
import math
from typing import Any

import numpy as np
import pandas as pd

from ml.features.config_loader import load_detection_thresholds
from ml.features.p0_signals import _clean_nonempty, _series_to_epoch_sec

FEATURE_NAMES_P1_P2: tuple[str, ...] = (
    # F4 SIM-Swap Night Cashout (2)
    "new_device_new_beneficiary_flag",
    "first_seen_beneficiary_amount_ratio",
    # F6 Co-Beneficiary Syndicate (3)
    "shared_beneficiary_accounts",
    "beneficiary_in_degree",
    "sender_community_concentration",
    # F7 Sub-2000 Micro-Smurfing (3)
    "low_cv_cluster_count_24h",
    "exact_amount_repeat_count",
    "median_normalized_amount_dev",
    # F8 Cross-Currency FX Layering (2)
    "currency_diversity_24h",
    "fx_normalized_passthrough_ratio",
    # F9 Shell Merchant Collusion (3)
    "merchant_hhi",
    "merchant_avg_ticket_zscore",
    "merchant_night_tx_ratio",
    # F10 Vishing Ascending Sequence (3)
    "ascending_amount_sequence_1h",
    "novel_counterparty_ratio",
    "amount_vs_user_p95",
    # F11 BIN Brute-Force Enumeration (2)
    "ip_distinct_accounts_10m",
    "sub_10sec_burst_count",
    # F13 Split-Hop Peel Chain (2)
    "peel_chain_depth_6h",
    "hop_decay_consistency",
    # Low-and-Slow + Adversarial Decayed Velocity (3)
    "passthrough_ratio_30d",
    "passthrough_ratio_90d",
    "decayed_velocity_score",
    # P2 F12 / F14 / F15 (4)
    "temporal_cooccurrence_score",
    "ip_prefix_24_cluster_size",
    "turnover_to_netflow_ratio",
    "reversal_to_spend_ratio",
)


def _fx_rate(currency: str, rates: dict[str, Any]) -> float:
    code = (currency or "USD").strip().upper()
    try:
        val = float(rates.get(code, 1.0))
        return val if val > 0.0 else 1.0
    except (TypeError, ValueError):
        return 1.0


def _ipv4_prefix_24(raw_ip: str) -> str:
    val = (raw_ip or "").strip()
    if not val:
        return ""
    try:
        obj = ipaddress.ip_address(val)
        if obj.version == 4 and not (obj.is_private or obj.is_loopback or obj.is_link_local):
            parts = val.split(".")
            if len(parts) == 4:
                return f"{parts[0]}.{parts[1]}.{parts[2]}.0/24"
    except ValueError:
        return ""
    return ""


def build_p1_p2_batch_context(
    df: pd.DataFrame,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute batch-level P1/P2 correlation structures once in O(N log N) time."""
    if df is None or df.empty:
        return {
            "beneficiary_map": {},
            "peel_chain_map": {},
            "ip_10m_map": {},
            "batch_drop_map": {},
        }

    cfg = thresholds if thresholds is not None else load_detection_thresholds()
    work = df.copy()
    if "ts" not in work.columns:
        if "timestamp" not in work.columns:
            return {"beneficiary_map": {}, "peel_chain_map": {}, "ip_10m_map": {}, "batch_drop_map": {}}
        work["ts"] = pd.to_datetime(work["timestamp"], errors="coerce", utc=True)
    work = work.dropna(subset=["ts", "sender_account_id", "receiver_account_id"]).sort_values("ts", kind="mergesort")
    if work.empty:
        return {"beneficiary_map": {}, "peel_chain_map": {}, "ip_10m_map": {}, "batch_drop_map": {}}

    work["_ts_sec"] = _series_to_epoch_sec(work["ts"])
    work["_amt"] = pd.to_numeric(work["amount"], errors="coerce").fillna(0.0).clip(lower=0.0)
    work["_sender"] = work["sender_account_id"].astype(str)
    work["_receiver"] = work["receiver_account_id"].astype(str)

    # 1. F6 Co-Beneficiary Syndicate: beneficiary_id -> distinct senders & volume stats
    beneficiary_map: dict[str, tuple[int, int, float]] = {}
    if "beneficiary_id" in work.columns:
        bens = _clean_nonempty(work["beneficiary_id"])
        b_mask = bens != ""
        if b_mask.any():
            b_sub = work.loc[b_mask, ["_sender", "_ts_sec"]].copy()
            b_sub["_ben"] = bens.loc[b_mask]
            # Trailing co-beneficiary window (does not mix recipients from older uploads).
            co_ben_window = float(cfg.get("co_beneficiary_window_sec", 86400.0))
            if co_ben_window > 0.0 and not b_sub.empty:
                latest_ts = int(b_sub["_ts_sec"].max())
                b_sub = b_sub[b_sub["_ts_sec"] >= latest_ts - int(co_ben_window)]
            # Per beneficiary distinct senders across batch / trailing window
            ben_senders: dict[str, set[str]] = defaultdict(set)
            ben_tx_cnt: dict[str, int] = defaultdict(int)
            sender_ben_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
            for s_id, b_id in zip(b_sub["_sender"], b_sub["_ben"]):
                ben_senders[b_id].add(s_id)
                ben_tx_cnt[b_id] += 1
                sender_ben_counts[s_id][b_id] += 1
            for s_id, counts_by_ben in sender_ben_counts.items():
                total_s_tx = sum(counts_by_ben.values())
                top_ben = max(counts_by_ben, key=lambda k: counts_by_ben[k])
                ben_indeg = len(ben_senders[top_ben])
                conc = float(counts_by_ben[top_ben] / total_s_tx) if total_s_tx > 0 else 0.0
                max_shared = max(len(ben_senders[b]) for b in counts_by_ben)
                max_other = max(0, max_shared - 1)
                beneficiary_map[s_id] = (max_other, max(ben_indeg, max_shared), round(conc, 4))

    # 2. F11 10-minute distinct accounts per public IP
    ip_10m_map: dict[str, int] = {}
    prefix_accounts: dict[str, list[tuple[int, str]]] = defaultdict(list)
    if "ip_address" in work.columns:
        ips = _clean_nonempty(work["ip_address"])
        ip_mask = ips != ""
        if ip_mask.any():
            ip_sub = work.loc[ip_mask, ["_sender", "_ts_sec"]].copy()
            ip_sub["_ip"] = ips.loc[ip_mask]
            for ip_val, grp in ip_sub.groupby("_ip", sort=False):
                t_arr = grp["_ts_sec"].to_numpy(dtype=np.int64)
                a_arr = grp["_sender"].tolist()
                counts: dict[str, int] = {}
                left = 0
                for right in range(len(t_arr)):
                    ra = a_arr[right]
                    counts[ra] = counts.get(ra, 0) + 1
                    while t_arr[right] - t_arr[left] > 600:
                        la = a_arr[left]
                        counts[la] -= 1
                        if counts[la] <= 0:
                            del counts[la]
                        left += 1
                    n_acc = len(counts)
                    if n_acc >= 2:
                        for active in counts:
                            if n_acc > ip_10m_map.get(active, 0):
                                ip_10m_map[active] = n_acc
                p24 = _ipv4_prefix_24(str(ip_val))
                if p24:
                    for t_val, acc_val in zip(t_arr, a_arr):
                        prefix_accounts[p24].append((int(t_val), acc_val))

    # 3. P2 F12 Synchronized Batch Drop (/24 prefix + tight std(ts) < 120s)
    batch_drop_map: dict[str, tuple[float, int]] = {}
    for p24, events in prefix_accounts.items():
        if len(events) < 4:
            continue
        events_sorted = sorted(events, key=lambda x: x[0])
        uniq_accts = {a for _, a in events_sorted}
        if len(uniq_accts) < 4:
            continue
        times = np.array([t for t, _ in events_sorted], dtype=float)
        # Check trailing/tight sliding cluster within 10m
        for idx_start in range(len(times)):
            win_end = np.searchsorted(times, times[idx_start] + 600.0, side="right")
            if win_end - idx_start >= 4:
                seg_times = times[idx_start:win_end]
                seg_accts = {events_sorted[k][1] for k in range(idx_start, win_end)}
                if len(seg_accts) >= 4:
                    ts_std = float(np.std(seg_times))
                    cooc = round(max(0.0, 1.0 - min(1.0, ts_std / 300.0)), 4)
                    for acc in seg_accts:
                        prev_c, prev_n = batch_drop_map.get(acc, (0.0, 0))
                        if len(seg_accts) > prev_n or (len(seg_accts) == prev_n and cooc > prev_c):
                            batch_drop_map[acc] = (cooc, len(seg_accts))
                    break

    # 4. F13 Split-Hop Peel Chain (A -> B -> C -> D with decay 0.85..0.98 in 6h)
    decay_min = float(cfg.get("peel_chain_decay_min", 0.85))
    decay_max = float(cfg.get("peel_chain_decay_max", 0.98))
    win_peel_sec = int(float(cfg.get("peel_chain_window_sec", 21600.0)))

    # Map sender -> sorted outgoing transactions [(ts, receiver, amt)]
    out_edges_by_acc: dict[str, list[tuple[int, str, float]]] = defaultdict(list)
    for s_id, r_id, t_val, amt_val in zip(work["_sender"], work["_receiver"], work["_ts_sec"], work["_amt"]):
        if s_id != r_id and amt_val > 0.0:
            out_edges_by_acc[s_id].append((int(t_val), r_id, float(amt_val)))

    peel_chain_map: dict[str, tuple[int, float]] = {}
    # Bounded DFS from each node with outgoing edges, tracking monotonic time & peel decay
    max_expansions = min(20000, max(2000, len(work) * 4))
    expansions = 0

    def _trace_chain(curr_node: str, start_ts: int, prev_ts: int, prev_amt: float, path: list[str], ratios: list[float]) -> None:
        nonlocal expansions
        if expansions >= max_expansions or len(path) >= 7:
            depth = len(path) - 1
            if depth >= 3:
                avg_cons = float(sum(ratios) / len(ratios)) if ratios else 0.0
                for node in path:
                    p_d, p_r = peel_chain_map.get(node, (0, 0.0))
                    if depth > p_d:
                        peel_chain_map[node] = (depth, round(avg_cons, 4))
            return

        extended = False
        for nxt_ts, nxt_node, nxt_amt in out_edges_by_acc.get(curr_node, ()):
            if expansions >= max_expansions:
                break
            expansions += 1
            if nxt_ts < prev_ts or (nxt_ts - start_ts) > win_peel_sec:
                continue
            if nxt_node in path:
                continue
            ratio = nxt_amt / prev_amt if prev_amt > 0.0 else 0.0
            if decay_min <= ratio <= decay_max:
                extended = True
                path.append(nxt_node)
                ratios.append(ratio)
                _trace_chain(nxt_node, start_ts, nxt_ts, nxt_amt, path, ratios)
                ratios.pop()
                path.pop()
        if not extended:
            depth = len(path) - 1
            if depth >= 3:
                avg_cons = float(sum(ratios) / len(ratios)) if ratios else 0.0
                for node in path:
                    p_d, p_r = peel_chain_map.get(node, (0, 0.0))
                    if depth > p_d:
                        peel_chain_map[node] = (depth, round(avg_cons, 4))

    for root_acc, txs in out_edges_by_acc.items():
        if expansions >= max_expansions:
            break
        for t0_sec, dst0, amt0 in txs[:10]:
            _trace_chain(dst0, t0_sec, t0_sec, amt0, [root_acc, dst0], [])

    return {
        "beneficiary_map": beneficiary_map,
        "peel_chain_map": peel_chain_map,
        "ip_10m_map": ip_10m_map,
        "batch_drop_map": batch_drop_map,
    }


def compute_account_p1_p2_signals(
    account_id: str,
    acc_txs: pd.DataFrame,
    send_rows: pd.DataFrame,
    recv_rows: pd.DataFrame,
    *,
    as_of: datetime | None = None,
    batch_ctx: dict[str, Any] | None = None,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute P1 (F4, F6-F11, F13, 30d/90d slow-drip) and P2 (F12, F14, F15) causal features + flags."""
    cfg = thresholds if thresholds is not None else load_detection_thresholds()
    zero_feats = {name: 0.0 for name in FEATURE_NAMES_P1_P2}
    if acc_txs is None or acc_txs.empty:
        return {
            "features": zero_feats,
            "is_payroll_whitelisted": False,
            "is_festival_burst_benign": False,
        }

    if as_of is not None:
        ref_ts = pd.Timestamp(as_of)
        if ref_ts.tzinfo is None:
            ref_ts = ref_ts.tz_localize("UTC")
    else:
        ref_ts = acc_txs["ts"].max()
    ref_sec = float(ref_ts.timestamp())

    s_ts = _series_to_epoch_sec(send_rows["ts"]).astype(np.float64) if not send_rows.empty else np.empty(0)
    s_amt = send_rows["amount"].to_numpy(dtype=float) if not send_rows.empty else np.empty(0)
    r_ts = _series_to_epoch_sec(recv_rows["ts"]).astype(np.float64) if not recv_rows.empty else np.empty(0)
    r_amt = recv_rows["amount"].to_numpy(dtype=float) if not recv_rows.empty else np.empty(0)
    all_ts = _series_to_epoch_sec(acc_txs["ts"]).astype(np.float64)

    # F4 SIM-Swap / Credential Reset -> Night Cashout
    night_start = int(cfg.get("night_hour_start", 0))
    night_end = int(cfg.get("night_hour_end", 5))
    new_dev_new_ben_flag = 0.0
    first_seen_ben_ratio = 0.0
    if not send_rows.empty:
        s_hours = send_rows["ts"].dt.hour.to_numpy(dtype=int)
        is_night = (s_hours >= night_start) & (s_hours < night_end)
        s_devs = _clean_nonempty(send_rows["device_id"]).tolist() if "device_id" in send_rows.columns else [""] * len(send_rows)
        if "beneficiary_id" in send_rows.columns:
            s_bens = _clean_nonempty(send_rows["beneficiary_id"]).tolist()
        else:
            s_bens = send_rows["receiver_account_id"].astype(str).tolist()

        seen_devs: set[str] = set()
        seen_bens: set[str] = set()
        novel_ben_amt = 0.0
        total_out = float(np.sum(s_amt)) if len(s_amt) else 0.0
        for idx_s in range(len(s_amt)):
            d_val = s_devs[idx_s]
            b_val = s_bens[idx_s]
            dev_is_new = bool(d_val and len(seen_devs) > 0 and d_val not in seen_devs)
            ben_is_new = bool(b_val and len(seen_bens) > 0 and b_val not in seen_bens)
            if ben_is_new:
                novel_ben_amt += float(s_amt[idx_s])
            if dev_is_new and ben_is_new and bool(is_night[idx_s]):
                new_dev_new_ben_flag = 1.0
            if d_val:
                seen_devs.add(d_val)
            if b_val:
                seen_bens.add(b_val)
        first_seen_ben_ratio = round(novel_ben_amt / total_out, 4) if total_out > 0.0 else 0.0

    # F6 Co-Beneficiary Syndicate
    b_ctx = (batch_ctx or {}).get("beneficiary_map", {})
    shared_ben_accts, ben_in_deg, sender_conc = b_ctx.get(account_id, (0, 0, 0.0))

    # F7 Sub-2000 Micro-Smurfing
    max_micro_amt = float(cfg.get("micro_structuring_max_amount", 2000.0))
    win_24_s = s_ts >= (ref_sec - 86400.0)
    micro_24 = s_amt[win_24_s & (s_amt > 0.0) & (s_amt < max_micro_amt)]
    low_cv_cnt = 0.0
    if len(micro_24) >= int(cfg.get("micro_structuring_min_count", 5)):
        mu = float(np.mean(micro_24))
        cv = float(np.std(micro_24) / mu) if mu > 0.0 else 1.0
        if cv <= float(cfg.get("micro_structuring_max_cv", 0.08)):
            low_cv_cnt = float(len(micro_24))

    exact_rep_cnt = 0.0
    if len(s_amt):
        rounded = np.round(s_amt[s_amt < max_micro_amt], 2)
        if len(rounded):
            _, counts = np.unique(rounded, return_counts=True)
            exact_rep_cnt = float(np.sum(counts[counts >= 2]))

    all_amt = acc_txs["amount"].to_numpy(dtype=float)
    user_med = float(np.median(all_amt)) if len(all_amt) else 1.0
    med_norm_dev = round(float(np.max(np.abs(all_amt - user_med) / max(user_med, 1.0))), 4) if len(all_amt) else 0.0

    # F8 Cross-Currency FX Layering
    rates = cfg.get("fx_rates_to_usd", {"USD": 1.0, "EUR": 1.085, "GBP": 1.27, "INR": 0.012})
    fx_win = float(cfg.get("fx_layering_window_sec", 7200.0))
    curr_div_24 = 0.0
    fx_pass_ratio = 0.0
    if "currency" in acc_txs.columns:
        win24_df = acc_txs.loc[all_ts >= (ref_sec - 86400.0)]
        currs = [c for c in win24_df["currency"].fillna("").astype(str).str.upper().str.strip().tolist() if c]
        curr_div_24 = float(len(set(currs)))

        fx_cut = ref_sec - fx_win
        s_fx_mask = s_ts >= fx_cut
        r_fx_mask = r_ts >= fx_cut
        # Fallback to trailing 24h if fx_win window empty relative to ref_sec
        if not (np.any(s_fx_mask) and np.any(r_fx_mask)):
            s_fx_mask = s_ts >= (ref_sec - 86400.0)
            r_fx_mask = r_ts >= (ref_sec - 86400.0)
        if np.any(s_fx_mask) and np.any(r_fx_mask):
            s_curs = send_rows.loc[s_fx_mask, "currency"].fillna("USD").astype(str).tolist()
            r_curs = recv_rows.loc[r_fx_mask, "currency"].fillna("USD").astype(str).tolist()
            s_usd = float(sum(float(a) * _fx_rate(c, rates) for a, c in zip(s_amt[s_fx_mask], s_curs)))
            r_usd = float(sum(float(a) * _fx_rate(c, rates) for a, c in zip(r_amt[r_fx_mask], r_curs)))
            if r_usd > 0.0 and len(set(s_curs + r_curs)) >= 2:
                fx_pass_ratio = round(s_usd / r_usd, 4)

    # F9 Shell Merchant Collusion
    merch_hhi = 0.0
    merch_z = 0.0
    merch_night = 0.0
    if not send_rows.empty and "merchant_id" in send_rows.columns:
        mercs = _clean_nonempty(send_rows["merchant_id"])
        m_mask = mercs != ""
        if m_mask.any():
            m_vals = mercs.loc[m_mask].tolist()
            m_amts = s_amt[m_mask.to_numpy()]
            m_hrs = send_rows.loc[m_mask, "ts"].dt.hour.to_numpy(dtype=int)
            tot_m = float(np.sum(m_amts))
            vol_by_m: dict[str, float] = defaultdict(float)
            cnt_by_m: dict[str, int] = defaultdict(int)
            for m_id, a_val in zip(m_vals, m_amts):
                vol_by_m[m_id] += float(a_val)
                cnt_by_m[m_id] += 1
            if tot_m > 0.0:
                merch_hhi = round(float(sum((v / tot_m) ** 2 for v in vol_by_m.values())), 4)
            else:
                n_m = len(m_vals)
                merch_hhi = round(float(sum((c / n_m) ** 2 for c in cnt_by_m.values())), 4) if n_m else 0.0
            if len(m_amts) >= 3 and np.std(m_amts) > 1e-6:
                merch_z = round(float((np.max(m_amts) - np.mean(m_amts)) / np.std(m_amts)), 4)
            merch_night = round(float(np.mean((m_hrs >= night_start) & (m_hrs < night_end))), 4)

    # F10 Vishing Ascending Sequence
    asc_seq_1h = 0.0
    novel_cp_ratio = 0.0
    amt_vs_p95 = 0.0
    if len(s_amt) >= 2:
        p95 = float(np.percentile(s_amt[:-1], 95)) if len(s_amt) >= 3 else float(s_amt[0])
        amt_vs_p95 = round(float(np.max(s_amt) / max(p95, 1.0)), 4)
        # Longest strictly ascending outbound run within 1h intervals
        best_run = 1
        cur_run = 1
        for idx_s in range(1, len(s_amt)):
            if (s_ts[idx_s] - s_ts[idx_s - 1]) <= 3600.0 and s_amt[idx_s] > s_amt[idx_s - 1]:
                cur_run += 1
                best_run = max(best_run, cur_run)
            else:
                cur_run = 1
        asc_seq_1h = float(best_run if best_run >= 2 else 0)
        rcvs = send_rows["receiver_account_id"].astype(str).tolist()
        seen_r: set[str] = set()
        novel_cnt = 0
        for r_id in rcvs:
            if r_id not in seen_r:
                novel_cnt += 1
                seen_r.add(r_id)
        novel_cp_ratio = round(float(novel_cnt / len(rcvs)), 4)

    # F11 BIN Brute-Force & Adversarial Exponentially Decayed Velocity
    ip_10m_cnt = float((batch_ctx or {}).get("ip_10m_map", {}).get(account_id, 0))
    sub_10s = 0.0
    if len(all_ts) >= 2:
        gaps = np.diff(all_ts)
        sub_10s = float(np.sum((gaps >= 0.0) & (gaps <= 10.0)))

    half_life = float(cfg.get("adversarial_decay_half_life_sec", 3600.0))
    decayed_vel = 0.0
    if len(all_ts):
        dt = np.maximum(0.0, ref_sec - all_ts)
        decayed_vel = round(float(np.sum(np.exp(-dt * math.log(2.0) / max(60.0, half_life)))), 4)

    # F13 Peel Chain
    peel_depth, peel_cons = (batch_ctx or {}).get("peel_chain_map", {}).get(account_id, (0, 0.0))

    # 30d & 90d Low-and-Slow Passthrough
    def _long_ratio(days_sec: float) -> float:
        cut = ref_sec - days_sec
        sw = float(np.sum(s_amt[s_ts >= cut])) if len(s_amt) else 0.0
        rw = float(np.sum(r_amt[r_ts >= cut])) if len(r_amt) else 0.0
        if sw <= 0.0 or rw <= 0.0:
            return 0.0
        return round(sw / rw, 4)

    ratio_30d = _long_ratio(float(cfg.get("slow_drip_window_30d_sec", 2592000.0)))
    ratio_90d = _long_ratio(float(cfg.get("slow_drip_window_90d_sec", 7776000.0)))

    # P2 F12 Batch Drop, F14 Wash-Trading Turnover Ratio, F15 Refund Asymmetry
    batch_cooc, prefix24_sz = (batch_ctx or {}).get("batch_drop_map", {}).get(account_id, (0.0, 0))
    tot_sent = float(np.sum(s_amt)) if len(s_amt) else 0.0
    tot_recv = float(np.sum(r_amt)) if len(r_amt) else 0.0
    net_flow = abs(tot_recv - tot_sent)
    turnover_ratio = round((tot_sent + tot_recv) / max(net_flow, 1.0), 4) if (tot_sent > 0 and tot_recv > 0) else 0.0

    rev_to_spend = 0.0
    if "transaction_type" in acc_txs.columns:
        t_types = acc_txs["transaction_type"].fillna("").astype(str).str.upper().str.strip()
        rev_mask = t_types.isin({"REFUND", "REVERSAL", "CHARGEBACK"})
        rev_sum = float(np.sum(all_amt[rev_mask.to_numpy()])) if np.any(rev_mask) else 0.0
        rev_to_spend = round(rev_sum / max(tot_sent, 1.0), 4) if tot_sent > 0 else 0.0

    # Payroll Whitelist & Festival-Burst Downgrade helpers
    payroll_wl = {str(x).strip() for x in (cfg.get("payroll_allowlist", []) or []) if str(x).strip()}
    out_cnt = len(s_amt)
    in_cnt = len(r_amt)
    unique_rcv = send_rows["receiver_account_id"].nunique() if not send_rows.empty else 0
    out_rep_ratio = 1.0 - (unique_rcv / out_cnt) if out_cnt > 0 else 0.0
    is_payroll = bool(
        account_id in payroll_wl
        or (out_cnt >= 6 and in_cnt == 0 and (out_rep_ratio >= 0.40 or unique_rcv >= 4) and tot_recv == 0.0)
    )

    # Festival burst: high velocity across previously seen merchants + same device + 0 inflow/passthrough
    is_festival = False
    if (
        len(s_amt) >= 6
        and tot_recv == 0.0
        and "merchant_id" in send_rows.columns
        and "device_id" in send_rows.columns
    ):
        devs = [d for d in _clean_nonempty(send_rows["device_id"]).tolist() if d]
        mercs = [m for m in _clean_nonempty(send_rows["merchant_id"]).tolist() if m]
        if len(set(devs)) == 1 and len(mercs) >= 4 and len(set(mercs)) < len(mercs):
            is_festival = True

    feats = {
        "new_device_new_beneficiary_flag": new_dev_new_ben_flag,
        "first_seen_beneficiary_amount_ratio": first_seen_ben_ratio,
        "shared_beneficiary_accounts": float(shared_ben_accts),
        "beneficiary_in_degree": float(ben_in_deg),
        "sender_community_concentration": float(sender_conc),
        "low_cv_cluster_count_24h": low_cv_cnt,
        "exact_amount_repeat_count": exact_rep_cnt,
        "median_normalized_amount_dev": med_norm_dev,
        "currency_diversity_24h": curr_div_24,
        "fx_normalized_passthrough_ratio": fx_pass_ratio,
        "merchant_hhi": merch_hhi,
        "merchant_avg_ticket_zscore": merch_z,
        "merchant_night_tx_ratio": merch_night,
        "ascending_amount_sequence_1h": asc_seq_1h,
        "novel_counterparty_ratio": novel_cp_ratio,
        "amount_vs_user_p95": amt_vs_p95,
        "ip_distinct_accounts_10m": ip_10m_cnt,
        "sub_10sec_burst_count": sub_10s,
        "peel_chain_depth_6h": float(peel_depth),
        "hop_decay_consistency": float(peel_cons),
        "passthrough_ratio_30d": ratio_30d,
        "passthrough_ratio_90d": ratio_90d,
        "decayed_velocity_score": decayed_vel,
        "temporal_cooccurrence_score": float(batch_cooc),
        "ip_prefix_24_cluster_size": float(prefix24_sz),
        "turnover_to_netflow_ratio": turnover_ratio,
        "reversal_to_spend_ratio": rev_to_spend,
    }

    return {
        "features": feats,
        "is_payroll_whitelisted": is_payroll,
        "is_festival_burst_benign": is_festival,
    }
