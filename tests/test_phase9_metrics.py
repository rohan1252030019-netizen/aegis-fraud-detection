"""Phase 9: Prometheus metrics for ingest rate, lag, freshness and error rate.

Uses an isolated SQLite API app plus fake status coroutines for optional stores.
No live Redis/Neo4j/ClickHouse runtime is required or claimed.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.events import EventEnvelope, enqueue_event  # noqa: E402
from app.models.user import Organization  # noqa: E402


def _isolated_client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / f"metrics_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)
    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), eng, factory


def _metric(text: str, name: str) -> float:
    for line in text.splitlines():
        if line.startswith(name + " ") or line.startswith(name + "{"):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(f"metric {name} not present in /metrics output")


def _env(org_id, tx_id: str, occurred: datetime) -> EventEnvelope:
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="ACC-METRICS",
        occurred_at=occurred,
        payload={
            "transaction_id": tx_id,
            "sender_account_id": "ACC-METRICS",
            "receiver_account_id": "ACC-METRICS-2",
            "amount": 5.0,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "metrics-test",
        },
    )


def test_metrics_expose_event_plane_and_store_lag_freshness_error_rate(
    tmp_path: Path, monkeypatch
):
    client, eng, factory = _isolated_client(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    try:
        async def seed():
            async with factory() as db:
                org = Organization(name="MetricBank", slug=f"mb-{uuid.uuid4().hex[:8]}")
                db.add(org)
                await db.commit()
                old = await enqueue_event(db, _env(org.id, "TX-OLD", now - timedelta(seconds=200)))
                old.occurred_at = now - timedelta(seconds=200)
                old.created_at = now
                fail = await enqueue_event(db, _env(org.id, "TX-FAIL", now))
                fail.occurred_at = now
                fail.created_at = now
                fail.attempts = 2
                fail.last_error = "broker down"
                dead = await enqueue_event(db, _env(org.id, "TX-DEAD", now))
                dead.status = "DEAD_LETTER"
                dead.occurred_at = now
                dead.created_at = now
                dead.attempts = 3
                dead.last_error = "bad payload"
                await db.commit()

        asyncio.run(seed())

        async def fake_feature_store():
            return {
                "status": "DEGRADED",
                "fresh": 4,
                "stale": 1,
                "max_freshness_age_seconds": 12.5,
                "max_event_lag_seconds": 3.5,
            }

        async def fake_graph_status():
            return {
                "status": "OPERATIONAL",
                "nodes": {"transactions": 7},
                "projection_lag_seconds": 2.5,
            }

        async def fake_clickhouse_status():
            return {"status": "OPERATIONAL"}

        monkeypatch.setattr(main_mod, "feature_store_status", fake_feature_store)
        monkeypatch.setattr(main_mod, "graph_status", fake_graph_status)
        monkeypatch.setattr(main_mod, "clickhouse_status", fake_clickhouse_status)

        with client:
            response = client.get("/metrics")
            assert response.status_code == 200
            text = response.text

        # SQL outbox metrics are computed from real rows.
        assert _metric(text, "aegis_event_ingest_rate_per_minute") >= 2.0
        assert _metric(text, "aegis_event_outbox_pending") == 2.0
        assert _metric(text, "aegis_event_outbox_failed") == 1.0
        assert _metric(text, "aegis_event_outbox_dead_letter") == 1.0
        lag = _metric(text, "aegis_event_consumer_lag_seconds")
        assert 190.0 <= lag <= 260.0
        assert abs(_metric(text, "aegis_event_error_rate") - (2.0 / 3.0)) < 1e-6

        # Optional store metrics reflect reported status/freshness/lag.
        assert _metric(text, "aegis_feature_store_available") == 1.0
        assert _metric(text, "aegis_feature_store_fresh_entities") == 4.0
        assert _metric(text, "aegis_feature_store_stale_entities") == 1.0
        assert _metric(text, "aegis_feature_store_max_freshness_age_seconds") == 12.5
        assert _metric(text, "aegis_feature_store_max_event_lag_seconds") == 3.5
        assert _metric(text, "aegis_neo4j_available") == 1.0
        assert _metric(text, "aegis_neo4j_projection_lag_seconds") == 2.5
        assert _metric(text, "aegis_neo4j_projected_transactions") == 7.0
        assert _metric(text, "aegis_clickhouse_available") == 1.0
        # No payload or raw error strings leak into metrics labels/lines.
        assert "bad payload" not in text
        assert "broker down" not in text
    finally:
        asyncio.run(eng.dispose())


def test_metrics_optional_stores_disabled_report_zero_available(
    tmp_path: Path, monkeypatch
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", False)
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", False)
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
    client, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with client:
            response = client.get("/metrics")
            assert response.status_code == 200
            text = response.text
        assert _metric(text, "aegis_feature_store_available") == 0.0
        assert _metric(text, "aegis_neo4j_available") == 0.0
        assert _metric(text, "aegis_clickhouse_available") == 0.0
        assert _metric(text, "aegis_event_outbox_pending") == 0.0
        assert _metric(text, "aegis_event_error_rate") == 0.0
    finally:
        asyncio.run(eng.dispose())
