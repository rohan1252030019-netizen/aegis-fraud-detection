"""Phase 8: secure service auth, unified ingestion, dead letters, tenancy.

These are SQLite/unit and ASGI contract tests. They do not claim a deployed
service mesh or production credential store; they verify fail-closed auth,
tenant binding, registry validation, dead-lettering and audit emission.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.core.service_dependencies import service_ingest_limiter  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import get_db  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.event import EventDeadLetter, EventOutbox, EventProjection  # noqa: E402
from app.models.service_client import ServiceClient  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services import service_auth as sa  # noqa: E402
from app.services import unified_ingestion as ui  # noqa: E402


def _alembic_cfg(url: str):
    from alembic.config import Config

    cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'phase8.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "SecBank") -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email=f"admin-{uuid.uuid4().hex[:8]}@aegis.local",
            hashed_password=get_password_hash("Phase8Pass!1"),
            full_name="Phase 8 Admin",
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        db.add(user)
        await db.commit()
        return org.id, user.id


def _transaction(org_id=None, tx_id: str = "TX-SEC-1", **overrides):
    record = {
        "transaction_id": tx_id,
        "sender_account_id": "ACC-SRC",
        "receiver_account_id": "ACC-DST",
        "amount": 125.50,
        "currency": "USD",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "source": "stream",
    }
    if org_id is not None:
        record["org_id"] = str(org_id)
    record.update(overrides)
    return record


def _enable(monkeypatch, *, enabled: bool = True) -> None:
    monkeypatch.setattr(settings, "UNIFIED_INGESTION_ENABLED", enabled)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_MAX_EVENTS_PER_JOB", 100)
    monkeypatch.setattr(settings, "UNIFIED_INGESTION_MAX_BATCH", 1000)
    monkeypatch.setattr(settings, "SERVICE_INGEST_RATE_LIMIT_PER_MINUTE", 600)
    monkeypatch.setattr(settings, "SERVICE_CLIENT_DEFAULT_TTL_DAYS", 90)
    service_ingest_limiter.reset_all()


def test_migration_0012_round_trip(tmp_path: Path):
    from alembic import command

    db_file = tmp_path / f"service_clients_{uuid.uuid4().hex[:8]}.db"
    cfg = _alembic_cfg(f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "0012_service_clients")
    con = sqlite3.connect(db_file)
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert version == "0012_service_clients"
    assert {"service_clients", "transactions", "organizations"}.issubset(tables)

    command.downgrade(cfg, "0011_mule_monitoring")
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0011_mule_monitoring"
    tables_down = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert "service_clients" not in tables_down
    assert "mule_entity_states" in tables_down

    command.upgrade(cfg, "0012_service_clients")
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0012_service_clients"
    con.close()


def test_service_client_secret_is_hashed_once_and_audited(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                client, secret = await sa.create_service_client(
                    db,
                    org_id=org,
                    name="stream-producer",
                    scopes=["ingest:write"],
                    actor_id=str(user_id),
                    actor_email="admin@aegis.local",
                    ttl_days=30,
                )
                with pytest.raises(ValueError):
                    await sa.create_service_client(
                        db,
                        org_id=org,
                        name="stream-producer",
                        scopes=["ingest:write"],
                        actor_id=str(user_id),
                    )
                await db.commit()
                client_id = client.id
            return client_id, secret

        client_id, secret = asyncio.run(run())
        assert secret.startswith("aegis_sk_")
        public = _list_public(factory, org)
        assert len(public) == 1
        assert "secret" not in public[0]
        row = _get_client(factory, client_id)
        assert row.secret_hash != secret
        assert secret not in row.secret_hash
        assert row.secret_salt not in public[0].values()

        async def verify():
            async with factory() as db:
                assert await sa.verify_service_credentials(db, str(client_id), secret) is not None
                assert await sa.verify_service_credentials(db, str(client_id), "wrong") is None
                audits = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org)
                    )
                ).scalars().all()
                assert "SERVICE_CLIENT_CREATED" in audits

                rotated, new_secret = await sa.rotate_service_secret(
                    db, org_id=org, client_id=client_id, actor_id=str(user_id)
                )
                await db.commit()
                assert new_secret != secret
                assert await sa.verify_service_credentials(db, str(client_id), secret) is None
                assert await sa.verify_service_credentials(db, str(client_id), new_secret) is not None
                assert rotated.rotated_at is not None

                revoked = await sa.revoke_service_client(
                    db, org_id=org, client_id=client_id, actor_id=str(user_id)
                )
                await db.commit()
                assert revoked.is_active is False
                assert await sa.verify_service_credentials(db, str(client_id), new_secret) is None
                actions = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org)
                    )
                ).scalars().all()
                assert {"SERVICE_CLIENT_CREATED", "SERVICE_CLIENT_ROTATED", "SERVICE_CLIENT_REVOKED"}.issubset(set(actions))
                # No audit payload contains secret material.
                audit_rows = (
                    await db.execute(select(AuditEvent).where(AuditEvent.org_id == org))
                ).scalars().all()
                for audit_row in audit_rows:
                    assert new_secret not in str(audit_row.payload)
                    assert secret not in str(audit_row.payload)

        asyncio.run(verify())
    finally:
        asyncio.run(engine.dispose())


def _list_public(factory, org):
    async def run():
        async with factory() as db:
            rows = await sa.list_service_clients(db, org)
            return [sa.service_client_to_dict(row) for row in rows]

    return asyncio.run(run())


def _get_client(factory, client_id):
    async def run():
        async with factory() as db:
            return await db.get(ServiceClient, client_id)

    return asyncio.run(run())


def test_service_credentials_reject_expired_and_wrong_scope(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                client, secret = await sa.create_service_client(
                    db,
                    org_id=org,
                    name="read-only",
                    scopes=["events:read"],
                    actor_id=str(user_id),
                    ttl_days=1,
                )
                await db.commit()
                cid = str(client.id)
                # Wrong scope -> PermissionError from authenticate helper.
                with pytest.raises(PermissionError):
                    await sa.authenticate_service_request(
                        db, client_id=cid, secret=secret, required_scope="ingest:write"
                    )
                # Expired credentials are rejected by the verifier.
                client.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                await db.commit()
                assert await sa.verify_service_credentials(db, cid, secret) is None
                # Missing headers / unknown client are rejected.
                assert await sa.verify_service_credentials(db, None, secret) is None
                assert await sa.verify_service_credentials(db, str(uuid.uuid4()), secret) is None

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_unified_ingestion_accepts_dedupes_deadletters_and_isolates_tenants(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a, user_a = asyncio.run(_new_org(factory, "Alpha"))
        org_b, user_b = asyncio.run(_new_org(factory, "Beta"))

        async def run():
            async with factory() as db:
                first = await ui.ingest_records(
                    db,
                    org_id=org_a,
                    records=[
                        _transaction(tx_id="TX-A-1"),
                        _transaction(tx_id="TX-A-2", sender_account_id="ACC-SRC-2"),
                    ],
                    source="stream",
                    producer="svc:alpha",
                    actor_id=str(user_a),
                )
                await db.commit()
                assert (first["accepted"], first["duplicates"], first["dead_lettered"]) == (2, 0, 0)

                # Replaying the same transaction ids is idempotent.
                second = await ui.ingest_records(
                    db,
                    org_id=org_a,
                    records=[_transaction(tx_id="TX-A-1")],
                    source="stream",
                    producer="svc:alpha",
                    actor_id=str(user_a),
                )
                await db.commit()
                assert (second["accepted"], second["duplicates"]) == (0, 1)

                # Unknown version / malformed / cross-tenant records are dead-lettered.
                bad = await ui.ingest_records(
                    db,
                    org_id=org_a,
                    records=[
                        {
                            "event_type": "transaction.ingested",
                            "event_version": 2,
                            "aggregate_type": "account",
                            "aggregate_id": "ACC-1",
                            "payload": {
                                "transaction_id": "TX-V2",
                                "sender_account_id": "A",
                                "receiver_account_id": "B",
                                "amount": 1,
                                "currency": "USD",
                                "occurred_at": datetime.now(timezone.utc).isoformat(),
                                "source": "test",
                            },
                        },
                        {"transaction_id": "TX-BAD", "sender_account_id": "A"},
                        _transaction(org_id=org_b, tx_id="TX-CROSS"),
                    ],
                    source="events",
                    producer="svc:alpha",
                    actor_id=str(user_a),
                )
                await db.commit()
                assert bad["accepted"] == 0
                assert bad["dead_lettered"] == 3
                assert bad["outcome"] == "FAILED"
                for item in bad["dead_letters"]:
                    assert "error" in item
                    assert "payload" not in item

                # Another tenant's ingestion is isolated, including dead letters.
                other = await ui.ingest_records(
                    db,
                    org_id=org_b,
                    records=[_transaction(tx_id="TX-B-1")],
                    source="stream",
                    producer="svc:beta",
                    actor_id=str(user_b),
                )
                await db.commit()
                assert other["accepted"] == 1

                a_dead = await ui.list_dead_letters(db, org_a)
                b_dead = await ui.list_dead_letters(db, org_b)
                assert len(a_dead) == 3
                assert len(b_dead) == 0
                # Cross-tenant record was dead-lettered against caller's tenant.
                for row in a_dead:
                    assert row.org_id == org_a
                    assert "TX-B" not in str(row.payload_sha256)
                # Dead-letter error text never contains secret values from payload.
                assert all("secret" not in row.error.lower() for row in a_dead)

                a_status = await ui.ingestion_status(db, org_a)
                b_status = await ui.ingestion_status(db, org_b)
                assert a_status["dead_letter_count"] == 3
                assert b_status["dead_letter_count"] == 0
                # Transaction events are tenant-scoped (audit events are also
                # in the outbox when EVENT_OUTBOX_ENABLED is on).
                from sqlalchemy import func

                a_tx_count = (
                    await db.execute(
                        select(func.count(EventOutbox.event_id)).where(
                            EventOutbox.org_id == org_a,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                    )
                ).scalar_one()
                b_tx_count = (
                    await db.execute(
                        select(func.count(EventOutbox.event_id)).where(
                            EventOutbox.org_id == org_b,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                    )
                ).scalar_one()
                assert a_tx_count == 2
                assert b_tx_count == 1
                # Tenant B's outbox rows never carry org A.
                b_rows = (
                    await db.execute(
                        select(EventOutbox).where(EventOutbox.org_id == org_b)
                    )
                ).scalars().all()
                assert all(str(row.org_id) == str(org_b) for row in b_rows)
                # Audit trail records accepted/rejected summaries per tenant.
                a_actions = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org_a)
                    )
                ).scalars().all()
                assert "UNIFIED_INGESTION_COMPLETED" in a_actions
                assert "UNIFIED_INGESTION_REJECTED" in a_actions
                b_actions = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org_b)
                    )
                ).scalars().all()
                assert "UNIFIED_INGESTION_COMPLETED" in b_actions

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_unified_ingestion_notifies_dead_letter_for_secret_payload_without_leaking(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                result = await ui.ingest_records(
                    db,
                    org_id=org,
                    records=[
                        {
                            "event_type": "alert.raised",
                            "event_version": 1,
                            "payload": {
                                "alert_id": "AL-1",
                                "account_id": "ACC-1",
                                "severity": "HIGH",
                                "risk_score": 90,
                                "source": "test",
                                "api_key": "sk-live-must-not-be-stored-or-logged",
                            },
                        }
                    ],
                    source="events",
                    producer="svc",
                    actor_id=str(user_id),
                )
                await db.commit()
                assert result["dead_lettered"] == 1
                rows = (await db.execute(select(EventDeadLetter))).scalars().all()
                assert len(rows) == 1
                blob = str(rows[0].error) + str(rows[0].payload_sha256)
                assert "sk-live-must-not-be-stored-or-logged" not in blob

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_rebuild_projection_emits_audit_event(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    # Do not mirror audit entries into the outbox in this focused replay test.
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", False)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                result = await ui.ingest_records(
                    db,
                    org_id=org,
                    records=[_transaction(tx_id="TX-REBUILD-1")],
                    source="stream",
                    producer="svc",
                    actor_id=str(user_id),
                )
                await db.commit()
                assert result["accepted"] == 1
            from app.events.outbox import consume_outbox, rebuild_projection

            consumed = await consume_outbox(factory, limit=10)
            assert consumed.published == 1
            rebuilt = await rebuild_projection(factory, str(org), actor_id=str(user_id))
            assert rebuilt["replayed"] == 1
            async with factory() as db:
                actions = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org)
                    )
                ).scalars().all()
                assert "PROJECTION_REBUILT" in actions
                projections = (
                    await db.execute(
                        select(EventProjection).where(EventProjection.org_id == org)
                    )
                ).scalars().all()
                assert len(projections) == 1
                assert projections[0].event_count == 1

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def _http_client(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EXECUTION_BACKEND", "local")
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'phase8_http.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    async def init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    import app.main as main_mod

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), eng, factory


def test_http_service_ingestion_auth_tenancy_and_rate_limit(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    client, eng, factory = _http_client(tmp_path, monkeypatch)
    try:
        org_a, user_a = asyncio.run(_new_org(factory, "HttpAlpha"))
        org_b, user_b = asyncio.run(_new_org(factory, "HttpBeta"))

        async def seed_clients():
            async with factory() as db:
                c_a, s_a = await sa.create_service_client(
                    db, org_id=org_a, name="ingest-a", scopes=["ingest:write"], actor_id=str(user_a)
                )
                c_b, s_b = await sa.create_service_client(
                    db, org_id=org_b, name="ingest-b", scopes=["ingest:write"], actor_id=str(user_b)
                )
                await db.commit()
                return (str(c_a.id), s_a), (str(c_b.id), s_b)

        (cid_a, secret_a), (cid_b, secret_b) = asyncio.run(seed_clients())

        async def tokens():
            async with factory() as db:
                users = (await db.execute(select(User))).scalars().all()
                out = {}
                for user in users:
                    out[str(user.org_id)] = create_access_token(
                        {"sub": str(user.id), "email": user.email}
                    )
                return out

        token_by_org = asyncio.run(tokens())
        token_a = token_by_org[str(org_a)]
        token_b = token_by_org[str(org_b)]

        with client:
            body = {"transactions": [_transaction(tx_id="TX-HTTP-1")], "source": "stream"}
            # Missing service credentials -> 401.
            r = client.post("/api/v1/stream/transactions", json=body)
            assert r.status_code == 401
            # User JWT is not service auth.
            r = client.post(
                "/api/v1/stream/transactions",
                json=body,
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert r.status_code == 401
            # Bad secret -> 401.
            r = client.post(
                "/api/v1/stream/transactions",
                json=body,
                headers={
                    "X-AEGIS-Service-Id": cid_a,
                    "X-AEGIS-Service-Secret": "aegis_sk_wrong",
                },
            )
            assert r.status_code == 401

            headers_a = {
                "X-AEGIS-Service-Id": cid_a,
                "X-AEGIS-Service-Secret": secret_a,
            }
            r = client.post("/api/v1/stream/transactions", json=body, headers=headers_a)
            assert r.status_code == 200, r.text
            data = r.json()
            assert data["accepted"] == 1
            assert data["org_id"] == str(org_a)

            # Retry is idempotent.
            r = client.post("/api/v1/stream/transactions", json=body, headers=headers_a)
            assert r.json()["duplicates"] == 1
            assert r.json()["accepted"] == 0

            # Org B service credentials ingest into org B only.
            headers_b = {
                "X-AEGIS-Service-Id": cid_b,
                "X-AEGIS-Service-Secret": secret_b,
            }
            r = client.post(
                "/api/v1/stream/transactions",
                json={"transactions": [_transaction(tx_id="TX-HTTP-B")]},
                headers=headers_b,
            )
            assert r.status_code == 200
            assert r.json()["org_id"] == str(org_b)

            # Generic events endpoint dead-letters unknown versions.
            r = client.post(
                "/api/v1/ingest/events",
                json={
                    "events": [
                        {
                            "event_type": "transaction.ingested",
                            "event_version": 9,
                            "payload": {},
                        }
                    ],
                    "source": "batch",
                },
                headers=headers_a,
            )
            assert r.status_code == 200
            assert r.json()["dead_lettered"] == 1

            # User status/read endpoints are tenant scoped.
            r = client.get(
                "/api/v1/ingest/status",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert r.status_code == 200
            assert r.json()["outbox_counts"].get("PENDING", 0) >= 1
            assert r.json()["dead_letter_count"] == 1
            async def tx_outbox_counts() -> dict[str, int]:
                async with factory() as db:
                    rows = (
                        await db.execute(
                            select(EventOutbox.org_id, EventOutbox.event_type)
                        )
                    ).all()
                from collections import Counter

                return dict(
                    Counter(
                        str(org_id)
                        for org_id, etype in rows
                        if etype == "transaction.ingested"
                    )
                )

            tx_counts = asyncio.run(tx_outbox_counts())
            assert tx_counts == {str(org_a): 1, str(org_b): 1}

            r = client.get(
                "/api/v1/ingest/dead-letters",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert r.status_code == 200
            items_a = r.json()["items"]
            assert len(items_a) == 1
            assert all("payload" not in item for item in items_a)

            r = client.get(
                "/api/v1/ingest/dead-letters",
                headers={"Authorization": f"Bearer {token_b}"},
            )
            assert r.status_code == 200
            assert r.json()["items"] == []

            # Service client administration never returns hashes and is admin-only.
            r = client.get(
                "/api/v1/service-clients",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert r.status_code == 200
            listed = r.json()["items"]
            assert len(listed) == 1
            assert "secret" not in listed[0]
            assert "secret_hash" not in listed[0]
            assert "secret_salt" not in listed[0]

            # A service client cannot call admin routes.
            r = client.get("/api/v1/service-clients", headers=headers_a)
            assert r.status_code == 401

            # Rate limit: set window budget to 2 and use a fresh client.
            service_ingest_limiter.reset_all()
            monkeypatch.setattr(settings, "SERVICE_INGEST_RATE_LIMIT_PER_MINUTE", 2)
            for i in range(2):
                r = client.post(
                    "/api/v1/stream/transactions",
                    json={"transactions": [_transaction(tx_id=f"TX-RL-{i}")]},
                    headers=headers_b,
                )
                assert r.status_code == 200
            r = client.post(
                "/api/v1/stream/transactions",
                json={"transactions": [_transaction(tx_id="TX-RL-3")]},
                headers=headers_b,
            )
            assert r.status_code == 429

            # Disabled flag fails closed with 503.
            monkeypatch.setattr(settings, "UNIFIED_INGESTION_ENABLED", False)
            r = client.post(
                "/api/v1/stream/transactions",
                json={"transactions": [_transaction(tx_id="TX-OFF")]},
                headers=headers_a,
            )
            assert r.status_code == 503
    finally:
        asyncio.run(eng.dispose())


def test_dependency_direct_rejects_missing_headers_without_db():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            __import__(
                "app.core.service_dependencies",
                fromlist=["get_service_context"],
            ).get_service_context(None, None, db=None)
        )
    assert exc_info.value.status_code == 401
