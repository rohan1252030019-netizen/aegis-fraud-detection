"""Point-in-time velocity, dormancy, and pass-through features for PaySim."""
from __future__ import annotations

import numpy as np
import pandas as pd


def add_paysim_features(
    df: pd.DataFrame,
    mode: str = "realtime",
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Compute strictly past-only velocity, dormancy, and pass-through features.

    Modes:
    - ``realtime`` (default): only features known BEFORE decision time (pre-transaction
      ``oldbalanceOrg`` / ``oldbalanceDest``, ``full_drain_flag``, ``type``, ``amount``,
      and ``step``-based past-only velocity/pass-through). Excludes ``newbalance*``.
    - ``post_hoc_audit``: adds post-transaction ``orig_balance_mismatch`` and
      ``dest_balance_mismatch`` for audit/simulation-artifact comparison only.
    """
    if mode not in {"realtime", "post_hoc_audit"}:
        raise ValueError(f"Unsupported PaySim mode '{mode}'; expected 'realtime' or 'post_hoc_audit'.")
    out = df.sort_values("step", kind="mergesort").reset_index(drop=True)
    amt = out["amount"].to_numpy(dtype=np.float32)
    steps = out["step"].to_numpy(dtype=np.float32)

    out["amount_log1p"] = np.log1p(np.maximum(amt, 0.0)).astype(np.float32)
    out["hour_of_day"] = (steps % 24).astype(np.float32)
    out["is_transfer_or_cashout"] = (
        out["type"].astype(str).isin(["TRANSFER", "CASH_OUT"])
    ).astype(np.float32)
    out["dest_is_merchant"] = out["nameDest"].astype(str).str.startswith("M").astype(np.float32)

    old_org = (
        out["oldbalanceOrg"].to_numpy(dtype=np.float32)
        if "oldbalanceOrg" in out.columns
        else np.zeros(len(out), dtype=np.float32)
    )
    old_dst = (
        out["oldbalanceDest"].to_numpy(dtype=np.float32)
        if "oldbalanceDest" in out.columns
        else np.zeros(len(out), dtype=np.float32)
    )
    out["oldbalanceOrg"] = old_org
    out["oldbalanceDest"] = old_dst
    out["full_drain_flag"] = ((old_org > 0.0) & (np.abs(old_org - amt) <= 1e-2)).astype(np.float32)

    if mode == "post_hoc_audit" and {"newbalanceOrig", "newbalanceDest"}.issubset(out.columns):
        new_org = out["newbalanceOrig"].to_numpy(dtype=np.float32)
        new_dst = out["newbalanceDest"].to_numpy(dtype=np.float32)
        out["orig_balance_mismatch"] = (old_org - amt - new_org).astype(np.float32)
        out["dest_balance_mismatch"] = (old_dst + amt - new_dst).astype(np.float32)

    # Sender (nameOrig) past-only cumulative velocity & dormancy
    orig_grp = out.groupby("nameOrig", sort=False, observed=False)
    orig_prior_cnt = orig_grp.cumcount().to_numpy(dtype=np.float32)
    orig_cum_amt = orig_grp["amount"].cumsum().to_numpy(dtype=np.float64) - amt
    orig_prev_step = orig_grp["step"].shift(1).to_numpy(dtype=np.float32)
    orig_hours_since = np.where(np.isnan(orig_prev_step), -1.0, steps - orig_prev_step).astype(np.float32)
    orig_prior_mean = np.where(orig_prior_cnt > 0, orig_cum_amt / np.maximum(orig_prior_cnt, 1.0), amt)

    out["orig_prior_tx_count"] = orig_prior_cnt
    out["orig_prior_amt_sum"] = orig_cum_amt.astype(np.float32)
    out["orig_hours_since_last_tx"] = orig_hours_since
    out["orig_amt_to_prior_mean"] = (amt / (orig_prior_mean + 1.0)).astype(np.float32)

    # Receiver (nameDest) past-only incoming velocity & fan-in proxy
    dest_grp = out.groupby("nameDest", sort=False, observed=False)
    dest_prior_cnt = dest_grp.cumcount().to_numpy(dtype=np.float32)
    dest_cum_amt = dest_grp["amount"].cumsum().to_numpy(dtype=np.float64) - amt
    dest_prev_step = dest_grp["step"].shift(1).to_numpy(dtype=np.float32)
    dest_hours_since = np.where(np.isnan(dest_prev_step), -1.0, steps - dest_prev_step).astype(np.float32)

    out["dest_prior_in_count"] = dest_prior_cnt
    out["dest_prior_in_sum"] = dest_cum_amt.astype(np.float32)
    out["dest_hours_since_last_in"] = dest_hours_since

    # Pass-through signal: sender (nameOrig) prior inbound receipts before current step
    # Build past-only inbound sum per account indexed by (account, step).
    inbound = (
        out[["nameDest", "step", "amount"]]
        .rename(columns={"nameDest": "acct", "amount": "in_amt"})
        .groupby(["acct", "step"], sort=False, as_index=False)["in_amt"]
        .sum()
        .sort_values(["acct", "step"], kind="mergesort")
    )
    inbound["cum_in_inclusive"] = inbound.groupby("acct", sort=False)["in_amt"].cumsum().astype(np.float32)

    # Strictly prior step lookup (step < current_step) via merge_asof
    orig_lookup = pd.DataFrame(
        {
            "acct": out["nameOrig"].astype(str),
            "step": out["step"].astype(np.int32),
            "_row_idx": np.arange(len(out), dtype=np.int64),
        }
    ).sort_values(["step", "acct"], kind="mergesort")
    inbound_sorted = inbound[["acct", "step", "cum_in_inclusive"]].copy()
    inbound_sorted["acct"] = inbound_sorted["acct"].astype(str)
    inbound_sorted["step"] = inbound_sorted["step"].astype(np.int32)
    inbound_sorted = inbound_sorted.sort_values(["step", "acct"], kind="mergesort")

    merged = pd.merge_asof(
        orig_lookup,
        inbound_sorted,
        on="step",
        by="acct",
        direction="backward",
        allow_exact_matches=False,
    ).sort_values("_row_idx")
    prior_in = merged["cum_in_inclusive"].fillna(0.0).to_numpy(dtype=np.float32)

    out["orig_prior_inbound_sum"] = prior_in
    out["pass_through_ratio"] = np.clip(amt / (prior_in + 1.0), 0.0, 100.0).astype(np.float32)
    out["rapid_passthrough_flag"] = (
        (prior_in > 0.0) & (amt >= 0.85 * prior_in) & (amt <= 1.15 * prior_in)
    ).astype(np.float32)

    num_cols = [
        "amount",
        "amount_log1p",
        "hour_of_day",
        "is_transfer_or_cashout",
        "dest_is_merchant",
        "orig_prior_tx_count",
        "orig_prior_amt_sum",
        "orig_hours_since_last_tx",
        "orig_amt_to_prior_mean",
        "dest_prior_in_count",
        "dest_prior_in_sum",
        "dest_hours_since_last_in",
        "orig_prior_inbound_sum",
        "pass_through_ratio",
        "rapid_passthrough_flag",
        "oldbalanceOrg",
        "oldbalanceDest",
        "full_drain_flag",
    ]
    if mode == "post_hoc_audit":
        num_cols.extend(["orig_balance_mismatch", "dest_balance_mismatch"])
    cat_cols = ["type"]
    return out, num_cols, cat_cols
