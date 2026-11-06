"""Single-feature leak audit for the synthetic cohorts.

The audit ranks every candidate feature and every engine score by univariate
ROC-AUC. A feature with AUC near 1.0 means the synthetic label can be recovered
from that one column, which is a generator tell rather than evidence that a
detector generalises.

This module only describes the data. It never tunes a detector and never uses a
test-window label to change anything. The audit table is produced on the
train + validation windows so a later generator can be fixed without touching
the final test score.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ml.behavioral.detector import BEHAVIORAL_FEATURES, BehavioralAnomalyDetector
from ml.graph.engine import FinancialGraphEngine, GraphContext


TELL_EXPLANATIONS: dict[str, str] = {
    "account_id_labelled": "Account id embeds a MULE/LEGIT token, so an id-aware model can read the label.",
    "tx_id_labelled_fraction": "Transaction ids embed MULE/LEGIT/archetype words.",
    "device_id_labelled": "Device ids embed MULE/LEGIT/SYNDICATE words.",
    "tx_count": "Archetypes use fixed transaction counts (velocity ~20, structuring ~13) while routine accounts use 3-12.",
    "unique_counterparties": "Archetype degree is fixed by construction (fan-in 6-9, fan-out 6, cycle 2).",
    "send_recv_ratio": "Mule archetypes are built as near pass-through, so sent/received amount separates them from salaried accounts.",
    "tx_velocity_per_day": "Mule bursts are placed in the last 1-3 days of the window while routine activity is spread over 7 days.",
    "max_amount_ratio": "Mule flows use one large funding transfer followed by many similar disbursements.",
    "amount_std": "Structuring uses 12 near-identical amounts, so the standard deviation is unusually small.",
    "amount_cv": "Same as amount_std: the amount distribution shape follows the archetype.",
    "same_amount_fraction": "Structuring and velocity archetypes reuse near-identical amounts.",
    "round_amount_fraction": "Mule funding and structuring amounts are round or just below a round limit; routine spend is exponential.",
    "round_1000_fraction": "Large mule funding transfers are round thousands; legitimate salaries are not.",
    "activity_span_days": "Mule activity is compressed into a short burst, legitimate activity spans most of the week.",
    "median_gap_minutes": "Archetype events are emitted at fixed minute offsets.",
    "min_gap_minutes": "Archetype events are emitted at fixed minute offsets.",
    "distinct_hours": "Bursty mule activity occupies fewer distinct hours.",
    "night_tx_ratio": "Archetype base timestamps are drawn from a uniform window, not a realistic hour-of-day profile.",
    "weekend_fraction": "Weekend share follows the random base timestamp, not a realistic calendar.",
    "burstiness": "Fixed inter-arrival spacing makes mule sequences more regular than ordinary spending.",
    "timestamp_second_zero_fraction": "Archetype timestamps share a base second and then add whole minutes.",
    "in_out_amount_ratio": "Near pass-through archetypes send almost exactly what they receive.",
    "net_flow_ratio": "Mule accounts are net pass-through, legitimate accounts retain salary.",
    "send_fraction": "Mule archetypes are either all-outbound (velocity, structuring) or balanced (pass-through).",
    "tx_per_counterparty": "Repeated payments to few counterparties is an archetype convention.",
    "counterparty_per_tx": "Degree relative to transaction count is fixed per archetype.",
    "in_degree": "Graph degree is the archetype shape.",
    "out_degree": "Graph degree is the archetype shape.",
    "in_transactions": "Transaction count per direction is fixed by the archetype.",
    "out_transactions": "Transaction count per direction is fixed by the archetype.",
    "in_repeat_ratio": "Archetype counterparties repeat at a fixed rate.",
    "out_repeat_ratio": "Archetype counterparties repeat at a fixed rate.",
    "shared_devices": "Device sharing is assigned per archetype, not by observed behaviour.",
    "shared_device_accounts": "Device sharing is assigned per archetype, not by observed behaviour.",
}

ENGINE_EXPLANATIONS: dict[str, str] = {
    "XGBoost": "Supervised model fitted on the generated labels; it can combine the generator's archetype conventions.",
    "Plain Isolation Forest": "Unsupervised model fitted on the same behavioural features that encode the archetypes.",
    "AEGIS Temporal": "Rule engine with fixed velocity/structuring thresholds that match the archetype design.",
    "AEGIS Behavioral": "Isolation Forest behavioural score built from the same eight features.",
    "AEGIS Graph": "Topology rules built from the same degree shapes.",
    "AEGIS Threat Memory": "Synthetic seed records and generated account fingerprints.",
    "AEGIS Fusion": "Weighted combination of the engines above.",
}


def _mask_for_account(df: pd.DataFrame, account: str) -> pd.Series:
    return (df["sender_account_id"] == account) | (df["receiver_account_id"] == account)


def _safe_ratio(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if denominator else 0.0


def _entropy(values: Iterable[float]) -> float:
    array = np.asarray([value for value in values if value > 0], dtype=float)
    if array.size == 0:
        return 0.0
    probabilities = array / array.sum()
    return float(-np.sum(probabilities * np.log(probabilities + 1e-12)))


def account_features(
    df: pd.DataFrame,
    account: str,
    *,
    detector: BehavioralAnomalyDetector | None = None,
    context: GraphContext | None = None,
) -> dict[str, float]:
    """All audited features for one account, including obvious ID tells."""
    detector = detector or BehavioralAnomalyDetector()
    base = detector.extract_features(account, df)
    row: dict[str, float] = {name: float(base[name]) for name in BEHAVIORAL_FEATURES}

    account_df = df[_mask_for_account(df, account)]
    if account_df.empty:
        row.update({key: 0.0 for key in TELL_EXPLANATIONS if key not in row})
        return row

    sends = account_df[account_df["sender_account_id"] == account]
    receives = account_df[account_df["receiver_account_id"] == account]
    amounts = account_df["amount"].astype(float)
    timestamps = pd.to_datetime(account_df["timestamp"], utc=True).sort_values()
    gaps = timestamps.diff().dt.total_seconds().dropna() / 60.0

    total_sent = float(sends["amount"].sum()) if not sends.empty else 0.0
    total_received = float(receives["amount"].sum()) if not receives.empty else 0.0
    counterparties = set(sends["receiver_account_id"]).union(set(receives["sender_account_id"]))
    counterparties.discard(account)

    amount_values = amounts.to_numpy(dtype=float)
    mean_amount = float(amount_values.mean()) if amount_values.size else 0.0
    std_amount = float(amount_values.std(ddof=0)) if amount_values.size else 0.0
    p95 = float(np.percentile(amount_values, 95)) if amount_values.size else 0.0
    median = float(np.median(amount_values)) if amount_values.size else 0.0
    modal = float(np.median(amount_values)) if amount_values.size else 0.0
    same_amount = (
        float(np.mean(np.isclose(amount_values, modal, rtol=0.01, atol=1.0)))
        if amount_values.size
        else 0.0
    )
    round_amount = (
        float(np.mean(np.isclose(np.mod(amount_values, 100.0), 0.0)))
        if amount_values.size
        else 0.0
    )
    round_1000 = (
        float(np.mean(np.isclose(np.mod(amount_values, 1000.0), 0.0)))
        if amount_values.size
        else 0.0
    )
    span_days = (
        float((timestamps.max() - timestamps.min()).total_seconds() / 86_400.0)
        if len(timestamps) > 1
        else 0.0
    )
    gap_mean = float(gaps.mean()) if not gaps.empty else 0.0
    gap_std = float(gaps.std(ddof=0)) if not gaps.empty else 0.0
    hours = timestamps.dt.hour
    weekend = timestamps.dt.weekday >= 5
    seconds = timestamps.dt.second

    tx_ids = account_df["transaction_id"].astype(str)
    device_ids = account_df["device_id"].astype(str) if "device_id" in account_df else pd.Series([], dtype=str)
    label_tokens = ("MULE", "LEGIT", "FANIN", "PASSTHROUGH", "CYCLE", "FANOUT", "VELOCITY", "STRUCTURE")
    account_label = any(token in str(account).upper() for token in label_tokens)
    tx_label_fraction = float(
        np.mean([any(token in value.upper() for token in label_tokens) for value in tx_ids])
    ) if len(tx_ids) else 0.0
    device_label = any(
        any(token in value.upper() for token in label_tokens) for value in device_ids
    ) if len(device_ids) else False

    row.update(
        {
            "activity_span_days": span_days,
            "median_gap_minutes": float(gaps.median()) if not gaps.empty else 0.0,
            "min_gap_minutes": float(gaps.min()) if not gaps.empty else 0.0,
            "distinct_hours": float(hours.nunique()),
            "night_tx_ratio": float(((hours < 6) | (hours >= 22)).mean()),
            "weekend_fraction": float(weekend.mean()),
            "round_amount_fraction": round_amount,
            "round_1000_fraction": round_1000,
            "same_amount_fraction": same_amount,
            "amount_cv": _safe_ratio(std_amount, mean_amount),
            "amount_p95_over_median": _safe_ratio(p95, median),
            "in_out_amount_ratio": _safe_ratio(total_received, total_sent),
            "net_flow_ratio": _safe_ratio(total_received - total_sent, total_received + total_sent),
            "send_fraction": _safe_ratio(len(sends), len(account_df)),
            "tx_per_counterparty": _safe_ratio(len(account_df), len(counterparties)),
            "counterparty_per_tx": _safe_ratio(len(counterparties), len(account_df)),
            "burstiness": _safe_ratio(gap_std, gap_mean),
            "timestamp_second_zero_fraction": float((seconds == 0).mean()),
            "account_id_labelled": float(account_label),
            "tx_id_labelled_fraction": tx_label_fraction,
            "device_id_labelled": float(device_label),
        }
    )

    if context is not None:
        graph_features = context.account_features(account)
        row.update({key: float(value) for key, value in graph_features.items()})

    return row


def feature_table(
    df: pd.DataFrame,
    truth: Mapping[str, bool],
    *,
    context: GraphContext | None = None,
) -> pd.DataFrame:
    """One row per labelled account, all audited features plus the label."""
    detector = BehavioralAnomalyDetector()
    if context is None:
        context = FinancialGraphEngine().build_context(df)
    rows: list[dict[str, Any]] = []
    for account, is_mule in truth.items():
        features = account_features(df, account, detector=detector, context=context)
        features["account"] = account
        features["is_mule"] = bool(is_mule)
        rows.append(features)
    return pd.DataFrame(rows)


def univariate_auc(
    table: pd.DataFrame,
    *,
    label_column: str = "is_mule",
) -> dict[str, dict[str, Any]]:
    """ROC-AUC of every numeric column against the label.

    AUC is reported in the direction of the raw value. ``strength`` is
    ``max(AUC, 1-AUC)`` and ``direction`` says whether higher or lower values
    lean mule, so a feature is not hidden by being inverted.
    """
    labels = table[label_column].astype(int).to_numpy()
    output: dict[str, dict[str, Any]] = {}
    for column in table.columns:
        if column in {label_column, "account"}:
            continue
        values = pd.to_numeric(table[column], errors="coerce").to_numpy(dtype=float)
        if not np.all(np.isfinite(values)) or values.std() == 0.0:
            continue
        if labels.sum() == 0 or labels.sum() == len(labels):
            continue
        auc = float(roc_auc_score(labels, values))
        output[column] = {
            "auc": round(auc, 6),
            "strength": round(max(auc, 1.0 - auc), 6),
            "direction": "higher_is_mule" if auc >= 0.5 else "lower_is_mule",
        }
    return output


ID_TOKEN_FEATURES: tuple[str, ...] = (
    "account_id_labelled",
    "tx_id_labelled_fraction",
    "device_id_labelled",
)


def constant_columns(
    table: pd.DataFrame,
    *,
    label_column: str = "is_mule",
) -> list[dict[str, Any]]:
    """Report columns that carry no account-level variation.

    ``univariate_auc`` skips zero-variance columns because AUC is undefined.
    That is exactly how a hard identifier leak can hide: if every account id
    contains a ``MULE``/``LEGIT`` token, ``account_id_labelled`` is constant
    ``1.0``. A constant ``0.0`` means no label token was found in any id.
    """
    rows: list[dict[str, Any]] = []
    for column in table.columns:
        if column in {label_column, "account"}:
            continue
        values = pd.to_numeric(table[column], errors="coerce").to_numpy(dtype=float)
        if values.size == 0 or not np.all(np.isfinite(values)):
            continue
        if float(np.max(values) - np.min(values)) != 0.0:
            continue
        value = float(values[0])
        is_id_token = column in ID_TOKEN_FEATURES
        rows.append(
            {
                "feature": column,
                "value": round(value, 6),
                "id_token_feature": is_id_token,
                "leak": bool(is_id_token and value > 0.0),
                "note": TELL_EXPLANATIONS.get(
                    column,
                    "Constant column; it carries no account-level variation.",
                ),
            }
        )
    return sorted(rows, key=lambda item: (not item["leak"], item["feature"]))


def high_leak_features(
    aucs: Mapping[str, Mapping[str, Any]],
    *,
    threshold: float = 0.95,
) -> list[dict[str, Any]]:
    """Features whose univariate separation crosses ``threshold``."""
    rows: list[dict[str, Any]] = []
    for name, values in aucs.items():
        if values["strength"] >= threshold:
            rows.append(
                {
                    "feature": name,
                    "auc": values["auc"],
                    "strength": values["strength"],
                    "direction": values["direction"],
                    "explanation": TELL_EXPLANATIONS.get(
                        name, "Generator convention; inspect the feature definition."
                    ),
                }
            )
    return sorted(rows, key=lambda item: (-item["strength"], item["feature"]))


def summarize_engine_scores(
    scores: Mapping[str, Mapping[str, float]],
    truth: Mapping[str, bool],
) -> dict[str, dict[str, Any]]:
    """AUC for each engine score against the same labels."""
    labels = np.asarray([1 if truth[a] else 0 for a in sorted(truth)], dtype=int)
    rows: dict[str, dict[str, Any]] = {}
    for name, score_map in scores.items():
        values = np.asarray([float(score_map[a]) for a in sorted(truth)], dtype=float)
        if labels.sum() == 0 or labels.sum() == len(labels) or values.std() == 0.0:
            rows[name] = {"auc": None, "strength": None, "explanation": ENGINE_EXPLANATIONS.get(name, "")}
            continue
        auc = float(roc_auc_score(labels, values))
        rows[name] = {
            "auc": round(auc, 6),
            "strength": round(max(auc, 1.0 - auc), 6),
            "direction": "higher_is_mule" if auc >= 0.5 else "lower_is_mule",
            "explanation": ENGINE_EXPLANATIONS.get(name, ""),
        }
    return rows
