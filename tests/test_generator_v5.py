"""V5 generator guards: typology quotas, schema parity with V4, sender-owned devices, holdout."""
from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.evaluation.generator_v5 import (  # noqa: E402
    DEVICE_FARM,
    LAYERING_CHAIN,
    V5_DECOY_ARCHETYPES,
    V5_NEW_ARCHETYPES,
    generate_v5_dataset,
)

END = datetime(2026, 9, 30, tzinfo=timezone.utc)


def _cohort(**kwargs):
    params = dict(num_legit=40, num_mule=12, num_v5_mule=25, num_v5_decoy=24, seed=5, end_time=END)
    params.update(kwargs)
    return generate_v5_dataset(**params)


def test_schema_matches_v4():
    v4, _, _ = generate_v4_dataset(num_legit=10, num_mule=4, seed=5, end_time=END)
    v5, _, _ = _cohort()
    assert list(v5.columns) == list(v4.columns)
    assert v5["transaction_id"].is_unique


def test_every_new_typology_gets_its_quota():
    _, truth, meta = _cohort()
    counts = Counter(meta["archetypes"][a] for a in truth)
    for archetype in V5_NEW_ARCHETYPES:
        assert 1 <= counts[archetype] <= 5, (archetype, counts[archetype])
    for archetype in V5_DECOY_ARCHETYPES:
        assert 1 <= counts[archetype] <= 8, (archetype, counts[archetype])


def test_labels_match_typology_family():
    _, truth, meta = _cohort()
    for account, archetype in meta["archetypes"].items():
        if archetype in V5_NEW_ARCHETYPES:
            assert truth[account] is True
        if archetype in V5_DECOY_ARCHETYPES:
            assert truth[account] is False


def test_device_farm_shares_one_device_per_farm():
    frame, _, meta = _cohort()
    farm = [a for a, kind in meta["archetypes"].items() if kind == DEVICE_FARM]
    devices = frame[frame["sender_account_id"].isin(farm)]["device_id"].unique()
    assert 1 <= len(devices) < len(farm)


def test_identifiers_carry_no_label_tell():
    frame, truth, _ = _cohort()
    prefixes = {account.rsplit("_", 1)[0] for account in truth}
    assert prefixes == {"ACC_V5"}
    assert frame["transaction_id"].str.match(r"^TX_V5_\d{6}_[0-9A-F]+$").all()


def test_heldout_typology_is_withheld():
    _, _, meta = _cohort(heldout_archetype=LAYERING_CHAIN, only_seen=True)
    assert LAYERING_CHAIN not in meta["archetype_counts"]
    assert meta["unseen_accounts"] == []


def test_generation_is_deterministic():
    a, truth_a, _ = _cohort()
    b, truth_b, _ = _cohort()
    assert a.equals(b)
    assert truth_a == truth_b
