"""Phase 2.1d synthetic generator V3: non-circular mule archetypes.

Why V3 exists
-------------
The B7/Phase 2.1 generator (``scripts/evaluate_pipeline.py::generate_benchmark_dataset``)
had two properties that made the graph result circular:

1. Every employer-sent salary row carried the *employee's* device id. The graph
   device index is keyed by ``(sender_account_id, device_id)``, so the employer
   looked like the owner of every employee's phone. The shared-device rule then
   fired on every legitimate account by construction.
2. Mule patterns were written to the detector's own thresholds (``m % 4`` gave
   fan-in, pass-through, cycle and burst), so the detector could not fail on the
   archetypes it was designed against.

V3 keeps the same transaction schema and the same account-level truth format, but:

* A row's ``device_id`` always belongs to the account that *sent* it. Salary rows
  carry the employer's device; an employee's device is never attached to an
  employer row.
* The legitimate population contains structures a naive topology rule confuses
  with mules: merchants with many inbound payers, payroll accounts with many
  outbound payments, shared family/office devices, and ordinary salary fan-out.
* Mule archetypes are defined by behaviour (what the account does with money),
  not by a copy of the detector thresholds. Two archetypes need no topology
  signal at all.
* One entire archetype is held out from train and validation and appears only in
  test. ``UNSEEN_ARCHETYPE`` is therefore a genuine unseen-typology probe.

Nothing in this module reads a detector threshold. The archetype list is a
documented behavioural taxonomy, and the holdout is fixed before any model is
fitted. Synthetic data remains synthetic: this generator reduces circularity, it
does not create external validity.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd


# Behavioural archetypes. The names describe money movement, not detector rules.
FANIN_SWEEP = "fanin_sweep"
RAPID_PASSTHROUGH = "rapid_passthrough"
CYCLE_RING = "cycle_ring"
FANOUT_DISPERSAL = "fanout_dispersal"
VELOCITY_NO_TOPOLOGY = "velocity_no_topology"
STRUCTURING_NO_TOPOLOGY = "structuring_no_topology"

SEEN_ARCHETYPES: tuple[str, ...] = (
    FANIN_SWEEP,
    RAPID_PASSTHROUGH,
    CYCLE_RING,
    FANOUT_DISPERSAL,
    VELOCITY_NO_TOPOLOGY,
)

# Held out from train and validation, present only in the test window.
UNSEEN_ARCHETYPE = STRUCTURING_NO_TOPOLOGY
ALL_ARCHETYPES: tuple[str, ...] = SEEN_ARCHETYPES + (UNSEEN_ARCHETYPE,)

LEGIT_ROUTINE = "legit_routine"
LEGIT_MERCHANT_HUB = "legit_merchant_hub"
LEGIT_PAYROLL_HUB = "legit_payroll_hub"
LEGIT_SHARED_DEVICE = "legit_shared_device"

# The synthetic review limit used by the structuring archetype. It is a
# generator parameter, not a claim about Indian reporting law; the amount is
# deliberately a round internal limit rather than a detector threshold.
STRUCTURING_LIMIT = 50_000.0


@dataclass(frozen=True)
class GeneratedCohort:
    frame: pd.DataFrame
    truth: dict[str, bool]
    archetypes: dict[str, str]
    unseen_accounts: tuple[str, ...]
    unseen_archetype: str
    device_owner: dict[str, str]
    device_accounts: dict[str, tuple[str, ...]]

    def metadata(self) -> dict[str, Any]:
        counts = Counter(self.archetypes.values())
        return {
            "generator": "v3",
            "unseen_archetype": self.unseen_archetype,
            "unseen_accounts": list(self.unseen_accounts),
            "archetypes": dict(sorted(self.archetypes.items())),
            "archetype_counts": dict(sorted(counts.items())),
            "device_owner": dict(sorted(self.device_owner.items())),
            "device_accounts": {
                device: list(accounts)
                for device, accounts in sorted(self.device_accounts.items())
                if len(accounts) > 1
            },
        }


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class _Builder:
    """Small deterministic builder. No global RNG state is touched."""

    def __init__(self, *, seed: int, end_time: datetime, namespace: str, lookback_days: float):
        self.rng = np.random.default_rng(seed)
        self.end_time = end_time.astimezone(timezone.utc)
        self.tag = namespace.upper()
        self.lookback_days = float(lookback_days)
        self.rows: list[dict[str, Any]] = []
        self.truth: dict[str, bool] = {}
        self.archetypes: dict[str, str] = {}
        self.device_owner: dict[str, str] = {}
        self.device_accounts: dict[str, set[str]] = {}
        self._tx_seq = 0

    # -- primitives -------------------------------------------------------
    def register(self, account: str, *, device: str, is_mule: bool, archetype: str) -> None:
        self.truth[account] = is_mule
        self.archetypes[account] = archetype
        self.device_owner[account] = device
        self.device_accounts.setdefault(device, set()).add(account)

    def _time(self, *, max_days: float | None = None) -> datetime:
        limit = self.lookback_days * 0.98 if max_days is None else max_days
        seconds = float(self.rng.uniform(0.0, max(1.0, limit * 86_400.0)))
        return self.end_time - timedelta(seconds=seconds)

    def add(
        self,
        *,
        sender: str,
        receiver: str,
        amount: float,
        timestamp: datetime,
        device: str,
        label: str,
    ) -> None:
        if not (self.end_time - timedelta(days=self.lookback_days) < timestamp < self.end_time):
            raise ValueError(
                f"transaction {label} falls outside the {self.lookback_days}-day window"
            )
        self._tx_seq += 1
        self.rows.append(
            {
                "transaction_id": f"TX_{self.tag}_{self._tx_seq:06d}_{label}",
                "sender_account_id": sender,
                "receiver_account_id": receiver,
                "amount": round(float(amount), 2),
                "timestamp": _iso(timestamp),
                "device_id": device,
            }
        )

    def external(self, kind: str, index: int) -> tuple[str, str]:
        account = f"{kind}_{self.tag}_{index:03d}"
        device = f"DEV_{self.tag}_{kind}_{index:03d}"
        self.device_owner.setdefault(account, device)
        self.device_accounts.setdefault(device, set()).add(account)
        return account, device


def _resolve_end_time(end_time: datetime | None) -> datetime:
    value = end_time or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def generate_v3_dataset(
    num_legit: int = 80,
    num_mule: int = 25,
    seed: int = 42,
    end_time: datetime | None = None,
    namespace: str = "V3",
    lookback_days: float = 7.0,
    include_unseen: bool = False,
) -> tuple[pd.DataFrame, dict[str, bool], dict[str, Any]]:
    """Generate one V3 cohort ending just before ``end_time``.

    ``include_unseen`` controls whether the held-out archetype is present. The
    training and validation windows must pass ``False``; the test window passes
    ``True``. This is enforced by the caller and asserted by the tests.
    """
    if num_legit < 1 or num_mule < 0:
        raise ValueError("num_legit must be >= 1 and num_mule must be >= 0")

    end = _resolve_end_time(end_time)
    b = _Builder(seed=seed, end_time=end, namespace=namespace, lookback_days=lookback_days)
    tag = b.tag

    # ---- external directories ------------------------------------------
    employers = [b.external("EMPLOYER", i) for i in range(4)]
    merchants = [b.external("MERCHANT", i) for i in range(10)]

    # ---- legitimate population -----------------------------------------
    legit_accounts = [f"ACC_{tag}_LEGIT_{i:03d}" for i in range(num_legit)]
    device_of: dict[str, str] = {}
    archetype_of: dict[str, str] = {}
    for i, account in enumerate(legit_accounts):
        if account in device_of:
            continue  # already assigned as a shared-device partner
        variant = i % 12
        if variant == 2 and i + 1 < num_legit:
            shared = f"DEV_{tag}_SHARED_{i // 12:02d}"
            device_of[account] = shared
            device_of[legit_accounts[i + 1]] = shared
            archetype_of[account] = LEGIT_SHARED_DEVICE
            archetype_of[legit_accounts[i + 1]] = LEGIT_SHARED_DEVICE
        else:
            device_of[account] = f"DEV_{tag}_LEGIT_{i:03d}"
            archetype_of[account] = (
                LEGIT_PAYROLL_HUB
                if variant == 0
                else LEGIT_MERCHANT_HUB
                if variant == 1
                else LEGIT_ROUTINE
            )

    for account in legit_accounts:
        b.register(
            account,
            device=device_of[account],
            is_mule=False,
            archetype=archetype_of[account],
        )

    for i, account in enumerate(legit_accounts):
        device = device_of[account]
        archetype = archetype_of[account]
        if archetype == LEGIT_PAYROLL_HUB:
            # A small payroll account: funded by two employers, then pays many
            # employees. Legitimate, but it looks like an out-degree hub.
            for funder_index in range(2):
                employer, employer_device = employers[(i + funder_index) % len(employers)]
                b.add(
                    sender=employer,
                    receiver=account,
                    amount=float(b.rng.uniform(120_000, 220_000)),
                    timestamp=b._time(max_days=lookback_days * 0.5),
                    device=employer_device,
                    label=f"LEGIT_PAYROLL_FUND_{i}_{funder_index}",
                )
            payees = [
                legit_accounts[(i + 1 + step) % num_legit]
                for step in range(min(8, max(0, num_legit - 1)))
            ]
            for step, payee in enumerate(payees):
                if payee == account:
                    continue
                b.add(
                    sender=account,
                    receiver=payee,
                    amount=float(b.rng.uniform(3_000, 5_500)),
                    timestamp=b._time(max_days=lookback_days * 0.7),
                    device=device,
                    label=f"LEGIT_PAYROLL_PAY_{i}_{step}",
                )
        elif archetype == LEGIT_MERCHANT_HUB:
            # A merchant: many unrelated payers, then a couple of supplier
            # payments. Legitimate, but it looks like an in-degree hub.
            payers = [
                legit_accounts[(i + 1 + step) % num_legit]
                for step in range(min(10, max(0, num_legit - 1)))
            ]
            for step, payer in enumerate(payers):
                if payer == account:
                    continue
                b.add(
                    sender=payer,
                    receiver=account,
                    amount=float(b.rng.uniform(40, 350)),
                    timestamp=b._time(max_days=lookback_days * 0.8),
                    device=device_of[payer],
                    label=f"LEGIT_MERCHANT_SALE_{i}_{step}",
                )
            supplier, supplier_device = merchants[(i + 3) % len(merchants)]
            for step in range(2):
                b.add(
                    sender=account,
                    receiver=supplier,
                    amount=float(b.rng.uniform(800, 2_500)),
                    timestamp=b._time(max_days=lookback_days * 0.6),
                    device=device,
                    label=f"LEGIT_MERCHANT_SUPPLIER_{i}_{step}",
                )
        else:
            # Ordinary salary account. Salary device is the employer's device;
            # the employee's device belongs only to rows the employee sends.
            employer, employer_device = employers[i % len(employers)]
            b.add(
                sender=employer,
                receiver=account,
                amount=float(b.rng.uniform(3_200, 5_500)),
                timestamp=b._time(max_days=lookback_days * 0.9),
                device=employer_device,
                label=f"LEGIT_SALARY_{i}",
            )
            # 2-7 distinct merchants: some accounts stay below a naive
            # degree threshold, others exceed it exactly as real spending does.
            expense_count = int(b.rng.integers(2, 8))
            merchant_choices = b.rng.choice(len(merchants), size=expense_count, replace=False)
            for step, merchant_index in enumerate(merchant_choices):
                merchant, _ = merchants[int(merchant_index)]
                b.add(
                    sender=account,
                    receiver=merchant,
                    amount=float(b.rng.exponential(65.0) + 8.0),
                    timestamp=b._time(max_days=lookback_days * 0.8),
                    device=device,
                    label=f"LEGIT_SPEND_{i}_{step}",
                )

    # ---- mule population ------------------------------------------------
    allowed = (
        (UNSEEN_ARCHETYPE,) + SEEN_ARCHETYPES if include_unseen else SEEN_ARCHETYPES
    )
    unseen_accounts: list[str] = []
    mule_accounts = [f"ACC_{tag}_MULE_{m:03d}" for m in range(num_mule)]
    for m, account in enumerate(mule_accounts):
        archetype = allowed[m % len(allowed)]
        device = f"DEV_{tag}_MULE_{m:03d}"
        if archetype == CYCLE_RING:
            # Deliberate collusion: the ring shares one device.
            device = f"DEV_{tag}_RING_{m:03d}"
        elif m % 10 in (0, 1):
            # Small shared-device cluster, not a generator-wide device pool.
            device = f"DEV_{tag}_MULE_CLUSTER_{m // 10:02d}"
        b.register(account, device=device, is_mule=True, archetype=archetype)
        if archetype == UNSEEN_ARCHETYPE:
            unseen_accounts.append(account)

        if archetype == FANIN_SWEEP:
            total = 0.0
            senders = int(b.rng.integers(6, 10))
            base = b._time(max_days=lookback_days * 0.5) - timedelta(hours=6)
            for step in range(senders):
                sender, sender_device = b.external("SMURF", m * 100 + step)
                amount = float(b.rng.uniform(1_500, 2_400))
                total += amount
                b.add(
                    sender=sender,
                    receiver=account,
                    amount=amount,
                    timestamp=base + timedelta(minutes=step * 25),
                    device=sender_device,
                    label=f"MULE_FANIN_IN_{m}_{step}",
                )
            cashout, cashout_device = b.external("CASHOUT", m)
            b.add(
                sender=account,
                receiver=cashout,
                amount=total * 0.97,
                timestamp=base + timedelta(minutes=(senders + 1) * 25),
                device=device,
                label=f"MULE_FANIN_SWEEP_{m}",
            )

        elif archetype == RAPID_PASSTHROUGH:
            base = b._time(max_days=lookback_days * 0.4) - timedelta(hours=2)
            for step in range(3):
                sender, sender_device = b.external("VICTIM", m * 10 + step)
                amount = float(b.rng.uniform(4_000, 9_000))
                b.add(
                    sender=sender,
                    receiver=account,
                    amount=amount,
                    timestamp=base + timedelta(minutes=step * 12),
                    device=sender_device,
                    label=f"MULE_PASS_IN_{m}_{step}",
                )
                receiver, receiver_device = b.external("BENEFICIARY", m * 10 + step)
                b.add(
                    sender=account,
                    receiver=receiver,
                    amount=amount * 0.985,
                    timestamp=base + timedelta(minutes=step * 12 + 4),
                    device=device,
                    label=f"MULE_PASS_OUT_{m}_{step}",
                )

        elif archetype == CYCLE_RING:
            base = b._time(max_days=lookback_days * 0.4) - timedelta(hours=2)
            ring_a, ring_a_device = b.external("RING", m * 3 + 0)
            ring_b, ring_b_device = b.external("RING", m * 3 + 1)
            # Give the external ring members the same device id as the mule
            # account: this is a real shared-device cluster in the data.
            b.device_owner[ring_a] = device
            b.device_owner[ring_b] = device
            b.device_accounts.setdefault(device, set()).update({ring_a, ring_b})
            amounts = [7_500.0, 7_350.0, 7_200.0]
            chain = [
                (account, ring_a, amounts[0], 0),
                (ring_a, ring_b, amounts[1], 18),
                (ring_b, account, amounts[2], 36),
            ]
            for step, (sender, receiver, amount, minutes) in enumerate(chain):
                b.add(
                    sender=sender,
                    receiver=receiver,
                    amount=amount,
                    timestamp=base + timedelta(minutes=minutes),
                    device=device,
                    label=f"MULE_CYCLE_{m}_{step}",
                )

        elif archetype == FANOUT_DISPERSAL:
            base = b._time(max_days=lookback_days * 0.4) - timedelta(hours=2)
            source, source_device = b.external("FUNDER", m)
            b.add(
                sender=source,
                receiver=account,
                amount=float(b.rng.uniform(10_000, 18_000)),
                timestamp=base,
                device=source_device,
                label=f"MULE_FANOUT_IN_{m}",
            )
            for step in range(6):
                beneficiary, _ = b.external("BENEFICIARY", 10_000 + m * 10 + step)
                b.add(
                    sender=account,
                    receiver=beneficiary,
                    amount=float(b.rng.uniform(1_400, 2_600)),
                    timestamp=base + timedelta(minutes=8 + step * 9),
                    device=device,
                    label=f"MULE_FANOUT_OUT_{m}_{step}",
                )

        elif archetype == VELOCITY_NO_TOPOLOGY:
            # Dormant, then a fast run of small payments to two recurring
            # beneficiaries. Degree stays low: no topology rule should fire.
            base = b._time(max_days=lookback_days * 0.25) - timedelta(hours=6)
            beneficiary_a, _ = b.external("RECURRING", m * 2)
            beneficiary_b, _ = b.external("RECURRING", m * 2 + 1)
            for step in range(20):
                beneficiary = beneficiary_a if step % 2 == 0 else beneficiary_b
                b.add(
                    sender=account,
                    receiver=beneficiary,
                    amount=float(b.rng.uniform(300, 900)),
                    timestamp=base + timedelta(minutes=step * 15),
                    device=device,
                    label=f"MULE_VELOCITY_{m}_{step}",
                )

        else:  # STRUCTURING_NO_TOPOLOGY (held out)
            # Many near-identical transfers just under a round internal review
            # limit, spread across three beneficiaries. Degree stays at three.
            base = b._time(max_days=lookback_days * 0.6) - timedelta(hours=48)
            source, source_device = b.external("FUNDER", 20_000 + m)
            b.add(
                sender=source,
                receiver=account,
                amount=float(b.rng.uniform(180_000, 260_000)),
                timestamp=base,
                device=source_device,
                label=f"MULE_STRUCTURE_IN_{m}",
            )
            beneficiaries = [
                b.external("BENEFICIARY", 30_000 + m * 10 + step)[0] for step in range(3)
            ]
            for step in range(12):
                b.add(
                    sender=account,
                    receiver=beneficiaries[step % 3],
                    amount=STRUCTURING_LIMIT - float(b.rng.uniform(150, 600)),
                    timestamp=base + timedelta(hours=2 + step * 4),
                    device=device,
                    label=f"MULE_STRUCTURE_OUT_{m}_{step}",
                )

    frame = pd.DataFrame(b.rows)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
    if frame.empty:
        raise ValueError("V3 generator produced no transactions")

    device_accounts = {
        device: tuple(sorted(accounts)) for device, accounts in b.device_accounts.items()
    }
    cohort = GeneratedCohort(
        frame=frame,
        truth=dict(b.truth),
        archetypes=dict(b.archetypes),
        unseen_accounts=tuple(unseen_accounts),
        unseen_archetype=UNSEEN_ARCHETYPE,
        device_owner=dict(b.device_owner),
        device_accounts=device_accounts,
    )
    _validate(cohort)
    return frame, cohort.truth, cohort.metadata()


def _validate(cohort: GeneratedCohort) -> None:
    """Fail closed if device attribution or the holdout contract is broken."""
    frame = cohort.frame
    if not set(cohort.truth) <= set(cohort.archetypes):
        raise AssertionError("every labelled account must have an archetype")
    if set(cohort.unseen_accounts) & {
        account for account, is_mule in cohort.truth.items() if not is_mule
    }:
        raise AssertionError("unseen archetype must contain only mule labels")
    if cohort.unseen_accounts:
        expected_archetype = cohort.unseen_archetype or UNSEEN_ARCHETYPE
        for account in cohort.unseen_accounts:
            if cohort.archetypes[account] != expected_archetype:
                raise AssertionError("unseen account has the wrong archetype")

    for row in frame.itertuples(index=False):
        sender = str(row.sender_account_id)
        device = str(row.device_id or "")
        expected = cohort.device_owner.get(sender)
        if expected is None:
            raise AssertionError(f"unmapped sender {sender!r} in device index")
        if device != expected:
            raise AssertionError(
                f"device {device!r} on row sent by {sender!r} does not belong to the sender"
            )
