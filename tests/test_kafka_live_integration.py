"""Live Kafka/Redpanda integration tests (AEGIS_TEST_KAFKA_BOOTSTRAP set).

Requires the optional ``aiokafka`` package (installed only for live streaming
verification) and an isolated broker. Verifies real producer connection,
versioned bytes/headers, consumer round-trip, outbox sink publication and
failure/retry behavior when the broker endpoint is unreachable.
Skipped when no broker endpoint is configured.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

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

LIVE_BOOTSTRAP = os.environ.get("AEGIS_TEST_KAFKA_BOOTSTRAP", "").strip()
pytestmark = pytest.mark.skipif(
    not LIVE_BOOTSTRAP,
    reason="AEGIS_TEST_KAFKA_BOOTSTRAP not set (isolated Kafka/Redpanda not running)",
)


def _enable_live(topic: str = "aegis.events.v1"):
    settings.KAFKA_ENABLED = True
    settings.KAFKA_BOOTSTRAP_SERVERS = LIVE_BOOTSTRAP
    settings.KAFKA_TOPIC_EVENTS = topic
    settings.KAFKA_CLIENT_ID = f"aegis-live-test-{uuid.uuid4().hex[:6]}"
    settings.KAFKA_PUBLISH_TIMEOUT_SECONDS = 5.0
    settings.EVENT_OUTBOX_ENABLED = True
    settings.EVENT_OUTBOX_TRANSACTION_ENABLED = True
    settings.REDIS_FEATURES_ENABLED = False
    settings.NEO4J_PROJECTION_ENABLED = False
    settings.CLICKHOUSE_ENABLED = False
    settings.MULE_MONITORING_ENABLED = False
    settings.CONTINUOUS_ML_ENABLED = False


def _envelope(org_id=None, tx_id=None):
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id or uuid.uuid4()),
        aggregate_type="account",
        aggregate_id="KAFKA-S",
        producer="live-test",
        payload={
            "transaction_id": tx_id or f"TX-K-{uuid.uuid4().hex[:8]}",
            "sender_account_id": "KAFKA-S",
            "receiver_account_id": "KAFKA-R",
            "amount": 42.5,
            "currency": "USD",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "source": "live-test",
        },
    )


async def _consume_one(topic: str, event_id: str, timeout: float = 20.0):
    from aiokafka import AIOKafkaConsumer

    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=LIVE_BOOTSTRAP,
        group_id=f"aegis-live-test-{uuid.uuid4().hex[:8]}",
        auto_offset_reset="earliest",
        enable_auto_commit=False,
        request_timeout_ms=5000,
    )
    await consumer.start()
    try:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise AssertionError(f"event {event_id} not observed on {topic}")
            batch = await consumer.getmany(timeout_ms=min(1000, int(remaining * 1000)))
            for messages in batch.values():
                for message in messages:
                    headers = {
                        key: value.decode("utf-8")
                        for key, value in (message.headers or [])
                    }
                    if headers.get("aegis-event-id") == event_id:
                        return message, headers
    finally:
        await consumer.stop()


async def _seed_org_and_event(factory, envelope):
    async with factory() as db:
        org = Organization(id=uuid.UUID(str(envelope.org_id)), name="KafkaBank", slug=f"kb-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
        await enqueue_event(db, envelope)
        await db.commit()


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'kafka_live.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_live_kafka_status_publish_and_consume_roundtrip():
    _enable_live()

    async def run():
        await kt.close_producer()
        try:
            assert kt.aiokafka_available() is True
            status = await kt.kafka_status(probe=True)
            assert status["status"] == "CONNECTED", status
            assert status["dependency_installed"] is True
            assert status["enabled"] is True

            env = _envelope()
            result = await kt.publish_envelope(env)
            assert result["topic"] == "aegis.events.v1"
            assert result["event_id"] == str(env.event_id)
            assert result["partition"] is not None
            assert int(result["offset"]) >= 0

            message, headers = await _consume_one(
                "aegis.events.v1", str(env.event_id)
            )
            decoded = json.loads(message.value.decode("utf-8"))
            assert decoded["event_id"] == str(env.event_id)
            assert decoded["event_type"] == "transaction.ingested"
            assert decoded["event_version"] == 1
            assert decoded["org_id"] == env.org_id
            assert decoded["payload"]["transaction_id"] == env.payload["transaction_id"]
            assert headers["aegis-org-id"] == env.org_id
            assert headers["aegis-event-type"] == "transaction.ingested"
            assert headers["aegis-event-version"] == "1"
            assert message.key == env.org_id.encode("utf-8")
        finally:
            await kt.close_producer()

    asyncio.run(run())


def test_live_kafka_outbox_sink_failure_retry_and_recovery(tmp_path: Path):
    _enable_live()
    engine, factory = _factory(tmp_path)

    async def run():
        await kt.close_producer()
        try:
            env = _envelope()
            await _seed_org_and_event(factory, env)

            # Real unreachable broker endpoint: consume fails and leaves the
            # outbox row PENDING (not marked published).
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.bind(("127.0.0.1", 0))
                closed_port = sock.getsockname()[1]
            finally:
                sock.close()
            settings.KAFKA_BOOTSTRAP_SERVERS = f"127.0.0.1:{closed_port}"
            settings.KAFKA_PUBLISH_TIMEOUT_SECONDS = 1.0
            await kt.close_producer()
            failed = await consume_outbox(
                factory,
                limit=5,
                org_id=str(env.org_id),
                max_attempts=3,
                retry_base_seconds=0.01,
            )
            assert failed.published == 0
            assert failed.failed == 1
            assert failed.dead_lettered == 0
            async with factory() as db:
                row = await db.get(EventOutbox, env.event_uuid)
                assert row is not None
                assert row.status == "PENDING"
                assert row.published_at is None
                assert row.attempts == 1
                assert row.last_error and "Kafka" in row.last_error
                row.available_at = datetime.now(timezone.utc)
                await db.commit()

            # Restore the real broker and retry the same row -> published once.
            settings.KAFKA_BOOTSTRAP_SERVERS = LIVE_BOOTSTRAP
            settings.KAFKA_PUBLISH_TIMEOUT_SECONDS = 5.0
            await kt.close_producer()
            recovered = await consume_outbox(
                factory,
                limit=5,
                org_id=str(env.org_id),
                max_attempts=3,
                retry_base_seconds=0.01,
            )
            assert recovered.published == 1, recovered.as_dict()
            assert recovered.failed == 0
            async with factory() as db:
                row = await db.get(EventOutbox, env.event_uuid)
                assert row is not None
                assert row.status == "PUBLISHED"
                assert row.published_at is not None
                assert row.last_error is None

            # The published envelope is actually consumable from the topic.
            message, _headers = await _consume_one(
                "aegis.events.v1", str(env.event_id)
            )
            decoded = json.loads(message.value.decode("utf-8"))
            assert decoded["event_id"] == str(env.event_id)
            assert decoded["payload"]["transaction_id"] == env.payload["transaction_id"]
        finally:
            try:
                await kt.close_producer()
            finally:
                await engine.dispose()

    asyncio.run(run())
