"""Phase 2.2 guards: V3.1 tells, graph variants, signals, audit and LOAO."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.evaluation.generator_v3_1 import (  # noqa: E402
    LEGIT_BILL_SPLITTER,
    LEGIT_FAMILY_POOL,
    LEGIT_REFUND_LOOP,
    generate_v31_dataset,
)
from ml.evaluation.leak_audit import (  # noqa: E402
    constant_columns,
    high_leak_features,
    univariate_auc,
)
from ml.evaluation.signature_free import (  # noqa: E402
    fit_peer_model,
    signal_scores,
)
from ml.graph.engine import FinancialGraphEngine  # noqa: E402
from ml.graph.engine_v2 import (  # noqa: E402
    DEFAULT_VARIANT,
    VARIANTS,
    configured_variant,
    score_variant,
    score_variants,
    variant_features,
)
from evaluate_pipeline import build_time_split  # noqa: E402
from leave_one_archetype_out import (  # noqa: E402
    _subset_for_archetype,
    build_loao_fold,
    learn_graph_weight,
)

END = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _cohort(seed: int = 7, namespace: str = "P22"):
    return generate_v31_dataset(
        num_legit=30,
        num_mule=12,
        seed=seed,
        end_time=END,
        namespace=namespace,
        archetypes=None,
        heldout_archetype="fanin_sweep",
    )


def test_v31_identifiers_are_opaque():
    frame, truth, meta = _cohort()
    tokens = ("MULE", "LEGIT", "FANIN", "PASSTHROUGH", "CYCLE", "FANOUT", "VELOCITY", "STRUCTURE")
    for account in truth:
        assert not any(token in account.upper() for token in tokens)
    assert not any(
        any(token in value.upper() for token in tokens)
        for value in frame["transaction_id"].astype(str)
    )
    assert not any(
        any(token in value.upper() for token in tokens)
        for value in frame["device_id"].astype(str)
    )


def test_v31_is_deterministic_for_a_fixed_seed():
    first, _, _ = _cohort(seed=11, namespace="DET")
    second, _, _ = _cohort(seed=11, namespace="DET")
    pd.testing.assert_frame_equal(first, second)


def test_v31_contains_legitimate_decoy_archetypes():
    _, _, meta = _cohort()
    labels = set(meta["archetypes"].values())
    assert {LEGIT_BILL_SPLITTER, LEGIT_FAMILY_POOL, LEGIT_REFUND_LOOP} <= labels


def test_v31_device_always_belongs_to_the_sender():
    frame, _, meta = _cohort()
    for row in frame.itertuples(index=False):
        assert row.device_id == meta["device_owner"][row.sender_account_id]


def test_v31_build_time_split_holds_the_archetype_out_of_train_and_validation():
    split = build_time_split(
        seed=101,
        accounts=40,
        mules=8,
        now=END,
        generator="v3_1",
        holdout_archetype="fanin_sweep",
    )
    assert split["generator"] == "v3_1"
    assert split["unseen_archetype"] == "fanin_sweep"
    assert split["unseen_accounts"]["train"] == []
    assert split["unseen_accounts"]["validation"] == []
    assert split["unseen_accounts"]["test"]
    for window in ("train", "validation"):
        assert "fanin_sweep" not in set(split["archetypes"][window].values())
    assert "fanin_sweep" in set(split["archetypes"]["test"].values())
    assert set(split["truths"]["train"]).isdisjoint(split["truths"]["test"])


def test_graph_v1_is_still_the_default(monkeypatch):
    monkeypatch.delenv("AEGIS_GRAPH_RULES", raising=False)
    assert DEFAULT_VARIANT == "v1"
    assert configured_variant() == "v1"
    assert set(VARIANTS) == {"v1", "c1", "c2", "c3", "v2"}


def test_graph_unknown_flag_falls_back_to_v1(monkeypatch):
    monkeypatch.setenv("AEGIS_GRAPH_RULES", "not-a-variant")
    assert configured_variant() == "v1"


def test_graph_v1_variant_matches_the_default_engine():
    frame, truth, _ = _cohort()
    context = FinancialGraphEngine().build_context(frame)
    account = sorted(truth)[0]
    baseline = FinancialGraphEngine().analyze_account(account, context=context)
    scored = score_variant(context, account, "v1")
    assert scored["score"] == baseline.network_risk_score
    assert scored["patterns"] == baseline.detected_patterns
    assert scored["features"] is None


def test_graph_v2_variants_return_bounded_scores_and_features():
    frame, truth, _ = _cohort()
    context = FinancialGraphEngine().build_context(frame)
    for account in sorted(truth)[:5]:
        features = variant_features(context, account)
        assert features.in_degree >= 0
        assert features.out_degree >= 0
        for variant in VARIANTS:
            scored = score_variant(context, account, variant)
            assert 0.0 <= scored["score"] <= 100.0
            assert isinstance(scored["patterns"], list)
            if variant != "v1":
                assert scored["features"]["in_degree"] == features.in_degree


def test_graph_score_variants_matches_individually_scored_variants():
    frame, truth, _ = _cohort()
    context = FinancialGraphEngine().build_context(frame)
    for account in sorted(truth)[:5]:
        batched = score_variants(context, account)
        for variant in VARIANTS:
            assert batched[variant] == score_variant(context, account, variant)


def test_signature_free_scores_are_bounded_and_deterministic():
    frame, truth, _ = _cohort()
    accounts = sorted(truth)
    peer = fit_peer_model(frame, accounts)
    first = signal_scores(frame, accounts, peer=peer)
    second = signal_scores(frame, accounts, peer=peer)
    assert set(first) == {
        "peer_deviation",
        "self_history_deviation",
        "counterparty_novelty",
        "balance_flow_shape",
    }
    for name, scores in first.items():
        assert set(scores) == set(accounts)
        for value in scores.values():
            assert 0.0 <= value <= 100.0
        assert scores == second[name]


def test_constant_columns_report_identifier_token_leaks():
    table = pd.DataFrame(
        {
            "account": ["a", "b", "c", "d"],
            "is_mule": [1, 0, 1, 0],
            "account_id_labelled": [1.0, 1.0, 1.0, 1.0],
            "device_id_labelled": [0.0, 0.0, 0.0, 0.0],
            "activity": [1.0, 10.0, 2.0, 20.0],
        }
    )
    constants = {row["feature"]: row for row in constant_columns(table)}
    assert constants["account_id_labelled"]["leak"] is True
    assert constants["account_id_labelled"]["value"] == 1.0
    assert constants["device_id_labelled"]["leak"] is False
    # A varying column is not constant and is left to the AUC table.
    assert "activity" not in constants

    aucs = univariate_auc(table)
    assert "account_id_labelled" not in aucs
    assert "activity" in aucs
    assert high_leak_features(aucs, threshold=0.95)


def test_loao_fold_excludes_the_archetype_from_train_and_validation():
    fold = build_loao_fold(
        "cycle_ring",
        seed=5,
        accounts=40,
        mules=8,
        now=END,
    )
    for window in ("train", "validation"):
        assert "cycle_ring" not in set(fold["archetypes"][window].values())
        assert fold["unseen"][window] == []
    assert "cycle_ring" in set(fold["archetypes"]["test"].values())
    assert fold["unseen"]["test"]


def test_loao_helpers_keep_legitimate_accounts_and_learn_on_supplied_truth():
    truth = {"a": True, "b": False, "c": True, "d": False}
    subset = _subset_for_archetype(truth, {"a"})
    assert subset == {"a": True, "b": False, "d": False}

    signals = {
        "a": {"temporal": 0.0, "behavioral": 0.0, "historical": 0.0, "contextual": 0.0},
        "b": {"temporal": 90.0, "behavioral": 90.0, "historical": 0.0, "contextual": 0.0},
    }
    graph = {"a": 90.0, "b": 0.0}
    weight = learn_graph_weight(signals, graph, {"a": True, "b": False})
    assert 0.0 < weight <= 0.6
