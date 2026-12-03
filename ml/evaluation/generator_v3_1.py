"""Phase 2.2 synthetic generator V3.1: remove generator tells.

V3 is kept byte-for-byte and reproducible under its own seed. V3.1 is a new,
versioned generator that fixes the tells found by ``scripts/audit_leaks.py``:

* Account, transaction and device identifiers are opaque hashes. They no longer
  contain ``MULE``, ``LEGIT``, ``FANIN`` or any other label token.
* Legitimate behaviour now includes the shapes a naive detector calls mule-like:
  bill splitting, rent collection, business disbursement, subscriptions, gig
  work, family pooling and refund loops. These are ordinary account behaviours.
* Mule archetypes use wide, overlapping counts, amounts and time spans. They are
  not compressed into the last two days and do not reuse one fixed amount.
* Amount distributions and timing jitter overlap the legitimate population.

V3.1 keeps V3's contract: same transaction schema, same account-level truth,
same behavioural archetype names, and one archetype (``structuring_no_topology``)
can be held out of train and validation. It is still synthetic data.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

import numpy as np
import pandas as pd

from ml.evaluation.generator_v3 import (
    ALL_ARCHETYPES,
    CYCLE_RING,
    FANIN_SWEEP,
    FANOUT_DISPERSAL,
    GeneratedCohort,
    RAPID_PASSTHROUGH,
    SEEN_ARCHETYPES,
    STRUCTURING_LIMIT,
    STRUCTURING_NO_TOPOLOGY,
    UNSEEN_ARCHETYPE,
    VELOCITY_NO_TOPOLOGY,
    _validate,
)

__all__ = [
    "ALL_ARCHETYPES",
    "CYCLE_RING",
    "FANIN_SWEEP",
    "FANOUT_DISPERSAL",
    "GeneratedCohort",
    "RAPID_PASSTHROUGH",
    "SEEN_ARCHETYPES",
    "STRUCTURING_LIMIT",
    "STRUCTURING_NO_TOPOLOGY",
    "UNSEEN_ARCHETYPE",
    "VELOCITY_NO_TOPOLOGY",
    "generate_v31_dataset",
]


LEGIT_ROUTINE = "legit_routine"
LEGIT_MERCHANT_HUB = "legit_merchant_hub"
LEGIT_PAYROLL_HUB = "legit_payroll_hub"
LEGIT_SHARED_DEVICE = "legit_shared_device"
LEGIT_BILL_SPLITTER = "legit_bill_splitter"
LEGIT_RENT_COLLECTOR = "legit_rent_collector"
LEGIT_BUSINESS_DISBURSER = "legit_business_disburser"
LEGIT_SUBSCRIPTION_PAYER = "legit_subscription_payer"
LEGIT_GIG_WORKER = "legit_gig_worker"
LEGIT_FAMILY_POOL = "legit_family_pool"
LEGIT_REFUND_LOOP = "legit_refund_loop"
LEGIT_DORMANT_BURST = "legit_dormant_burst"

LEGIT_ARCHETYPES: tuple[str, ...] = (
    LEGIT_ROUTINE,
    LEGIT_MERCHANT_HUB,
    LEGIT_PAYROLL_HUB,
    LEGIT_SHARED_DEVICE,
    LEGIT_BILL_SPLITTER,
    LEGIT_RENT_COLLECTOR,
    LEGIT_BUSINESS_DISBURSER,
    LEGIT_SUBSCRIPTION_PAYER,
    LEGIT_GIG_WORKER,
    LEGIT_FAMILY_POOL,
    LEGIT_REFUND_LOOP,
    LEGIT_DORMANT_BURST,
)


def _token(seed: int, namespace: str, kind: str, index: int, length: int = 12) -> str:
    payload = f"{seed}|{namespace}|{kind}|{index}".encode("utf-8")
    return hashlib.blake2s(payload, digest_size=length // 2).hexdigest().upper()


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class _OpaqueBuilder:
    """Deterministic builder with opaque identifiers and a fixed-row schema."""

    def __init__(self, *, seed: int, end_time: datetime, namespace: str, lookback_days: float):
        self.rng = np.random.default_rng(seed)
        self.seed = seed
        self.end_time = end_time.astimezone(timezone.utc)
        self.tag = namespace.upper()
        self.lookback_days = float(lookback_days)
        self.rows: list[dict[str, Any]] = []
        self.truth: dict[str, bool] = {}
        self.archetypes: dict[str, str] = {}
        self.device_owner: dict[str, str] = {}
        self.device_accounts: dict[str, set[str]] = {}
        self._tx_seq = 0
        self._external_index = 0

    # -- identifiers ------------------------------------------------------
    def account(self, kind: str, index: int) -> str:
        return f"ACC_{self.tag}_{_token(self.seed, self.tag, kind, index)}"

    def device(self, kind: str, index: int) -> str:
        return f"DEV_{self.tag}_{_token(self.seed, self.tag, kind, index)}"

    def external(self, kind: str, index: int) -> tuple[str, str]:
        account = self.account(kind, index)
        device = self.device(kind, index)
        self.device_owner.setdefault(account, device)
        self.device_accounts.setdefault(device, set()).add(account)
        return account, device

    def register(self, account: str, *, device: str, is_mule: bool, archetype: str) -> None:
        self.truth[account] = is_mule
        self.archetypes[account] = archetype
        self.device_owner[account] = device
        self.device_accounts.setdefault(device, set()).add(account)

    # -- primitives -------------------------------------------------------
    def time(self, *, start_days: float = 0.0, end_days: float | None = None) -> datetime:
        """Uniform timestamp in the window, with real second-level jitter."""
        if end_days is None:
            end_days = self.lookback_days * 0.98
        if start_days > end_days:
            start_days, end_days = end_days, start_days
        seconds = float(self.rng.uniform(start_days * 86_400.0, end_days * 86_400.0))
        seconds += float(self.rng.normal(0.0, 45.0))
        return self.end_time - timedelta(seconds=max(1.0, seconds))

    def burst_time(self, *, base: datetime, max_minutes: float) -> datetime:
        minutes = float(self.rng.uniform(0.0, max(1.0, max_minutes)))
        return base + timedelta(minutes=minutes, seconds=float(self.rng.normal(0.0, 30.0)))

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
            timestamp = self.end_time - timedelta(
                seconds=float(self.rng.uniform(60.0, self.lookback_days * 86_400.0 * 0.98))
            )
        self._tx_seq += 1
        self._external_index += 1
        token = _token(self.seed, self.tag, "tx", self._tx_seq, length=8)
        self.rows.append(
            {
                "transaction_id": f"TX_{self.tag}_{self._tx_seq:06d}_{token}",
                "sender_account_id": sender,
                "receiver_account_id": receiver,
                "amount": round(float(amount), 2),
                "timestamp": _iso(timestamp),
                "device_id": device,
            }
        )


def _lognormal(rng: np.random.Generator, median: float, sigma: float) -> float:
    return float(rng.lognormal(mean=np.log(max(1.0, median)), sigma=sigma))


def _limit(rng: np.random.Generator) -> float:
    """A round internal review limit, not the detector's structuring threshold."""
    return float(rng.choice([20_000.0, 25_000.0, 40_000.0, 50_000.0, 60_000.0]))


def _choose_count(rng: np.random.Generator, low: int, high: int) -> int:
    return int(rng.integers(low, high + 1))


def _legit_device_plan(
    b: _OpaqueBuilder, num_legit: int
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    accounts = [b.account("person", i) for i in range(num_legit)]
    device_of: dict[str, str] = {}
    # Archetype assignment is independent of device sharing. Tying the two
    # together previously overwrote the bill-splitter, refund-loop and
    # dormant-burst decoys with the shared-device/family blocks.
    archetype_of: dict[str, str] = {
        account: LEGIT_ARCHETYPES[i % len(LEGIT_ARCHETYPES)]
        for i, account in enumerate(accounts)
    }
    i = 0
    while i < num_legit:
        variant = i % 12
        if variant == 3 and i + 1 < num_legit:
            shared = b.device("shared", i // 12)
            device_of[accounts[i]] = shared
            device_of[accounts[i + 1]] = shared
            i += 2
        elif variant == 9 and i + 2 < num_legit:
            shared = b.device("family", i // 12)
            for offset in range(3):
                device_of[accounts[i + offset]] = shared
            i += 3
        else:
            device_of[accounts[i]] = b.device("person", i)
            i += 1
    return accounts, device_of, archetype_of


def generate_v31_dataset(
    num_legit: int = 80,
    num_mule: int = 25,
    seed: int = 42,
    end_time: datetime | None = None,
    namespace: str = "V31",
    lookback_days: float = 7.0,
    *,
    archetypes: Sequence[str] | None = None,
    force_archetype: str | None = None,
    heldout_archetype: str | None = None,
) -> tuple[pd.DataFrame, dict[str, bool], dict[str, Any]]:
    """Generate one V3.1 cohort.

    ``archetypes`` limits which mule archetypes can appear (used by
    leave-one-archetype-out evaluation). ``force_archetype`` assigns the first
    block of mule slots to one archetype so a small test window still exercises
    it. ``heldout_archetype`` controls which accounts are reported as the
    unseen holdout; it does not change the data.
    """
    if num_legit < 1 or num_mule < 0:
        raise ValueError("num_legit must be >= 1 and num_mule must be >= 0")

    end = end_time or datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    b = _OpaqueBuilder(seed=seed, end_time=end, namespace=namespace, lookback_days=lookback_days)
    rng = b.rng

    employers = [b.external("employer", i) for i in range(4)]
    merchants = [b.external("merchant", i) for i in range(14)]

    # ---- legitimate population -----------------------------------------
    legit_accounts, device_of, archetype_of = _legit_device_plan(b, num_legit)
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
        salary_amount = _lognormal(rng, 5_500.0, 0.55)
        salary_amount = float(np.clip(salary_amount, 500.0, 90_000.0))

        if archetype == LEGIT_MERCHANT_HUB:
            payer_count = _choose_count(rng, 6, 18)
            payers = [
                b.external("customer", i * 100 + step)[0] for step in range(payer_count)
            ]
            for step, payer in enumerate(payers):
                repeats = _choose_count(rng, 1, 3)
                for repeat in range(repeats):
                    b.add(
                        sender=payer,
                        receiver=account,
                        amount=_lognormal(rng, 180.0, 1.15),
                        timestamp=b.time(),
                        device=b.device_owner[payer],
                        label=f"L_MERCHANT_SALE_{i}_{step}_{repeat}",
                    )
            for step in range(_choose_count(rng, 1, 5)):
                supplier, supplier_device = merchants[(i + step) % len(merchants)]
                b.add(
                    sender=account,
                    receiver=supplier,
                    amount=_lognormal(rng, 2_000.0, 1.0),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_MERCHANT_SUPPLIER_{i}_{step}",
                )

        elif archetype == LEGIT_PAYROLL_HUB:
            for step in range(_choose_count(rng, 1, 4)):
                employer, employer_device = employers[(i + step) % len(employers)]
                b.add(
                    sender=employer,
                    receiver=account,
                    amount=_lognormal(rng, 160_000.0, 0.6),
                    timestamp=b.time(),
                    device=employer_device,
                    label=f"L_PAYROLL_FUND_{i}_{step}",
                )
            payee_count = _choose_count(rng, 5, 15)
            payees = [
                legit_accounts[(i + 1 + step) % num_legit] for step in range(payee_count)
            ]
            for step, payee in enumerate(payees):
                if payee == account:
                    continue
                b.add(
                    sender=account,
                    receiver=payee,
                    amount=_lognormal(rng, 6_000.0, 0.45),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_PAYROLL_PAY_{i}_{step}",
                )

        elif archetype in {LEGIT_BILL_SPLITTER, LEGIT_REFUND_LOOP, LEGIT_FAMILY_POOL}:
            # Ordinary shared expenses: receive from peers, send near-equal
            # amounts to a few payees. This deliberately looks pass-through.
            group_size = _choose_count(rng, 3, 9)
            peers = [b.external("peer", i * 100 + step)[0] for step in range(group_size)]
            for step, peer in enumerate(peers):
                amount = _lognormal(rng, 900.0, 1.1)
                b.add(
                    sender=peer,
                    receiver=account,
                    amount=amount,
                    timestamp=b.time(),
                    device=b.device_owner[peer],
                    label=f"L_SPLIT_IN_{i}_{step}",
                )
                if step % 2 == 0 or archetype == LEGIT_REFUND_LOOP:
                    b.add(
                        sender=account,
                        receiver=peer,
                        amount=amount * float(rng.uniform(0.88, 1.02)),
                        timestamp=b.time(),
                        device=device,
                        label=f"L_SPLIT_OUT_{i}_{step}",
                    )
            for step in range(_choose_count(rng, 1, 3)):
                payee, payee_device = b.external("payee", i * 100 + 900 + step)
                b.add(
                    sender=account,
                    receiver=payee,
                    amount=_lognormal(rng, 2_500.0, 0.8),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_SPLIT_BILL_{i}_{step}",
                )

        elif archetype == LEGIT_RENT_COLLECTOR:
            tenant_count = _choose_count(rng, 5, 13)
            tenants = [
                b.external("tenant", i * 100 + step)[0] for step in range(tenant_count)
            ]
            for step, tenant in enumerate(tenants):
                b.add(
                    sender=tenant,
                    receiver=account,
                    amount=_lognormal(rng, 12_000.0, 0.5),
                    timestamp=b.time(),
                    device=b.device_owner[tenant],
                    label=f"L_RENT_IN_{i}_{step}",
                )
            for step in range(_choose_count(rng, 1, 3)):
                landlord, landlord_device = b.external("landlord", i * 10 + step)
                b.add(
                    sender=account,
                    receiver=landlord,
                    amount=_lognormal(rng, 70_000.0, 0.5),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_RENT_OUT_{i}_{step}",
                )

        elif archetype == LEGIT_BUSINESS_DISBURSER:
            for step in range(_choose_count(rng, 1, 4)):
                client, client_device = b.external("client", i * 10 + step)
                b.add(
                    sender=client,
                    receiver=account,
                    amount=_lognormal(rng, 90_000.0, 0.8),
                    timestamp=b.time(),
                    device=client_device,
                    label=f"L_BUSINESS_IN_{i}_{step}",
                )
            for step in range(_choose_count(rng, 6, 14)):
                supplier, _ = b.external("supplier", i * 100 + step)
                b.add(
                    sender=account,
                    receiver=supplier,
                    amount=_lognormal(rng, 8_000.0, 1.0),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_BUSINESS_OUT_{i}_{step}",
                )

        elif archetype == LEGIT_SUBSCRIPTION_PAYER:
            subscription_count = _choose_count(rng, 2, 5)
            subscriptions = [
                b.external("subscription", i * 10 + step)[0]
                for step in range(subscription_count)
            ]
            base_amount = float(rng.choice([199.0, 499.0, 999.0, 1_499.0, 2_999.0]))
            for step in range(_choose_count(rng, 8, 16)):
                subscription = subscriptions[step % len(subscriptions)]
                b.add(
                    sender=account,
                    receiver=subscription,
                    amount=base_amount * float(rng.uniform(0.94, 1.06)),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_SUBSCRIPTION_{i}_{step}",
                )

        elif archetype == LEGIT_GIG_WORKER:
            platform, platform_device = b.external("platform", i)
            for step in range(_choose_count(rng, 12, 30)):
                if step % 4 == 0:
                    sender, sender_device = platform, platform_device
                else:
                    sender, sender_device = b.external("gig_customer", i * 100 + step)
                b.add(
                    sender=sender,
                    receiver=account,
                    amount=_lognormal(rng, 600.0, 1.15),
                    timestamp=b.time(),
                    device=sender_device,
                    label=f"L_GIG_IN_{i}_{step}",
                )
            for step in range(_choose_count(rng, 8, 20)):
                payee, _ = b.external("gig_expense", i * 100 + step)
                b.add(
                    sender=account,
                    receiver=payee,
                    amount=_lognormal(rng, 450.0, 1.0),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_GIG_OUT_{i}_{step}",
                )

        elif archetype == LEGIT_DORMANT_BURST:
            for step in range(_choose_count(rng, 2, 4)):
                merchant, _ = merchants[(i + step) % len(merchants)]
                b.add(
                    sender=account,
                    receiver=merchant,
                    amount=_lognormal(rng, 70.0, 0.9),
                    timestamp=b.time(start_days=lookback_days * 0.55, end_days=lookback_days * 0.9),
                    device=device,
                    label=f"L_DORMANT_EARLY_{i}_{step}",
                )
            base = b.time(start_days=0.2, end_days=1.6)
            for step in range(_choose_count(rng, 8, 18)):
                merchant, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(
                    sender=account,
                    receiver=merchant,
                    amount=_lognormal(rng, 160.0, 1.0),
                    timestamp=b.burst_time(base=base, max_minutes=1_800),
                    device=device,
                    label=f"L_DORMANT_BURST_{i}_{step}",
                )

        else:
            # Routine salaried account, with varied activity and an occasional
            # large purchase or transfer.
            employer, employer_device = employers[i % len(employers)]
            b.add(
                sender=employer,
                receiver=account,
                amount=salary_amount,
                timestamp=b.time(),
                device=employer_device,
                label=f"L_SALARY_{i}",
            )
            for step in range(_choose_count(rng, 2, 10)):
                merchant, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(
                    sender=account,
                    receiver=merchant,
                    amount=_lognormal(rng, 110.0, 1.2),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_SPEND_{i}_{step}",
                )
            if rng.random() < 0.25:
                payee, _ = b.external("large_payee", i)
                b.add(
                    sender=account,
                    receiver=payee,
                    amount=_lognormal(rng, 18_000.0, 0.8),
                    timestamp=b.time(),
                    device=device,
                    label=f"L_LARGE_TRANSFER_{i}",
                )

    # ---- mule population ------------------------------------------------
    allowed = list(archetypes) if archetypes is not None else (
        list(ALL_ARCHETYPES) if heldout_archetype or force_archetype else list(SEEN_ARCHETYPES)
    )
    available = [name for name in ALL_ARCHETYPES if name in allowed]
    if not available:
        raise ValueError("no mule archetypes are enabled")

    assignment: list[str] = []
    if force_archetype and force_archetype in available:
        block = max(1, num_mule // len(ALL_ARCHETYPES))
        assignment.extend([force_archetype] * block)
        others = [name for name in available if name != force_archetype]
        while len(assignment) < num_mule:
            assignment.append(others[(len(assignment) - block) % len(others)])
    else:
        assignment = [available[index % len(available)] for index in range(num_mule)]

    mule_accounts = [b.account("business", 10_000 + m) for m in range(num_mule)]
    unseen_accounts: list[str] = []
    for m, account in enumerate(mule_accounts):
        archetype = assignment[m]
        device = b.device("mule_device", m)
        if archetype == CYCLE_RING:
            device = b.device("ring_device", m // 2)
        elif rng.random() < 0.22:
            device = b.device("cluster_device", m // 4)
        b.register(account, device=device, is_mule=True, archetype=archetype)
        if heldout_archetype and archetype == heldout_archetype:
            unseen_accounts.append(account)

        if archetype == FANIN_SWEEP:
            sender_count = _choose_count(rng, 4, 12)
            total = 0.0
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            for step in range(sender_count):
                sender, sender_device = b.external("collector", m * 100 + step)
                amount = _lognormal(rng, 1_800.0, 1.1)
                total += amount
                b.add(
                    sender=sender,
                    receiver=account,
                    amount=amount,
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=sender_device,
                    label=f"M_FANIN_IN_{m}_{step}",
                )
            for step in range(_choose_count(rng, 1, 3)):
                cashout, cashout_device = b.external("cashout", m * 10 + step)
                b.add(
                    sender=account,
                    receiver=cashout,
                    amount=total * float(rng.uniform(0.55, 0.95)) / 2.0,
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440),
                    device=device,
                    label=f"M_FANIN_SWEEP_{m}_{step}",
                )

        elif archetype == RAPID_PASSTHROUGH:
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            for step in range(_choose_count(rng, 2, 6)):
                sender, sender_device = b.external("payer", m * 100 + step)
                amount = _lognormal(rng, 3_500.0, 1.2)
                b.add(
                    sender=sender,
                    receiver=account,
                    amount=amount,
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=sender_device,
                    label=f"M_PASS_IN_{m}_{step}",
                )
                receiver, _ = b.external("beneficiary", m * 100 + step)
                b.add(
                    sender=account,
                    receiver=receiver,
                    amount=amount * float(rng.uniform(0.70, 0.99)),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440),
                    device=device,
                    label=f"M_PASS_OUT_{m}_{step}",
                )

        elif archetype == CYCLE_RING:
            ring_size = _choose_count(rng, 2, 5)
            members = []
            for step in range(ring_size):
                member, _ = b.external("ring", m * 10 + step)
                b.device_owner[member] = device
                b.device_accounts.setdefault(device, set()).add(member)
                members.append(member)
            chain = [account] + members
            amount = _lognormal(rng, 9_000.0, 0.9)
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            for step in range(len(chain)):
                sender = chain[step]
                receiver = chain[(step + 1) % len(chain)]
                b.add(
                    sender=sender,
                    receiver=receiver,
                    amount=amount * float(rng.uniform(0.92, 1.0)),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=device,
                    label=f"M_CYCLE_{m}_{step}",
                )

        elif archetype == FANOUT_DISPERSAL:
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            total = 0.0
            for step in range(_choose_count(rng, 1, 4)):
                source, source_device = b.external("funder", m * 10 + step)
                amount = _lognormal(rng, 25_000.0, 1.0)
                total += amount
                b.add(
                    sender=source,
                    receiver=account,
                    amount=amount,
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=source_device,
                    label=f"M_FANOUT_IN_{m}_{step}",
                )
            for step in range(_choose_count(rng, 4, 14)):
                beneficiary, _ = b.external("beneficiary", 20_000 + m * 100 + step)
                b.add(
                    sender=account,
                    receiver=beneficiary,
                    amount=max(20.0, _lognormal(rng, max(60.0, total / 8.0), 0.9)),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440),
                    device=device,
                    label=f"M_FANOUT_OUT_{m}_{step}",
                )

        elif archetype == VELOCITY_NO_TOPOLOGY:
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            beneficiaries = [
                b.external("recurring", m * 10 + step)[0]
                for step in range(_choose_count(rng, 2, 6))
            ]
            for step in range(_choose_count(rng, 8, 30)):
                beneficiary = beneficiaries[step % len(beneficiaries)]
                b.add(
                    sender=account,
                    receiver=beneficiary,
                    amount=_lognormal(rng, 650.0, 1.2),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=device,
                    label=f"M_VELOCITY_{m}_{step}",
                )

        else:  # STRUCTURING_NO_TOPOLOGY
            base = b.time(start_days=0.2, end_days=lookback_days * 0.95)
            for step in range(_choose_count(rng, 1, 3)):
                source, source_device = b.external("funder", 40_000 + m * 10 + step)
                b.add(
                    sender=source,
                    receiver=account,
                    amount=_lognormal(rng, 180_000.0, 0.8),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=source_device,
                    label=f"M_STRUCTURE_IN_{m}_{step}",
                )
            beneficiaries = [
                b.external("beneficiary", 60_000 + m * 10 + step)[0]
                for step in range(_choose_count(rng, 2, 6))
            ]
            limit = _limit(rng)
            for step in range(_choose_count(rng, 6, 20)):
                beneficiary = beneficiaries[step % len(beneficiaries)]
                b.add(
                    sender=account,
                    receiver=beneficiary,
                    amount=limit * float(rng.uniform(0.90, 0.998)),
                    timestamp=b.burst_time(base=base, max_minutes=lookback_days * 1_440 * 0.98),
                    device=device,
                    label=f"M_STRUCTURE_OUT_{m}_{step}",
                )

        # Common cover behaviour: many mule accounts also receive an ordinary
        # payment and buy from merchants. This deliberately overlaps the
        # legitimate amount, timing and activity shapes.
        if rng.random() < 0.55:
            employer, employer_device = employers[int(rng.integers(0, len(employers)))]
            b.add(
                sender=employer,
                receiver=account,
                amount=_lognormal(rng, 4_500.0, 0.6),
                timestamp=b.time(),
                device=employer_device,
                label=f"M_COVER_INCOME_{m}",
            )
        if rng.random() < 0.70:
            for step in range(_choose_count(rng, 1, 7)):
                merchant, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(
                    sender=account,
                    receiver=merchant,
                    amount=_lognormal(rng, 120.0, 1.2),
                    timestamp=b.time(),
                    device=device,
                    label=f"M_COVER_SPEND_{m}_{step}",
                )

    frame = pd.DataFrame(b.rows)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
    if frame.empty:
        raise ValueError("V3.1 generator produced no transactions")

    device_accounts = {
        device: tuple(sorted(accounts)) for device, accounts in b.device_accounts.items()
    }
    cohort = GeneratedCohort(
        frame=frame,
        truth=dict(b.truth),
        archetypes=dict(b.archetypes),
        unseen_accounts=tuple(unseen_accounts),
        unseen_archetype=heldout_archetype or "",
        device_owner=dict(b.device_owner),
        device_accounts=device_accounts,
    )
    _validate(cohort)
    meta = cohort.metadata()
    meta["generator"] = "v3_1"
    meta["archetype_counts"] = dict(sorted(Counter(b.archetypes.values()).items()))
    return frame, cohort.truth, meta
