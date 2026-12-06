"""AEGIS Complete Matrix Verification Suite (TC-05, TC-06, TC-10, TC-12, TC-14, TC-16..TC-20 & 1M-row smoke)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import sys
import time
import uuid

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from ml.features.p0_signals import (  # noqa: E402
    build_shared_ip_context,
    compute_probe_spike_metrics,
)
from ml.fusion.engine_v2 import (  # noqa: E402
    EvidenceFusionV2,
    LayerEvidenceInput,
)
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402


def _isolated_api_client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / f"tc_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)
    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db

    async def _seed_user():
        async with factory() as db:
            org = Organization(name="TCBank", slug=f"tc-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            admin = User(
                org_id=org.id,
                email="admin@tc.test",
                hashed_password=get_password_hash("TcPass!12345"),
                full_name="TC Admin",
                role=UserRole.ADMIN.value,
            )
            db.add(admin)
            await db.commit()
            return org.id, admin.id

    org_id, admin_id = asyncio.run(_seed_user())
    tok = create_access_token({"sub": str(admin_id), "org_id": str(org_id), "role": "ADMIN", "email": "admin@tc.test"})
    return TestClient(app), eng, factory, org_id, tok


def test_tc05_co_beneficiary_syndicate():
    """TC-05 (P1 F6):
    Input: 8 distinct senders (zero shared devices/IPs) sending to shared `beneficiary_id=BEN_777` in 3h.
    Expected: Graph/Temporal co-beneficiary alert (`CO_BENEFICIARY_CONCENTRATION`).
    Reason: Coordinated payout aggregation across unrelated devices evades shared-device correlation.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": f"COB_{i}",
                "sender_account_id": f"MULE_S_{i}",
                "receiver_account_id": f"EXT_R_{i}",
                "amount": 5000.0 + 100 * i,
                "timestamp": (t0 + timedelta(minutes=15 * i)).isoformat(),
                "beneficiary_id": "BEN_777",
                "device_id": f"DEV_{i}",
                "ip_address": f"45.33.32.{10 + i}",
            }
            for i in range(8)
        ]
    )
    g2 = GraphIntelligenceV2().analyze_account("MULE_S_0", df)
    assert any("BENEFICIARY" in p["pattern"] for p in g2.detected_patterns)


def test_tc06_sub_2000_micro_structuring():
    """TC-06 (P1 F7):
    Input: 7 transfers of `$1,450.00` within 45 minutes (`CV=0`, below `$2,000` rule floor).
    Expected: `MICRO_STRUCTURING` pattern fires cleanly.
    Reason: Uniform sub-threshold splitting evades legacy `2000 <= amount <= 9999` structuring cutoff.
    """
    t0 = datetime(2026, 6, 15, 11, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": f"MS_{i}",
                "sender_account_id": "ACC_SMURF",
                "receiver_account_id": f"DEST_{i % 3}",
                "amount": 1450.0,
                "timestamp": (t0 + timedelta(minutes=6 * i)).isoformat(),
            }
            for i in range(7)
        ]
    )
    _, detected, _ = TemporalAnalysisEngine().analyze_rules("ACC_SMURF", df, as_of=t0 + timedelta(hours=1))
    assert any(p["pattern"] == "MICRO_STRUCTURING" for p in detected)


def test_tc10_api_rejects_zero_and_negative_amounts(tmp_path: Path, monkeypatch):
    """TC-10 (P0 Validation):
    Input: CSV upload with `amount = 0.0` or `-500.0` (both standalone and mixed with valid row).
    Expected: Pure invalid CSV fails HTTP 400 (`SCHEMA_VALIDATION_FAILED`); mixed drops bad rows (`records_rejected >= 1`).
    Reason: Negative/zero monetary transfers are blocked in pre-ingestion before reaching ML.
    """
    client, eng, _, _, tok = _isolated_api_client(tmp_path, monkeypatch)
    try:
        bad_csv = (
            "transaction_id,sender_account_id,receiver_account_id,amount,timestamp\n"
            "T_ZERO,S1,R1,0.0,2026-06-15T10:00:00Z\n"
            "T_NEG,S1,R2,-500.0,2026-06-15T10:05:00Z\n"
        ).encode("utf-8")
        with client:
            res = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("bad_amts.csv", io.BytesIO(bad_csv), "text/csv")},
            )
            assert res.status_code in (400, 422)

            mixed_csv = (
                "transaction_id,sender_account_id,receiver_account_id,amount,timestamp\n"
                "T_OK,S1,R1,500.0,2026-06-15T10:00:00Z\n"
                "T_NEG,S1,R2,-500.0,2026-06-15T10:05:00Z\n"
            ).encode("utf-8")
            res_mix = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("mixed_amts.csv", io.BytesIO(mixed_csv), "text/csv")},
            )
            assert res_mix.status_code == 200
            body = res_mix.json()
            assert body["data_quality"]["records_rejected"] >= 1
            assert body["metrics"]["transactions_inserted"] == 1
    finally:
        asyncio.run(eng.dispose())


def test_tc12_api_duplicate_tx_id_idempotent_skip(tmp_path: Path, monkeypatch):
    """TC-12 (P0 Deduplication):
    Input: Duplicate `transaction_id` twice inside single CSV + identical file re-uploaded.
    Expected: `1` DB row inserted on first upload; `0` inserted & `transactions_skipped_existing >= 1` on re-upload.
    Reason: Ledger idempotency prevents inflated risk scores and duplicate database rows.
    """
    client, eng, factory, org_id, tok = _isolated_api_client(tmp_path, monkeypatch)
    try:
        dup_csv = (
            "transaction_id,sender_account_id,receiver_account_id,amount,timestamp\n"
            "TX_DUP_1,ACC_D1,ACC_D2,2500.0,2026-06-15T10:00:00Z\n"
            "TX_DUP_1,ACC_D1,ACC_D2,2500.0,2026-06-15T10:00:00Z\n"
        ).encode("utf-8")
        with client:
            r1 = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("dup1.csv", io.BytesIO(dup_csv), "text/csv")},
            )
            assert r1.status_code == 200
            j1 = r1.json()
            assert j1["metrics"]["transactions_inserted"] == 1
            assert j1["data_quality"]["duplicates_detected"] >= 1

            r2 = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("dup2.csv", io.BytesIO(dup_csv), "text/csv")},
            )
            assert r2.status_code == 200
            j2 = r2.json()
            assert j2["metrics"]["transactions_inserted"] == 0
            assert j2["metrics"]["transactions_skipped_existing"] >= 1

        async def _count_rows():
            async with factory() as db:
                rows = (await db.execute(select(Transaction).where(Transaction.org_id == org_id))).scalars().all()
                return len(rows)

        assert asyncio.run(_count_rows()) == 1
    finally:
        asyncio.run(eng.dispose())


def test_tc14_invalid_timestamp_and_missing_required_col(tmp_path: Path, monkeypatch):
    """TC-14 (P0 Schema Gate):
    Input: CSV with invalid ISO timestamp `"2026-99-99"` and another missing required `amount` column.
    Expected: `/upload/validate` fails missing column cleanly; `/upload` rejects with 400/422 & 0 committed rows.
    Reason: Schema & temporal parsing gate fails closed without partial dirty database writes.
    """
    client, eng, factory, org_id, tok = _isolated_api_client(tmp_path, monkeypatch)
    try:
        bad_ts_csv = (
            "transaction_id,sender_account_id,receiver_account_id,amount,timestamp\n"
            "TX_BADTS,A1,A2,500.0,2026-99-99\n"
        ).encode("utf-8")
        missing_col_csv = (
            "transaction_id,sender_account_id,receiver_account_id,timestamp\n"
            "TX_NOAMT,A1,A2,2026-06-15T10:00:00Z\n"
        ).encode("utf-8")

        with client:
            v_miss = client.post(
                "/api/v1/upload/validate",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("missing_amt.csv", io.BytesIO(missing_col_csv), "text/csv")},
            )
            assert v_miss.status_code == 200
            assert v_miss.json()["valid"] is False
            assert "amount" in v_miss.json()["missing_required_columns"]

            u_badts = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("bad_ts.csv", io.BytesIO(bad_ts_csv), "text/csv")},
            )
            assert u_badts.status_code in (400, 422)

            u_miss = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": ("missing_amt.csv", io.BytesIO(missing_col_csv), "text/csv")},
            )
            assert u_miss.status_code in (400, 422)

        async def _count_rows():
            async with factory() as db:
                rows = (await db.execute(select(Transaction).where(Transaction.org_id == org_id))).scalars().all()
                return len(rows)

        assert asyncio.run(_count_rows()) == 0
    finally:
        asyncio.run(eng.dispose())


def test_tc16_legacy_structuring_exact_threshold_boundaries():
    """TC-16 (P1 Regression Baseline):
    Input: 3 txs at `2000.00` vs 2 txs at `2000.00` vs 3 txs at `1999.99`.
    Expected: 3 txs at `2000.00` trigger `STRUCTURING_REPEATED_AMOUNTS`; 2 txs and `1999.99` miss legacy rule.
    Reason: Verifies exact legacy floor before and alongside F7 sub-threshold micro-smurfing.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)

    def _run_case(n: int, amt: float) -> bool:
        df = pd.DataFrame(
            [
                {
                    "transaction_id": f"ST_{i}",
                    "sender_account_id": "ACC_ST",
                    "receiver_account_id": f"DEST_{i}",
                    "amount": amt,
                    "timestamp": (t0 + timedelta(minutes=10 * i)).isoformat(),
                }
                for i in range(n)
            ]
        )
        _, detected, _ = TemporalAnalysisEngine().analyze_rules("ACC_ST", df, as_of=t0 + timedelta(hours=2))
        return any(p["pattern"] == "STRUCTURING_REPEATED_AMOUNTS" for p in detected)

    assert _run_case(3, 2000.00) is True
    assert _run_case(2, 2000.00) is False
    assert _run_case(3, 1999.99) is False


def test_tc17_and_tc18_ood_and_unavailable_primary_force_abstention():
    """TC-17 + TC-18 (P0 Fusion Abstention Gate):
    Input: (a) Primary OOD extreme score (`ood_detected=True`); (b) Primary unavailable with low temporal (`10.0`).
    Expected: Both decisions force `EvidenceState.ABSTAIN_HUMAN_REVIEW` & `human_review_recommended=True`.
    Reason: Out-of-distribution spikes and degraded ML layers must NEVER auto-clear an account.
    """
    fusion = EvidenceFusionV2()

    # TC-17: Extreme OOD escalation
    res_ood = fusion.fuse_with_supporting_intelligence(
        "ACC_WHALE_OOD",
        primary_layer=LayerEvidenceInput(
            layer_name="champion_supervised_v2",
            score=42.0,
            available=True,
            informative=True,
            confidence=0.92,
            ood_detected=True,
            ood_score=8.5,
        ),
        supporting_layers=[
            LayerEvidenceInput(layer_name="temporal_rules", score=30.0, available=True, informative=True, confidence=0.8),
            LayerEvidenceInput(layer_name="graph_intelligence_v2", score=25.0, available=True, informative=True, confidence=0.8),
        ],
    )
    assert res_ood.abstention_state == "ABSTAIN_HUMAN_REVIEW"
    assert res_ood.human_review_recommended is True

    # TC-18: Primary unavailable + low temporal score -> never auto-clear
    res_unavail = fusion.fuse_with_supporting_intelligence(
        "ACC_DEGRADED",
        primary_layer=LayerEvidenceInput(
            layer_name="champion_supervised_v2",
            score=0.0,
            available=False,
            informative=False,
            confidence=0.0,
        ),
        supporting_layers=[
            LayerEvidenceInput(layer_name="temporal_rules", score=10.0, available=True, informative=True, confidence=0.8),
            LayerEvidenceInput(layer_name="graph_intelligence_v2", score=5.0, available=True, informative=False, confidence=0.4),
        ],
    )
    assert res_unavail.abstention_state == "ABSTAIN_HUMAN_REVIEW"
    assert res_unavail.human_review_recommended is True


def test_tc19_cross_currency_fx_layering():
    """TC-19 (P1 F8):
    Input: `+10,000 USD` inbound, `-9,150 EUR` outbound within 20 minutes.
    Expected: `FX_PASSTHROUGH_LAYERING` fires via currency-normalized valuation.
    Reason: Raw currency-agnostic summation misses FX arbitrage layering pairs.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "FX_IN",
                "sender_account_id": "SRC_USD",
                "receiver_account_id": "ACC_FX",
                "amount": 10000.0,
                "currency": "USD",
                "timestamp": t0.isoformat(),
            },
            {
                "transaction_id": "FX_OUT",
                "sender_account_id": "ACC_FX",
                "receiver_account_id": "DEST_EUR",
                "amount": 9150.0,
                "currency": "EUR",
                "timestamp": (t0 + timedelta(minutes=20)).isoformat(),
            },
        ]
    )
    _, detected, _ = TemporalAnalysisEngine().analyze_rules("ACC_FX", df, as_of=t0 + timedelta(hours=1))
    assert any(p["pattern"] == "FX_PASSTHROUGH_LAYERING" for p in detected)


def test_tc20_directed_peel_chain_depth3():
    """TC-20 (P1 F13):
    Input: Directed path `ACC_0 -> ACC_1 ($10k) -> ACC_2 ($9.3k) -> ACC_3 ($8.7k)` within 90 min.
    Expected: `PEEL_CHAIN_DETECTED` (depth >= 3).
    Reason: Multi-hop slight-decay funnels lack closed cycles and evade ring rules.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "PC1",
                "sender_account_id": "ACC_0",
                "receiver_account_id": "ACC_1",
                "amount": 10000.0,
                "timestamp": t0.isoformat(),
            },
            {
                "transaction_id": "PC2",
                "sender_account_id": "ACC_1",
                "receiver_account_id": "ACC_2",
                "amount": 9300.0,
                "timestamp": (t0 + timedelta(minutes=30)).isoformat(),
            },
            {
                "transaction_id": "PC3",
                "sender_account_id": "ACC_2",
                "receiver_account_id": "ACC_3",
                "amount": 8700.0,
                "timestamp": (t0 + timedelta(minutes=60)).isoformat(),
            },
        ]
    )
    g2 = GraphIntelligenceV2().analyze_account("ACC_1", df)
    assert any(p["pattern"] == "PEEL_CHAIN_DETECTED" for p in g2.detected_patterns)


@pytest.mark.perf
def test_one_million_row_vectorized_smoke_benchmark():
    """1M-Row Vectorized Smoke Benchmark:
    Input: 1,000,000 sorted timestamps & transaction amounts + 25,000 IP rows.
    Expected: `compute_probe_spike_metrics` completes 1M events in < 10.0s cleanly without O(N^2) blowup.
    Reason: Guarantees scalable throughput on enterprise CSV/ledger workloads.
    """
    rng = np.random.default_rng(7)
    n = 1_000_000
    ts_sec = np.cumsum(rng.integers(1, 4, size=n)).astype(np.float64)
    amts = rng.uniform(50.0, 450.0, size=n)
    amts[250_000] = 8.0
    amts[250_015] = 22_000.0

    start = time.perf_counter()
    ratio, hits = compute_probe_spike_metrics(ts_sec, amts)
    elapsed_probe = time.perf_counter() - start
    assert ratio >= 2500.0
    assert hits >= 1
    assert elapsed_probe < 10.0, f"1M micro-probe took {elapsed_probe:.2f}s (expected < 10.0s)"

    # Also check shared-IP sliding window throughput over 25k public IP events
    base_ts = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    n_ip = 25_000
    df_ip = pd.DataFrame(
        {
            "sender_account_id": [f"A_{i % 500}" for i in range(n_ip)],
            "timestamp": [(base_ts + timedelta(seconds=i)).isoformat() for i in range(n_ip)],
            "ip_address": [f"45.33.32.{1 + (i % 60)}" for i in range(n_ip)],
            "device_id": [f"D_{i}" for i in range(n_ip)],
        }
    )
    t_ip0 = time.perf_counter()
    ip_ctx = build_shared_ip_context(df_ip)
    assert len(ip_ctx) == 500
    assert ip_ctx["A_0"][0] >= 3
    assert (time.perf_counter() - t_ip0) < 10.0


@pytest.mark.perf
def test_full_pipeline_scales_with_50_accounts_20k_rows():
    """Batch scaling guard (H1 regression): 20k rows / 50 accounts must build the
    V2 graph once and then analyze all accounts from that shared context, not rebuild
    per account (which was O(accounts * rows) and took minutes)."""
    from app.services.pipeline_orchestrator import AegisPipelineOrchestrator

    rng = np.random.default_rng(11)
    n_rows, n_acc = 20_000, 50
    t0 = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(n_rows):
        acc_idx = i % n_acc
        rows.append(
            {
                "transaction_id": f"SCALE_{i}",
                "sender_account_id": f"ACC_SCALE_{acc_idx}",
                "receiver_account_id": f"MERCH_{i % 700}",
                "amount": float(rng.uniform(10.0, 5000.0)),
                "timestamp": (t0 + timedelta(seconds=i * 20)).isoformat(),
                "device_id": f"DEV_{acc_idx}",
                "ip_address": f"45.33.{acc_idx % 20}.{1 + (acc_idx % 60)}",
                "channel": "UPI",
            }
        )
    df = pd.DataFrame(rows)

    orch = AegisPipelineOrchestrator()
    start = time.perf_counter()
    ctx = orch.build_context(df)
    build_elapsed = time.perf_counter() - start
    assert ctx.v2_graph_context is not None
    assert len(ctx.clean_df) == n_rows
    assert build_elapsed < 15.0, f"batch context build took {build_elapsed:.2f}s (expected < 15.0s)"
    assert ctx.graph_v2_build_ms < 10_000.0

    start = time.perf_counter()
    for acc_idx in range(n_acc):
        orch.graph_v2.analyze_account(
            f"ACC_SCALE_{acc_idx}",
            ctx.clean_df,
            v2_context=ctx.v2_graph_context,
        )
    analyze_elapsed = time.perf_counter() - start
    assert analyze_elapsed < 5.0, (
        f"50 shared-context analyses took {analyze_elapsed:.2f}s; a per-account graph rebuild "
        "would indicate the H1 regression returned"
    )
