"""Phase 9 failure drills: broker, Redis, Neo4j and ClickHouse down + replay storm.

Every optional dependency is replaced by a local fake/failing callable so no
real service is contacted. Each drill proves the failure is explicit, the
authoritative outbox is not marked published, and the event recovers on retry.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, consume_outbox, enqueue_event  # noqa: E402
from app.events.outbox import rebuild_projection, utcnow  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.event import EventOutbox, EventProcessed  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import clickhouse_analytics as ch  # noqa: E402
from app.services import feature_store as fs  # noqa: E402
from app.services import kafka_transport as kt  # noqa: E402
from app.services import neo4j_graph as graph  # noqa: E402


class FakeProducer:
    def __init__(self):
        self.sent: list[dict] = []
        self.fail: Exception | None = None
        self.partitions = {0, 1}

    async def send_and_wait(self, topic, *, value, key, headers):
        if self.fail is not None:
            raise self.fail
        self.sent.append({"topic": topic, "value": value, "key": key})
        return SimpleNamespace(partition=0, offset=len(self.sent))

    def partitions_for(self, topic):
        return self.partitions

    async def stop(self):
        return None


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'drills.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _envelope(org_id, tx_id: str) -> EventEnvelope:
    occurred = datetime.now(timezone.utc)
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="ACC-DRILL-A",
        producer="drill",
        payload={
            "transaction_id": tx_id,
            "sender_account_id": "ACC-DRILL-A",
            "receiver_account_id": "ACC-DRILL-B",
            "amount": 77.0,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "drill",
        },
    )


def _set_flags(monkeypatch, **overrides):
    flags = {
        "EVENT_OUTBOX_ENABLED": True,
        "KAFKA_ENABLED": False,
        "REDIS_FEATURES_ENABLED": False,
        "REDIS_FEATURES_READS_ENABLED": False,
        "NEO4J_PROJECTION_ENABLED": False,
        "NEO4J_GRAPH_READS_ENABLED": False,
        "CLICKHOUSE_ENABLED": False,
        "CLICKHOUSE_READS_ENABLED": False,
        "MULE_MONITORING_ENABLED": False,
        "CONTINUOUS_ML_ENABLED": False,
    }
    flags.update(overrides)
    for key, value in flags.items():
        monkeypatch.setattr(settings, key, value)


async def _new_org(factory, label: str = "DrillBank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=label, slug=f"{label.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


async def _make_available(factory, envelope: EventEnvelope) -> None:
    async with factory() as db:
        row = await db.get(EventOutbox, envelope.event_uuid)
        assert row is not None
        row.available_at = utcnow() - timedelta(seconds=1)
        await db.commit()


async def _outbox_state(factory, envelope: EventEnvelope):
    async with factory() as db:
        row = await db.get(EventOutbox, envelope.event_uuid)
        assert row is not None
        processed = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(EventProcessed)
                    .where(EventProcessed.event_id == envelope.event_uuid)
                )
            ).scalar_one()
            or 0
        )
        return {
            "status": row.status,
            "attempts": int(row.attempts or 0),
            "last_error": row.last_error,
            "published_at": row.published_at,
            "processed": processed,
        }


def test_broker_down_explicit_retry_then_recovery(tmp_path: Path, monkeypatch):
    _set_flags(monkeypatch, KAFKA_ENABLED=True)
    engine, factory = _factory(tmp_path)
    fake = FakeProducer()
    try:
        org = asyncio.run(_new_org(factory))
        env = _envelope(org, "TX-BROKER-1")

        async def seed():
            async with factory() as db:
                await enqueue_event(db, env)
                await db.commit()

        asyncio.run(seed())

        async def _producer():
            return fake

        monkeypatch.setattr(kt, "_get_producer", _producer)
        monkeypatch.setattr(kt, "aiokafka_available", lambda: True)
        fake.fail = RuntimeError("broker refused connection secret=abc")

        failed = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=3, retry_base_seconds=0.01
            )
        )
        assert failed.published == 0
        assert failed.failed == 1
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PENDING"
        assert state["published_at"] is None
        assert state["processed"] == 0
        assert state["attempts"] == 1
        assert "Kafka publish failed: RuntimeError" in (state["last_error"] or "")
        assert "secret=abc" not in (state["last_error"] or "")

        # Health probe while the broker connection factory is down.
        async def _producer_down():
            raise kt.KafkaUnavailable("Kafka broker connection failed: ConnectionError")

        monkeypatch.setattr(kt, "_get_producer", _producer_down)
        status = asyncio.run(kt.kafka_status(probe=True))
        assert status["status"] == "UNAVAILABLE"
        assert status["reason"] == "KafkaUnavailable"

        # Broker recovers; the same outbox row is retried and published once.
        monkeypatch.setattr(kt, "_get_producer", _producer)
        fake.fail = None
        asyncio.run(_make_available(factory, env))
        recovered = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=3, retry_base_seconds=0.01
            )
        )
        assert recovered.published == 1
        assert recovered.failed == 0
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PUBLISHED"
        assert state["published_at"] is not None
        assert state["last_error"] is None
        assert state["processed"] == 1
        assert len(fake.sent) == 1
    finally:
        asyncio.run(engine.dispose())


def test_redis_down_rolls_back_and_recovers(tmp_path: Path, monkeypatch):
    _set_flags(monkeypatch, REDIS_FEATURES_ENABLED=True)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        env = _envelope(org, "TX-REDIS-1")

        async def seed():
            async with factory() as db:
                await enqueue_event(db, env)
                await db.commit()

        asyncio.run(seed())

        async def _redis_down(envelope, *, client=None):
            raise fs.FeatureStoreUnavailable("ConnectionError")

        monkeypatch.setattr(fs, "apply_transaction_event_from_envelope", _redis_down)
        failed = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert failed.failed == 1 and failed.published == 0
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PENDING"
        assert state["processed"] == 0
        assert "ConnectionError" in (state["last_error"] or "")

        async def _redis_up(envelope, *, client=None):
            return {
                "applied": True,
                "duplicate": False,
                "status": "APPLIED",
                "entity_keys": ["a", "b"],
            }

        monkeypatch.setattr(fs, "apply_transaction_event_from_envelope", _redis_up)
        asyncio.run(_make_available(factory, env))
        recovered = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert recovered.published == 1
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PUBLISHED"
        assert state["processed"] == 1
    finally:
        asyncio.run(engine.dispose())


def test_neo4j_down_degrades_explicitly_and_recovers(tmp_path: Path, monkeypatch):
    _set_flags(monkeypatch, NEO4J_PROJECTION_ENABLED=True)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        env = _envelope(org, "TX-GRAPH-1")

        async def seed():
            async with factory() as db:
                await enqueue_event(db, env)
                await db.commit()

        asyncio.run(seed())

        async def _graph_down(envelope):
            raise graph.GraphStoreUnavailable("ConnectionError")

        monkeypatch.setattr(graph, "project_transaction_event_from_envelope", _graph_down)
        failed = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert failed.failed == 1 and failed.published == 0
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PENDING"
        assert state["processed"] == 0

        async def _read_down(work):
            raise ConnectionError("neo4j unreachable token=hidden")

        monkeypatch.setattr(graph, "_read", _read_down)
        status = asyncio.run(graph.graph_status(org_id=str(org)))
        assert status["status"] == "UNAVAILABLE"
        assert "ConnectionError" in status["reason"]

        async def _graph_up(envelope):
            return {"projected": 1}

        monkeypatch.setattr(graph, "project_transaction_event_from_envelope", _graph_up)
        asyncio.run(_make_available(factory, env))
        recovered = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert recovered.published == 1
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PUBLISHED"
        assert state["processed"] == 1
    finally:
        asyncio.run(engine.dispose())


def test_clickhouse_down_retries_and_recovers(tmp_path: Path, monkeypatch):
    _set_flags(monkeypatch, CLICKHOUSE_ENABLED=True)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        env = _envelope(org, "TX-CH-1")

        async def seed():
            async with factory() as db:
                await enqueue_event(db, env)
                await db.commit()

        asyncio.run(seed())

        async def _ch_down(envelope):
            raise ch.ClickHouseUnavailable("ConnectionError")

        monkeypatch.setattr(ch, "project_event_to_clickhouse", _ch_down)
        failed = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert failed.failed == 1 and failed.published == 0
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PENDING"
        assert state["processed"] == 0

        class _DownBackend:
            base_url = "fake://down"

            async def query(self, sql):
                raise RuntimeError("clickhouse unreachable password=hidden")

            async def command(self, sql):
                raise RuntimeError("clickhouse unreachable password=hidden")

        monkeypatch.setattr(ch, "_get_backend", lambda: _DownBackend())
        ch._schema_ready.clear()
        status = asyncio.run(ch.clickhouse_status())
        assert status["status"] == "UNAVAILABLE"
        assert status["reason"] == "ClickHouse query failed: RuntimeError"
        assert "hidden" not in str(status)

        async def _ch_up(envelope):
            return {"projected": 1, "events_inserted": 1, "scores_inserted": 0, "skipped": 0}

        monkeypatch.setattr(ch, "project_event_to_clickhouse", _ch_up)
        asyncio.run(_make_available(factory, env))
        recovered = asyncio.run(
            consume_outbox(
                factory, limit=5, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert recovered.published == 1
        state = asyncio.run(_outbox_state(factory, env))
        assert state["status"] == "PUBLISHED"
        assert state["processed"] == 1
    finally:
        asyncio.run(engine.dispose())


def test_replay_storm_is_idempotent_and_rebuild_is_audited(
    tmp_path: Path, monkeypatch
):
    _set_flags(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        envs = [_envelope(org, f"TX-REPLAY-{i}") for i in range(15)]

        async def seed():
            async with factory() as db:
                for env in envs:
                    await enqueue_event(db, env)
                await db.commit()

        asyncio.run(seed())
        first = asyncio.run(
            consume_outbox(factory, limit=50, org_id=str(org), max_attempts=2)
        )
        assert first.published == 15
        assert first.failed == 0

        # Simulate a replay storm: every delivered row is marked pending again
        # while the idempotency ledger remains intact.
        async def replay_rows():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox).where(EventOutbox.org_id == org)
                    )
                ).scalars().all()
                assert len(rows) == 15
                for row in rows:
                    row.status = "PENDING"
                    row.published_at = None
                    row.claimed_at = None
                    row.available_at = utcnow() - timedelta(seconds=1)
                await db.commit()

        asyncio.run(replay_rows())
        replay = asyncio.run(
            consume_outbox(factory, limit=50, org_id=str(org), max_attempts=2)
        )
        assert replay.claimed == 15
        assert replay.published == 0
        assert replay.duplicates == 15
        assert replay.failed == 0
        assert replay.dead_lettered == 0

        async def counts():
            async with factory() as db:
                processed = int(
                    (
                        await db.execute(
                            select(func.count())
                            .select_from(EventProcessed)
                            .where(EventProcessed.org_id == org)
                        )
                    ).scalar_one()
                    or 0
                )
                pending = int(
                    (
                        await db.execute(
                            select(func.count())
                            .select_from(EventOutbox)
                            .where(
                                EventOutbox.org_id == org,
                                EventOutbox.status != "PUBLISHED",
                            )
                        )
                    ).scalar_one()
                    or 0
                )
                return processed, pending

        assert asyncio.run(counts()) == (15, 0)

        # New traffic after the storm processes normally.
        new_env = _envelope(org, "TX-AFTER-STORM")

        async def seed_one():
            async with factory() as db:
                await enqueue_event(db, new_env)
                await db.commit()

        asyncio.run(seed_one())
        after = asyncio.run(
            consume_outbox(factory, limit=10, org_id=str(org), max_attempts=2)
        )
        assert after.published == 1
        assert asyncio.run(counts()) == (16, 0)

        # Full projection rebuild replays all 16 events once and is audited.
        rebuilt = asyncio.run(rebuild_projection(factory, str(org), actor_id="drill"))
        assert rebuilt == {"replayed": 16, "skipped": 0}

        async def after_rebuild():
            async with factory() as db:
                processed = int(
                    (
                        await db.execute(
                            select(func.count())
                            .select_from(EventProcessed)
                            .where(EventProcessed.org_id == org)
                        )
                    ).scalar_one()
                    or 0
                )
                pending = int(
                    (
                        await db.execute(
                            select(func.count())
                            .select_from(EventOutbox)
                            .where(
                                EventOutbox.org_id == org,
                                EventOutbox.status != "PUBLISHED",
                            )
                        )
                    ).scalar_one()
                    or 0
                )
                audited = (
                    await db.execute(
                        select(AuditEvent.id).where(
                            AuditEvent.org_id == org,
                            AuditEvent.action == "PROJECTION_REBUILT",
                        )
                    )
                ).first() is not None
                return processed, pending, audited

        processed, pending, audited = asyncio.run(after_rebuild())
        assert processed == 16
        assert pending == 1  # audited rebuild emits its own audit outbox row
        assert audited

        # Draining that audit outbox row also succeeds idempotently.
        audit_drain = asyncio.run(
            consume_outbox(factory, limit=10, org_id=str(org), max_attempts=2)
        )
        assert audit_drain.published == 1
        assert audit_drain.failed == 0
        assert asyncio.run(counts()) == (17, 0)
    finally:
        asyncio.run(engine.dispose())
