"""Live Kafka application consumer-group tests (real Redpanda + aiokafka).

Requires AEGIS_TEST_KAFKA_BOOTSTRAP. Verifies actual business processing from
Kafka records (not just publish/consume): authoritative Transaction/Account
persistence, duplicate event idempotency, DLQ for invalid envelope without
payload leakage, manual committed offsets across consumer restart, group
rebalance event, lag snapshot, and graceful shutdown. Uses an isolated SQLite
business DB and unique topic/group per run.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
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

LIVE_BOOTSTRAP = os.environ.get("AEGIS_TEST_KAFKA_BOOTSTRAP", "").strip()
pytestmark = pytest.mark.skipif(
    not LIVE_BOOTSTRAP,
    reason="AEGIS_TEST_KAFKA_BOOTSTRAP not set (isolated Kafka/Redpanda not running)",
)


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'kafka_consumer_live.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _envelope(org, tx_id, fx_version=1):
    occurred = datetime.now(timezone.utc)
    return EventEnvelope(
        event_type="transaction.ingested",
        event_version=fx_version,
        org_id=str(org),
        aggregate_type="account",
        aggregate_id="ACC-LIVE-KC-S",
        occurred_at=occurred,
        payload={
            "transaction_id": tx_id,
            "sender_account_id": "ACC-LIVE-KC-S",
            "receiver_account_id": "ACC-LIVE-KC-R",
            "amount": 99.5,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "kafka-consumer-live",
        },
    )


async def _new_org(factory):
    async with factory() as db:
        org = Organization(name="LiveKafkaConsumer", slug=f"lkc-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


async def _publish(producer, topic, envelope):
    return await producer.send_and_wait(
        topic,
        value=kt.envelope_to_kafka_bytes(envelope),
        key=str(envelope.org_id).encode("utf-8"),
        headers=kt._headers(envelope),
    )


async def _consume_dlq(topic: str):
    from aiokafka import AIOKafkaConsumer

    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=LIVE_BOOTSTRAP,
        group_id=f"kafka-consumer-dlq-{uuid.uuid4().hex[:8]}",
        auto_offset_reset="earliest",
        enable_auto_commit=False,
        request_timeout_ms=5000,
    )
    await consumer.start()
    try:
        for _ in range(10):
            batch = await consumer.getmany(timeout_ms=1000)
            for messages in batch.values():
                for message in messages:
                    return message
    finally:
        await consumer.stop()
    raise AssertionError("no DLQ message observed")


def test_live_kafka_consumer_group_business_processing_dlq_offsets_restart_and_lag(
    tmp_path: Path,
):
    from aiokafka import AIOKafkaProducer
    from aiokafka.admin import AIOKafkaAdminClient, NewTopic

    suffix = uuid.uuid4().hex[:8]
    topic = f"aegis.consumer.live.{suffix}"
    group_id = f"aegis-live-consumer-{suffix}"
    for key, value in {
        "KAFKA_ENABLED": True,
        "KAFKA_CONSUMER_ENABLED": True,
        "KAFKA_BOOTSTRAP_SERVERS": LIVE_BOOTSTRAP,
        "KAFKA_CONSUMER_TOPIC": topic,
        "KAFKA_CONSUMER_GROUP_ID": group_id,
        "KAFKA_CONSUMER_MAX_ATTEMPTS": 2,
        "KAFKA_CONSUMER_RETRY_BACKOFF_SECONDS": 0.05,
        "KAFKA_CONSUMER_POLL_TIMEOUT_MS": 500,
        "KAFKA_PUBLISH_TIMEOUT_SECONDS": 5.0,
        "KAFKA_CLIENT_ID": f"aegis-kc-{suffix}",
        "REDIS_FEATURES_ENABLED": False,
        "NEO4J_PROJECTION_ENABLED": False,
        "CLICKHOUSE_ENABLED": False,
        "MULE_MONITORING_ENABLED": False,
        "CONTINUOUS_ML_ENABLED": False,
    }.items():
        setattr(settings, key, value)

    engine, factory = _factory(tmp_path)

    async def run():
        admin = AIOKafkaAdminClient(bootstrap_servers=LIVE_BOOTSTRAP)
        await admin.start()
        await admin.create_topics(
            [
                NewTopic(topic, num_partitions=2, replication_factor=1),
                NewTopic(topic + ".dlq", num_partitions=1, replication_factor=1),
            ]
        )
        await admin.close()
        producer = AIOKafkaProducer(
            bootstrap_servers=LIVE_BOOTSTRAP,
            client_id=f"aegis-kc-producer-{suffix}",
            acks="all",
        )
        await producer.start()
        try:
            org = await _new_org(factory)
            env1 = _envelope(org, "TX-KC-LIVE-1")
            bad = _envelope(org, "TX-KC-LIVE-BAD", fx_version=2)
            # duplicate same event id/bytes (simulating at-least-once redelivery)
            await _publish(producer, topic, env1)
            await _publish(producer, topic, env1)
            await _publish(producer, topic, bad)

            consumer = kc.KafkaBusinessConsumer(factory)
            summary_total = {
                "processed": 0,
                "dead_lettered": 0,
                "batch_messages": 0,
            }
            for _ in range(12):
                summary = await consumer.consume_once(max_messages=50, timeout_ms=1000)
                for key in summary_total:
                    summary_total[key] += int(summary.get(key, 0))
                if summary_total["processed"] >= 2 and summary_total["dead_lettered"] >= 1:
                    break
            assert summary_total["processed"] == 2, (summary_total, summary)
            assert summary_total["dead_lettered"] == 1
            assert summary["failed"] == 0
            assert consumer.rebalance_events >= 1
            await consumer.stop()

            async with factory() as db:
                tx_count = int(
                    (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
                )
                accounts = (await db.execute(select(Account))).scalars().all()
                dl_rows = (await db.execute(select(EventDeadLetter))).scalars().all()
                assert tx_count == 1
                assert len(accounts) == 2
                assert {a.account_id: a.total_transactions for a in accounts} == {
                    "ACC-LIVE-KC-S": 1,
                    "ACC-LIVE-KC-R": 1,
                }
                assert len(dl_rows) == 1
                assert dl_rows[0].event_type == "transaction.ingested"

            dlq_message = await _consume_dlq(topic + ".dlq")
            dlq_payload = json.loads(dlq_message.value.decode("utf-8"))
            assert dlq_payload["error_type"] == "KafkaConsumerValidationError"
            assert len(dlq_payload["payload_sha256"]) == 64
            assert "payload" not in dlq_payload
            assert "TX-KC-LIVE-BAD" not in dlq_message.value.decode("utf-8")

            # Restart with same group: committed offsets mean no reprocessing.
            consumer2 = kc.KafkaBusinessConsumer(factory)
            idle = await consumer2.consume_once(max_messages=50, timeout_ms=1200)
            assert idle["batch_messages"] == 0, idle

            env2 = _envelope(org, "TX-KC-LIVE-2")
            env2.payload["sender_account_id"] = "ACC-LIVE-KC-S2"
            env2.payload["receiver_account_id"] = "ACC-LIVE-KC-R2"
            env2.aggregate_id = "ACC-LIVE-KC-S2"
            await _publish(producer, topic, env2)
            summary2 = {
                "processed": 0,
                "dead_lettered": 0,
                "batch_messages": 0,
            }
            for _ in range(8):
                result = await consumer2.consume_once(max_messages=50, timeout_ms=1000)
                for key in summary2:
                    summary2[key] += int(result.get(key, 0))
                if summary2["processed"] >= 1:
                    break
            assert summary2["processed"] == 1
            assert result["lag_partitions"], result
            assert result["lag_messages"] >= 0
            status = kc.kafka_consumer_status()
            assert status["enabled"] is True
            assert status["group_id"] == group_id
            assert status["topic"] == topic
            assert status["processed_total"] >= 1
            await consumer2.stop()

            async with factory() as db:
                tx_count = int(
                    (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
                )
                account_count = int(
                    (await db.execute(select(func.count()).select_from(Account))).scalar_one()
                )
                assert tx_count == 2
                assert account_count == 4

            # Graceful stop during run loop exits and stops the consumer.
            consumer3 = kc.KafkaBusinessConsumer(factory)
            stop_event = asyncio.Event()
            stop_event.set()
            await consumer3.run(stop_event=stop_event)
            assert consumer3._consumer is None
        finally:
            await kt.close_producer()
            await producer.stop()
            await engine.dispose()

    asyncio.run(run())
