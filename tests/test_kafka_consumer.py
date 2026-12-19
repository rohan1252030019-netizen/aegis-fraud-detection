"""Unit/fake Kafka application consumer group tests (SQLite/fakes, no broker)."""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from datetime import datetime, timezone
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
from app.events import EventEnvelope  # noqa: E402
from app.models.event import EventDeadLetter  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import kafka_consumer as kc  # noqa: E402
from app.services import kafka_transport as kt  # noqa: E402


class FakeTP:
    def __init__(self, topic="aegis.events.v1", partition=0):
        self.topic = topic
        self.partition = partition

    def __hash__(self):
        return hash((self.topic, self.partition))

    def __eq__(self, other):
        return (self.topic, self.partition) == (
            getattr(other, "topic", None),
            getattr(other, "partition", None),
        )


class FakeRecord:
    def __init__(self, offset, value, headers, topic="aegis.events.v1", partition=0):
        self.offset = offset
        self.value = value
        self.headers = headers
        self.topic = topic
        self.partition = partition


class FakeConsumer:
    def __init__(self, messages, *, topic="aegis.events.v1"):
        self.tp = FakeTP(topic)
        self.messages = list(messages)
        self.committed: dict = {}
        self.positions: dict = {}
        self.index = 0
        self.subscribed = None
        self.listener = None
        self.started = False
        self.stopped = False

    async def start(self):
        self.started = True

    def subscribe(self, topics, listener=None):
        self.subscribed = list(topics)
        self.listener = listener

    async def getmany(self, timeout_ms=0, max_records=None):
        if self.index >= len(self.messages):
            return {}
        take = self.messages[self.index : self.index + (max_records or 100)]
        self.index += len(take)
        return {self.tp: take}

    async def commit(self, offsets):
        self.committed.update(offsets)

    def assignment(self):
        return [self.tp]

    async def position(self, tp):
        return int(self.committed.get(tp, 0))

    async def committed(self, tp):
        return self.committed.get(tp)

    async def end_offsets(self, tps):
        return {self.tp: len(self.messages)}

    async def stop(self):
        self.stopped = True


class FakeDLQProducer:
    def __init__(self, *, fail: Exception | None = None):
        self.sent: list[dict] = []
        self.fail = fail

    async def send_and_wait(self, topic, *, value, key, headers):
        if self.fail is not None:
            raise self.fail
        self.sent.append({"topic": topic, "value": value, "key": key, "headers": headers})
        return SimpleNamespace(partition=0, offset=len(self.sent))


class FakeSessionFactory:
    """Callable async context manager compatible with AsyncSessionLocal."""

    def __init__(self, factory):
        self.factory = factory

    def __call__(self):
        return self.factory()


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'kafka_consumer.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _envelope(org_id, tx_id="TX-KC-1", event_version=1, **overrides):
    occurred = datetime.now(timezone.utc)
    payload = {
        "transaction_id": tx_id,
        "sender_account_id": "ACC-KC-S",
        "receiver_account_id": "ACC-KC-R",
        "amount": 125.0,
        "currency": "USD",
        "occurred_at": occurred.isoformat(),
        "source": "kafka-consumer-test",
        "device_id": "DEV-KC",
        "country": "US",
        "channel": "mobile",
    }
    payload.update(overrides.pop("payload", {}))
    return EventEnvelope(
        event_type=overrides.pop("event_type", "transaction.ingested"),
        event_version=event_version,
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="ACC-KC-S",
        occurred_at=occurred,
        payload=payload,
        **overrides,
    )


def _record(offset, envelope, *, header_overrides=None, raw=None):
    raw = raw if raw is not None else kt.envelope_to_kafka_bytes(envelope)
    headers = list(kt._headers(envelope))
    if header_overrides:
        headers = [
            (key, header_overrides.get(key, value))
            for key, value in headers
            if key not in header_overrides or header_overrides[key] is not None
        ]
    return FakeRecord(offset, raw, headers)


def _disable_optional(monkeypatch):
    for key, value in {
        "KAFKA_ENABLED": True,
        "KAFKA_CONSUMER_ENABLED": True,
        "KAFKA_CONSUMER_TOPIC": "aegis.events.unit",
        "KAFKA_CONSUMER_GROUP_ID": "aegis-unit-group",
        "KAFKA_CONSUMER_MAX_ATTEMPTS": 2,
        "KAFKA_CONSUMER_RETRY_BACKOFF_SECONDS": 0.0,
        "KAFKA_CONSUMER_ORG_ID": "",
        "REDIS_FEATURES_ENABLED": False,
        "NEO4J_PROJECTION_ENABLED": False,
        "CLICKHOUSE_ENABLED": False,
        "MULE_MONITORING_ENABLED": False,
        "CONTINUOUS_ML_ENABLED": False,
    }.items():
        monkeypatch.setattr(settings, key, value)


async def _new_org(factory, name="KafkaConsumerBank"):
    async with factory() as db:
        org = Organization(name=name, slug=f"kcb-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def test_consumer_processes_business_event_idempotently_and_commits(tmp_path: Path, monkeypatch):
    _disable_optional(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org = await _new_org(factory)
            env = _envelope(org)
            duplicate = _record(1, env)
            records = [_record(0, env), duplicate]
            fake_consumer = FakeConsumer(records, topic=settings.KAFKA_CONSUMER_TOPIC)
            session_factory = FakeSessionFactory(factory)
            consumer = kc.KafkaBusinessConsumer(
                session_factory,
                consumer_factory=lambda **kwargs: fake_consumer,
                producer=FakeDLQProducer(),
            )
            summary = await consumer.consume_once(max_messages=10, timeout_ms=10)
            assert summary["batch_messages"] == 2
            assert summary["processed"] == 2
            assert summary["dead_lettered"] == 0
            assert summary["failed"] == 0
            assert fake_consumer.started is True
            assert fake_consumer.subscribed == [settings.KAFKA_CONSUMER_TOPIC]
            assert fake_consumer.committed[fake_consumer.tp] == 2
            assert summary["lag_messages"] == 0

            async with factory() as db:
                tx_count = int(
                    (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
                )
                accounts = (await db.execute(select(Account))).scalars().all()
                assert tx_count == 1
                assert len(accounts) == 2
                assert {a.account_id: a.total_transactions for a in accounts} == {
                    "ACC-KC-S": 1,
                    "ACC-KC-R": 1,
                }
                row = (await db.execute(select(Transaction))).scalar_one()
                assert str(row.amount) == "125.0000"
                assert row.currency == "USD"

            status = kc.kafka_consumer_status()
            assert status["enabled"] is True
            assert status["topic"] == settings.KAFKA_CONSUMER_TOPIC
            assert status["group_id"] == settings.KAFKA_CONSUMER_GROUP_ID
            assert status["processed_total"] >= 2
            await consumer.stop()
            assert fake_consumer.stopped is True

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_consumer_dead_letters_invalid_messages_without_payload_leak(tmp_path: Path, monkeypatch):
    _disable_optional(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org = await _new_org(factory)
            valid = _envelope(org, tx_id="TX-KC-VALID")
            # 1) malformed JSON containing a secret marker -> envelope None.
            secret_marker = "SUPER_SECRET_CUSTOMER_NOTE_XYZ"
            malformed_raw = json.dumps(
                {"payload": {"customer_note": secret_marker}, "bad": True}
            ).encode()
            malformed = FakeRecord(0, malformed_raw, [("aegis-event-id", b"x")])
            # 2) valid envelope but header org mismatch.
            header_bad = _record(
                1,
                _envelope(org, tx_id="TX-KC-HDR"),
                header_overrides={"aegis-org-id": b"00000000-0000-0000-0000-000000000000"},
            )
            # 3) unknown event version (valid header matching envelope).
            unknown = _record(2, _envelope(org, tx_id="TX-KC-V2", event_version=2))
            # 4) valid envelope for a tenant that does not exist (no DB dead-letter FK).
            ghost_org = uuid.uuid4()
            ghost = _record(3, _envelope(ghost_org, tx_id="TX-KC-GHOST"))
            # 5) valid transaction event -> must still be processed in same batch.
            good = _record(4, valid)
            dlq = FakeDLQProducer()
            fake_consumer = FakeConsumer(
                [malformed, header_bad, unknown, ghost, good],
                topic=settings.KAFKA_CONSUMER_TOPIC,
            )
            consumer = kc.KafkaBusinessConsumer(
                FakeSessionFactory(factory),
                consumer_factory=lambda **kwargs: fake_consumer,
                producer=dlq,
            )
            summary = await consumer.consume_once(max_messages=20, timeout_ms=10)
            assert summary["processed"] == 1
            assert summary["dead_lettered"] == 4
            assert summary["failed"] == 0
            assert fake_consumer.committed[fake_consumer.tp] == 5
            assert len(dlq.sent) == 4
            assert all(item["topic"].endswith(".dlq") for item in dlq.sent)
            serialized = b"".join(item["value"] for item in dlq.sent)
            assert secret_marker.encode() not in serialized
            payloads = [json.loads(item["value"]) for item in dlq.sent]
            assert all("payload_sha256" in p and "error_type" in p for p in payloads)
            assert all("payload" not in p for p in payloads)

            async with factory() as db:
                tx_count = int(
                    (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
                )
                assert tx_count == 1
                dl_rows = (await db.execute(select(EventDeadLetter))).scalars().all()
                # Header mismatch and unknown version have org context; malformed/ghost do not.
                assert len(dl_rows) == 2
                assert all("SUPER_SECRET" not in (row.error or "") for row in dl_rows)

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_consumer_retries_transient_failure_then_dead_letters_keeps_offset_on_dlq_failure(
    tmp_path: Path, monkeypatch
):
    _disable_optional(monkeypatch)
    monkeypatch.setattr(settings, "KAFKA_CONSUMER_MAX_ATTEMPTS", 2)
    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org = await _new_org(factory)
            env = _envelope(org, tx_id="TX-KC-RETRY")
            record = _record(0, env)
            calls = {"n": 0}
            original = kc.process_kafka_envelope

            async def flaky(session_factory, envelope):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("transient")
                return await original(session_factory, envelope)

            monkeypatch.setattr(kc, "process_kafka_envelope", flaky)
            dlq = FakeDLQProducer()
            fake_consumer = FakeConsumer([record], topic=settings.KAFKA_CONSUMER_TOPIC)
            consumer = kc.KafkaBusinessConsumer(
                FakeSessionFactory(factory),
                consumer_factory=lambda **kwargs: fake_consumer,
                producer=dlq,
            )
            summary = await consumer.consume_once(max_messages=5, timeout_ms=10)
            assert summary["processed"] == 1
            assert summary["dead_lettered"] == 0
            assert calls["n"] == 2
            assert fake_consumer.committed[fake_consumer.tp] == 1

            # Permanent failure: retries exhausted -> DLQ + offset committed.
            env2 = _envelope(org, tx_id="TX-KC-DEAD")
            record2 = _record(1, env2)

            async def permanent(session_factory, envelope):
                raise RuntimeError("permanent")

            monkeypatch.setattr(kc, "process_kafka_envelope", permanent)
            fake_consumer2 = FakeConsumer([record2], topic=settings.KAFKA_CONSUMER_TOPIC)
            dlq2 = FakeDLQProducer()
            consumer2 = kc.KafkaBusinessConsumer(
                FakeSessionFactory(factory),
                consumer_factory=lambda **kwargs: fake_consumer2,
                producer=dlq2,
            )
            summary2 = await consumer2.consume_once(max_messages=5, timeout_ms=10)
            assert summary2["dead_lettered"] == 1
            assert len(dlq2.sent) == 1
            assert fake_consumer2.committed[fake_consumer2.tp] == 2

            # DLQ publish failure: no offset commit, consumer reports failed/stopped_early.
            fake_consumer3 = FakeConsumer([record2], topic=settings.KAFKA_CONSUMER_TOPIC)
            dlq_fail = FakeDLQProducer(fail=RuntimeError("dlq broker down"))
            consumer3 = kc.KafkaBusinessConsumer(
                FakeSessionFactory(factory),
                consumer_factory=lambda **kwargs: fake_consumer3,
                producer=dlq_fail,
            )
            summary3 = await consumer3.consume_once(max_messages=5, timeout_ms=10)
            assert summary3["failed"] == 1
            assert summary3["stopped_early"] is True
            assert fake_consumer3.tp not in fake_consumer3.committed

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_consumer_rebalance_listener_lag_and_graceful_stop(tmp_path: Path, monkeypatch):
    _disable_optional(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org = await _new_org(factory)
            records = [
                _record(index, _envelope(org, tx_id=f"TX-KC-{index}"))
                for index in range(3)
            ]
            fake_consumer = FakeConsumer(records, topic=settings.KAFKA_CONSUMER_TOPIC)
            consumer = kc.KafkaBusinessConsumer(
                FakeSessionFactory(factory),
                consumer_factory=lambda **kwargs: fake_consumer,
                producer=FakeDLQProducer(),
            )
            await consumer.start()
            assert fake_consumer.listener is not None
            await fake_consumer.listener.on_partitions_assigned([fake_consumer.tp])
            await fake_consumer.listener.on_partitions_revoked([fake_consumer.tp])
            assert consumer.rebalance_events == 2
            fake_consumer.committed[fake_consumer.tp] = 1
            lag = await consumer._lag_snapshot()
            assert lag["lag_messages"] == 2

            # Graceful stop before processing any record leaves offsets untouched.
            stop = asyncio.Event()
            stop.set()
            summary = await consumer.consume_once(
                max_messages=10, timeout_ms=10, stop_event=stop
            )
            assert summary["stopped_early"] is True
            assert summary["processed"] == 0
            assert fake_consumer.committed[fake_consumer.tp] == 1

            # stop_event set during run() exits cleanly and stops consumer.
            stop2 = asyncio.Event()
            stop2.set()
            await consumer.run(stop_event=stop2)
            assert fake_consumer.stopped is True

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())
