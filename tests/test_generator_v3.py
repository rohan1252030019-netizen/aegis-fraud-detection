"""V3 generator guards: sender-owned devices, realistic legit hubs, unseen holdout."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.evaluation.generator_v3 import (  # noqa: E402
    FANOUT_DISPERSAL,
    LEGIT_MERCHANT_HUB,
    LEGIT_PAYROLL_HUB,
    LEGIT_SHARED_DEVICE,
    SEEN_ARCHETYPES,
    STRUCTURING_NO_TOPOLOGY,
    UNSEEN_ARCHETYPE,
    VELOCITY_NO_TOPOLOGY,
    generate_v3_dataset,
)
from evaluate_pipeline import build_time_split  # noqa: E402


def _cohort(include_unseen: bool = False, namespace: str = "TEST"):
    return generate_v3_dataset(
        num_legit=30,
        num_mule=12,
        seed=7,
        end_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        namespace=namespace,
        include_unseen=include_unseen,
    )


def test_device_id_always_belongs_to_the_sender():
    frame, truth, meta = _cohort(include_unseen=True)
    device_owner = meta["device_owner"]
    for row in frame.itertuples(index=False):
        assert row.device_id == device_owner[row.sender_account_id]


def test_employer_salary_rows_do_not_carry_the_employee_device():
    frame, truth, meta = _cohort(include_unseen=False)
    salary = frame[frame["sender_account_id"].str.startswith("EMPLOYER_")]
    assert not salary.empty
    employee_devices = {
        device
        for account, device in meta["device_owner"].items()
        if account.startswith("ACC_") and "_LEGIT_" in account
    }
    assert not set(salary["device_id"]).intersection(employee_devices)
    assert all(device.startswith("DEV_") and "EMPLOYER" in device for device in salary["device_id"])


def test_legitimate_hubs_and_shared_devices_exist():
    frame, truth, meta = _cohort(include_unseen=False)
    assert LEGIT_MERCHANT_HUB in meta["archetype_counts"]
    assert LEGIT_PAYROLL_HUB in meta["archetype_counts"]
    assert LEGIT_SHARED_DEVICE in meta["archetype_counts"]

    in_degree = pd.concat(
        [frame["receiver_account_id"], frame["sender_account_id"]]
    ).value_counts()
    merchant = next(
        account for account, label in meta["archetypes"].items() if label == LEGIT_MERCHANT_HUB
    )
    payroll = next(
        account for account, label in meta["archetypes"].items() if label == LEGIT_PAYROLL_HUB
    )
    assert int((frame["receiver_account_id"] == merchant).sum()) >= 5
    assert int((frame["sender_account_id"] == payroll).sum()) >= 5

    shared = [
        accounts for accounts in meta["device_accounts"].values() if len(accounts) > 1
    ]
    assert shared, "V3 must contain at least one legitimate shared-device cluster"
    assert any(
        all(meta["archetypes"][account] == LEGIT_SHARED_DEVICE for account in accounts)
        for accounts in shared
        if len(accounts) == 2
    )


def test_velocity_archetype_needs_no_topology_signal():
    frame, truth, meta = _cohort(include_unseen=False)
    velocity = [
        account for account, label in meta["archetypes"].items() if label == VELOCITY_NO_TOPOLOGY
    ]
    assert velocity
    account = velocity[0]
    out_degree = frame[frame["sender_account_id"] == account]["receiver_account_id"].nunique()
    in_degree = frame[frame["receiver_account_id"] == account]["sender_account_id"].nunique()
    assert out_degree <= 2
    assert in_degree <= 1


def test_unseen_archetype_is_absent_from_seen_windows_and_present_in_test():
    split = build_time_split(
        seed=101,
        accounts=30,
        mules=6,
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
        generator="v3",
    )
    assert split["generator"] == "v3"
    assert split["unseen_archetype"] == UNSEEN_ARCHETYPE
    assert split["unseen_accounts"]["train"] == []
    assert split["unseen_accounts"]["validation"] == []
    assert split["unseen_accounts"]["test"], "test must contain the held-out archetype"
    for window in ("train", "validation"):
        labels = set(split["archetypes"][window].values())
        assert STRUCTURING_NO_TOPOLOGY not in labels
        assert labels.intersection(SEEN_ARCHETYPES)
    test_labels = set(split["archetypes"]["test"].values())
    assert STRUCTURING_NO_TOPOLOGY in test_labels
    assert set(split["truths"]["train"]).isdisjoint(split["truths"]["test"])


def test_v3_generator_is_deterministic_for_same_seed_and_end_time():
    first = _cohort(include_unseen=True, namespace="DET")
    second = _cohort(include_unseen=True, namespace="DET")
    pd.testing.assert_frame_equal(first[0], second[0])
    assert first[1] == second[1]
