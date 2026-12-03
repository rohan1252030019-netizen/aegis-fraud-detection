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
        include=["app.worker.tasks"],
    )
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
        beat_schedule={
            "aegis-sweep-outbox-and-leases": {
                "task": "aegis.sweep_outbox_and_leases",
                "schedule": 15.0,
            }
        },
    )
    return app


celery_app = create_celery_app()


def check_redis_broker() -> dict:
    """Probe the Redis broker cleanly without raising."""
    url = settings.effective_celery_broker_url
    try:
        client = Redis.from_url(url, socket_connect_timeout=0.35, socket_timeout=0.35)
        pong = bool(client.ping())
        client.close()
        return {"status": "CONNECTED" if pong else "UNAVAILABLE", "url": url}
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNAVAILABLE",
            "url": url,
            "error": f"{type(exc).__name__}: {exc}",
        }
