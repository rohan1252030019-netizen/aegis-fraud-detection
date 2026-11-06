"""Graph rule variants v2 (experimental, Phase 2.2).

``ml/graph/engine.py`` is ``graph_rules_v1`` and is kept byte-for-byte: it is the
default and it is the patent-relevant implementation. This module adds
versioned, config-flagged variants:

* ``c1``: hub / merchant discrimination. Degree alone is not enough when the
  account repeats counterparties or shows hub-like amount variation.
* ``c2``: time-windowed edges. Fan-in, fan-out and conduit use unique
  counterparties inside a rolling 24h/1h window instead of the whole 7 days.
* ``c3``: transaction-count-aware degrees. Many transactions to few
  counterparties is a separate pattern from many unique counterparties.
* ``v2``: c1 + c2 + c3 together.

Nothing here changes the default. The orchestrator only selects a variant when
``AEGIS_GRAPH_RULES`` is set to one of the variant names.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd

from ml.fusion.evidence import EvidenceItem, EvidenceSeverity, EvidenceSourceType
from ml.graph.engine import FinancialGraphEngine, GraphContext, GraphEvidence


VARIANTS: tuple[str, ...] = ("v1", "c1", "c2", "c3", "v2")
DEFAULT_VARIANT = "v1"
ENV_VAR = "AEGIS_GRAPH_RULES"


def configured_variant() -> str:
    """Read the config flag. Unknown values fall back to v1, never to v2."""
    value = os.environ.get(ENV_VAR, DEFAULT_VARIANT).strip().lower()
    return value if value in VARIANTS else DEFAULT_VARIANT


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = pd.Timestamp(value)
    except Exception:
        return None
    if parsed is pd.NaT:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")
    return parsed.to_pydatetime()


def _edge_events(context: GraphContext, account: str, incoming: bool) -> list[tuple[datetime, str]]:
    """(timestamp, counterparty) for every transaction on the account's edges."""
    events: list[tuple[datetime, str]] = []
    pairs = context.graph.in_edges(account, data=True) if incoming else context.graph.out_edges(
        account, data=True
    )
    for source, target, data in pairs:
        counterparty = str(source) if incoming else str(target)
        for tx in data.get("transactions", []) or []:
            timestamp = _parse_ts(tx.get("ts"))
            if timestamp is not None:
                events.append((timestamp, counterparty))
    return events


def _max_unique_in_window(events: list[tuple[datetime, str]], minutes: float) -> int:
    """Maximum unique counterparties in any rolling window of ``minutes``."""
    if not events:
        return 0
    ordered = sorted(events, key=lambda item: item[0])
    best = 0
    left = 0
    counts: dict[str, int] = {}
    for right, (timestamp, counterparty) in enumerate(ordered):
        counts[counterparty] = counts.get(counterparty, 0) + 1
        while (timestamp - ordered[left][0]).total_seconds() > minutes * 60.0:
            old = ordered[left][1]
            counts[old] -= 1
            if counts[old] == 0:
                del counts[old]
            left += 1
        best = max(best, len(counts))
    return best


def _amount_cv(amounts: list[float]) -> float:
    if not amounts:
        return 0.0
    values = pd.Series(amounts, dtype=float)
    mean = float(values.mean())
    return float(values.std(ddof=0) / mean) if mean else 0.0


@dataclass(frozen=True)
class VariantFeatures:
    in_degree: int
    out_degree: int
    in_transactions: int
    out_transactions: int
    in_repeat_ratio: float
    out_repeat_ratio: float
    in_degree_1h: int
    out_degree_1h: int
    in_degree_24h: int
    out_degree_24h: int
    in_amount_cv: float
    out_amount_cv: float
    shared_device_accounts: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "in_degree": self.in_degree,
            "out_degree": self.out_degree,
            "in_transactions": self.in_transactions,
            "out_transactions": self.out_transactions,
            "in_repeat_ratio": round(self.in_repeat_ratio, 4),
            "out_repeat_ratio": round(self.out_repeat_ratio, 4),
            "in_degree_1h": self.in_degree_1h,
            "out_degree_1h": self.out_degree_1h,
            "in_degree_24h": self.in_degree_24h,
            "out_degree_24h": self.out_degree_24h,
            "in_amount_cv": round(self.in_amount_cv, 4),
            "out_amount_cv": round(self.out_amount_cv, 4),
            "shared_device_accounts": self.shared_device_accounts,
        }


def variant_features(context: GraphContext, account: str) -> VariantFeatures:
    if account not in context.graph:
        return VariantFeatures(0, 0, 0, 0, 0.0, 0.0, 0, 0, 0, 0, 0.0, 0.0, 0)
    in_edges = list(context.graph.in_edges(account, data=True))
    out_edges = list(context.graph.out_edges(account, data=True))
    in_transactions = sum(int(data.get("count", 0)) for _, _, data in in_edges)
    out_transactions = sum(int(data.get("count", 0)) for _, _, data in out_edges)
    in_amounts = [
        float(tx.get("amount", 0.0) or 0.0)
        for _, _, data in in_edges
        for tx in (data.get("transactions") or [])
    ]
    out_amounts = [
        float(tx.get("amount", 0.0) or 0.0)
        for _, _, data in out_edges
        for tx in (data.get("transactions") or [])
    ]
    in_events = _edge_events(context, account, incoming=True)
    out_events = _edge_events(context, account, incoming=False)
    shared = 0
    for device in context.account_devices.get(account, set()):
        shared = max(shared, len(context.device_accounts.get(device, set())) - 1)
    return VariantFeatures(
        in_degree=len(in_edges),
        out_degree=len(out_edges),
        in_transactions=in_transactions,
        out_transactions=out_transactions,
        in_repeat_ratio=(1.0 - len(in_edges) / in_transactions) if in_transactions else 0.0,
        out_repeat_ratio=(1.0 - len(out_edges) / out_transactions) if out_transactions else 0.0,
        in_degree_1h=_max_unique_in_window(in_events, 60),
        out_degree_1h=_max_unique_in_window(out_events, 60),
        in_degree_24h=_max_unique_in_window(in_events, 1_440),
        out_degree_24h=_max_unique_in_window(out_events, 1_440),
        in_amount_cv=_amount_cv(in_amounts),
        out_amount_cv=_amount_cv(out_amounts),
        shared_device_accounts=shared,
    )


def _base_components(v1: GraphEvidence) -> dict[str, float]:
    components = {"FAN_IN": 0.0, "FAN_OUT": 0.0, "RAPID_PASSTHROUGH_CONDUIT": 0.0}
    for pattern in v1.detected_patterns:
        name = pattern.get("pattern")
        if name == "FAN_IN":
            components["FAN_IN"] = 35.0
        elif name == "FAN_OUT":
            components["FAN_OUT"] = 35.0
        elif name == "RAPID_PASSTHROUGH_CONDUIT":
            components["RAPID_PASSTHROUGH_CONDUIT"] = 55.0
    return components


PATTERN_WEIGHTS: dict[str, float] = {
    "FAN_IN": 35.0,
    "FAN_OUT": 35.0,
    "RAPID_PASSTHROUGH_CONDUIT": 55.0,
    "CIRCULAR_FUND_ROUTING": 40.0,
    "SHARED_DEVICE_ASSOCIATION": 30.0,
}


def _v1_uncapped_score(v1: GraphEvidence) -> float:
    """Rebuild v1's risk total before its 100-point cap.

    ``GraphEvidence.network_risk_score`` is capped at 100. Subtracting a
    degree-based component from a capped score undercounts the remaining
    shared-device and cycle components when v1 saturated, so variants sum the
    known rule weights directly.
    """
    return sum(
        PATTERN_WEIGHTS.get(str(pattern.get("pattern")), 0.0)
        for pattern in v1.detected_patterns
    )


def _c1_keep_fan_in(features: VariantFeatures) -> bool:
    if features.in_degree < 4 or features.out_degree > 2:
        return False
    # A repeated counterparty or hub-like amount variation needs a higher
    # degree before it is treated as a collection node.
    if features.in_repeat_ratio >= 0.35 and features.in_degree < 6:
        return False
    if features.in_amount_cv > 1.2 and features.in_degree < 6:
        return False
    return True


def _c1_keep_fan_out(features: VariantFeatures) -> bool:
    if features.out_degree < 4 or features.in_degree > 2:
        return False
    if features.out_repeat_ratio >= 0.35 and features.out_degree < 6:
        return False
    if features.out_amount_cv > 1.2 and features.out_degree < 6:
        return False
    return True


def _c2_fan_in(features: VariantFeatures) -> bool:
    return features.in_degree_24h >= 4 and features.out_degree_24h <= 2


def _c2_fan_out(features: VariantFeatures) -> bool:
    return features.out_degree_24h >= 4 and features.in_degree_24h <= 2


def _c2_conduit(features: VariantFeatures) -> bool:
    return features.in_degree_1h >= 3 and features.out_degree_1h >= 3


def _c3_patterns(features: VariantFeatures) -> list[str]:
    patterns: list[str] = []
    if (
        features.out_transactions >= 8
        and features.out_degree <= 4
        and features.out_repeat_ratio >= 0.4
    ):
        patterns.append("HIGH_COUNT_FAN_OUT")
    if (
        features.in_transactions >= 8
        and features.in_degree <= 4
        and features.in_repeat_ratio >= 0.4
    ):
        patterns.append("HIGH_COUNT_FAN_IN")
    return patterns


def _score_from_v1(
    v1: GraphEvidence,
    features: VariantFeatures,
    variant: str,
) -> dict[str, Any]:
    """Score a non-v1 variant from cached v1 evidence and variant features."""
    components = _base_components(v1)
    score = _v1_uncapped_score(v1)
    patterns: list[dict[str, Any]] = []

    # Keep cycle and shared-device components from v1 untouched.
    for pattern in v1.detected_patterns:
        if pattern.get("pattern") not in {
            "FAN_IN",
            "FAN_OUT",
            "RAPID_PASSTHROUGH_CONDUIT",
        }:
            patterns.append(pattern)

    # Remove the v1 degree-based components; they are rebuilt below.
    score -= sum(components.values())

    fan_in = False
    fan_out = False
    conduit = False
    if variant == "c1":
        fan_in = _c1_keep_fan_in(features)
        fan_out = _c1_keep_fan_out(features)
        conduit = features.in_degree >= 3 and features.out_degree >= 3
    elif variant == "c2":
        fan_in = _c2_fan_in(features)
        fan_out = _c2_fan_out(features)
        conduit = _c2_conduit(features)
    elif variant == "c3":
        fan_in = features.in_degree >= 4 and features.out_degree <= 2
        fan_out = features.out_degree >= 4 and features.in_degree <= 2
        conduit = features.in_degree >= 3 and features.out_degree >= 3
    else:  # v2
        fan_in = _c2_fan_in(features) and _c1_keep_fan_in(features)
        fan_out = _c2_fan_out(features) and _c1_keep_fan_out(features)
        conduit = _c2_conduit(features)

    if fan_in:
        score += 35.0
        patterns.append(
            {
                "pattern": "FAN_IN",
                "description": f"Fan-in pattern: {features.in_degree} accounts converging funds",
                "severity": 0.75,
            }
        )
    if fan_out:
        score += 35.0
        patterns.append(
            {
                "pattern": "FAN_OUT",
                "description": f"Fan-out pattern: dispersing to {features.out_degree} accounts",
                "severity": 0.75,
            }
        )
    if conduit:
        score += 55.0
        patterns.append(
            {
                "pattern": "RAPID_PASSTHROUGH_CONDUIT",
                "description": (
                    f"Conduit node (in={features.in_degree}, out={features.out_degree})"
                ),
                "severity": 0.90,
            }
        )

    if variant in {"c3", "v2"}:
        for name in _c3_patterns(features):
            score += 45.0
            patterns.append(
                {
                    "pattern": name,
                    "description": (
                        f"High transaction count on few counterparties "
                        f"(in={features.in_transactions}/{features.in_degree}, "
                        f"out={features.out_transactions}/{features.out_degree})"
                    ),
                    "severity": 0.80,
                }
            )

    return {
        "score": min(100.0, round(score, 1)),
        "patterns": patterns,
        "features": features.as_dict(),
    }


def score_variant(
    context: GraphContext,
    account: str,
    variant: str = DEFAULT_VARIANT,
) -> dict[str, Any]:
    """Score one account under a named rule variant.

    ``v1`` delegates to ``FinancialGraphEngine`` so the default rules are not
    duplicated. The other variants start from the v1 cycle/shared-device
    components and replace only the degree-based components.
    """
    if variant not in VARIANTS:
        raise ValueError(f"unknown graph rule variant: {variant!r}")
    v1 = FinancialGraphEngine().analyze_account(account, context=context)
    if variant == "v1":
        return {
            "score": v1.network_risk_score,
            "patterns": v1.detected_patterns,
            "features": None,
        }
    return _score_from_v1(v1, variant_features(context, account), variant)


def score_variants(
    context: GraphContext,
    account: str,
    variants: tuple[str, ...] = VARIANTS,
) -> dict[str, dict[str, Any]]:
    """Score one account under several variants with shared work.

    LOAO scores every account under every variant, which made the naive loop
    recompute v1 evidence and the variant features up to five times per account.
    This computes both once and reuses them.
    """
    unknown = set(variants) - set(VARIANTS)
    if unknown:
        raise ValueError(f"unknown graph rule variants: {sorted(unknown)!r}")
    v1 = FinancialGraphEngine().analyze_account(account, context=context)
    output: dict[str, dict[str, Any]] = {}
    features: VariantFeatures | None = None
    for variant in variants:
        if variant == "v1":
            output[variant] = {
                "score": v1.network_risk_score,
                "patterns": v1.detected_patterns,
                "features": None,
            }
            continue
        if features is None:
            features = variant_features(context, account)
        output[variant] = _score_from_v1(v1, features, variant)
    return output


class FinancialGraphEngineV2(FinancialGraphEngine):
    """Same interface as v1, with a config-selected rule variant."""

    def __init__(self, variant: str | None = None):
        super().__init__()
        self.variant = variant or configured_variant()

    def analyze_account(self, account_id: str, df=None, context=None) -> GraphEvidence:
        if context is None:
            if df is not None:
                self.build_graph(df)
            context = self.build_context(df) if df is not None else None
        if context is None:
            return GraphEvidence(account_id=account_id)
        scored = score_variant(context, account_id, self.variant)
        v1 = super().analyze_account(account_id, context=context)
        evidence_items = [
            EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature=pattern["pattern"].lower(),
                observed_value=pattern.get("description", ""),
                expected_value="ordinary topology",
                severity=EvidenceSeverity.HIGH,
                score_contribution=0.0,
                rule_or_model=f"GraphEngine_Topology_{self.variant}",
                description=pattern.get("description", ""),
            )
            for pattern in scored["patterns"]
        ]
        return GraphEvidence(
            account_id=account_id,
            network_risk_score=scored["score"],
            detected_patterns=scored["patterns"],
            evidence_items=evidence_items,
            fan_in_degree=v1.fan_in_degree,
            fan_out_degree=v1.fan_out_degree,
            in_degree=v1.in_degree,
            out_degree=v1.out_degree,
            cycles_detected=v1.cycles_detected,
            shared_device_accounts=v1.shared_device_accounts,
            confidence=0.94,
        )
