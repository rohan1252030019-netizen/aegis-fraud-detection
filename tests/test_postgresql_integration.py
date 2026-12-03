"""Real PostgreSQL 16 runtime integration tests (Phase 1 & concurrent audit/job parity).

Requires a reachable PostgreSQL instance configured via ``AEGIS_TEST_POSTGRES_URL``
(defaulting to local dev instance ``postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/aegis_test``).
If no PostgreSQL server is reachable in the environment, tests report SKIPPED cleanly
without claiming a false pass.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.core.security import (  # noqa: E402
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from app.db.database import build_async_engine, check_database  # noqa: E402
from app.models.audit import Case  # noqa: E402
from app.models.enums import AccountClassification, RiskLevel, UserRole  # noqa: E402
from app.models.token import RevokedToken  # noqa: E402
from app.models.transaction import Account  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services.audit_log import append_event, verify_chain  # noqa: E402
from app.services.ingestion import (  # noqa: E402
    apply_investigation_risk_to_account,
    persist_transactions,
    upsert_accounts,
)
from app.services.job_store import (  # noqa: E402
    claim_job_lease,
    create_job_with_outbox,
    finalize_job_with_lease,
    load_job_record,
    mark_cancelled,
)
from ml.pipeline_stages import PIPELINE_STAGES  # noqa: E402

PG_TEST_URL = os.environ.get(
    "AEGIS_TEST_POSTGRES_URL",
    "postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/aegis_test",
)


def _ensure_pg_available() -> None:
    async def _probe():
        eng = build_async_engine(PG_TEST_URL)
        try:
            health = await check_database(eng)
            return health
        finally:
            await eng.dispose()

    health = asyncio.run(_probe())
    if health.get("status") != "CONNECTED":
        pytest.skip(f"PostgreSQL runtime unavailable ({health.get('error')}) -> BLOCKED")


@pytest.fixture(scope="module")
def pg_url() -> str:
    _ensure_pg_available()
    return PG_TEST_URL


def test_postgres_migration_and_schema_parity(pg_url: str):
    """Run real Alembic upgrade head -> downgrade -1 -> upgrade head against PG 16."""
    from scripts.migrate_database import run_migration

    assert run_migration(database_url=pg_url, target="head") == 0
    assert run_migration(database_url=pg_url, downgrade="-1") == 0
    assert run_migration(database_url=pg_url, target="head") == 0

    async def _inspect_constraints():
        eng = build_async_engine(pg_url)
        try:
            async with eng.connect() as conn:
                tables = set(
                    (
                        await conn.execute(
                            text(
                                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {
                    "organizations",
                    "users",
                    "accounts",
                    "transactions",
                    "cases",
                    "alerts",
                    "investigations",
                    "investigation_jobs",
                    "job_outbox",
                    "audit_events",
                    "audit_checkpoints",
                    "model_lifecycle_records",
                }.issubset(tables)

                # Verify exact column parity for every ORM model against live PostgreSQL
                from app.db.base import Base
                import app.models  # noqa: F401
                from sqlalchemy import inspect as sa_inspect

                def _check_cols(sync_conn):
                    insp = sa_inspect(sync_conn)
                    for tbl_name, tbl in Base.metadata.tables.items():
                        actual = {c["name"] for c in insp.get_columns(tbl_name)}
                        expected = {c.name for c in tbl.columns}
                        missing = expected - actual
                        assert not missing, f"{tbl_name} missing columns on PG: {missing}"

                await conn.run_sync(_check_cols)
        finally:
            await eng.dispose()

    asyncio.run(_inspect_constraints())


def test_postgres_full_lifecycle_and_concurrent_audit(pg_url: str):
    """Exercise user provisioning, auth rotation, ingestion, job cancel, concurrent PG audit, case update, isolation & reconnect."""

    async def _run():
        eng = build_async_engine(pg_url)
        factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
        suffix = uuid.uuid4().hex[:8]
        org_a_id = None
        org_b_id = None
        try:
            # 1. Provisioning & tenant isolation setup
            async with factory() as db:
                org_a = Organization(name=f"PG Bank A {suffix}", slug=f"pg-a-{suffix}")
                org_b = Organization(name=f"PG Bank B {suffix}", slug=f"pg-b-{suffix}")
                db.add_all([org_a, org_b])
                await db.flush()
                org_a_id, org_b_id = org_a.id, org_b.id

                user_a = User(
                    org_id=org_a.id,
                    email=f"analyst-{suffix}@bank-a.test",
                    hashed_password=get_password_hash("StrongPass!987"),
                    full_name="Alice PG",
                    role=UserRole.INVESTIGATOR.value,
                )
                db.add(user_a)
                await db.commit()
                assert verify_password("StrongPass!987", user_a.hashed_password)

            # 2. Refresh token rotation & revocation persistence on PG
            async with factory() as db:
                token_1 = create_refresh_token(
                    {"sub": str(user_a.id), "org_id": str(org_a_id), "role": user_a.role}
                )
                payload_1 = decode_token(token_1)
                db.add(
                    RevokedToken(
                        jti=payload_1["jti"],
                        subject=str(user_a.id),
                        token_type="refresh",
                        expires_at=datetime.fromtimestamp(payload_1["exp"], tz=timezone.utc),
                    )
                )
                await db.commit()
                revoked = (
                    await db.execute(
                        select(RevokedToken).where(RevokedToken.jti == payload_1["jti"])
                    )
                ).scalar_one_or_none()
                assert revoked is not None
                _access_2 = create_access_token(
                    {"sub": str(user_a.id), "org_id": str(org_a_id), "role": user_a.role}
                )
                assert decode_token(_access_2)["type"] == "access"

            # 3. Ingestion with incremental timestamp min/max & Account risk update
            import pandas as pd

            t1 = datetime(2026, 9, 10, 10, 0, tzinfo=timezone.utc)
            t2 = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)
            t0 = datetime(2026, 9, 5, 10, 0, tzinfo=timezone.utc)
            async with factory() as db:
                df1 = pd.DataFrame([
                    {
                        "transaction_id": f"PG_TX1_{suffix}",
                        "sender_account_id": f"PG_ACC1_{suffix}",
                        "receiver_account_id": f"PG_ACC2_{suffix}",
                        "amount": 50000.0,
                        "currency": "INR",
                        "timestamp": t1.isoformat(),
                    }
                ])
                meta1 = await persist_transactions(db, org_a_id, df1)
                await upsert_accounts(db, org_a_id, meta1["activity"])
                await apply_investigation_risk_to_account(
                    db,
                    org_a_id,
                    f"PG_ACC1_{suffix}",
                    {
                        "risk_profile": {
                            "composite_score": 88.5,
                            "risk_level": RiskLevel.CRITICAL.value,
                            "temporal_score": 82.0,
                            "behavioral_score": 76.0,
                            "graph_score": 84.0,
                        }
                    },
                )
                await db.commit()

            async with factory() as db:
                # Re-ingest earlier & later transactions -> verify min/max preservation
                df2 = pd.DataFrame([
                    {
                        "transaction_id": f"PG_TX0_{suffix}",
                        "sender_account_id": f"PG_ACC1_{suffix}",
                        "receiver_account_id": f"PG_ACC3_{suffix}",
                        "amount": 1000.0,
                        "currency": "INR",
                        "timestamp": t0.isoformat(),
                    },
                    {
                        "transaction_id": f"PG_TX2_{suffix}",
                        "sender_account_id": f"PG_ACC1_{suffix}",
                        "receiver_account_id": f"PG_ACC3_{suffix}",
                        "amount": 2000.0,
                        "currency": "INR",
                        "timestamp": t2.isoformat(),
                    },
                ])
                meta2 = await persist_transactions(db, org_a_id, df2)
                await upsert_accounts(db, org_a_id, meta2["activity"])
                await db.commit()

                acc = (
                    await db.execute(
                        select(Account).where(
                            Account.org_id == org_a_id,
                            Account.account_id == f"PG_ACC1_{suffix}",
                        )
                    )
                ).scalar_one()
                assert acc.first_seen == t0
                assert acc.last_seen == t2
                assert acc.composite_risk_score == pytest.approx(88.5)
                assert acc.risk_level == RiskLevel.CRITICAL.value
                assert acc.classification == AccountClassification.CONFIRMED_MULE.value

            # 4. Investigation job create, claim lease, cancel protection on PG
            job_id = f"pg-job-{suffix}"
            async with factory() as db:
                await create_job_with_outbox(
                    db,
                    job_id=job_id,
                    org_id=org_a_id,
                    case_id=f"CASE-{suffix}",
                    account_id=f"PG_ACC1_{suffix}",
                    stages=[{"stage": s["stage"], "status": "PENDING"} for s in PIPELINE_STAGES],
                    execution_backend="celery",
                    idempotency_key=f"idem-{suffix}",
                )
                await db.commit()

            lease = await claim_job_lease(job_id, "pg-worker-1", session_factory=factory)
            assert lease is not None
            assert await mark_cancelled(job_id, "PG cancel test", session_factory=factory)
            # Worker attempting to complete after cancel must not resurrect job
            await finalize_job_with_lease(
                job_id,
                lease,
                status="COMPLETED",
                result={"should_not_win": True},
                session_factory=factory,
            )
            reloaded_job = await load_job_record(job_id, session_factory=factory)
            assert reloaded_job is not None and reloaded_job.status == "CANCELLED"

            # 5. Concurrent PG audit appends (12 simultaneous writers via pg_advisory_xact_lock)
            async def _write_audit(idx: int):
                async with factory() as db:
                    await append_event(
                        db,
                        org_id=org_a_id,
                        actor_email=user_a.email,
                        action="CONCURRENT_PG_AUDIT",
                        entity_type="ACCOUNT",
                        entity_id=f"ACC_{idx}",
                        payload={"idx": idx, "password": "should_be_redacted"},
                    )
                    await db.commit()

            await asyncio.gather(*[_write_audit(i) for i in range(12)])

            async with factory() as db:
                chain_a = await verify_chain(db, org_a_id)
                assert chain_a["status"] == "VERIFIED", chain_a
                assert chain_a["events"] == 12

                # Tenant B sees 0 events and 0 accounts from Tenant A
                chain_b = await verify_chain(db, org_b_id)
                assert chain_b["status"] == "EMPTY"
                b_accts = (
                    await db.execute(select(Account).where(Account.org_id == org_b_id))
                ).scalars().all()
                assert b_accts == []

            # 6. Case unique constraint & decision update
            async with factory() as db:
                c1 = Case(
                    org_id=org_a_id,
                    case_number=f"PG-CASE-{suffix}",
                    title="PG Investigation",
                    status="OPEN",
                    priority="HIGH",
                )
                db.add(c1)
                await db.commit()

            with pytest.raises(IntegrityError):
                async with factory() as db:
                    db.add(
                        Case(
                            org_id=org_a_id,
                            case_number=f"PG-CASE-{suffix}",
                            title="Duplicate Number",
                        )
                    )
                    await db.commit()

            async with factory() as db:
                row = (
                    await db.execute(
                        select(Case).where(
                            Case.org_id == org_a_id, Case.case_number == f"PG-CASE-{suffix}"
                        )
                    )
                ).scalar_one()
                row.status = "CLOSED"
                row.final_decision = "CONFIRMED_MULE"
                await db.commit()

            # 7. Pool restart/dispose recovery test
            await eng.dispose()
            recovered_health = await check_database(eng)
            assert recovered_health["status"] == "CONNECTED"
            assert recovered_health["dialect"] == "postgresql"
            assert recovered_health["persistent"] is True

        finally:
            # Clean up test tenant rows cleanly without touching other data
            async with factory() as db:
                for oid in (org_a_id, org_b_id):
                    if oid is not None:
                        org = (
                            await db.execute(select(Organization).where(Organization.id == oid))
                        ).scalar_one_or_none()
                        if org is not None:
                            await db.delete(org)
                await db.commit()
            await eng.dispose()

    asyncio.run(_run())
