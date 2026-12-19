"""Celery task entry point for the optional Kafka application consumer group."""
from __future__ import annotations

import asyncio
import sys
from typing import Any

from app.db.database import AsyncSessionLocal, engine
from app.services.kafka_consumer import KafkaBusinessConsumer, kafka_consumer_status
from app.worker.celery_app import celery_app
from app.services.kafka_transport import close_producer


async def consume_kafka_once(*, max_messages: int | None = None) -> dict[str, Any]:
    consumer = KafkaBusinessConsumer(AsyncSessionLocal)
    try:
        return await consumer.consume_once(max_messages=max_messages)
    finally:
        await consumer.stop()


async def _run_drain(max_messages: int | None = None) -> dict[str, Any]:
    try:
        return await consume_kafka_once(max_messages=max_messages)
    finally:
        try:
            await close_producer()
        finally:
            await engine.dispose()


@celery_app.task(name="aegis.consume_kafka_events", bind=True, acks_late=True)
def consume_kafka_events_task(self, max_messages: int | None = None) -> dict[str, Any]:
    if not (settings_enabled()):
        return {"skipped": True, "reason": "KAFKA_CONSUMER_ENABLED is off", **kafka_consumer_status()}
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(_run_drain(max_messages))


def settings_enabled() -> bool:
    from app.core.config import settings

    return bool(settings.KAFKA_CONSUMER_ENABLED and settings.KAFKA_ENABLED)
