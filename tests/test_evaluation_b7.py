"""B7: time-based split, ranking metrics, bootstrap CIs and generated report."""
from __future__ import annotations

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import (  # noqa: E402
    bootstrap_ci,
    compute_metrics,
    evaluate_silo_baseline,
    generate_benchmark_dataset,
    precision_at_k,
    render_markdown,
)
from ml.pipeline_stages import ORCHESTRATOR_STAGES  # noqa: E402


def test_time_split_is_disjoint_in_accounts_and_time():
    now = datetime.now(timezone.utc)
    train_df, train_truth = generate_benchmark_dataset(
        num_legit=8,
        num_mule=4,
        seed=1,
        end_time=now - timedelta(days=14),
        namespace="TR",
        lookback_days=7.0,
    )
    test_df, test_truth = generate_benchmark_dataset(
        num_legit=8,
        num_mule=4,
        seed=2,
        end_time=now,
        namespace="TE",
        lookback_days=7.0,
    )
    assert set(train_truth).isdisjoint(set(test_truth))
    assert train_df["timestamp"].max() < test_df["timestamp"].min()


def test_compute_metrics_reports_all_headline_numbers():
    truth = {"A": True, "B": True, "C": False, "D": False}
    preds = {"A": True, "B": False, "C": True, "D": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.4, "D": 0.1}
    metrics = compute_metrics(truth, preds, scores)
    assert metrics["TP"] == 1
    assert metrics["FN"] == 1
    assert metrics["FP"] == 1
    assert metrics["TN"] == 1
    assert metrics["Precision"] == 0.5
    assert metrics["Recall"] == 0.5
    assert metrics["F1"] == 0.5
    assert metrics["FPR"] == 0.5
    assert metrics["FNR"] == 0.5
    assert metrics["PR_AUC"] == pytest.approx(1.0)


def test_precision_at_k_uses_score_ranking():
    truth = {"A": True, "B": False, "C": True, "D": False}
    scores = {"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.1}
    assert precision_at_k(truth, scores, 2) == 0.5
    assert precision_at_k(truth, scores, 4) == 0.5
    assert precision_at_k(truth, scores, 0) == 0.0


def test_bootstrap_ci_is_deterministic_and_bounded():
    truth = {f"A{i}": i < 5 for i in range(20)}
    preds = {f"A{i}": i < 4 for i in range(20)}
    scores = {f"A{i}": 1.0 - i / 20 for i in range(20)}
    first = bootstrap_ci(truth, preds, scores, iterations=200)
    second = bootstrap_ci(truth, preds, scores, iterations=200)
    assert first == second
    for metric in ("Precision", "Recall", "F1", "PR_AUC"):
        low, high = first[metric]
        assert low is not None and high is not None
        assert 0.0 <= low <= high <= 1.0


def test_silo_baseline_scores_are_threshold_consistent():
    now = datetime.now(timezone.utc).isoformat()
    df = pd.DataFrame(
        [
            {
                "transaction_id": "TX_1",
                "sender_account_id": "A",
                "receiver_account_id": "M",
                "amount": 10_000.0,
                "timestamp": now,
            },
            {
                "transaction_id": "TX_2",
                "sender_account_id": "B",
                "receiver_account_id": "M",
                "amount": 50.0,
                "timestamp": now,
            },
        ]
    )
    truth = {"A": True, "B": False}
    preds, scores, per_account_ms = evaluate_silo_baseline(df, truth)
    assert preds["A"] is True
    assert preds["B"] is False
    assert scores["A"] >= 1.0
    assert scores["B"] < 1.0
    assert per_account_ms >= 0.0


def test_report_is_generated_with_required_sections():
    metric = {
        "TP": 1,
        "FP": 0,
        "TN": 1,
        "FN": 0,
        "Precision": 1.0,
        "Recall": 1.0,
        "F1": 1.0,
        "PR_AUC": 1.0,
        "FPR": 0.0,
        "FNR": 0.0,
        "precision_at_k": 1.0,
        "precision_at_10": 1.0,
        "ci": {
            "Precision": (1.0, 1.0),
            "Recall": (1.0, 1.0),
            "F1": (1.0, 1.0),
            "PR_AUC": (1.0, 1.0),
        },
    }
    zero = {"n": 0, "mean": None, "p50": None, "p95": None, "p99": None}
    results = {
        "dataset": {
            "train_start": "2026-01-01T00:00:00+00:00",
            "train_end": "2026-01-08T00:00:00+00:00",
            "test_start": "2026-01-15T00:00:00+00:00",
            "test_end": "2026-01-22T00:00:00+00:00",
            "train_accounts": 10,
            "train_mules": 2,
            "test_accounts": 10,
            "test_mules": 2,
            "train_transactions": 100,
            "test_transactions": 100,
            "base_rate": 0.2,
        },
        "methods": {"AEGIS Multi-Layer": metric},
        "latency": {"n": 10, "mean": 10.0, "p50": 9.0, "p95": 12.0, "p99": 13.0},
        "stage_stats": {name: zero for name in ORCHESTRATOR_STAGES},
        "k_value": 2,
        "method_descriptions": {"AEGIS Multi-Layer": "pipeline"},
        "generated_at": "2026-01-22 00:00:00 UTC",
    }
    report = render_markdown(results)
    assert "SYNTHETIC_DETECTOR_ALIGNED" in report
    assert "Time-based" in report
    assert "PR-AUC" in report
    assert "precision@2" in report
    assert "95% Bootstrap Confidence Intervals" in report
    assert "p99 (ms)" in report
    assert "not independent validation" in report
