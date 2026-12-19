"""Phase 9: tenant reconciliation between SQL and derived stores (unit/fakes).

No live ClickHouse/Neo4j/Redis servers are required or claimed. Fakes verify
explicit OK / MISMATCH / UNAVAILABLE / INCOMPLETE / DISABLED reporting,
tenant scope, sanitized reasons and CLI exit codes.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, enqueue_event  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import clickhouse_analytics as ch  # noqa: E402
from app.services import feature_store as fs  # noqa: E402
from app.services import neo4j_graph as graph  # noqa: E402
from app.services.reconciliation import reconcile_tenant  # noqa: E402


class FakeClickHouse:
    def __init__(self):
        self.base_url = "fake://reconcile"
        self.tables = {ch.EVENTS_TABLE, ch.SCORES_TABLE}
        self.events: list[dict] = []
        self.fail_with: Exception | None = None

    async def command(self, sql: str) -> str:
        if self.fail_with is not None:
            raise self.fail_with
        match = re.search(r"EXISTS\s+\w+\.(aegis_\w+)", sql)
        if match:
            self.tables.add(match.group(1))
        return ""

    async def query(self, sql: str) -> list[dict]:
        if self.fail_with is not None:
            raise self.fail_with
        if "SELECT 1 AS ok" in sql:
            return [{"ok": 1}]
        if "system.tables" in sql:
            wanted = re.findall(r"'(aegis_[a-z_]+)'", sql)
            return [{"name": name} for name in wanted if name in self.tables]
        if "SELECT DISTINCT event_id FROM aegis_events" in sql:
            match = re.search(r"org_id = '([^']+)'", sql)
            limit_match = re.search(r"LIMIT\s+(\d+)", sql)
            limit = int(limit_match.group(1)) if limit_match else 5000
            org = match.group(1) if match else None
            ids = sorted(
                {
                    row["event_id"]
                    for row in self.events
                    if row["org_id"] == org
                }
            )
            return [{"event_id": eid} for eid in ids[:limit]]
        raise AssertionError(f"Unhandled reconcile ClickHouse query: {sql[:200]}")

    async def insert(self, table: str, rows: list[dict]) -> None:
        if table == ch.EVENTS_TABLE:
            self.events.extend(dict(row) for row in rows)


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'reconcile.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _envelope(org_id, tx_id: str):
    occurred = datetime.now(timezone.utc)
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="ACC-A",
        occurred_at=occurred,
        payload={
            "transaction_id": tx_id,
            "sender_account_id": "ACC-A",
            "receiver_account_id": "ACC-B",
            "amount": 10.0,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "reconcile-test",
        },
    )


def _seed(tmp_path: Path, *, event_count: int = 2):
    engine, factory = _factory(tmp_path)

    async def seed():
        async with factory() as db:
            org = Organization(name="ReconBank", slug=f"recon-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            for index in range(event_count):
                env = _envelope(org.id, f"TX-{index + 1}")
                row = await enqueue_event(db, env)
                row.status = "PUBLISHED"
                row.published_at = datetime.now(timezone.utc)
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id="TX-1",
                    sender_account_id="ACC-A",
                    receiver_account_id="ACC-B",
                    amount=10.0,
                    currency="USD",
                    timestamp=datetime.now(timezone.utc),
                )
            )
            await db.commit()
            return org.id
    org_id = asyncio.run(seed())
    return engine, factory, org_id


def _disable_optional(monkeypatch):
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", False)
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", False)
    monkeypatch.setattr(settings, "NEO4J_GRAPH_READS_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", False)
    ch._schema_ready.clear()


def test_disabled_stores_are_neutral_and_tenant_scoped(tmp_path: Path, monkeypatch):
    _disable_optional(monkeypatch)
    engine, factory, org_id = _seed(tmp_path)
    other_org = uuid.uuid4()
    try:
        # A different tenant's outbox rows/transactions must never appear.
        async def seed_other():
            async with factory() as db:
                org = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
                db.add(org)
                await db.commit()
                env = _envelope(org.id, "TX-OTHER")
                row = await enqueue_event(db, env)
                row.status = "PUBLISHED"
                await db.commit()

        asyncio.run(seed_other())
        report = asyncio.run(
            reconcile_tenant(factory, org_id, max_ids=100)
        )
        assert report["status"] == "OK"
        assert report["org_id"] == str(org_id)
        assert report["stores"]["clickhouse"]["status"] == "DISABLED"
        assert report["stores"]["neo4j"]["status"] == "DISABLED"
        assert report["stores"]["feature_store"]["status"] == "DISABLED"
        assert report["mismatches"] == []
        assert report["authoritative"]["published"] == 2
        assert report["authoritative"]["transactions"] == 1
        assert report["authoritative"]["account_entities_scanned"] == 2
        assert report["authoritative"]["by_event_type"] == {"transaction.ingested": 2}
        assert str(other_org) not in json.dumps(report)
    finally:
        asyncio.run(engine.dispose())


def test_clickhouse_parity_mismatch_unavailable_and_truncated(tmp_path: Path, monkeypatch):
    _disable_optional(monkeypatch)
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", True)
    monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", True)
    fake = FakeClickHouse()
    monkeypatch.setattr(ch, "_get_backend", lambda: fake)
    engine, factory, org_id = _seed(tmp_path)
    try:
        async def published_ids():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox.event_id).where(
                            EventOutbox.org_id == org_id
                        )
                    )
                ).scalars().all()
                return [str(value) for value in rows]

        ids = asyncio.run(published_ids())
        fake.events = [
            {"org_id": str(org_id), "event_id": eid} for eid in ids
        ]

        ok = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert ok["status"] == "OK"
        assert ok["stores"]["clickhouse"]["status"] == "OK"
        assert ok["stores"]["clickhouse"]["missing_count"] == 0
        assert ok["stores"]["clickhouse"]["orphan_count"] == 0

        # Drop one projected id and add an orphan from nowhere.
        fake.events = [{"org_id": str(org_id), "event_id": ids[0]}]
        fake.events.append({"org_id": str(org_id), "event_id": "orphan-event-id"})
        mismatch = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert mismatch["status"] == "MISMATCH"
        store = mismatch["stores"]["clickhouse"]
        assert store["status"] == "MISMATCH"
        assert store["missing_count"] == 1
        assert store["missing_event_ids_sample"] == [ids[1]]
        assert store["orphan_event_ids_sample"] == ["orphan-event-id"]
        kinds = {item["kind"] for item in mismatch["mismatches"]}
        assert kinds == {"missing_projected_events", "orphan_projected_events"}

        # Truncated comparison is explicitly INCOMPLETE, never a false OK.
        truncated = asyncio.run(reconcile_tenant(factory, org_id, max_ids=1))
        assert truncated["status"] == "INCOMPLETE"
        assert truncated["stores"]["clickhouse"]["status"] == "INCOMPLETE"

        # Reads disabled -> explicit UNAVAILABLE (not zero events).
        monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", False)
        reads_off = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert reads_off["status"] == "INCOMPLETE"
        assert reads_off["stores"]["clickhouse"]["status"] == "UNAVAILABLE"
        assert "READS_ENABLED" in reads_off["stores"]["clickhouse"]["reason"]

        # Backend failure must not leak raw exception/DSN text.
        monkeypatch.setattr(settings, "CLICKHOUSE_READS_ENABLED", True)
        fake.fail_with = RuntimeError("clickhouse://user:super-secret@host failed")
        failed = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert failed["status"] == "INCOMPLETE"
        assert failed["stores"]["clickhouse"]["status"] == "UNAVAILABLE"
        serialized = json.dumps(failed)
        assert "super-secret" not in serialized
        assert "clickhouse://" not in serialized
    finally:
        asyncio.run(engine.dispose())


def test_neo4j_count_parity_mismatch_and_sanitized_unavailable(
    tmp_path: Path, monkeypatch
):
    _disable_optional(monkeypatch)
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", True)
    engine, factory, org_id = _seed(tmp_path)
    try:
        async def status_ok(*, org_id=None):
            return {
                "status": "OPERATIONAL",
                "nodes": {"accounts": 2, "transactions": 1},
                "projection_lag_seconds": 0.1,
            }

        monkeypatch.setattr(graph, "graph_status", status_ok)
        ok = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert ok["status"] == "OK"
        assert ok["stores"]["neo4j"]["status"] == "OK"
        assert ok["stores"]["neo4j"]["comparison"] == "count_only"
        assert ok["stores"]["neo4j"]["projected_transactions"] == 1

        async def status_mismatch(*, org_id=None):
            return {
                "status": "OPERATIONAL",
                "nodes": {"accounts": 2, "transactions": 0},
                "projection_lag_seconds": 1.0,
            }

        monkeypatch.setattr(graph, "graph_status", status_mismatch)
        mismatch = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert mismatch["status"] == "MISMATCH"
        store = mismatch["stores"]["neo4j"]
        assert store["status"] == "MISMATCH"
        assert store["delta"] == 1
        assert mismatch["mismatches"][0]["kind"] == "transaction_count_mismatch"

        async def status_unavailable(*, org_id=None):
            return {
                "status": "UNAVAILABLE",
                "reason": "ServiceUnavailable: bolt://neo4j:topsecret@host:7687",
            }

        monkeypatch.setattr(graph, "graph_status", status_unavailable)
        unavailable = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert unavailable["status"] == "INCOMPLETE"
        assert unavailable["stores"]["neo4j"]["status"] == "UNAVAILABLE"
        assert unavailable["stores"]["neo4j"]["reason"] == "ServiceUnavailable"
        assert "topsecret" not in json.dumps(unavailable)
    finally:
        asyncio.run(engine.dispose())


def test_feature_store_parity_schema_freshness_and_unavailable(
    tmp_path: Path, monkeypatch
):
    _disable_optional(monkeypatch)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", True)
    engine, factory, org_id = _seed(tmp_path)
    try:
        base = {
            "status": "OPERATIONAL",
            "sampled_entity_keys": 2,
            "fresh": 2,
            "stale": 0,
            "schema_mismatch": 0,
            "scan_limit_reached": False,
            "schema_version": 3,
            "max_freshness_age_seconds": 1.5,
            "max_event_lag_seconds": 2.0,
        }

        async def status_ok(*, org_id=None, client=None):
            return dict(base)

        monkeypatch.setattr(fs, "feature_store_status", status_ok)
        ok = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert ok["status"] == "OK"
        assert ok["stores"]["feature_store"]["status"] == "OK"
        assert ok["stores"]["feature_store"]["delta"] == 0

        async def status_missing_key(*, org_id=None, client=None):
            return {**base, "sampled_entity_keys": 1, "fresh": 1}

        monkeypatch.setattr(fs, "feature_store_status", status_missing_key)
        mismatch = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert mismatch["status"] == "MISMATCH"
        assert mismatch["stores"]["feature_store"]["status"] == "MISMATCH"
        assert mismatch["mismatches"][0]["kind"] == "entity_key_count_mismatch"
        assert mismatch["mismatches"][0]["delta"] == 1

        async def status_schema(*, org_id=None, client=None):
            return {
                **base,
                "status": "DEGRADED",
                "schema_mismatch": 1,
                "sampled_entity_keys": 2,
                "fresh": 1,
            }

        monkeypatch.setattr(fs, "feature_store_status", status_schema)
        schema = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert schema["status"] == "MISMATCH"
        assert schema["mismatches"][0]["kind"] == "schema_mismatch"

        async def status_truncated(*, org_id=None, client=None):
            return {**base, "scan_limit_reached": True, "sampled_entity_keys": 1}

        monkeypatch.setattr(fs, "feature_store_status", status_truncated)
        truncated = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert truncated["status"] == "INCOMPLETE"
        assert truncated["stores"]["feature_store"]["status"] == "INCOMPLETE"

        async def status_stale(*, org_id=None, client=None):
            return {
                **base,
                "status": "DEGRADED",
                "fresh": 1,
                "stale": 1,
                "max_freshness_age_seconds": 999.0,
            }

        monkeypatch.setattr(fs, "feature_store_status", status_stale)
        stale = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert stale["status"] == "OK"
        assert stale["stores"]["feature_store"]["stale"] == 1
        assert stale["stores"]["feature_store"]["health"] == "DEGRADED"

        async def status_unavailable(*, org_id=None, client=None):
            return {
                "status": "UNAVAILABLE",
                "reason": "redis://:password@host:6379 ConnectionError",
            }

        monkeypatch.setattr(fs, "feature_store_status", status_unavailable)
        unavailable = asyncio.run(reconcile_tenant(factory, org_id, max_ids=100))
        assert unavailable["status"] == "INCOMPLETE"
        assert unavailable["stores"]["feature_store"]["status"] == "UNAVAILABLE"
        # read flag must be on for this branch
        assert "password" not in json.dumps(unavailable)
    finally:
        asyncio.run(engine.dispose())


def test_reconcile_cli_exit_codes_and_sanitized_error(
    tmp_path: Path, monkeypatch, capsys
):
    _disable_optional(monkeypatch)
    engine, factory, org_id = _seed(tmp_path)
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'reconcile.db').as_posix()}"
    asyncio.run(engine.dispose())
    script_path = ROOT / "scripts" / "reconcile_v3.py"
    spec = importlib.util.spec_from_file_location("reconcile_v3_script", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "reconcile_v3.py",
            "--org-id",
            str(org_id),
            "--database-url",
            db_url,
            "--max-ids",
            "100",
        ],
    )
    assert module.main() == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "OK"
    assert payload["org_id"] == str(org_id)

    monkeypatch.setattr(
        sys,
        "argv",
        ["reconcile_v3.py", "--org-id", "not-a-uuid"],
    )
    with pytest.raises(SystemExit) as exc_info:
        module.main()
    assert exc_info.value.code == 2

    # Runtime failure: only the exception type is printed (never raw DSNs).
    def _raise(coro):
        coro.close()
        raise RuntimeError("postgresql://user:secret@host/db")

    monkeypatch.setattr(module.asyncio, "run", _raise)
    monkeypatch.setattr(sys, "argv", ["reconcile_v3.py", "--org-id", str(org_id)])
    assert module.main() == 1
    out = capsys.readouterr().out
    assert "RuntimeError" in out
    assert "secret" not in out
    assert "postgresql://" not in out
