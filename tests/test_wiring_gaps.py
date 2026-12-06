"""Wiring gaps: V2.1 drift in the API helper and temporal batch-context options."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.drift import assess_v21_feature_drift_from_transactions  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402


def _tx_frame(amount: float, day_offset: int = 0, accounts: int = 12) -> pd.DataFrame:
    t0 = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc) + timedelta(days=day_offset)
    rows = []
    for i in range(accounts):
        rows.append(
            {
                "transaction_id": f"DRIFT_{day_offset}_{i}",
                "sender_account_id": f"DRIFT_ACC_{i}",
                "receiver_account_id": f"DRIFT_M_{i}",
                "amount": amount + i * 10.0,
                "timestamp": (t0 + timedelta(minutes=i)).isoformat(),
                "device_id": f"DRIFT_DEV_{i}",
                "channel": "UPI",
            }
        )
    return pd.DataFrame(rows)


def test_v21_drift_from_transactions_reports_shifted_v21_features():
    baseline = _tx_frame(amount=100.0, day_offset=0)
    current = _tx_frame(amount=9000.0, day_offset=30)
    result = assess_v21_feature_drift_from_transactions(baseline, current)

    assert result["baseline_samples"] >= 10
    assert result["current_samples"] >= 10
    assert "avg_amount" in result["features"]
    assert result["features"]["avg_amount"]["severity"] in {"WARNING", "CRITICAL"}
    assert result["status"] in {"WARNING", "DRIFT_DETECTED"}


def test_temporal_uses_batch_ctx_for_bin_bruteforce_ip_signal():
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    frame = pd.DataFrame(
        [
            {
                "transaction_id": f"IP_{i}",
                "sender_account_id": "ACC_IP",
                "receiver_account_id": f"M_{i}",
                "amount": 500.0 + i,
                "timestamp": (t0 + timedelta(seconds=30 * i)).isoformat(),
            }
            for i in range(3)
        ]
    )
    batch_ctx = {
        "beneficiary_map": {},
        "peel_chain_map": {},
        "ip_10m_map": {"ACC_IP": 7},
        "batch_drop_map": {},
    }
    _, patterns, _ = TemporalAnalysisEngine().analyze_rules(
        "ACC_IP", frame, batch_ctx=batch_ctx
    )
    assert "BIN_BRUTE_FORCE_BURST" in [p["pattern"] for p in patterns]


def _shared_ip_frame() -> pd.DataFrame:
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    rows = []
    for acc_idx in range(3):
        for tx_idx in range(2):
            rows.append(
                {
                    "transaction_id": f"SIP_{acc_idx}_{tx_idx}",
                    "sender_account_id": f"ACC_SIP_{acc_idx}",
                    "receiver_account_id": f"MERCH_{acc_idx}_{tx_idx}",
                    "amount": 100.0 + acc_idx,
                    "timestamp": (t0 + timedelta(minutes=tx_idx)).isoformat(),
                    "ip_address": "45.33.32.10",
                    "device_id": f"DEV_{acc_idx}",
                }
            )
    return pd.DataFrame(rows)


def test_pipeline_passes_graph_batch_context_into_temporal(monkeypatch):
    """The orchestrator must reuse its batch graph context instead of dropping it."""
    from app.services.pipeline_orchestrator import AegisPipelineOrchestrator

    orch = AegisPipelineOrchestrator()
    df = _shared_ip_frame()
    ctx = orch.build_context(df)

    expected_stats = ctx.graph_context.shared_ip_accounts.get("ACC_SIP_0")
    assert expected_stats is not None
    assert expected_stats[0] >= 3

    captured: dict[str, object] = {}
    original = orch.temporal_engine.analyze_rules

    def spy(account_id, frame, **kwargs):
        captured.update(kwargs)
        return original(account_id, frame, **kwargs)

    monkeypatch.setattr(orch.temporal_engine, "analyze_rules", spy)
    orch.run_account_investigation("ACC_SIP_0", df, context=ctx)

    assert captured.get("shared_ip_stats") == expected_stats
    assert captured.get("batch_ctx") is ctx.graph_context.p1_p2_context
