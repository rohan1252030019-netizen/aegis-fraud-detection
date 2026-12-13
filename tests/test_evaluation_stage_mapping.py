"""The evaluation harness must derive latency buckets from the canonical config."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import (  # noqa: E402
    evaluate_aegis_pipeline,
    stage_latency_buckets,
    summary_stats,
)
from ml.pipeline_stages import ORCHESTRATOR_STAGES  # noqa: E402


class FakeOllama:
    _cached_available = False

    def is_available(self):
        return False


class FakeOrchestrator:
    def __init__(self, stages):
        self.ollama_client = FakeOllama()
        self.stages = stages

    def run_account_investigation(self, account_id, df, **kwargs):
        return {
            "risk_profile": {"composite_score": 90.0, "risk_level": "CRITICAL"},
            "total_execution_ms": 12.5,
            "pipeline_trace": [{"stage": name, "duration_ms": 1.0} for name in self.stages],
        }


def test_buckets_match_canonical_orchestrator_stages():
    assert list(stage_latency_buckets()) == ORCHESTRATOR_STAGES


def test_summary_stats_reports_all_percentiles():
    stats = summary_stats([1.0, 2.0, 3.0, 4.0, 100.0])
    assert stats["n"] == 5
    assert stats["mean"] == 22.0
    assert stats["p50"] == 3.0
    assert stats["p95"] == pytest.approx(80.8)
    assert stats["p99"] == pytest.approx(96.16)
    assert summary_stats([]) == {"n": 0, "mean": None, "p50": None, "p95": None, "p99": None}


def test_known_legacy_stage_name_fails_loudly():
    orchestrator = FakeOrchestrator(["PREPROCESSING", "BEHAVIORAL_ANOMALY"])
    with pytest.raises(RuntimeError, match="BEHAVIORAL_ANOMALY"):
        evaluate_aegis_pipeline(pd.DataFrame(), {"ACC_1": True}, orchestrator)


def test_canonical_trace_fills_every_bucket():
    orchestrator = FakeOrchestrator(ORCHESTRATOR_STAGES)
    _, _, _, buckets = evaluate_aegis_pipeline(
        pd.DataFrame(), {"ACC_1": True}, orchestrator
    )
    assert set(buckets) == set(ORCHESTRATOR_STAGES)
    assert all(len(values) == 1 for values in buckets.values()), buckets
