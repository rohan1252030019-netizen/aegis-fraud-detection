"""Signature-free candidate signals (Phase 2.2).

These signals do not encode a known mule archetype. They describe how an
account differs from its peers, how it differs from its own earlier behaviour,
how novel its counterparties are, and what shape its balance flow has.

They are candidates, not deployed fusion components. Selection is done by
leave-one-archetype-out on train/validation only; the final test is never used
to choose one. A signal that does not help is marked experimental.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

import numpy as np
import pandas as pd

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector


PEER_FEATURES = (
    "avg_amount",
    "tx_velocity_per_day",
    "send_recv_ratio",
    "unique_counterparties",
)


@dataclass
class PeerModel:
    """Unsupervised peer bands fitted on a training window only."""

    edges: list[float] = field(default_factory=list)
    medians: dict[int, dict[str, float]] = field(default_factory=dict)
    scales: dict[int, dict[str, float]] = field(default_factory=dict)

    def group(self, tx_count: float) -> int:
        if not self.edges:
            return 0
        return int(np.searchsorted(self.edges, tx_count, side="right"))


def _safe(value: float) -> float:
    return float(value) if np.isfinite(value) else 0.0


def _account_frame(df: pd.DataFrame, account: str) -> pd.DataFrame:
    return df[(df["sender_account_id"] == account) | (df["receiver_account_id"] == account)].copy()


def _feature_row(df: pd.DataFrame, account: str, detector: BehavioralAnomalyDetector) -> dict[str, float]:
    base = detector.extract_features(account, df)
    return {name: float(base[name]) for name in BEHAVIORAL_FEATURES}


def fit_peer_model(
    df: pd.DataFrame,
    accounts: Iterable[str],
    *,
    detector: BehavioralAnomalyDetector | None = None,
) -> PeerModel:
    detector = detector or BehavioralAnomalyDetector()
    rows = [_feature_row(df, account, detector) for account in accounts]
    if not rows:
        return PeerModel()
    tx_counts = np.asarray([row["tx_count"] for row in rows], dtype=float)
    edges = sorted({float(np.quantile(tx_counts, q)) for q in (0.2, 0.4, 0.6, 0.8)})
    model = PeerModel(edges=edges)
    groups = [model.group(row["tx_count"]) for row in rows]
    for group in sorted(set(groups)):
        members = [row for row, g in zip(rows, groups) if g == group]
        if len(members) < 5:
            continue
        model.medians[group] = {
            name: float(np.median([row[name] for row in members])) for name in PEER_FEATURES
        }
        model.scales[group] = {}
        for name in PEER_FEATURES:
            values = np.asarray([row[name] for row in members], dtype=float)
            q75, q25 = np.percentile(values, [75, 25])
            model.scales[group][name] = max(float(q75 - q25), 1e-6)
    return model


def peer_deviation(
    df: pd.DataFrame,
    account: str,
    peer: PeerModel,
    *,
    detector: BehavioralAnomalyDetector | None = None,
) -> float:
    detector = detector or BehavioralAnomalyDetector()
    row = _feature_row(df, account, detector)
    group = peer.group(row["tx_count"])
    if group not in peer.medians:
        return 0.0
    z_scores = [
        abs(row[name] - peer.medians[group][name]) / peer.scales[group][name]
        for name in PEER_FEATURES
    ]
    return min(100.0, 18.0 * max(z_scores))


def self_history_deviation(
    df: pd.DataFrame,
    account: str,
    *,
    detector: BehavioralAnomalyDetector | None = None,
) -> float:
    detector = detector or BehavioralAnomalyDetector()
    account_df = _account_frame(df, account)
    if len(account_df) < 4:
        return 0.0
    account_df["timestamp"] = pd.to_datetime(account_df["timestamp"], utc=True)
    account_df = account_df.sort_values("timestamp")
    midpoint = len(account_df) // 2
    early = account_df.iloc[:midpoint]
    late = account_df.iloc[midpoint:]
    early_row = detector.extract_features(account, early)
    late_row = detector.extract_features(account, late)
    changes: list[float] = []
    for name in ("avg_amount", "tx_velocity_per_day", "unique_counterparties"):
        before = float(early_row.get(name, 0.0))
        after = float(late_row.get(name, 0.0))
        if before > 0 and after > 0:
            changes.append(abs(float(np.log(after / before))))
    if not changes:
        return 0.0
    return min(100.0, 30.0 * max(changes))


def counterparty_novelty(
    df: pd.DataFrame,
    account: str,
) -> float:
    account_df = _account_frame(df, account)
    if len(account_df) < 4:
        return 0.0
    account_df["timestamp"] = pd.to_datetime(account_df["timestamp"], utc=True)
    account_df = account_df.sort_values("timestamp")
    sends = account_df[account_df["sender_account_id"] == account]
    receives = account_df[account_df["receiver_account_id"] == account]
    counterparties = pd.concat(
        [
            sends.assign(counterparty=sends["receiver_account_id"]),
            receives.assign(counterparty=receives["sender_account_id"]),
        ]
    )
    if counterparties.empty:
        return 0.0
    midpoint = len(counterparties) // 2
    early = set(counterparties.iloc[:midpoint]["counterparty"])
    late = set(counterparties.iloc[midpoint:]["counterparty"])
    novel = len(late - early) / max(1, len(late))
    counts = counterparties["counterparty"].value_counts(normalize=True).to_numpy(dtype=float)
    entropy = float(-np.sum(counts * np.log(counts + 1e-12)))
    normalised_entropy = entropy / max(1e-6, np.log(max(2, len(counts))))
    return min(100.0, 55.0 * novel + 25.0 * normalised_entropy)


def balance_flow_shape(
    df: pd.DataFrame,
    account: str,
    *,
    detector: BehavioralAnomalyDetector | None = None,
) -> float:
    detector = detector or BehavioralAnomalyDetector()
    account_df = _account_frame(df, account)
    if account_df.empty:
        return 0.0
    account_df["timestamp"] = pd.to_datetime(account_df["timestamp"], utc=True)
    sends = account_df[account_df["sender_account_id"] == account].sort_values("timestamp")
    receives = account_df[account_df["receiver_account_id"] == account].sort_values("timestamp")
    total_sent = float(sends["amount"].sum()) if not sends.empty else 0.0
    total_received = float(receives["amount"].sum()) if not receives.empty else 0.0
    if total_received <= 0 or total_sent <= 0:
        return 0.0

    ratio = total_sent / total_received
    pass_through = max(0.0, 1.0 - abs(np.log(max(ratio, 1e-6))))  # 1.0 at perfect pass-through
    net_flow = abs(total_received - total_sent) / (total_received + total_sent)
    preservation = pass_through * (1.0 - net_flow)

    lags: list[float] = []
    for _, receive in receives.iterrows():
        later = sends[sends["timestamp"] >= receive["timestamp"]]
        if not later.empty:
            lags.append(float((later.iloc[0]["timestamp"] - receive["timestamp"]).total_seconds() / 3600.0))
    short_lag = 0.0
    if lags:
        median_lag = float(np.median(lags))
        short_lag = float(np.exp(-median_lag / 24.0))

    amounts = account_df["amount"].to_numpy(dtype=float)
    round_share = float(np.mean(np.isclose(np.mod(amounts, 100.0), 0.0))) if len(amounts) else 0.0
    return min(
        100.0,
        55.0 * preservation + 25.0 * short_lag + 20.0 * round_share,
    )


def signal_scores(
    df: pd.DataFrame,
    accounts: Iterable[str],
    *,
    peer: PeerModel | None = None,
    detector: BehavioralAnomalyDetector | None = None,
) -> dict[str, dict[str, float]]:
    """Return all four signature-free signals as account -> 0-100 scores."""
    detector = detector or BehavioralAnomalyDetector()
    accounts = list(accounts)
    peer = peer or fit_peer_model(df, accounts, detector=detector)
    return {
        "peer_deviation": {
            account: round(peer_deviation(df, account, peer, detector=detector), 4)
            for account in accounts
        },
        "self_history_deviation": {
            account: round(self_history_deviation(df, account, detector=detector), 4)
            for account in accounts
        },
        "counterparty_novelty": {
            account: round(counterparty_novelty(df, account), 4) for account in accounts
        },
        "balance_flow_shape": {
            account: round(balance_flow_shape(df, account, detector=detector), 4)
            for account in accounts
        },
    }
