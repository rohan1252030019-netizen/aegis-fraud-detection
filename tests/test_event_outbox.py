"""v3 event plane: envelope validation, outbox, idempotent consumer, migration."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import (  # noqa: E402
    EventEnvelope,
    consume_outbox,
    enqueue_event,
    outbox_stats,
    rebuild_projection,
)
from app.events.outbox import envelope_from_row  # noqa: E402
from app.models.event import (  # noqa: E402
    EventDeadLetter,
    EventOutbox,
    EventProcessed,
    EventProjection,
)
from app.models.user import Organization  # noqa: E402
from app.services.audit_log import append_event  # noqa: E402

TXN_PAYLOAD = {
    "transaction_id": "TX-1",
    "sender_account_id": "ACC_A",
    "receiver_account_id": "ACC_B",
    "amount": 123.45,
    "currency": "USD",
    "occurred_at": "2026-12-13T00:00:00+00:00",
    "source": "csv",
}


def _make_factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'events.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "Bank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def _config_path_root() -> Path:
    return ROOT


def test_envelope_rejects_naive_time_and_secret_payload():
    with pytest.raises(ValueError, match="timezone-aware"):
        EventEnvelope(
            event_type="transaction.ingested",
            org_id=str(uuid.uuid4()),
            aggregate_type="account",
            aggregate_id="ACC_A",
            occurred_at=datetime(2026, 12, 13),
            payload=TXN_PAYLOAD,
        )

    with pytest.raises(ValueError, match="secret-bearing key"):
        EventEnvelope(
            event_type="transaction.ingested",
            org_id=str(uuid.uuid4()),
            aggregate_type="account",
            aggregate_id="ACC_A",
            payload={**TXN_PAYLOAD, "api_key": "sk-live-should-never-be-stored"},
        )

    with pytest.raises(ValueError, match="event_version"):
        EventEnvelope(
            event_type="transaction.ingested",
            event_version=0,
            org_id=str(uuid.uuid4()),
            aggregate_type="account",
            aggregate_id="ACC_A",
            payload=TXN_PAYLOAD,
        )


def test_outbox_round_trip_preserves_the_envelope(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_id),
                aggregate_type="account",
                aggregate_id="ACC_A",
                payload=TXN_PAYLOAD,
                correlation_id="req-1",
            )
            async with factory() as db:
                assert await enqueue_event(db, envelope) is not None
                await db.commit()
            async with factory() as db:
                stored = (await db.execute(select(EventOutbox))).scalar_one()
                restored = envelope_from_row(stored)
                assert restored.event_id == str(stored.event_id)
                assert restored.org_id == str(org_id)
                assert restored.payload == TXN_PAYLOAD
                assert restored.correlation_id == "req-1"
                assert restored.occurred_at.tzinfo is not None

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_rollback_removes_the_event_with_the_domain_write(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_id),
                aggregate_type="account",
                aggregate_id="ACC_A",
                payload=TXN_PAYLOAD,
            )
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.rollback()
            async with factory() as db:
                count = (await db.execute(select(func.count()).select_from(EventOutbox))).scalar_one()
                assert count == 0

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_duplicate_event_id_is_a_noop(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_id),
                aggregate_type="account",
                aggregate_id="ACC_A",
                payload=TXN_PAYLOAD,
            )
            async with factory() as db:
                first = await enqueue_event(db, envelope)
                second = await enqueue_event(db, envelope)
                await db.commit()
                assert first is not None
                assert second is None
            async with factory() as db:
                count = (await db.execute(select(func.count()).select_from(EventOutbox))).scalar_one()
                assert count == 1

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def _seed_audit_events(factory, org_id, count: int) -> None:
    async def run():
        async with factory() as db:
            for index in range(count):
                await append_event(
                    db,
                    action="TEST_ACTION",
                    entity_type="case",
                    entity_id=f"CASE-{index}",
                    org_id=org_id,
                    actor_email="analyst@aegis.local",
                    correlation_id=f"corr-{index}",
                )
            await db.commit()

    asyncio.run(run())


def test_audit_write_and_event_share_one_transaction(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    engine, factory = _make_factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory))
        _seed_audit_events(factory, org_id, 2)

        async def inspect():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox).order_by(EventOutbox.occurred_at.asc())
                    )
                ).scalars().all()
                return rows

        rows = asyncio.run(inspect())
        assert len(rows) == 2
        assert {row.event_type for row in rows} == {"audit.event.appended"}
        assert rows[0].payload["chain_seq"] == 1
        assert "authorization" not in rows[0].payload

        # A rolled-back audit append must not leave an event behind.
        async def rollback_run():
            async with factory() as db:
                await append_event(
                    db,
                    action="ROLLED_BACK",
                    entity_type="case",
                    org_id=org_id,
                    actor_email="analyst@aegis.local",
                )
                await db.rollback()

        asyncio.run(rollback_run())
        assert len(asyncio.run(inspect())) == 2
    finally:
        asyncio.run(engine.dispose())



async def _seed_events_async(factory, org_id, count: int = 3) -> list[str]:
    ids = []
    async with factory() as db:
        for index in range(count):
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_id),
                aggregate_type="account",
                aggregate_id=f"ACC_{index}",
                payload={**TXN_PAYLOAD, "transaction_id": f"TX-{index}"},
            )
            await enqueue_event(db, envelope)
            ids.append(envelope.event_id)
        await db.commit()
    return ids


def test_consumer_projects_and_is_idempotent_under_redelivery(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            ids = await _seed_events_async(factory, org_id, 3)

            first = await consume_outbox(factory)
            assert first.claimed == 3
            assert first.published == 3
            assert first.duplicates == 0
            assert first.failed == 0

            # Simulate at-least-once redelivery of one already-applied event.
            async with factory() as db:
                await db.execute(
                    update(EventOutbox)
                    .where(EventOutbox.event_id == uuid.UUID(ids[0]))
                    .values(status="PENDING", published_at=None)
                )
                await db.commit()

            second = await consume_outbox(factory)
            assert second.claimed == 1
            assert second.duplicates == 1
            assert second.published == 0

            async with factory() as db:
                processed = (
                    await db.execute(select(func.count()).select_from(EventProcessed))
                ).scalar_one()
                projection = (
                    await db.execute(select(EventProjection))
                ).scalar_one()
                stats = await outbox_stats(db)
            assert processed == 3
            assert projection.event_count == 3
            assert stats["pending"] == 0
            assert stats["counts"]["PUBLISHED"] == 3

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_unknown_version_is_dead_lettered_and_the_consumer_continues(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            await _seed_events_async(factory, org_id, 1)
            async with factory() as db:
                poisoned = EventOutbox(
                    event_id=uuid.uuid4(),
                    org_id=org_id,
                    event_type="transaction.ingested",
                    event_version=99,
                    aggregate_type="account",
                    aggregate_id="ACC_POISON",
                    producer="simulator",
                    occurred_at=datetime.now(timezone.utc),
                    payload={"transaction_id": "TX-BAD"},
                    status="PENDING",
                )
                db.add(poisoned)
                await db.commit()

            result = await consume_outbox(factory)
            assert result.claimed == 2
            assert result.published == 1
            assert result.dead_lettered == 1
            assert "Unknown event_version 99" in result.errors[0]

            async with factory() as db:
                dead = (await db.execute(select(EventDeadLetter))).scalar_one()
                assert dead.event_type == "transaction.ingested"
                assert dead.event_version == 99
                processed = (
                    await db.execute(select(func.count()).select_from(EventProcessed))
                ).scalar_one()
            assert processed == 1

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_projection_rebuild_is_repeatable_and_tenant_scoped(tmp_path: Path):
    engine, factory = _make_factory(tmp_path)
    try:
        async def run():
            org_a = await _new_org(factory, "Alpha")
            org_b = await _new_org(factory, "Beta")
            await _seed_events_async(factory, org_a, 2)
            await _seed_events_async(factory, org_b, 1)
            await consume_outbox(factory)

            first = await rebuild_projection(factory, str(org_a))
            second = await rebuild_projection(factory, str(org_a))
            assert first["replayed"] == 2
            assert second["replayed"] == 2

            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventProjection).order_by(EventProjection.org_id)
                    )
                ).scalars().all()
                assert len(rows) == 2
                by_org = {row.org_id: row for row in rows}
                assert by_org[org_a].event_count == 2
                assert by_org[org_b].event_count == 1
                assert by_org[org_a].rebuilt_at is not None
                assert by_org[org_b].rebuilt_at is None

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_migration_0009_is_reversible(tmp_path: Path):
    from alembic import command
    from alembic.config import Config
    import sqlite3

    db_file = tmp_path / f"events_migration_{uuid.uuid4().hex[:8]}.db"
    cfg = Config(str(_config_path_root() / "apps" / "api" / "alembic.ini"))
    cfg.set_main_option("script_location", str(_config_path_root() / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "head")
    con = sqlite3.connect(db_file)
    tables_up = {
        row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert {
        "event_outbox",
        "event_processed",
        "event_projection",
        "event_dead_letter",
    }.issubset(tables_up)

    command.downgrade(cfg, "0008_case_ml_evidence")
    con = sqlite3.connect(db_file)
    tables_down = {
        row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert not {
        "event_outbox",
        "event_processed",
        "event_projection",
        "event_dead_letter",
    } & tables_down
    # The v2 tables are untouched by the downgrade.
    assert "audit_events" in tables_down

    command.upgrade(cfg, "head")
