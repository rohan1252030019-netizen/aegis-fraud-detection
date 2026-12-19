"""Live ClickHouse integration tests (run with AEGIS_TEST_CLICKHOUSE_URL set).

Uses the real ClickHouse HTTP interface and real ReplacingMergeTree tables.
Covers schema creation, idempotent projection, backfill replay, SQL-vs-ClickHouse
aggregate parity, reconciliation, and fail-closed reads when disabled/unavailable.
Skipped cleanly when no isolated ClickHouse endpoint is configured.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, enqueue_event  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import clickhouse_analytics as ch  # noqa: E402
from app.services.reconciliation import reconcile_tenant  # noqa: E402

LIVE_URL = os.environ.get("AEGIS_TEST_CLICKHOUSE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not LIVE_URL,
    reason="AEGIS_TEST_CLICKHOUSE_URL not set (isolated ClickHouse harness not running)",
)


def _enable_live():
    settings.CLICKHOUSE_ENABLED = True
    settings.CLICKHOUSE_READS_ENABLED = True
    settings.CLICKHOUSE_URL = LIVE_URL
    settings.CLICKHOUSE_DATABASE = os.environ.get(
        "AEGIS_TEST_CLICKHOUSE_DATABASE", "aegis_analytics"
    )
    settings.CLICKHOUSE_USER = os.environ.get("AEGIS_TEST_CLICKHOUSE_USER", "aegis")
    settings.CLICKHOUSE_PASSWORD = os.environ.get(
        "AEGIS_TEST_CLICKHOUSE_PASSWORD", "clickhouse_pw"
    )
    settings.CLICKHOUSE_TIMEOUT_SECONDS = 10.0
    ch._schema_ready.clear()


def _envelope(org_id, event_type, *, tx_id=None, occurred_at=None, amount=100.0):
    occurred = occurred_at or datetime.now(timezone.utc)
    payloads = {
        "transaction.ingested": {
            "transaction_id": tx_id or f"TX-{uuid.uuid4().hex[:8]}",
            "sender_account_id": "CH-S",
            "receiver_account_id": "CH-R",
            "amount": amount,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "clickhouse-live-test",
        },
        "scoring.event.persisted": {
            "scored_event_id": f"SC-{uuid.uuid4().hex[:8]}",
            "transaction_id": tx_id or "TX-SCORE",
            "account_id": "CH-S",
            "dataset": "paysim",
            "mode": "stream",
            "score": 0.92,
            "risk_band": "CRITICAL",
            "model_name": "lightgbm",
        },
        "alert.raised": {
            "alert_id": f"AL-{uuid.uuid4().hex[:8]}",
            "account_id": "CH-S",
            "severity": "HIGH",
            "risk_score": 88,
            "source": "clickhouse-live-test",
        },
        "case.opened": {
            "case_id": f"CASE-{uuid.uuid4().hex[:8]}",
            "case_number": "C-CH-1",
            "account_ids": ["CH-S"],
            "opened_by": "system",
            "priority": "HIGH",
        },
    }
    return EventEnvelope(
        event_type=event_type,
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="CH-S",
        occurred_at=occurred,
        payload=payloads[event_type],
    )


def test_live_clickhouse_schema_projection_backfill_parity_and_reconciliation(
    tmp_path: Path, monkeypatch
):
    _enable_live()
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'clickhouse_live.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    factory = async_sessionmaker(engine, expire_on_commit=False)
    org_id = uuid.uuid4()

    async def run():
        try:
            schema = await ch.ensure_schema()
            assert schema["tables"] == [ch.EVENTS_TABLE, ch.SCORES_TABLE]
            status = await ch.clickhouse_status()
            assert status["status"] == "OPERATIONAL", status
            assert status["available"] is True
            assert status["tables"] == sorted([ch.EVENTS_TABLE, ch.SCORES_TABLE])

            now = datetime.now(timezone.utc)
            # Direct projection: 3 event rows + 1 derived score row.
            envs = [
                _envelope(org_id, "transaction.ingested", tx_id="CH-TX-1", occurred_at=now - timedelta(minutes=5)),
                _envelope(org_id, "alert.raised", occurred_at=now - timedelta(minutes=4)),
                _envelope(org_id, "scoring.event.persisted", tx_id="CH-TX-1", occurred_at=now - timedelta(minutes=3)),
            ]
            first = await ch.project_envelopes(envs)
            assert first == {
                "projected": 3,
                "events_inserted": 3,
                "scores_inserted": 1,
                "skipped": 0,
            }, first
            replay = await ch.project_envelopes(envs)
            assert replay == {
                "projected": 0,
                "events_inserted": 0,
                "scores_inserted": 0,
                "skipped": 3,
            }, replay

            ids = await ch.list_event_ids_for_org(org_id, limit=100)
            assert ids["truncated"] is False
            assert set(ids["event_ids"]) == {str(env.event_id) for env in envs}

            # Backfill SQL outbox rows (4 rows incl. case.opened) into fresh org.
            backfill_org = uuid.uuid4()
            async with factory() as db:
                org = Organization(
                    id=backfill_org,
                    name="CH Backfill",
                    slug=f"ch-{backfill_org.hex[:8]}",
                )
                db.add(org)
                await db.flush()
                backfill_envs = [
                    _envelope(backfill_org, "transaction.ingested", tx_id=f"CH-BF-{i}", occurred_at=now - timedelta(minutes=i))
                    for i in range(3)
                ] + [
                    _envelope(backfill_org, "alert.raised", occurred_at=now - timedelta(minutes=1)),
                ]
                for env in backfill_envs:
                    await enqueue_event(db, env)
                await db.commit()

            bf_first = await ch.backfill_outbox_events(
                factory, org_id=backfill_org, batch_size=2
            )
            assert bf_first["events_scanned"] == 4
            assert bf_first["events_inserted"] == 4
            assert bf_first["scores_inserted"] == 0
            assert bf_first["pages"] == 2
            bf_again = await ch.backfill_outbox_events(
                factory, org_id=backfill_org, batch_size=2
            )
            assert bf_again["events_inserted"] == 0
            assert bf_again["skipped_existing"] == 4

            # Aggregate parity with SQL outbox counts.
            daily = await ch.daily_event_counts(backfill_org, days=30)
            assert sum(int(row["event_count"]) for row in daily) == 4
            by_type = {row["event_type"]: int(row["event_count"]) for row in daily}
            assert by_type.get("transaction.ingested") == 3
            assert by_type.get("alert.raised") == 1
            bands = await ch.score_band_summary(org_id, days=30)
            assert any(row["risk_band"] == "CRITICAL" and row["score_count"] == 1 for row in bands)
            risk_dist = await ch.account_risk_distribution(org_id, days=30)
            assert any(
                row["risk_band"] == "CRITICAL"
                and row["account_count"] == 1
                and row["score_count"] == 1
                for row in risk_dist
            ), risk_dist
            funnel = await ch.alert_funnel(backfill_org, days=30)
            assert any(row["event_type"] == "alert.raised" and row["event_count"] == 1 for row in funnel)
            throughput = await ch.transaction_throughput(backfill_org, days=30)
            volume = await ch.transaction_volume(backfill_org, days=30)
            assert sum(row["tx_count"] for row in throughput) == 3
            assert round(sum(row["total_amount"] for row in throughput), 4) == 300.0
            assert sum(row["tx_count"] for row in volume) == 3
            assert round(sum(row["total_amount"] for row in volume), 4) == 300.0
            alert_trend_rows = await ch.alert_trends(backfill_org, days=30)
            assert any(
                row["event_type"] == "alert.raised" and row["event_count"] == 1
                for row in alert_trend_rows
            )
            inv_rows = await ch.investigation_statistics(backfill_org, days=30)
            assert inv_rows == []
            health = await ch.projection_health(backfill_org)
            assert health["status"] == "OPERATIONAL"
            assert health["event_count"] == 4
            assert health["transaction_events"] == 3
            assert health["projection_lag_seconds"] is not None

            # SQL-vs-ClickHouse parity for transaction volume/alert trends.
            from sqlalchemy import func, select as sa_select

            from app.models.event import EventOutbox

            async with factory() as db:
                sql_tx_rows = (
                    await db.execute(
                        sa_select(EventOutbox.payload).where(
                            EventOutbox.org_id == backfill_org,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                    )
                ).scalars().all()
                sql_alert_count = int(
                    (
                        await db.execute(
                            sa_select(func.count())
                            .select_from(EventOutbox)
                            .where(
                                EventOutbox.org_id == backfill_org,
                                EventOutbox.event_type == "alert.raised",
                            )
                        )
                    ).scalar_one()
                    or 0
                )
            assert len(sql_tx_rows) == 3
            assert round(
                sum(float((payload or {}).get("amount") or 0.0) for payload in sql_tx_rows), 4
            ) == round(sum(row["total_amount"] for row in volume), 4)
            assert sql_alert_count == sum(
                row["event_count"]
                for row in alert_trend_rows
                if row["event_type"] == "alert.raised"
            )

            # Tenant reconciliation against real ClickHouse reports MATCH.
            report = await reconcile_tenant(
                factory,
                backfill_org,
                max_ids=100,
                check_clickhouse=True,
                check_neo4j=False,
                check_feature_store=False,
            )
            assert report["status"] == "OK", report
            assert report["stores"]["clickhouse"]["status"] == "OK"
            assert report["stores"]["clickhouse"]["missing_count"] == 0
            assert report["stores"]["clickhouse"]["orphan_count"] == 0

            # Read flag off fails closed.
            settings.CLICKHOUSE_READS_ENABLED = False
            try:
                with pytest.raises(ch.ClickHouseUnavailable):
                    await ch.daily_event_counts(backfill_org)
            finally:
                settings.CLICKHOUSE_READS_ENABLED = True
        finally:
            await engine.dispose()

    asyncio.run(run())
