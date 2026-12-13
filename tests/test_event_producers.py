"""v3 Phase 1b: ingestion and scoring producers, policy, and idempotency."""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import consume_outbox  # noqa: E402
from app.events.envelope import EventEnvelope  # noqa: E402
from app.events.outbox import envelope_from_row  # noqa: E402
from app.events.policy import BatchEventContext, deterministic_event_id  # noqa: E402
from app.events.producers import (  # noqa: E402
    emit_ingestion_batch,
    emit_ingestion_completed,
    emit_scoring_batch_completed,
    emit_scoring_event_persisted,
    ingestion_events_enabled,
    new_ingestion_context,
    scoring_events_enabled,
)
from app.models.event import EventOutbox, EventProjection  # noqa: E402
from app.models.user import Organization  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'producers.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _new_org(factory, name: str = "Bank") -> uuid.UUID:
    async def run():
        async with factory() as db:
            org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            return org.id

    return asyncio.run(run())


def _enable(monkeypatch, *, ingestion: bool = True, scoring: bool = True) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INGESTION_ENABLED", ingestion)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_SCORING_ENABLED", scoring)


def _ctx(org_id, *, max_events: int = 100, actor: str | None = "user-1"):
    return BatchEventContext(
        org_id=str(org_id),
        job_id=str(uuid.uuid4()),
        source="dataframe",
        actor_id=actor,
        filename="ledger.csv",
        max_events=max_events,
    )


def _rows(factory) -> list[EventOutbox]:
    async def run():
        async with factory() as db:
            return (
                await db.execute(select(EventOutbox).order_by(EventOutbox.created_at))
            ).scalars().all()

    return asyncio.run(run())


# --------------------------------------------------------------------------- flags


def test_producers_are_inert_when_the_flags_are_off(tmp_path: Path):
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        assert not ingestion_events_enabled()
        assert not scoring_events_enabled()
        assert (
            new_ingestion_context(
                org_id=org_id, job_id=uuid.uuid4(), actor_id="u", filename="f", source="x"
            )
            is None
        )

        async def run():
            async with factory() as db:
                emitted = await emit_ingestion_batch(
                    db, _ctx(org_id), rows_inserted=10
                )
                completed = await emit_ingestion_completed(
                    db, _ctx(org_id), totals={"inserted": 10}
                )
                scored = await emit_scoring_event_persisted(
                    db,
                    org_id=org_id,
                    actor_id="u",
                    scored_event_id=uuid.uuid4(),
                    dataset="baf",
                    mode="realtime",
                    score=0.4,
                    risk_band="LOW",
                    model_name="m",
                    model_version="v",
                    flagged=False,
                    threshold=0.5,
                )
                await db.commit()
                return emitted, completed, scored

        assert asyncio.run(run()) == (False, False, False)
        assert _rows(factory) == []
    finally:
        asyncio.run(engine.dispose())


def test_each_producer_flag_is_independent(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, ingestion=True, scoring=False)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        assert ingestion_events_enabled() and not scoring_events_enabled()

        async def run():
            async with factory() as db:
                scored = await emit_scoring_event_persisted(
                    db,
                    org_id=org_id,
                    actor_id="u",
                    scored_event_id=uuid.uuid4(),
                    dataset="baf",
                    mode="realtime",
                    score=0.9,
                    risk_band="HIGH",
                    model_name="m",
                    model_version="v",
                    flagged=True,
                    threshold=0.5,
                )
                await db.commit()
                return scored

        assert asyncio.run(run()) is False
        assert _rows(factory) == []
    finally:
        asyncio.run(engine.dispose())


# --------------------------------------------------------------------------- policy


def test_an_unflushed_job_has_no_event_context(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    assert (
        new_ingestion_context(
            org_id=uuid.uuid4(),
            job_id=None,
            actor_id="u",
            filename="f",
            source="dataframe",
        )
        is None
    )


def test_batch_policy_caps_events_and_counts_the_rest():
    context = BatchEventContext(
        org_id="o", job_id="j", source="csv_stream", max_events=3
    )
    indexes = [context.take_batch(rows=1000) for _ in range(5)]
    assert indexes == [0, 1, 2, None, None]
    assert context.emitted == 3
    assert context.suppressed == 2
    assert context.batches_total == 5
    assert context.rows_seen == 5000


def test_batch_policy_is_deterministic_per_org_job_and_index():
    first = deterministic_event_id("ingestion", "batch", "org", "job", 0)
    again = deterministic_event_id("ingestion", "batch", "org", "job", 0)
    other_job = deterministic_event_id("ingestion", "batch", "org", "job-2", 0)
    other_org = deterministic_event_id("ingestion", "batch", "org-2", "job", 0)
    assert first == again
    assert first != other_job and first != other_org
    uuid.UUID(first)


def test_a_1_36m_row_projection_stays_inside_the_budget():
    # 1.36M rows at the default 1,000-row batch is 1,360 batches; the policy
    # must emit 100 batch events, not 1,360.
    context = BatchEventContext(
        org_id="o", job_id="j", source="csv_stream", max_events=100
    )
    for _ in range(1360):
        context.take_batch(rows=1000)
    assert context.emitted == 100
    assert context.suppressed == 1260
    assert context.batches_total == 1360


# --------------------------------------------------------------------------- ingestion


def test_ingestion_batch_event_is_valid_and_tenant_scoped(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = _ctx(org_id, actor="analyst-9")

        async def run():
            async with factory() as db:
                assert await emit_ingestion_batch(
                    db,
                    context,
                    rows_inserted=1000,
                    rows_skipped_existing=4,
                    rows_skipped_duplicate_in_file=2,
                    batch_size=1000,
                )
                await db.commit()

        asyncio.run(run())
        rows = _rows(factory)
        assert len(rows) == 1
        row = rows[0]
        assert row.event_type == "ingestion.batch.persisted"
        assert str(row.org_id) == str(org_id)
        assert row.aggregate_id == context.job_id
        assert row.payload["batch_index"] == 0
        assert row.payload["rows_inserted"] == 1000
        assert row.payload["rows_skipped_existing"] == 4
        assert row.payload["rows_skipped_duplicate_in_file"] == 2
        assert row.payload["actor_id"] == "analyst-9"
        envelope = envelope_from_row(row)
        envelope.validate_against_registry()
        assert envelope.aggregate_type == "ingestion_job"
    finally:
        asyncio.run(engine.dispose())


def test_ingestion_batch_event_is_idempotent_by_job_and_index(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        job_id = uuid.uuid4()

        def fresh_context():
            # A retry starts a new producer execution for the same job, so the
            # first batch is index 0 again and must map to the same event id.
            return BatchEventContext(
                org_id=str(org_id),
                job_id=str(job_id),
                source="dataframe",
                actor_id="user-1",
                max_events=10,
            )

        async def emit_once():
            async with factory() as db:
                await emit_ingestion_batch(
                    db, fresh_context(), rows_inserted=10
                )
                await db.commit()

        asyncio.run(emit_once())
        asyncio.run(emit_once())  # simulated producer retry
        rows = _rows(factory)
        assert len(rows) == 1
        assert rows[0].payload["rows_inserted"] == 10
        assert rows[0].aggregate_id == str(job_id)
    finally:
        asyncio.run(engine.dispose())


def test_completion_event_reports_the_budget(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = _ctx(org_id, max_events=2)

        async def run():
            async with factory() as db:
                for _ in range(4):
                    await emit_ingestion_batch(db, context, rows_inserted=500)
                await emit_ingestion_completed(
                    db,
                    context,
                    totals={"inserted": 2000, "skipped_existing": 7, "truncated": 0},
                    accounts_created=12,
                    accounts_analyzed=5,
                    analysis_errors=1,
                    quality_grade="GOOD",
                )
                await db.commit()

        asyncio.run(run())
        rows = _rows(factory)
        assert len(rows) == 3  # two batch events + one completion
        completed = [r for r in rows if r.event_type == "ingestion.job.completed"][0]
        assert completed.payload["batches_total"] == 4
        assert completed.payload["events_emitted"] == 2
        assert completed.payload["events_suppressed"] == 2
        assert completed.payload["transactions_inserted"] == 2000
        assert completed.payload["accounts_created"] == 12
        assert completed.payload["actor_id"] == "user-1"
        envelope_from_row(completed).validate_against_registry()

        # A retried completion must not create a second summary event.
        async def retry():
            async with factory() as db:
                await emit_ingestion_completed(
                    db, context, totals={"inserted": 2000}
                )
                await db.commit()

        asyncio.run(retry())
        assert len(_rows(factory)) == 3
    finally:
        asyncio.run(engine.dispose())


# --------------------------------------------------------------------------- scoring


def test_scoring_event_keeps_caller_identity_and_deduplicates(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        scored_id = uuid.uuid4()

        async def emit():
            async with factory() as db:
                await emit_scoring_event_persisted(
                    db,
                    org_id=org_id,
                    actor_id="investigator-7",
                    scored_event_id=scored_id,
                    dataset="paysim",
                    mode="realtime",
                    score=0.87,
                    risk_band="HIGH",
                    model_name="xgboost",
                    model_version="paysim:v2.1.0",
                    flagged=True,
                    threshold=0.5,
                )
                await db.commit()

        asyncio.run(emit())
        asyncio.run(emit())
        rows = _rows(factory)
        assert len(rows) == 1
        row = rows[0]
        assert row.event_type == "scoring.event.persisted"
        assert row.aggregate_id == str(scored_id)
        assert row.payload["actor_id"] == "investigator-7"
        assert row.payload["flagged"] is True
        envelope_from_row(row).validate_against_registry()
    finally:
        asyncio.run(engine.dispose())


def test_scoring_batch_is_keyed_by_the_upload_digest(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        digest = "a" * 64

        async def emit():
            async with factory() as db:
                await emit_scoring_batch_completed(
                    db,
                    org_id=org_id,
                    actor_id="analyst-2",
                    batch_key=digest,
                    dataset="ibm_aml",
                    row_count=1200,
                    flagged_count=13,
                    model_name="xgboost",
                    model_version="ibm_aml:v2.1.0",
                    threshold=0.5,
                )
                await db.commit()

        asyncio.run(emit())
        asyncio.run(emit())  # byte-identical retry
        rows = _rows(factory)
        assert len(rows) == 1
        assert rows[0].aggregate_id == digest
        assert rows[0].payload["flagged_count"] == 13
        assert rows[0].payload["row_count"] == 1200
        envelope_from_row(rows[0]).validate_against_registry()
    finally:
        asyncio.run(engine.dispose())


# --------------------------------------------------------------------------- consumer


def test_consumer_accepts_every_new_event_type(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = _ctx(org_id)

        async def produce():
            async with factory() as db:
                await emit_ingestion_batch(db, context, rows_inserted=25)
                await emit_ingestion_completed(
                    db, context, totals={"inserted": 25}, accounts_created=2
                )
                await emit_scoring_batch_completed(
                    db,
                    org_id=org_id,
                    actor_id="u",
                    batch_key="b" * 64,
                    dataset="baf",
                    row_count=10,
                    flagged_count=1,
                    model_name="m",
                    model_version="v",
                    threshold=0.5,
                )
                await db.commit()

        asyncio.run(produce())
        result = asyncio.run(consume_outbox(factory))
        assert result.published == 3
        assert result.dead_lettered == 0

        async def projection_count():
            async with factory() as db:
                return (
                    await db.execute(
                        select(func.sum(EventProjection.event_count)).where(
                            EventProjection.org_id == uuid.UUID(str(org_id))
                        )
                    )
                ).scalar_one()

        assert asyncio.run(projection_count()) == 3

        # Redelivery is a duplicate, not a second projection increment.
        again = asyncio.run(consume_outbox(factory))
        assert again.claimed == 0 or again.duplicates == 0
        assert asyncio.run(projection_count()) == 3
    finally:
        asyncio.run(engine.dispose())


def test_envelope_still_validates_unregistered_types():
    with pytest.raises(ValueError):
        EventEnvelope(
            event_type="ingestion.",
            org_id=str(uuid.uuid4()),
            aggregate_type="job",
            aggregate_id="x",
            payload={},
        )
