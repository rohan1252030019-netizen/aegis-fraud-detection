"""Protocol guards: chronological split, validation-only tuning, no self-training."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import build_time_split, evaluate_method, run_evaluation  # noqa: E402
from ml.behavioral.detector import BehavioralAnomalyDetector  # noqa: E402


@pytest.fixture(scope="module")
def split():
    return build_time_split(
        seed=101,
        accounts=40,
        mules=10,
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_three_windows_are_disjoint_in_accounts(split):
    truths = split["truths"]
    assert set(truths["train"]).isdisjoint(truths["validation"])
    assert set(truths["train"]).isdisjoint(truths["test"])
    assert set(truths["validation"]).isdisjoint(truths["test"])
    assert len(truths["train"]) == 40
    assert sum(truths["train"].values()) == 10


def test_windows_are_chronological_and_ordered(split):
    frames = split["frames"]
    assert frames["train"]["timestamp"].max() < frames["validation"]["timestamp"].min()
    assert frames["validation"]["timestamp"].max() < frames["test"]["timestamp"].min()
    for name in ("train", "validation", "test"):
        assert not frames[name].empty


def test_split_rejects_all_mule_cohort():
    with pytest.raises(ValueError):
        build_time_split(accounts=10, mules=10)


def _val_test_maps():
    val_truth = {f"V{i:02d}": i < 5 for i in range(20)}
    val_scores = {f"V{i:02d}": 20.0 - i for i in range(20)}
    test_truth = {f"T{i:02d}": i < 5 for i in range(20)}
    good_test = {f"T{i:02d}": 20.0 - i for i in range(20)}
    bad_test = {f"T{i:02d}": float(i) for i in range(20)}
    return val_truth, val_scores, test_truth, good_test, bad_test


def test_operating_point_does_not_depend_on_test_scores_or_labels():
    val_truth, val_scores, test_truth, good_test, bad_test = _val_test_maps()
    reference = evaluate_method(
        "reference",
        val_scores=val_scores,
        test_scores=good_test,
        val_truth=val_truth,
        test_truth=test_truth,
        bootstrap_iterations=20,
        seed=5,
    )
    reversed_ranking = evaluate_method(
        "reversed",
        val_scores=val_scores,
        test_scores=bad_test,
        val_truth=val_truth,
        test_truth=test_truth,
        bootstrap_iterations=20,
        seed=5,
    )
    assert reference["selected_threshold"] == reversed_ranking["selected_threshold"]
    assert reference["selected_k_validation"] == reversed_ranking["selected_k_validation"]
    assert reference["validation_operating_point"] == reversed_ranking["validation_operating_point"]
    # Only the frozen test evaluation may move.
    assert reference["AP"] != reversed_ranking["AP"]

    flipped_truth = {account: False for account in test_truth}
    flipped_truth[list(sorted(test_truth))[0]] = True
    flipped = evaluate_method(
        "flipped",
        val_scores=val_scores,
        test_scores=good_test,
        val_truth=val_truth,
        test_truth=flipped_truth,
        bootstrap_iterations=20,
        seed=5,
    )
    assert flipped["selected_threshold"] == reference["selected_threshold"]
    assert flipped["selected_k_validation"] == reference["selected_k_validation"]


def test_alert_queue_cut_is_reported_with_its_tie_block():
    val_truth = {f"V{i:03d}": i < 25 for i in range(100)}
    val_scores = {f"V{i:03d}": 100.0 - i for i in range(100)}
    test_truth = {f"T{i:03d}": i < 25 for i in range(100)}
    tied_test = {account: 1.0 for account in test_truth}
    metrics = evaluate_method(
        "tied",
        val_scores=val_scores,
        test_scores=tied_test,
        val_truth=val_truth,
        test_truth=test_truth,
        bootstrap_iterations=20,
        seed=5,
    )
    assert metrics["selected_k_validation"] == 1
    assert metrics["selected_k_test"] == 1
    assert metrics["cutoff_tied_fraction_test"] == 1.0
    assert metrics["cutoff_tie_count_test"] == len(test_truth)


def test_same_seed_and_end_time_reproduce_the_cohort(tmp_path):
    common = dict(
        accounts=12,
        mules=3,
        seed=21,
        bootstrap_iterations=5,
        paired_iterations=5,
        end_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        progress=False,
    )
    first = run_evaluation(
        output_path=tmp_path / "a.json", report_path=tmp_path / "a.md", **common
    )
    second = run_evaluation(
        output_path=tmp_path / "b.json", report_path=tmp_path / "b.md", **common
    )
    assert first["provenance"]["data_sha256"] == second["provenance"]["data_sha256"]
    primary = first["primary_method"]
    for key in ("AP", "Recall", "Precision", "Alerts", "selected_threshold"):
        assert first["methods"][primary][key] == second["methods"][primary][key]


def test_evaluation_never_trains_or_writes_a_deployed_artifact(tmp_path, monkeypatch):
    def _forbidden(*args, **kwargs):  # pragma: no cover - only fires on regression
        raise AssertionError(
            "evaluation must not call BehavioralAnomalyDetector.train; "
            "use fit_in_memory for evaluation-only refits"
        )

    monkeypatch.setattr(BehavioralAnomalyDetector, "train", _forbidden)
    artifact = tmp_path / "artifact.json"
    report = tmp_path / "EVALUATION.md"
    run_evaluation(
        accounts=12,
        mules=3,
        seed=13,
        bootstrap_iterations=10,
        paired_iterations=10,
        output_path=artifact,
        report_path=report,
        progress=False,
    )
    assert artifact.exists()
    assert report.exists()
    stored = json.loads(artifact.read_text(encoding="utf-8"))
    assert stored["protocol"]["split_type"].startswith("three chronological")
    assert stored["provenance"]["machine"]["versions"]["scikit-learn"] != "not installed"
    assert stored["primary_method"] in stored["methods"]
    # The evaluation-only refit is explicitly labelled, not passed off as deployed.
    assert any("train-window refit" in name for name in stored["methods"])


def test_llm_narration_can_be_disabled_without_network(monkeypatch):
    """Offline evaluation must never touch Ollama, even when it is configured."""
    from ml.llm.client import OllamaIntelligenceClient

    client = OllamaIntelligenceClient(
        base_url="http://127.0.0.1:11434", allow_private_networks=True
    )

    def _network_forbidden(*args, **kwargs):  # pragma: no cover - regression guard
        raise AssertionError("offline evaluation attempted an LLM network call")

    monkeypatch.setattr(client, "is_available", _network_forbidden)
    monkeypatch.setattr(client, "_build_pinned_request_target", _network_forbidden)

    brief = client.generate_investigation_brief(
        account_id="A1",
        composite_score=90.0,
        risk_level="CRITICAL",
        classification="MULE",
        evidence_descriptions=["tx-1"],
        top_shap_factors=["velocity"],
        threat_memory_matches=[],
        formal_verification_status="VERIFIED",
        use_llm=False,
    )
    assert brief["provider"] == "Deterministic Grounded Synthesis"
