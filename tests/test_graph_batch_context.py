"""Batch graph context must be independent per window and behaviour-preserving."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.graph.engine import FinancialGraphEngine  # noqa: E402

TS = "2026-01-01T00:00:00+00:00"


def _frame(prefix: str) -> pd.DataFrame:
    rows = []
    # Fan-out source: one sender, five receivers.
    for i in range(5):
        rows.append(
            {
                "transaction_id": f"TX_{prefix}_OUT_{i}",
                "sender_account_id": f"{prefix}_SRC",
                "receiver_account_id": f"{prefix}_M{i}",
                "amount": 100.0,
                "timestamp": TS,
                "device_id": f"DEV_{prefix}_SRC",
            }
        )
    # Fan-in destination: five senders, one receiver sharing a device.
    for i in range(5):
        rows.append(
            {
                "transaction_id": f"TX_{prefix}_IN_{i}",
                "sender_account_id": f"{prefix}_S{i}",
                "receiver_account_id": f"{prefix}_DST",
                "amount": 900.0,
                "timestamp": TS,
                "device_id": f"DEV_{prefix}_SHARED",
            }
        )
    # Two-node cycle.
    rows.append(
        {
            "transaction_id": f"TX_{prefix}_C1",
            "sender_account_id": f"{prefix}_C1",
            "receiver_account_id": f"{prefix}_C2",
            "amount": 500.0,
            "timestamp": TS,
            "device_id": f"DEV_{prefix}_C1",
        }
    )
    rows.append(
        {
            "transaction_id": f"TX_{prefix}_C2",
            "sender_account_id": f"{prefix}_C2",
            "receiver_account_id": f"{prefix}_C1",
            "amount": 490.0,
            "timestamp": TS,
            "device_id": f"DEV_{prefix}_C2",
        }
    )
    return pd.DataFrame(rows)


def test_contexts_do_not_alias_each_other_or_the_engine_graph():
    engine = FinancialGraphEngine()
    first = engine.build_context(_frame("A"))
    second = engine.build_context(_frame("B"))

    assert "A_SRC" in first.graph
    assert "B_SRC" not in first.graph
    assert "B_SRC" in second.graph
    assert "A_SRC" not in second.graph
    # The legacy single-graph path is a separate object as well.
    assert first.graph is not engine.G
    assert second.graph is not engine.G


def test_batch_context_reproduces_per_account_detection_exactly():
    frame = _frame("A")
    accounts = sorted(
        set(frame["sender_account_id"]).union(frame["receiver_account_id"])
    )
    engine = FinancialGraphEngine()
    context = engine.build_context(frame)

    legacy_engine = FinancialGraphEngine()
    for account in accounts:
        legacy = legacy_engine.analyze_account(account, frame)
        batched = engine.analyze_account(account, frame, context=context)
        assert legacy.network_risk_score == batched.network_risk_score
        assert [p["pattern"] for p in legacy.detected_patterns] == [
            p["pattern"] for p in batched.detected_patterns
        ]
        assert legacy.fan_in_degree == batched.fan_in_degree
        assert legacy.fan_out_degree == batched.fan_out_degree
        assert set(legacy.shared_device_accounts) == set(batched.shared_device_accounts)


def test_batch_context_diagnostics_match_analyze_account():
    frame = _frame("A")
    engine = FinancialGraphEngine()
    context = engine.build_context(frame)
    features = context.account_features("A_SRC")
    evidence = engine.analyze_account("A_SRC", frame, context=context)
    assert features["out_degree"] == evidence.out_degree == 5
    assert features["in_degree"] == evidence.in_degree == 0
    assert features["unique_receivers"] == 5
