"""Unit coverage for ML utility functions the suite previously never executed."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.evaluation.leak_audit import _entropy, _safe_ratio  # noqa: E402
from ml.evaluation.provenance import compute_file_sha256  # noqa: E402
from ml.features.config_loader import (  # noqa: E402
    _parse_scalar,
    _simple_yaml_load,
    load_detection_thresholds,
)
from ml.features.privacy import sanitize_log_telemetry  # noqa: E402
from ml.fusion.advanced import (  # noqa: E402
    SupervisedStackingFusion,
    cost_sensitive_threshold_optimization,
    disjunctive_max_signal_fusion,
    graph_aware_adaptive_fusion,
    reliability_aware_adaptive_fusion,
    static_weighted_fusion,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", True),
        ("False", False),
        ("[]", []),
        ("{}", {}),
        ('"quoted"', "quoted"),
        ("'single'", "single"),
        ("42", 42),
        ("1.5", 1.5),
        ("[1, 2]", [1, 2]),
        ("[a, b]", ["a", "b"]),
        ("config/detection_thresholds.yaml", "config/detection_thresholds.yaml"),
    ],
)
def test_parse_scalar_handles_yaml_scalars(raw, expected):
    assert _parse_scalar(raw) == expected


def test_simple_yaml_load_handles_comments_nested_maps_and_lists():
    text = """
# top comment
P0:
  structuring_amount_min: 2000    # inline comment
  enabled: true
  name: "P0 rules"
weights: [0.2, 0.3]
"""
    parsed = _simple_yaml_load(text)
    assert parsed["P0"]["structuring_amount_min"] == 2000
    assert parsed["P0"]["enabled"] is True
    assert parsed["P0"]["name"] == "P0 rules"
    assert parsed["weights"] == [0.2, 0.3]


def test_load_detection_thresholds_reads_explicit_path(tmp_path: Path):
    cfg = tmp_path / "thresholds.yaml"
    cfg.write_text("structuring_amount_min: 2500\nvelocity_max_tx: 7\n", encoding="utf-8")
    loaded = load_detection_thresholds(str(cfg))
    assert loaded["structuring_amount_min"] == 2500
    assert loaded["velocity_max_tx"] == 7


def test_static_weighted_fusion_is_weight_normalised_mean():
    assert static_weighted_fusion(100.0, 0.0, 0.0) == pytest.approx(35.0)
    assert static_weighted_fusion(0.0, 100.0, 0.0) == pytest.approx(35.0)
    assert static_weighted_fusion(0.0, 0.0, 100.0) == pytest.approx(30.0)
    assert static_weighted_fusion(120.0, 120.0, 120.0) == pytest.approx(100.0)


def test_graph_aware_fusion_gates_absent_graph_signal():
    score, weights = graph_aware_adaptive_fusion(40.0, 60.0, 0.0)
    assert weights["graph"] == 0.0
    assert score == pytest.approx(50.0)

    score, weights = graph_aware_adaptive_fusion(40.0, 60.0, 80.0)
    assert weights == {"temporal": 0.35, "behavioral": 0.35, "graph": 0.30}
    assert score == pytest.approx(0.35 * 40 + 0.35 * 60 + 0.30 * 80)


def test_disjunctive_fusion_rewards_a_single_extreme_layer():
    assert disjunctive_max_signal_fusion(90.0, 10.0, 5.0) == pytest.approx(0.70 * 90 + 0.30 * 10)
    assert disjunctive_max_signal_fusion(95.0, 95.0, 95.0) == pytest.approx(95.0)


def test_reliability_aware_fusion_normalises_weights():
    score, weights = reliability_aware_adaptive_fusion(10.0, 20.0, 30.0)
    assert sum(weights.values()) == pytest.approx(1.0)
    assert 10.0 <= score <= 30.0
    assert weights["graph"] > weights["temporal"]


def test_supervised_stacking_requires_fit_and_ranks_positives_higher():
    rng = np.random.default_rng(2026)
    n = 160
    y = rng.integers(0, 2, n)
    temporal = np.clip(50 + y * 30 + rng.normal(0, 8, n), 0, 100)
    behavioral = np.clip(45 + y * 35 + rng.normal(0, 8, n), 0, 100)
    graph = np.clip(40 + y * 25 + rng.normal(0, 10, n), 0, 100)

    model = SupervisedStackingFusion(random_state=7)
    with pytest.raises(RuntimeError):
        model.predict_risk(temporal, behavioral, graph)

    model.fit_cv(temporal, behavioral, graph, y, n_splits=4)
    preds = model.predict_risk(temporal, behavioral, graph)
    assert preds.shape == y.shape
    assert np.all(preds >= 0) and np.all(preds <= 100)
    assert preds[y == 1].mean() > preds[y == 0].mean()


def test_cost_sensitive_threshold_optimizer_respects_cost_assumptions():
    y = np.array([0] * 80 + [1] * 20)
    scores = np.concatenate([np.linspace(5, 60, 80), np.linspace(55, 95, 20)])
    result = cost_sensitive_threshold_optimization(
        y, scores, cost_fp=50.0, cost_fn=5000.0
    )
    assert 5.0 <= result["optimal_threshold"] <= 95.0
    assert result["minimum_cost"] >= 0
    assert result["cost_assumptions"] == {
        "cost_false_positive": 50.0,
        "cost_false_negative": 5000.0,
    }
    # Expensive misses push the threshold down relative to a symmetric cost.
    symmetric = cost_sensitive_threshold_optimization(
        y, scores, cost_fp=5000.0, cost_fn=50.0
    )
    assert result["optimal_threshold"] <= symmetric["optimal_threshold"]


def test_privacy_telemetry_masks_pii_recursively():
    masked = sanitize_log_telemetry(
        {
            "account": "ACC_1",
            "ip_address": "203.0.113.9",
            "nested": {"device_id": "DEV-ABC", "location": "Mumbai", "amount": 10},
            "items": [{"ip_address": "198.51.100.7"}],
        }
    )
    assert masked["account"] == "ACC_1"
    assert masked["ip_address"] != "203.0.113.9"
    assert masked["nested"]["device_id"] != "DEV-ABC"
    assert masked["nested"]["location"] != "Mumbai"
    assert masked["nested"]["amount"] == 10
    assert masked["items"][0]["ip_address"] != "198.51.100.7"


def test_provenance_sha256_matches_hashlib(tmp_path: Path):
    f = tmp_path / "artifact.bin"
    f.write_bytes(b"aegis-provenance")
    assert compute_file_sha256(f) == hashlib.sha256(b"aegis-provenance").hexdigest()


def test_leak_audit_helpers_handle_zero_denominators():
    assert _safe_ratio(3, 0) == 0.0
    assert _safe_ratio(3, 6) == 0.5
    assert _entropy([]) == 0.0
    assert _entropy([0.0, 0.0]) == 0.0
    assert _entropy([1.0, 1.0]) == pytest.approx(np.log(2))
