"""Phase 7: optional Kafka sink contracts (SQLite/unit, fake producer).

Verifies the versioned envelope bytes/headers, producer failure propagation,
status truthfulness, and that the transactional outbox remains authoritative
when Kafka publish fails. No live broker is contacted.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, consume_outbox, enqueue_event  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import kafka_transport as kt  # noqa: E402


class FakeProducer:
    def __init__(self, *, fail: Exception | None = None):
        self.sent: list[dict] = []
        self.fail = fail
        self.partitions = {0, 1, 2}

    async def send_and_wait(self, topic, *, value, key, headers):
        if self.fail is not None:
            raise self.fail
        self.sent.append(
            {"topic": topic, "value": value, "key": key, "headers": headers}
        )
        return SimpleNamespace(partition=1, offset=42)

    def partitions_for(self, topic):
        return self.partitions

    async def stop(self):
        return None


def _envelope(org_id: uuid.UUID | None = None) -> EventEnvelope:
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id or uuid.uuid4()),
        aggregate_type="account",
        aggregate_id="ACC-1",
        producer="ingestion",
        payload={
            "transaction_id": "TX-KAFKA-1",
            "sender_account_id": "ACC-1",
            "receiver_account_id": "ACC-2",
            "amount": 42.5,
            "currency": "USD",
            "occurred_at": "2026-01-01T00:00:00+00:00",
            "source": "ingestion",
        },
    )


def test_envelope_bytes_are_deterministic_versioned_json():
    env = _envelope()
    raw_one = kt.envelope_to_kafka_bytes(env)
    raw_two = kt.envelope_to_kafka_bytes(env)
    assert raw_one == raw_two
    decoded = json.loads(raw_one.decode("utf-8"))
    assert decoded["event_id"] == str(env.event_id)
    assert decoded["event_type"] == "transaction.ingested"
    assert decoded["event_version"] == 1
    assert decoded["org_id"] == env.org_id
    assert decoded["payload"]["transaction_id"] == "TX-KAFKA-1"
    headers = dict(kt._headers(env))
    assert headers["aegis-event-id"] == str(env.event_id).encode()
    assert headers["aegis-org-id"] == env.org_id.encode()
    assert headers["aegis-event-type"] == b"transaction.ingested"
    assert headers["aegis-event-version"] == b"1"


def test_publish_envelope_uses_fake_producer_and_returns_metadata():
    env = _envelope()
    fake = FakeProducer()

    result = asyncio.run(kt.publish_envelope(env, producer=fake))

    assert result["topic"] == settings.KAFKA_TOPIC_EVENTS
    assert result["partition"] == 1 and result["offset"] == 42
    assert result["event_id"] == str(env.event_id)
    assert len(fake.sent) == 1
    sent = fake.sent[0]
    assert sent["topic"] == settings.KAFKA_TOPIC_EVENTS
    assert sent["key"] == env.org_id.encode("utf-8")
    assert json.loads(sent["value"])["event_id"] == str(env.event_id)
    # Payload parity: no extra system metadata beyond the versioned envelope.
    assert "headers" in sent and len(sent["headers"]) == 4


def test_publish_failure_raises_sanitized_kafka_unavailable():
    fake = FakeProducer(fail=RuntimeError("broker secret token=abc"))
    with pytest.raises(kt.KafkaUnavailable) as excinfo:
        asyncio.run(kt.publish_envelope(_envelope(), producer=fake))
    text = str(excinfo.value)
    assert "RuntimeError" in text
    assert "secret token" not in text


def test_kafka_status_reports_disabled_unavailable_configured_connected(monkeypatch):
    fake = FakeProducer()
    monkeypatch.setattr(kt, "aiokafka_available", lambda: False)
    monkeypatch.setattr(kt, "_get_producer", _async_return(fake))

    monkeypatch.setattr(settings, "KAFKA_ENABLED", False)
    assert asyncio.run(kt.kafka_status())["status"] == "DISABLED"

    monkeypatch.setattr(settings, "KAFKA_ENABLED", True)
    status = asyncio.run(kt.kafka_status())
    assert status["status"] == "UNAVAILABLE"
    assert status["reason"] == "aiokafka_not_installed"
    assert status["enabled"] is True

    monkeypatch.setattr(kt, "aiokafka_available", lambda: True)
    assert asyncio.run(kt.kafka_status())["status"] == "CONFIGURED"

    probed = asyncio.run(kt.kafka_status(probe=True))
    assert probed["status"] == "CONNECTED"
    assert probed["topic_partitions_known"] == 3


def _async_return(value):
    async def inner():
        return value

    return inner


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'kafka_outbox.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory) -> uuid.UUID:
    async with factory() as db:
        org = Organization(name="KayBank", slug=f"kay-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def test_outbox_calls_kafka_sink_when_enabled(tmp_path: Path, monkeypatch):
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))

        async def run():
            envelope = _envelope(org)
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.commit()

        asyncio.run(run())

        monkeypatch.setattr(settings, "KAFKA_ENABLED", True)
        monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
        captured: list[str] = []

        async def _fake_publish(envelope, *, producer=None):
            captured.append(str(envelope.event_id))
            return {"topic": "x", "partition": 0, "offset": 1}

        monkeypatch.setattr(kt, "publish_envelope", _fake_publish)
        asyncio.run(
            consume_outbox(
                factory, limit=10, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )

        async def check():
            async with factory() as db:
                row = (
                    await db.execute(
                        EventOutbox.__table__.select().where(EventOutbox.org_id == org)
                    )
                ).first()
                assert row is not None and row.status == "PUBLISHED"

        asyncio.run(check())
        assert len(captured) == 1
        assert isinstance(captured[0], str)
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.parametrize("mode", ["retry_then_dead_letter"])
def test_kafka_failure_propagates_and_outbox_retries_not_published(
    tmp_path: Path, monkeypatch, mode: str
):
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        envelope = _envelope(org)

        async def seed():
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.commit()

        asyncio.run(seed())
        monkeypatch.setattr(settings, "KAFKA_ENABLED", True)
        monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
        monkeypatch.setattr(settings, "CONTINUOUS_ML_ENABLED", False)
        monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
        monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", False)
        monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", False)
        monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", False)

        async def _fail(envelope, *, producer=None):
            raise kt.KafkaUnavailable("broker down")

        monkeypatch.setattr(kt, "publish_envelope", _fail)
        result = asyncio.run(
            consume_outbox(
                factory, limit=10, org_id=str(org), max_attempts=2, retry_base_seconds=0.01
            )
        )
        assert result.published == 0
        assert result.failed == 1

        async def inspect_pending():
            async with factory() as db:
                row = await db.get(EventOutbox, envelope.event_uuid)
                assert row is not None
                assert row.status == "PENDING"
                assert row.published_at is None
                assert row.attempts == 1
                assert "broker down" in (row.last_error or "")

        asyncio.run(inspect_pending())
    finally:
        asyncio.run(engine.dispose())
