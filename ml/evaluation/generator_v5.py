"""
AEGIS — Synthetic Fraud & AML Cohort Generator V5 (Extended Typology Benchmark)

PROMINENT DISCLOSURE:
This module generates SYNTHETIC transaction populations for controlled evaluation
and software stress testing. Results on this generator NEVER represent real banking
performance and must not be reported as such.

V5 extends a V4 cohort (same schema, same opaque identifier format, same time
window) with five additional laundering typologies documented in public AML
guidance (FATF money-mule and professional-money-laundering reports):

- ``layering_chain``     the account is one hop in a 4-6 hop chain; each hop forwards
                         the received value minus a small fee after minutes to hours.
- ``scatter_gather``     one source scatters funds to several intermediaries, which all
                         forward to the labelled collector account within a day.
- ``recruited_mule``     a newly active account receives 1-3 deposits from unrelated
                         senders late in the window and forwards nearly all of it to
                         one beneficiary, then goes quiet.
- ``round_tripping``     funds leave the account and return through 2-3 external hops
                         days later, less a small loss.
- ``device_farm``        4-8 mule accounts operated from one device each receive modest
                         amounts and forward them to a shared collector.

Each typology is paired with a legitimate look-alike population so that no single
feature separates the classes trivially:

- ``legit_new_customer``      new accounts with a few genuine early transactions.
- ``legit_treasury_sweep``    businesses sweeping funds to their own sub-accounts and back.
- ``legit_household_device``  4-6 relatives sharing one device with ordinary spending.

Generation is deterministic for a given seed.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from ml.evaluation.generator_v3_1 import _choose_count, _lognormal, _OpaqueBuilder
from ml.evaluation.generator_v4 import V4_MULE_ARCHETYPES, generate_v4_dataset

LAYERING_CHAIN = "layering_chain"
SCATTER_GATHER = "scatter_gather"
RECRUITED_MULE = "recruited_mule"
ROUND_TRIPPING = "round_tripping"
DEVICE_FARM = "device_farm"

V5_NEW_ARCHETYPES: tuple[str, ...] = (
    LAYERING_CHAIN,
    SCATTER_GATHER,
    RECRUITED_MULE,
    ROUND_TRIPPING,
    DEVICE_FARM,
)
V5_MULE_ARCHETYPES: tuple[str, ...] = V4_MULE_ARCHETYPES + V5_NEW_ARCHETYPES

LEGIT_NEW_CUSTOMER = "legit_new_customer"
LEGIT_TREASURY_SWEEP = "legit_treasury_sweep"
LEGIT_HOUSEHOLD_DEVICE = "legit_household_device"
V5_DECOY_ARCHETYPES: tuple[str, ...] = (
    LEGIT_NEW_CUSTOMER,
    LEGIT_TREASURY_SWEEP,
    LEGIT_HOUSEHOLD_DEVICE,
)


def _blocks(archetypes: tuple[str, ...], total: int) -> list[str]:
    """Split ``total`` account slots evenly across archetypes, as contiguous blocks."""
    if not archetypes or total <= 0:
        return []
    base, extra = divmod(total, len(archetypes))
    plan: list[str] = []
    for i, archetype in enumerate(archetypes):
        plan += [archetype] * (base + (1 if i < extra else 0))
    return plan


def _run(plan: list[str], start: int) -> int:
    """Number of consecutive slots from ``start`` that share the archetype at ``start``."""
    end = start
    while end < len(plan) and plan[end] == plan[start]:
        end += 1
    return end - start


def generate_v5_dataset(
    num_legit: int = 200,
    num_mule: int = 40,
    num_v5_mule: int = 40,
    num_v5_decoy: int = 40,
    seed: int = 2026,
    end_time: datetime | None = None,
    namespace: str = "V5",
    lookback_days: float = 10.0,
    *,
    heldout_archetype: str | None = None,
    only_seen: bool = False,
) -> tuple[pd.DataFrame, dict[str, bool], dict[str, Any]]:
    """Generate a V5 cohort: a V4 base population plus the V5 typologies and decoys.

    ``heldout_archetype`` names one V5 typology to withhold when ``only_seen`` is
    true, so it can be used for unseen-typology evaluation.
    """
    if num_v5_mule < 0 or num_v5_decoy < 0:
        raise ValueError("num_v5_mule and num_v5_decoy must be >= 0")
    if heldout_archetype is not None and heldout_archetype not in V5_NEW_ARCHETYPES:
        raise ValueError(f"heldout_archetype must be one of {V5_NEW_ARCHETYPES}")

    end = end_time or datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    base_frame, truth, base_meta = generate_v4_dataset(
        num_legit=num_legit,
        num_mule=num_mule,
        seed=seed,
        end_time=end,
        namespace=namespace,
        lookback_days=lookback_days,
        only_seen=False,
    )

    # A second builder shares the namespace tag, so identifiers keep the same
    # format as the base cohort. A derived seed keeps its tokens and draws
    # independent; transaction numbering continues after the base rows.
    b = _OpaqueBuilder(seed=seed + 7_919, end_time=end, namespace=namespace, lookback_days=lookback_days)
    b._tx_seq = len(base_frame)
    rng = b.rng
    # Reuse the base cohort's merchants so cover spending lands on the same counterparties.
    base_builder = _OpaqueBuilder(seed=seed, end_time=end, namespace=namespace, lookback_days=lookback_days)
    merchants = [base_builder.external("merchant", i)[0] for i in range(20)]
    legit_pool = sorted(a for a, is_mule in truth.items() if not is_mule)
    # Devices are always the sender's own; take each base account's device from its outgoing rows.
    sender_device = base_frame.drop_duplicates("sender_account_id").set_index("sender_account_id")["device_id"].to_dict()
    legit_pool = [a for a in legit_pool if a in sender_device]

    def cover_spend(account: str, device: str, tag: str, low: int, high: int) -> None:
        for s in range(_choose_count(rng, low, high)):
            b.add(
                sender=account,
                receiver=merchants[int(rng.integers(0, len(merchants)))],
                amount=_lognormal(rng, 140.0, 1.05),
                timestamp=b.time(),
                device=device,
                label=f"{tag}_{s}",
            )

    # ---- legitimate look-alikes ------------------------------------------------
    # Quotas are in accounts, grouped by archetype, so multi-account groups
    # (households, device farms) only consume their own share.
    decoy_plan = _blocks(V5_DECOY_ARCHETYPES, num_v5_decoy)
    d = 0
    while d < len(decoy_plan):
        archetype = decoy_plan[d]
        if archetype == LEGIT_HOUSEHOLD_DEVICE:
            shared = b.device("household", d)
            members = [b.account("household", d * 10 + k) for k in range(min(_choose_count(rng, 4, 6), _run(decoy_plan, d)))]
            for k, member in enumerate(members):
                b.register(member, device=shared, is_mule=False, archetype=archetype)
                if legit_pool:
                    payer = legit_pool[int(rng.integers(0, len(legit_pool)))]
                    payer_dev = sender_device[payer]
                else:
                    payer, payer_dev = b.external("hh_payer", d * 10 + k)
                b.add(sender=payer, receiver=member, amount=_lognormal(rng, 900.0, 0.8), timestamp=b.time(), device=payer_dev, label=f"L5_HH_IN_{d}_{k}")
                cover_spend(member, shared, f"L5_HH_SPEND_{d}_{k}", 3, 9)
            d += len(members)
            continue

        account = b.account("customer5", d)
        device = b.device("customer5", d)
        b.register(account, device=device, is_mule=False, archetype=archetype)
        if archetype == LEGIT_NEW_CUSTOMER:
            opened = b.time(start_days=0.2, end_days=2.0)
            employer, employer_dev = b.external("employer5", d)
            b.add(sender=employer, receiver=account, amount=_lognormal(rng, 3_800.0, 0.6), timestamp=opened, device=employer_dev, label=f"L5_NEW_SAL_{d}")
            if rng.random() < 0.5:
                # Moving savings in from an old bank: one large in, one large out.
                old, old_dev = b.external("oldbank", d)
                amt = _lognormal(rng, 12_000.0, 0.7)
                b.add(sender=old, receiver=account, amount=amt, timestamp=opened + timedelta(hours=float(rng.uniform(1, 30))), device=old_dev, label=f"L5_NEW_MOVE_IN_{d}")
                b.add(sender=account, receiver=b.external("landlord5", d)[0], amount=amt * float(rng.uniform(0.5, 0.95)), timestamp=opened + timedelta(hours=float(rng.uniform(30, 44))), device=device, label=f"L5_NEW_MOVE_OUT_{d}")
            for s in range(_choose_count(rng, 1, 5)):
                b.add(sender=account, receiver=merchants[int(rng.integers(0, len(merchants)))], amount=_lognormal(rng, 120.0, 1.0), timestamp=opened + timedelta(hours=float(rng.uniform(2, 46))), device=device, label=f"L5_NEW_SPEND_{d}_{s}")
        else:  # LEGIT_TREASURY_SWEEP
            subs = [b.external("subacct", d * 10 + k)[0] for k in range(_choose_count(rng, 2, 4))]
            for s in range(_choose_count(rng, 3, 8)):
                payer, payer_dev = b.external("client5", d * 100 + s)
                b.add(sender=payer, receiver=account, amount=_lognormal(rng, 6_000.0, 0.9), timestamp=b.time(), device=payer_dev, label=f"L5_TRS_IN_{d}_{s}")
            for k, sub in enumerate(subs):
                amt = _lognormal(rng, 15_000.0, 0.6)
                t_out = b.time(start_days=2.0)
                b.add(sender=account, receiver=sub, amount=amt, timestamp=t_out, device=device, label=f"L5_TRS_SWEEP_{d}_{k}")
                b.add(sender=sub, receiver=account, amount=amt * float(rng.uniform(0.97, 1.01)), timestamp=t_out + timedelta(days=float(rng.uniform(0.5, 2.0))), device=b.device_owner[sub], label=f"L5_TRS_BACK_{d}_{k}")
            cover_spend(account, device, f"L5_TRS_OPS_{d}", 2, 6)
        d += 1

    # ---- V5 laundering typologies --------------------------------------------
    pool = [a for a in V5_NEW_ARCHETYPES if not (only_seen and a == heldout_archetype)]
    assignment = _blocks(tuple(pool), num_v5_mule)
    unseen_accounts: list[str] = []

    m = 0
    while m < len(assignment):
        archetype = assignment[m]
        base_t = b.time(start_days=0.3, end_days=lookback_days * 0.85)

        if archetype == DEVICE_FARM:
            farm_device = b.device("farm", m)
            collector = b.external("farm_collector", m)[0]
            size = min(_choose_count(rng, 4, 8), _run(assignment, m))
            for k in range(max(1, size)):
                account = b.account("farm_mule", m * 10 + k)
                b.register(account, device=farm_device, is_mule=True, archetype=archetype)
                if archetype == heldout_archetype:
                    unseen_accounts.append(account)
                total = 0.0
                for s in range(_choose_count(rng, 2, 5)):
                    src, src_dev = b.external("farm_src", m * 100 + k * 10 + s)
                    amt = _lognormal(rng, 900.0, 0.9)
                    total += amt
                    b.add(sender=src, receiver=account, amount=amt, timestamp=b.burst_time(base=base_t, max_minutes=2_880), device=src_dev, label=f"M5_FARM_IN_{m}_{k}_{s}")
                b.add(sender=account, receiver=collector, amount=total * float(rng.uniform(0.85, 0.97)), timestamp=base_t + timedelta(hours=float(rng.uniform(30, 60))), device=farm_device, label=f"M5_FARM_OUT_{m}_{k}")
                if rng.random() < 0.5:
                    cover_spend(account, farm_device, f"M5_FARM_COV_{m}_{k}", 1, 3)
            m += max(1, size)
            continue

        account = b.account("mule5", m)
        device = b.device("mule5", m)
        b.register(account, device=device, is_mule=True, archetype=archetype)
        if archetype == heldout_archetype:
            unseen_accounts.append(account)

        if archetype == LAYERING_CHAIN:
            hops_before = _choose_count(rng, 1, 3)
            hops_after = _choose_count(rng, 1, 3)
            chain = [b.external("layer", m * 10 + h) for h in range(hops_before)]
            chain.append((account, device))
            chain += [b.external("layer", m * 10 + 5 + h) for h in range(hops_after)]
            amt = _lognormal(rng, 18_000.0, 0.8)
            t = base_t
            for h in range(len(chain) - 1):
                sender, s_dev = chain[h]
                t = t + timedelta(minutes=float(rng.uniform(20.0, 360.0)))
                b.add(sender=sender, receiver=chain[h + 1][0], amount=amt, timestamp=t, device=s_dev, label=f"M5_LAY_{m}_{h}")
                amt *= float(rng.uniform(0.97, 0.995))

        elif archetype == SCATTER_GATHER:
            source, source_dev = b.external("scatter_src", m)
            mids = [b.external("scatter_mid", m * 10 + k) for k in range(_choose_count(rng, 3, 7))]
            for k, (mid, mid_dev) in enumerate(mids):
                amt = _lognormal(rng, 4_500.0, 0.5)
                t_in = b.burst_time(base=base_t, max_minutes=240)
                b.add(sender=source, receiver=mid, amount=amt, timestamp=t_in, device=source_dev, label=f"M5_SG_OUT_{m}_{k}")
                b.add(sender=mid, receiver=account, amount=amt * float(rng.uniform(0.95, 0.99)), timestamp=t_in + timedelta(hours=float(rng.uniform(1, 20))), device=mid_dev, label=f"M5_SG_IN_{m}_{k}")
            b.add(sender=account, receiver=b.external("sg_exit", m)[0], amount=_lognormal(rng, 4_500.0, 0.5) * len(mids) * 0.9, timestamp=base_t + timedelta(hours=float(rng.uniform(24, 48))), device=device, label=f"M5_SG_EXIT_{m}")

        elif archetype == RECRUITED_MULE:
            opened = b.time(start_days=0.2, end_days=2.0)
            total = 0.0
            for s in range(_choose_count(rng, 1, 3)):
                src, src_dev = b.external("victim", m * 10 + s)
                amt = _lognormal(rng, 7_000.0, 0.7)
                total += amt
                b.add(sender=src, receiver=account, amount=amt, timestamp=opened + timedelta(hours=float(rng.uniform(0, 10))), device=src_dev, label=f"M5_REC_IN_{m}_{s}")
            b.add(sender=account, receiver=b.external("handler", m)[0], amount=total * float(rng.uniform(0.85, 0.95)), timestamp=opened + timedelta(hours=float(rng.uniform(11, 30))), device=device, label=f"M5_REC_OUT_{m}")
            if rng.random() < 0.4:
                b.add(sender=account, receiver=merchants[int(rng.integers(0, len(merchants)))], amount=_lognormal(rng, 60.0, 0.6), timestamp=opened + timedelta(hours=float(rng.uniform(1, 30))), device=device, label=f"M5_REC_COV_{m}")

        else:  # ROUND_TRIPPING
            hops = [b.external("rt_hop", m * 10 + h) for h in range(_choose_count(rng, 2, 3))]
            funder, funder_dev = b.external("rt_fund", m)
            amt = _lognormal(rng, 25_000.0, 0.7)
            t = b.time(start_days=lookback_days * 0.6, end_days=lookback_days * 0.9)
            b.add(sender=funder, receiver=account, amount=amt, timestamp=t, device=funder_dev, label=f"M5_RT_FUND_{m}")
            t += timedelta(hours=float(rng.uniform(2, 24)))
            b.add(sender=account, receiver=hops[0][0], amount=amt * 0.99, timestamp=t, device=device, label=f"M5_RT_OUT_{m}")
            for h in range(len(hops)):
                sender, s_dev = hops[h]
                receiver = hops[h + 1][0] if h + 1 < len(hops) else account
                t += timedelta(days=float(rng.uniform(0.5, 2.0)))
                amt *= float(rng.uniform(0.95, 0.99))
                b.add(sender=sender, receiver=receiver, amount=amt, timestamp=t, device=s_dev, label=f"M5_RT_HOP_{m}_{h}")
            if rng.random() < 0.6:
                cover_spend(account, device, f"M5_RT_COV_{m}", 2, 5)

        m += 1

    extra = pd.DataFrame(b.rows)
    if not extra.empty:
        extra["timestamp"] = pd.to_datetime(extra["timestamp"], utc=True, format="ISO8601")
    frame = pd.concat([base_frame, extra], ignore_index=True).sort_values("timestamp", kind="stable").reset_index(drop=True)
    truth = {**truth, **b.truth}
    archetypes = {**base_meta["archetypes"], **b.archetypes}

    meta = {
        "generator": "v5_synthetic_internal",
        "warning": "SYNTHETIC_INTERNAL: Do not report as real banking performance.",
        "seed": seed,
        "base_generator": base_meta["generator"],
        "heldout_archetype": heldout_archetype,
        "only_seen": only_seen,
        "unseen_accounts": unseen_accounts,
        "archetypes": dict(sorted(archetypes.items())),
        "archetype_counts": dict(sorted(Counter(archetypes.values()).items())),
        "num_accounts": len(truth),
        "num_mule_accounts": int(sum(truth.values())),
        "num_transactions": int(len(frame)),
    }
    return frame, truth, meta
