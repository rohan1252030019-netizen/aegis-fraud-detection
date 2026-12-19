"""Phase 5: ClickHouse analytics projection contracts (unit, no server).

The fake backend implements only the SQL shapes this service emits, so these
tests verify tenant scope, event-id dedupe, score derivation, replay idempotency,
aggregate parity with the SQL outbox and explicit 503 fail-closed behaviour.
They do NOT verify live ClickHouse syntax or deployment; that requires a running
runtime and is reported separately.
"""
from __future__ import annotations

import asyncio
import re
import sys
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select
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
from app.services import clickhouse_analytics as ch  # noqa: E402


class FakeClickHouse:
    """Small semantic simulator for the ClickHouse statements we emit."""

    def __init__(self):
        self.base_url = "fake://clickhouse"
        self.schema_commands: list[str] = []
        self.events: list[dict] = []
        self.scores: list[dict] = []
        self.fail_with: Exception | None = None
        self.tables: set[str] = set()

    async def command(self, sql: str) -> str:
        if self.fail_with is not None:
            raise self.fail_with
        self.schema_commands.append(sql.strip())
        if "CREATE TABLE" in sql:
            match = re.search(r"EXISTS\s+\w+\.(\w+)", sql)
            if match:
                self.tables.add(match.group(1))
        return ""

    def _extract_org(self, sql: str) -> str | None:
        match = re.search(r"org_id = '((?:[^']|'')*)'", sql)
        if not match:
            return None
        return match.group(1).replace("''", "'")

    async def query(self, sql: str) -> list[dict]:
        if self.fail_with is not None:
            raise self.fail_with
        if "SELECT 1 AS ok" in sql:
            return [{"ok": 1}]
        if "system.tables" in sql:
            wanted = re.findall(r"'(aegis_[a-z_]+)'", sql)
            return [{"name": name} for name in wanted if name in self.tables]
        org = self._extract_org(sql)
        if "SELECT DISTINCT event_id AS id FROM aegis_events" in sql:
            ids = set(re.findall(r"'([^']+)'", sql.split(" IN (", 1)[1]))
            return [
                {"id": eid}
                for eid in sorted({row["event_id"] for row in self.events})
                if eid in ids and any(
                    row["event_id"] == eid and row["org_id"] == org for row in self.events
                )
            ]
        if "SELECT DISTINCT score_id AS id FROM aegis_scores" in sql:
            ids = set(re.findall(r"'([^']+)'", sql.split(" IN (", 1)[1]))
            return [
                {"id": sid}
                for sid in sorted({row["score_id"] for row in self.scores})
                if sid in ids and any(
                    row["score_id"] == sid and row["org_id"] == org for row in self.scores
                )
            ]
        if "AS day, event_type, count() AS event_count" in sql:
            counts: Counter[tuple[str, str]] = Counter()
            seen = set()
            for row in self.events:
                if row["org_id"] != org or row["event_id"] in seen:
                    continue
                seen.add(row["event_id"])
                counts[(str(row["occurred_at"])[:10], row["event_type"])] += 1
            return [
                {"day": day, "event_type": etype, "event_count": count}
                for (day, etype), count in sorted(counts.items())
            ]
        if "SELECT risk_band, count() AS score_count, avg(score) AS avg_score" in sql:
            grouped: dict[str, list[float]] = {}
            seen = set()
            for row in self.scores:
                if row["org_id"] != org or row["score_id"] in seen:
                    continue
                seen.add(row["score_id"])
                grouped.setdefault(row["risk_band"], []).append(float(row["score"]))
            return [
                {
                    "risk_band": band,
                    "score_count": len(values),
                    "avg_score": sum(values) / len(values),
                }
                for band, values in sorted(grouped.items())
            ]
        if "SELECT event_type, count() AS event_count" in sql and "event_type IN (" in sql:
            allowed = set(re.findall(r"'([a-z_.]+)'", sql.split("event_type IN (", 1)[1]))
            counts = Counter(
                row["event_type"]
                for row in self._unique_events()
                if row["org_id"] == org and row["event_type"] in allowed
            )
            return [
                {"event_type": etype, "event_count": count}
                for etype, count in sorted(counts.items())
            ]
        raise AssertionError(f"Unhandled fake ClickHouse query: {sql[:200]}")

    def _unique_events(self) -> list[dict]:
        seen = set()
        result = []
        for row in self.events:
            if row["event_id"] in seen:
                continue
            seen.add(row["event_id"])
            result.append(row)
        return result

    async def insert(self, table: str, rows: list[dict]) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        assert rows, "insert must not be called with no rows"
        if table == ch.EVENTS_TABLE:
            self.events.extend(dict(row) for row in rows)
        elif table == ch.SCORES_TABLE:
            self.scores.extend(dict(row) for row in rows)
        else:
            raise AssertionError(f"unexpected table {table}")


class FakeAuth:
    def __init__(self, org_id):
        self.org_id = org_id
        self.role = "ANALYST"


@pytest.fixture
def fake_clickhouse(monkeypatch):
    fake = FakeClickHouse()
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", True)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", True)
    monkeypatch.setattr(ch, "_get_backend", lambda: fake)
    ch._schema_ready.clear()
    yield fake
    ch._schema_ready.clear()


def _envelope(org_id, event_type, *, event_id=None, occurred_at=None, **payload):
    defaults = {
        "transaction.ingested": {
            "transaction_id": "TX-1",
            "sender_account_id": "A",
            "receiver_account_id": "B",
            "amount": "10.00",
            "currency": "USD",
            "occurred_at": (occurred_at or datetime.now(timezone.utc)).isoformat(),
            "source": "test",
        },
        "scoring.event.persisted": {
            "scored_event_id": "SC-1",
            "dataset": "paysim",
            "mode": "realtime",
            "score": 0.91,
            "risk_band": "HIGH",
            "model_name": "aegis",
        },
        "alert.raised": {
            "alert_id": "AL-1",
            "account_id": "A",
            "severity": "HIGH",
            "risk_score": 88,
            "source": "test",
        },
        "case.opened": {
            "case_id": "CASE-1",
            "case_number": "C-1",
            "account_ids": ["A"],
            "opened_by": "system",
            "priority": "HIGH",
        },
    }
    body = defaults.get(event_type, {}).copy()
    body.update(payload)
    return EventEnvelope(
        event_id=event_id or str(uuid.uuid4()),
        event_type=event_type,
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="A",
        occurred_at=occurred_at or datetime.now(timezone.utc),
        payload=body,
    )


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'clickhouse.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_disabled_and_read_flag_are_fail_closed(monkeypatch):
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", False)
    ch._schema_ready.clear()
    assert ch.clickhouse_enabled() is False
    assert ch.clickhouse_reads_enabled() is False
    status = asyncio.run(ch.clickhouse_status())
    assert status["status"] == "DISABLED"
    assert status["available"] is False
    assert asyncio.run(ch.project_envelopes([_envelope(uuid.uuid4(), "alert.raised")])) == {
        "projected": False,
        "reason": "disabled",
    }
    with pytest.raises(ch.ClickHouseUnavailable):
        asyncio.run(ch.daily_event_counts(uuid.uuid4()))

    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", True)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", False)
    with pytest.raises(ch.ClickHouseUnavailable):
        asyncio.run(ch.daily_event_counts(uuid.uuid4()))


def test_analytics_endpoints_return_503_when_unavailable(monkeypatch):
    from app.api.v1 import analytics_clickhouse as routes

    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", False)
    auth = FakeAuth(uuid.uuid4())
    for func in (
        routes.get_daily_event_counts,
        routes.get_score_band_summary,
        routes.get_alert_funnel,
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(func(auth, days=7))
        assert exc_info.value.status_code == 503
        assert "ClickHouse" in exc_info.value.detail
    for func in (
        routes.get_transaction_throughput,
        routes.get_transaction_volume,
        routes.get_account_risk_distribution,
        routes.get_alert_trends,
        routes.get_investigation_statistics,
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(func(auth, days=7))
        assert exc_info.value.status_code == 503
        assert "ClickHouse" in exc_info.value.detail
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(routes.get_projection_health(auth))
    assert exc_info.value.status_code == 503
    assert "ClickHouse" in exc_info.value.detail


def test_project_envelopes_is_idempotent_and_derives_scores(fake_clickhouse, monkeypatch):
    org = uuid.uuid4()
    env_alert = _envelope(org, "alert.raised")
    env_score = _envelope(org, "scoring.event.persisted")
    env_tx = _envelope(org, "transaction.ingested")

    first = asyncio.run(ch.project_envelopes([env_alert, env_score, env_tx]))
    assert first == {
        "projected": 3,
        "events_inserted": 3,
        "scores_inserted": 1,
        "skipped": 0,
    }
    # Replaying the exact envelopes inserts nothing new.
    second = asyncio.run(ch.project_envelopes([env_alert, env_score, env_tx]))
    assert second == {
        "projected": 0,
        "events_inserted": 0,
        "scores_inserted": 0,
        "skipped": 3,
    }
    assert len(fake_clickhouse.events) == 3
    assert len(fake_clickhouse.scores) == 1
    # No transaction event from another tenant can leak into this tenant's read.
    other = uuid.uuid4()
    asyncio.run(ch.project_envelopes([_envelope(other, "case.opened")]))

    counts = asyncio.run(ch.daily_event_counts(org, days=2))
    assert {(r["event_type"], r["event_count"]) for r in counts} == {
        ("transaction.ingested", 1),
        ("scoring.event.persisted", 1),
        ("alert.raised", 1),
    }
    bands = asyncio.run(ch.score_band_summary(org, days=2))
    assert bands == [{"risk_band": "HIGH", "score_count": 1, "avg_score": 0.91}]
    funnel = asyncio.run(ch.alert_funnel(org, days=2))
    assert {r["event_type"]: r["event_count"] for r in funnel} == {"alert.raised": 1}
    other_funnel = asyncio.run(ch.alert_funnel(other, days=2))
    assert other_funnel == [{"event_type": "case.opened", "event_count": 1}]


def test_backfill_replay_parity_with_sql_outbox(tmp_path: Path, fake_clickhouse, monkeypatch):
    engine, factory = _factory(tmp_path)
    try:
        org_a, org_b = uuid.uuid4(), uuid.uuid4()
        now = datetime.now(timezone.utc)
        events_a = [
            _envelope(org_a, "alert.raised", occurred_at=now - timedelta(days=1)),
            _envelope(org_a, "alert.raised", occurred_at=now - timedelta(hours=2)),
            _envelope(org_a, "case.opened", occurred_at=now - timedelta(hours=1)),
            _envelope(
                org_a,
                "scoring.event.persisted",
                occurred_at=now - timedelta(minutes=30),
                score=0.2,
                risk_band="LOW",
            ),
        ]
        events_b = [
            _envelope(org_b, "alert.raised", occurred_at=now - timedelta(minutes=10)),
        ]

        async def seed():
            async with factory() as db:
                db.add(Organization(name="A", slug=f"a-{uuid.uuid4().hex[:6]}"))
                db.add(Organization(name="B", slug=f"b-{uuid.uuid4().hex[:6]}"))
                await db.commit()
                for env in events_a + events_b:
                    db.add(
                        EventOutbox(
                            event_id=env.event_uuid,
                            org_id=uuid.UUID(env.org_id),
                            event_type=env.event_type,
                            event_version=env.event_version,
                            aggregate_type=env.aggregate_type,
                            aggregate_id=env.aggregate_id,
                            correlation_id=env.correlation_id,
                            causation_id=env.causation_id,
                            producer=env.producer,
                            occurred_at=env.occurred_at,
                            payload=env.payload,
                            status="PENDING",
                            attempts=0,
                            available_at=env.occurred_at,
                        )
                    )
                await db.commit()

        asyncio.run(seed())
        first = asyncio.run(
            ch.backfill_outbox_events(
                factory, org_id=org_a, batch_size=2, backend=fake_clickhouse
            )
        )
        assert first["events_scanned"] == 4
        assert first["events_inserted"] == 4
        assert first["scores_inserted"] == 1
        assert first["skipped_existing"] == 0
        assert first["pages"] == 2
        # Tenant B was never included in the tenant-scoped backfill.
        assert all(row["org_id"] != str(org_b) for row in fake_clickhouse.events)

        replay = asyncio.run(
            ch.backfill_outbox_events(
                factory, org_id=org_a, batch_size=10, backend=fake_clickhouse
            )
        )
        assert replay["events_inserted"] == 0
        assert replay["skipped_existing"] == 4

        # Parity: SQL outbox aggregate vs ClickHouse aggregate for the same org.
        async def sql_counts():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox).where(EventOutbox.org_id == org_a)
                    )
                ).scalars().all()
            return rows

        rows = asyncio.run(sql_counts())
        expected = Counter((row.occurred_at.date().isoformat(), row.event_type) for row in rows)
        actual = Counter(
            (row["day"], row["event_type"])
            for row in asyncio.run(ch.daily_event_counts(org_a, days=30))
            for _ in range(row["event_count"])
        )
        assert actual == expected
    finally:
        asyncio.run(engine.dispose())


def test_outbox_consumer_projects_to_clickhouse(fake_clickhouse, monkeypatch):
    engine_holder: dict = {}

    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        engine_holder["engine"] = engine
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        org = uuid.uuid4()
        async with factory() as db:
            db.add(Organization(name="GraphBank", slug=f"g-{uuid.uuid4().hex[:6]}"))
            await db.commit()
            envelope = _envelope(org, "transaction.ingested")
            assert await enqueue_event(db, envelope) is not None
            await db.commit()
        result = await consume_outbox(factory, limit=10, max_attempts=1)
        assert result.published == 1
        assert result.failed == 0
        assert len(fake_clickhouse.events) == 1
        assert fake_clickhouse.events[0]["event_type"] == "transaction.ingested"

    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", True)
    monkeypatch.setattr(ch, "_get_backend", lambda: fake_clickhouse)
    asyncio.run(run())
