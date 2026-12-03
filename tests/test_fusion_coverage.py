"""Fusion coverage, contribution accounting and uncertainty tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.fusion.engine import EvidenceFusionEngine  # noqa: E402


def test_missing_layer_redistributes_weight_instead_of_zero_risk():
    engine = EvidenceFusionEngine()
    complete = engine.fuse(
        account_id="ACC_1",
        temporal_score=60.0,
        behavioral_score=60.0,
        graph_score=60.0,
        historical_score=60.0,
        contextual_score=60.0,
    )
    assert complete.composite_score == pytest.approx(60.0)
    assert complete.layer_coverage == 1.0
    assert complete.missing_layers == []

    partial = engine.fuse(
        account_id="ACC_1",
        temporal_score=60.0,
        behavioral_score=60.0,
        graph_score=60.0,
        historical_score=60.0,
        contextual_score=0.0,
        available_layers={"contextual": False},
    )
    # Missing contextual evidence must not drag the score down as if it were
    # a measured zero.
    assert partial.composite_score == pytest.approx(60.0)
    assert partial.raw_weighted_score == pytest.approx(54.0)
    assert partial.layer_coverage == pytest.approx(0.9)
    assert partial.missing_layers == ["contextual"]
    assert partial.layer_scores["contextual"].available is False
    assert partial.layer_scores["contextual"].effective_weight == 0.0
    assert "redistributed" in partial.layer_scores["contextual"].note


def test_layer_contributions_sum_to_composite():
    engine = EvidenceFusionEngine()
    profile = engine.fuse(
        account_id="ACC_2",
        temporal_score=40.0,
        behavioral_score=70.0,
        graph_score=90.0,
        historical_score=10.0,
        contextual_score=50.0,
    )
    total = sum(profile.layer_contributions.values())
    assert total == pytest.approx(profile.composite_score, abs=0.1)
    for name, contribution in profile.layer_contributions.items():
        layer = profile.layer_scores[
            "threat_memory" if name == "historical" else name
        ]
        assert layer.contribution == pytest.approx(contribution, abs=0.01)


def test_engine_disagreement_lowers_confidence():
    engine = EvidenceFusionEngine()
    agreeing = engine.fuse(
        account_id="ACC_A",
        temporal_score=70.0,
        behavioral_score=70.0,
        graph_score=70.0,
        historical_score=70.0,
        contextual_score=70.0,
    )
    conflicting = engine.fuse(
        account_id="ACC_B",
        temporal_score=95.0,
        behavioral_score=5.0,
        graph_score=95.0,
        historical_score=5.0,
        contextual_score=95.0,
    )
    assert agreeing.engine_disagreement == pytest.approx(0.0, abs=0.01)
    assert conflicting.engine_disagreement > 30.0
    assert conflicting.confidence < agreeing.confidence
    assert conflicting.confidence_factors["engine_agreement"] < 0.5


def test_score_is_not_reported_as_a_calibrated_probability():
    engine = EvidenceFusionEngine()
    profile = engine.fuse(account_id="ACC_C", graph_score=90.0)
    payload = profile.to_dict()
    assert payload["probability_calibrated"] is False
    assert payload["calibrated_fraud_probability"] is None
    assert "not a calibrated" in payload["calibration_note"] or "No calibrated" in payload["calibration_note"]


def test_degraded_behavioral_layer_is_excluded():
    engine = EvidenceFusionEngine()
    profile = engine.fuse(
        account_id="ACC_D",
        temporal_score=80.0,
        behavioral_score=80.0,
        graph_score=80.0,
        historical_score=0.0,
        available_layers={"behavioral": False, "contextual": False},
    )
    assert profile.layer_scores["behavioral"].available is False
    assert profile.layer_scores["behavioral"].effective_weight == 0.0
    assert set(profile.missing_layers) == {"behavioral", "contextual"}
    # Temporal + graph + historical carry the full available weight.
    assert profile.layer_coverage == pytest.approx(0.65)
    # Historical is available but genuinely zero (no match), so it legitimately
    # lowers the redistributed score.
    assert profile.composite_score == pytest.approx(67.7, abs=0.1)
