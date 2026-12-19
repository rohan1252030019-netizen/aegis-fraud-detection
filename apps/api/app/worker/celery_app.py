"""AEGIS Celery application configured with PostgreSQL-authoritative durability.

Redis serves strictly as the task transport broker. Authoritative job state,
leases, retries, cancellation flags, and dead-letter markers reside in PostgreSQL.
"""
from __future__ import annotations

from celery import Celery
from redis import Redis

from app.core.config import settings


def create_celery_app() -> Celery:
    app = Celery(
        "aegis_worker",
        broker=settings.effective_celery_broker_url,
        backend=settings.effective_celery_result_backend,
        include=[
            "app.worker.tasks",
            "app.worker.outbox_consumer",
            "app.worker.simulator",
            "app.worker.kafka_consumer",
        ],
    )
    beat_schedule: dict[str, dict[str, object]] = {
        "aegis-sweep-outbox-and-leases": {
            "task": "aegis.sweep_outbox_and_leases",
            "schedule": 15.0,
        }
    }
    if settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_WORKER_ENABLED:
        beat_schedule["aegis-consume-event-outbox"] = {
            "task": "aegis.consume_event_outbox",
            "schedule": max(1.0, float(settings.EVENT_OUTBOX_POLL_INTERVAL_SECONDS)),
        }
    if settings.SIMULATOR_ENABLED and settings.UNIFIED_INGESTION_ENABLED:
        beat_schedule["aegis-tick-simulators"] = {
            "task": "aegis.tick_simulators",
            "schedule": max(1.0, float(settings.SIMULATOR_TICK_INTERVAL_SECONDS)),
        }
    if settings.KAFKA_ENABLED and settings.KAFKA_CONSUMER_ENABLED:
        beat_schedule["aegis-consume-kafka-events"] = {
            "task": "aegis.consume_kafka_events",
            "schedule": max(1.0, float(settings.EVENT_OUTBOX_POLL_INTERVAL_SECONDS)),
        }
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_track_started=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=settings.INVESTIGATION_SOFT_TIMEOUT_SECONDS,
        task_time_limit=settings.INVESTIGATION_HARD_TIMEOUT_SECONDS,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": max(300, settings.INVESTIGATION_LEASE_SECONDS * 3)},
        beat_schedule=beat_schedule,
    )
    return app


celery_app = create_celery_app()


def check_redis_broker() -> dict:
    """Probe the Redis broker cleanly without raising."""
    url = settings.effective_celery_broker_url
    try:
        client = Redis.from_url(url, socket_connect_timeout=0.35, socket_timeout=0.35)
        try:
            return {"status": "CONNECTED" if client.ping() else "UNAVAILABLE"}
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNAVAILABLE",
            "error": type(exc).__name__,
        }
