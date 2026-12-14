"""v3 Phase 1b failure recovery: retry, redelivery, and dead letters."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, consume_outbox, enqueue_event  # noqa: E402
from app.events import outbox as outbox_module  # noqa: E402
from app.events.policy import BatchEventContext  # noqa: E402
from app.events.producers import (  # noqa: E402
    emit_ingestion_batch,
    emit_ingestion_completed,
)
from app.models.event import (  # noqa: E402
    EventDeadLetter,
    EventOutbox,
    EventProcessed,
    EventProjection,
)
from app.models.user import Organization  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'recovery.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _new_org(factory) -> uuid.UUID:
    async def run():
        async with factory() as db:
            org = Organization(name="Bank", slug=f"bank-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            return org.id

    return asyncio.run(run())


def _enable(monkeypatch) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INGESTION_ENABLED", True)


def _projection_total(factory, org_id) -> int:
    async def run():
        async with factory() as db:
            total = (
                await db.execute(
                    select(func.sum(EventProjection.event_count)).where(
                        EventProjection.org_id == uuid.UUID(str(org_id))
                    )
                )
            ).scalar_one_or_none()
            return int(total or 0)

    return asyncio.run(run())


def test_transient_projection_failure_retries_without_double_counting(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
        )

        async def produce():
            async with factory() as db:
                await emit_ingestion_batch(db, context, rows_inserted=50)
                await emit_ingestion_completed(
                    db, context, totals={"inserted": 50}
                )
                await db.commit()

        asyncio.run(produce())

        calls = {"n": 0}
        original = outbox_module._increment_projection

        async def flaky(db, envelope):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("projection store unavailable")
            return await original(db, envelope)

        monkeypatch.setattr(outbox_module, "_increment_projection", flaky)
        first = asyncio.run(consume_outbox(factory))
        assert first.failed == 1
        assert first.published == 1  # the other event was unaffected

        async def statuses():
            async with factory() as db:
                rows = (await db.execute(select(EventOutbox))).scalars().all()
                return {r.event_type: r.status for r in rows}

        states = asyncio.run(statuses())
        assert sorted(states.values()) == ["PENDING", "PUBLISHED"]
        assert _projection_total(factory, org_id) == 1

        # Exponential backoff holds the retry until ``available_at`` elapses.
        async def expire_backoff():
            async with factory() as db:
                await db.execute(
                    update(EventOutbox)
                    .where(EventOutbox.status == "PENDING")
                    .values(available_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                )
                await db.commit()

        asyncio.run(expire_backoff())
        second = asyncio.run(consume_outbox(factory))
        assert second.published == 1
        assert _projection_total(factory, org_id) == 2

        # The idempotency ledger has one row per applied event, not per attempt.
        async def processed_count():
            async with factory() as db:
                return len(
                    (await db.execute(select(EventProcessed))).scalars().all()
                )

        assert asyncio.run(processed_count()) == 2
    finally:
        asyncio.run(engine.dispose())


def test_redelivery_of_a_published_batch_is_a_duplicate(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
        )

        async def produce():
            async with factory() as db:
                await emit_ingestion_batch(db, context, rows_inserted=10)
                await db.commit()

        asyncio.run(produce())
        assert asyncio.run(consume_outbox(factory)).published == 1

        async def requeue():
            async with factory() as db:
                row = (await db.execute(select(EventOutbox))).scalars().one()
                row.status = "PENDING"
                await db.commit()

        asyncio.run(requeue())
        again = asyncio.run(consume_outbox(factory))
        assert again.published == 0
        assert again.duplicates == 1
        assert _projection_total(factory, org_id) == 1
    finally:
        asyncio.run(engine.dispose())


def test_unknown_version_is_dead_lettered_and_the_consumer_continues(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
        )

        async def produce():
            async with factory() as db:
                bad = EventEnvelope(
                    event_type="ingestion.batch.persisted",
                    event_version=99,
                    org_id=str(org_id),
                    aggregate_type="ingestion_job",
                    aggregate_id="job-x",
                    payload={"job_id": "job-x"},
                )
                await enqueue_event(db, bad)
                await emit_ingestion_batch(db, context, rows_inserted=5)
                await db.commit()

        asyncio.run(produce())
        result = asyncio.run(consume_outbox(factory))
        assert result.dead_lettered == 1
        assert result.published == 1
        assert result.errors and "Unknown event_version" in result.errors[0]

        async def dead_letters():
            async with factory() as db:
                return (await db.execute(select(EventDeadLetter))).scalars().all()

        letters = asyncio.run(dead_letters())
        assert len(letters) == 1
        assert letters[0].event_version == 99
        assert len(letters[0].payload_sha256) == 64
        assert _projection_total(factory, org_id) == 1
    finally:
        asyncio.run(engine.dispose())


def test_stale_lease_is_reclaimed_once(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
        )

        async def produce():
            async with factory() as db:
                await emit_ingestion_batch(db, context, rows_inserted=1)
                await db.commit()

        asyncio.run(produce())

        async def strand():
            async with factory() as db:
                row = (await db.execute(select(EventOutbox))).scalars().one()
                row.status = "PROCESSING"
                row.claimed_at = outbox_module.utcnow() - outbox_module.timedelta(
                    seconds=outbox_module.LEASE_SECONDS + 60
                )
                row.attempts = 1
                await db.commit()

        asyncio.run(strand())
        recovered = asyncio.run(
            consume_outbox(factory, lease_seconds=outbox_module.LEASE_SECONDS)
        )
        assert recovered.published == 1
        assert _projection_total(factory, org_id) == 1
    finally:
        asyncio.run(engine.dispose())
