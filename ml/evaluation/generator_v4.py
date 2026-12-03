"""
AEGIS — Synthetic Fraud & AML Cohort Generator V4 (Controlled Experimental Benchmark)

PROMINENT DISCLOSURE:
This module generates SYNTHETIC transaction populations strictly for controlled
ablation, out-of-time robustness, and software pipeline stress testing.
Results on this generator NEVER represent real banking performance.

Key V4 Enhancements over V3.1:
- Larger-scale continuous distributions with heavier overlap between legitimate hubs
  and illicit syndicates (non-trivial ROC/PR boundaries).
- Adds `sleeper_smurfing` (dormant legit account compromised -> multi-tier structured cashouts).
- Preserves strict opaque identifiers (`blake2s` hashes), zero generator label tells,
  disjoint time windows (`[-21d..-14d]`, `[-14d..-7d]`, `[-7d..0d]`), and held-out typologies.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from ml.evaluation.generator_v3_1 import (
    ALL_ARCHETYPES,
    CYCLE_RING,
    FANIN_SWEEP,
    FANOUT_DISPERSAL,
    RAPID_PASSTHROUGH,
    STRUCTURING_NO_TOPOLOGY,
    VELOCITY_NO_TOPOLOGY,
    _choose_count,
    _legit_device_plan,
    _limit,
    _lognormal,
    _OpaqueBuilder,
)

SLEEPER_SMURFING = "sleeper_smurfing"
V4_MULE_ARCHETYPES: tuple[str, ...] = ALL_ARCHETYPES + (SLEEPER_SMURFING,)
V4_SEEN_ARCHETYPES: tuple[str, ...] = tuple(
    a for a in ALL_ARCHETYPES if a != STRUCTURING_NO_TOPOLOGY
) + (SLEEPER_SMURFING,)


def generate_v4_dataset(
    num_legit: int = 200,
    num_mule: int = 40,
    seed: int = 2026,
    end_time: datetime | None = None,
    namespace: str = "V4",
    lookback_days: float = 10.0,
    *,
    heldout_archetype: str = STRUCTURING_NO_TOPOLOGY,
    only_seen: bool = False,
    force_archetype: str | None = None,
) -> tuple[pd.DataFrame, dict[str, bool], dict[str, Any]]:
    """Generate a V4 synthetic cohort with realistic legitimate/fraud behavioral overlap."""
    if num_legit < 1 or num_mule < 0:
        raise ValueError("num_legit must be >= 1 and num_mule must be >= 0")

    end = end_time or datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    b = _OpaqueBuilder(seed=seed, end_time=end, namespace=namespace, lookback_days=lookback_days)
    rng = b.rng

    employers = [b.external("employer", i) for i in range(6)]
    merchants = [b.external("merchant", i) for i in range(20)]

    # 1. Generate realistic overlapping legitimate population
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
        # Varied routine + hub personas
        salary_amount = float(np.clip(_lognormal(rng, 5_800.0, 0.65), 400.0, 95_000.0))
        if archetype in {"legit_merchant_hub", "legit_business_disburser"}:
            n_in = _choose_count(rng, 4, 16)
            n_out = _choose_count(rng, 2, 10)
            for s in range(n_in):
                payer, p_dev = b.external("cust", i * 100 + s)
                b.add(
                    sender=payer,
                    receiver=account,
                    amount=_lognormal(rng, 320.0, 1.15),
                    timestamp=b.time(),
                    device=p_dev,
                    label=f"L4_IN_{i}_{s}",
                )
            for s in range(n_out):
                sup, _ = merchants[(i + s) % len(merchants)]
                b.add(
                    sender=account,
                    receiver=sup,
                    amount=_lognormal(rng, 2_200.0, 1.05),
                    timestamp=b.time(),
                    device=device,
                    label=f"L4_OUT_{i}_{s}",
                )
        elif archetype in {"legit_bill_splitter", "legit_refund_loop", "legit_family_pool"}:
            g_size = _choose_count(rng, 3, 8)
            peers = [b.external("peer", i * 100 + s)[0] for s in range(g_size)]
            for s, peer in enumerate(peers):
                amt = _lognormal(rng, 1_100.0, 1.1)
                b.add(
                    sender=peer,
                    receiver=account,
                    amount=amt,
                    timestamp=b.time(),
                    device=b.device_owner[peer],
                    label=f"L4_PEER_IN_{i}_{s}",
                )
                if rng.random() < 0.75:
                    b.add(
                        sender=account,
                        receiver=peer,
                        amount=amt * float(rng.uniform(0.85, 1.05)),
                        timestamp=b.time(),
                        device=device,
                        label=f"L4_PEER_OUT_{i}_{s}",
                    )
        elif archetype == "legit_payroll_hub":
            emp, emp_dev = employers[i % len(employers)]
            b.add(
                sender=emp,
                receiver=account,
                amount=_lognormal(rng, 140_000.0, 0.7),
                timestamp=b.time(),
                device=emp_dev,
                label=f"L4_PAY_FUND_{i}",
            )
            for s in range(_choose_count(rng, 5, 14)):
                payee = legit_accounts[(i + s + 1) % num_legit]
                if payee != account:
                    b.add(
                        sender=account,
                        receiver=payee,
                        amount=_lognormal(rng, 5_500.0, 0.5),
                        timestamp=b.time(),
                        device=device,
                        label=f"L4_PAY_OUT_{i}_{s}",
                    )
        else:
            # Routine + occasional bursts + subscriptions
            emp, emp_dev = employers[i % len(employers)]
            b.add(
                sender=emp,
                receiver=account,
                amount=salary_amount,
                timestamp=b.time(),
                device=emp_dev,
                label=f"L4_SAL_{i}",
            )
            for s in range(_choose_count(rng, 4, 15)):
                merch, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(
                    sender=account,
                    receiver=merch,
                    amount=_lognormal(rng, 160.0, 1.15),
                    timestamp=b.time(),
                    device=device,
                    label=f"L4_SPEND_{i}_{s}",
                )
            if rng.random() < 0.25:
                # Occasional legitimate near-limit large transfer (creates realistic overlap!)
                b.add(
                    sender=account,
                    receiver=b.external("escrow", i)[0],
                    amount=_limit(rng) * float(rng.uniform(0.88, 0.99)),
                    timestamp=b.time(),
                    device=device,
                    label=f"L4_LARGE_{i}",
                )

    # 2. Generate illicit / mule accounts
    if force_archetype:
        available = [a for a in V4_MULE_ARCHETYPES if a != heldout_archetype] if only_seen else list(V4_MULE_ARCHETYPES)
        if force_archetype not in available:
            available.append(force_archetype)
        block = max(1, num_mule // 3)
        assignment = [force_archetype] * block
        others = [a for a in available if a != force_archetype]
        while len(assignment) < num_mule:
            assignment.append(others[(len(assignment) - block) % len(others)])
    else:
        pool = V4_SEEN_ARCHETYPES if only_seen else V4_MULE_ARCHETYPES
        assignment = [pool[idx % len(pool)] for idx in range(num_mule)]

    mule_accounts = [b.account("biz", 20_000 + m) for m in range(num_mule)]
    unseen_accounts: list[str] = []

    for m, account in enumerate(mule_accounts):
        archetype = assignment[m]
        device = b.device("mule_dev", m)
        if archetype == CYCLE_RING:
            device = b.device("ring_dev", m // 2)
        elif rng.random() < 0.18:
            device = b.device("cluster_dev", m // 4)
        b.register(account, device=device, is_mule=True, archetype=archetype)
        if archetype == heldout_archetype:
            unseen_accounts.append(account)

        base = b.time(start_days=0.3, end_days=lookback_days * 0.92)
        if archetype == FANIN_SWEEP:
            total = 0.0
            for s in range(_choose_count(rng, 4, 12)):
                src, src_dev = b.external("col", m * 100 + s)
                amt = _lognormal(rng, 2_100.0, 1.05)
                total += amt
                b.add(sender=src, receiver=account, amount=amt, timestamp=b.burst_time(base=base, max_minutes=2_400), device=src_dev, label=f"M4_FI_{m}_{s}")
            for s in range(_choose_count(rng, 1, 2)):
                dst, _ = b.external("cashout", m * 10 + s)
                b.add(sender=account, receiver=dst, amount=total * float(rng.uniform(0.75, 0.98)) / 2.0, timestamp=b.burst_time(base=base, max_minutes=3_600), device=device, label=f"M4_FO_{m}_{s}")

        elif archetype == RAPID_PASSTHROUGH:
            for s in range(_choose_count(rng, 3, 7)):
                src, src_dev = b.external("pay", m * 100 + s)
                dst, _ = b.external("ben", m * 100 + s)
                amt = _lognormal(rng, 4_200.0, 1.1)
                t_in = b.burst_time(base=base, max_minutes=3_600)
                t_out = t_in + timedelta(minutes=float(rng.uniform(3.0, 90.0)))
                b.add(sender=src, receiver=account, amount=amt, timestamp=t_in, device=src_dev, label=f"M4_RP_IN_{m}_{s}")
                b.add(sender=account, receiver=dst, amount=amt * float(rng.uniform(0.85, 0.99)), timestamp=t_out, device=device, label=f"M4_RP_OUT_{m}_{s}")

        elif archetype == CYCLE_RING:
            ring_len = _choose_count(rng, 3, 5)  # 3-to-5 hop ring cycles
            members = [b.external("ring_n", m * 10 + s)[0] for s in range(ring_len - 1)]
            chain = [account] + members
            amt = _lognormal(rng, 8_500.0, 0.85)
            for s in range(len(chain)):
                b.add(
                    sender=chain[s],
                    receiver=chain[(s + 1) % len(chain)],
                    amount=amt * float(rng.uniform(0.92, 0.995)),
                    timestamp=base + timedelta(minutes=15.0 * (s + 1)),
                    device=device,
                    label=f"M4_CYC_{m}_{s}",
                )

        elif archetype == FANOUT_DISPERSAL:
            src, src_dev = b.external("funder", m)
            total = _lognormal(rng, 30_000.0, 0.9)
            b.add(sender=src, receiver=account, amount=total, timestamp=base, device=src_dev, label=f"M4_FO_IN_{m}")
            n_dest = _choose_count(rng, 5, 13)
            for s in range(n_dest):
                dst, _ = b.external("mule_ben", 30_000 + m * 100 + s)
                b.add(sender=account, receiver=dst, amount=max(50.0, total / n_dest * float(rng.uniform(0.75, 1.15))), timestamp=b.burst_time(base=base, max_minutes=1_800), device=device, label=f"M4_FO_OUT_{m}_{s}")

        elif archetype == SLEEPER_SMURFING:
            # 3-6 mundane early cover txs, then sudden multi-tier structured burst just below tier limits
            for s in range(_choose_count(rng, 3, 6)):
                merch, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(sender=account, receiver=merch, amount=_lognormal(rng, 90.0, 0.8), timestamp=b.time(start_days=lookback_days * 0.5, end_days=lookback_days * 0.9), device=device, label=f"M4_SLP_COV_{m}_{s}")
            burst_start = b.time(start_days=0.1, end_days=1.5)
            limit = _limit(rng)
            receivers = [b.external("slp_rec", m * 10 + s)[0] for s in range(_choose_count(rng, 2, 4))]
            for s in range(_choose_count(rng, 6, 14)):
                b.add(sender=account, receiver=receivers[s % len(receivers)], amount=limit * float(rng.uniform(0.91, 0.996)), timestamp=b.burst_time(base=burst_start, max_minutes=720), device=device, label=f"M4_SLP_OUT_{m}_{s}")

        elif archetype == VELOCITY_NO_TOPOLOGY:
            bens = [b.external("vel_rec", m * 10 + s)[0] for s in range(_choose_count(rng, 2, 4))]
            for s in range(_choose_count(rng, 10, 26)):
                b.add(sender=account, receiver=bens[s % len(bens)], amount=_lognormal(rng, 750.0, 1.15), timestamp=b.burst_time(base=base, max_minutes=1_440), device=device, label=f"M4_VEL_{m}_{s}")

        else:  # STRUCTURING_NO_TOPOLOGY
            funder, f_dev = b.external("str_fund", m)
            b.add(sender=funder, receiver=account, amount=_lognormal(rng, 160_000.0, 0.7), timestamp=base, device=f_dev, label=f"M4_STR_IN_{m}")
            bens = [b.external("str_ben", m * 10 + s)[0] for s in range(_choose_count(rng, 2, 5))]
            limit = _limit(rng)
            for s in range(_choose_count(rng, 6, 16)):
                b.add(sender=account, receiver=bens[s % len(bens)], amount=limit * float(rng.uniform(0.91, 0.998)), timestamp=b.burst_time(base=base, max_minutes=2_880), device=device, label=f"M4_STR_OUT_{m}_{s}")

        # Realistic noisy legitimate cover activity on 60% of mules
        if rng.random() < 0.60:
            for s in range(_choose_count(rng, 2, 5)):
                merch, _ = merchants[int(rng.integers(0, len(merchants)))]
                b.add(sender=account, receiver=merch, amount=_lognormal(rng, 130.0, 1.0), timestamp=b.time(), device=device, label=f"M4_COV_{m}_{s}")

    frame = pd.DataFrame(b.rows)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
    meta = {
        "generator": "v4_synthetic_internal",
        "warning": "SYNTHETIC_INTERNAL: Do not report as real banking performance.",
        "seed": seed,
        "heldout_archetype": heldout_archetype,
        "unseen_accounts": unseen_accounts,
        "archetypes": dict(sorted(b.archetypes.items())),
        "archetype_counts": dict(sorted(Counter(b.archetypes.values()).items())),
    }
    return frame, dict(b.truth), meta
