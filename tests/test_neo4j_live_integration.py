"""Live Neo4j integration tests (run only with AEGIS_TEST_NEO4J_URI set).

These tests contact a real Neo4j server with the real async driver and verify
schema constraints, tenant-scoped projection, idempotency, fan-in/fan-out/cycle
queries, backfill/correction/rebuild/clear, and SQL fallback behavior. They are
skipped when no isolated Neo4j endpoint is configured.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import neo4j_graph as graph  # noqa: E402

LIVE_URI = os.environ.get("AEGIS_TEST_NEO4J_URI", "").strip()
LIVE_PASSWORD = os.environ.get("AEGIS_TEST_NEO4J_PASSWORD", "").strip()
pytestmark = pytest.mark.skipif(
    not LIVE_URI,
    reason="AEGIS_TEST_NEO4J_URI not set (isolated Neo4j harness not running)",
)


def _enable_live(monkeypatch=None):
    if LIVE_URI:
        settings.NEO4J_URI = LIVE_URI
        settings.NEO4J_USER = os.environ.get("AEGIS_TEST_NEO4J_USER", "neo4j")
        settings.NEO4J_PASSWORD = LIVE_PASSWORD
    settings.NEO4J_PROJECTION_ENABLED = True
    settings.NEO4J_GRAPH_READS_ENABLED = True
    settings.NEO4J_CONNECTION_TIMEOUT_SECONDS = 5.0
    settings.NEO4J_QUERY_TIMEOUT_SECONDS = 15.0


def _record(org, tx_id, sender, receiver, *, minutes=0, device=None):
    occurred = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return {
        "org_id": str(org),
        "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"live-neo4j:{org}:{tx_id}")),
        "transaction_id": tx_id,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": 100.0 + minutes,
        "currency": "USD",
        "occurred_at": occurred,
        "transaction_type": "TRANSFER",
        "channel": "mobile",
        "source": "live-test",
        "device_id": device,
        "beneficiary_id": receiver,
    }


def test_live_neo4j_schema_projection_queries_tenancy_and_outbox_hook():
    _enable_live()
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()
    records_a = []
    # Fan-in hub: 4 senders -> HUB, HUB -> 2 receivers.
    for index in range(4):
        records_a.append(
            _record(org_a, f"TX-FI-{index}", f"S{index}", "HUB", minutes=index, device="D-HUB")
        )
    for index in range(2):
        records_a.append(
            _record(org_a, f"TX-FO-{index}", "HUB", f"R{index}", minutes=10 + index)
        )
    # Fan-out account: FO -> 4 distinct receivers, 1 sender -> FO.
    records_a.append(_record(org_a, "TX-FOX-IN", "S-IN", "FO", minutes=20))
    for index in range(4):
        records_a.append(
            _record(org_a, f"TX-FOX-{index}", "FO", f"OUT{index}", minutes=21 + index)
        )
    # Cycle C1 -> C2 -> C1 (plus one incoming edge so degrees are bounded).
    records_a.append(_record(org_a, "TX-CYC-1", "C1", "C2", minutes=30))
    records_a.append(_record(org_a, "TX-CYC-2", "C2", "C1", minutes=31))
    records_a.append(_record(org_a, "TX-CYC-IN", "S-CYC", "C1", minutes=32))

    async def run():
        try:
            schema = await graph.ensure_schema()
            assert schema["ready"] is True
            # Idempotent second call is cached.
            cached = await graph.ensure_schema()
            assert cached["cached"] is True

            # Clear only the two test tenants first (safe if a prior run aborted).
            await graph.clear_tenant_graph(org_a)
            await graph.clear_tenant_graph(org_b)

            projected = await graph.project_transaction_records(records_a)
            assert projected["projected"] == len(records_a)

            # Idempotent replay: MERGE on natural keys leaves counts unchanged.
            before = await graph.graph_status(org_id=org_a)
            again = await graph.project_transaction_records(records_a[:3])
            assert again["projected"] == 3
            after = await graph.graph_status(org_id=org_a)
            assert after["status"] == "OPERATIONAL"
            assert after["nodes"] == before["nodes"]
            assert after["nodes"]["transactions"] == len(records_a)
            assert after["nodes"]["accounts"] >= 12
            assert after["relationships"] > len(records_a)
            assert after["checkpoint"]["corrections"] == 0

            fan_in = await graph.query_fan_in(org_a)
            assert any(
                item["account_id"] == "HUB"
                and item["in_degree"] == 4
                and item["out_degree"] == 2
                for item in fan_in
            ), fan_in

            fan_out = await graph.query_fan_out(org_a)
            assert any(
                item["account_id"] == "FO"
                and item["out_degree"] == 4
                and item["in_degree"] == 1
                for item in fan_out
            ), fan_out

            degrees = await graph.query_account_degrees(org_a, "HUB")
            assert degrees["in_degree"] == 4
            assert degrees["out_degree"] == 2

            findings = await graph.query_findings(org_a, "HUB")
            assert findings["source"] == "neo4j"
            assert findings["degraded"] is False
            assert findings["in_degree"] == 4 and findings["out_degree"] == 2
            assert [p["pattern"] for p in findings["patterns"]] == ["FAN_IN"]

            cycles = await graph.query_cycles(org_a, account_id="C1", max_per_account=3)
            assert cycles.get("C1"), cycles
            assert any(set(cycle) == {"C1", "C2"} for cycle in cycles["C1"])

            subgraph = await graph.query_account_subgraph(org_a, "HUB", limit=20)
            assert len(subgraph["edges"]) >= 6
            assert all(edge["source"] == "HUB" or edge["target"] == "HUB" for edge in subgraph["edges"])

            # Tenant isolation: same account ids in org B must not leak into A.
            await graph.project_transaction_records(
                [_record(org_b, "TX-B-1", "S0", "HUB", minutes=1)]
            )
            b_findings = await graph.query_findings(org_b, "HUB")
            assert b_findings["in_degree"] == 1
            assert b_findings["out_degree"] == 0
            a_findings = await graph.query_findings(org_a, "HUB")
            assert a_findings["in_degree"] == 4 and a_findings["out_degree"] == 2
            status_a = await graph.graph_status(org_id=org_a)
            status_b = await graph.graph_status(org_id=org_b)
            assert status_a["nodes"]["transactions"] == len(records_a)
            assert status_b["nodes"]["transactions"] == 1
            subgraph_a = await graph.query_account_subgraph(org_a, "HUB", limit=50)
            assert all(edge["transaction_id"] != "TX-B-1" for edge in subgraph_a["edges"])

            # Envelope/outbox hook path on the live server.
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_b),
                aggregate_type="account",
                aggregate_id="S0",
                payload={
                    "transaction_id": "TX-B-ENV",
                    "sender_account_id": "S-ENV",
                    "receiver_account_id": "HUB",
                    "amount": 50.0,
                    "currency": "USD",
                    "occurred_at": datetime.now(timezone.utc).isoformat(),
                    "source": "live-test",
                },
            )
            hook = await graph.project_transaction_event_from_envelope(envelope)
            assert hook["projected"] == 1
            env_findings = await graph.query_findings(org_b, "HUB")
            assert env_findings["in_degree"] == 2
        finally:
            try:
                await graph.clear_tenant_graph(org_a)
                await graph.clear_tenant_graph(org_b)
            finally:
                await graph.close_graph_driver()

    asyncio.run(run())


def test_live_neo4j_backfill_correct_rebuild_and_clear(tmp_path: Path):
    _enable_live()
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'neo4j_live.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def run():
        org_a = uuid.uuid4()
        org_b = uuid.uuid4()
        try:
            async with factory() as db:
                db.add_all(
                    [
                        Organization(id=org_a, name="Live Graph A", slug=f"ga-{org_a.hex[:8]}"),
                        Organization(id=org_b, name="Live Graph B", slug=f"gb-{org_b.hex[:8]}"),
                    ]
                )
                await db.flush()
                base = datetime.now(timezone.utc) - timedelta(hours=1)
                for index in range(4):
                    db.add(
                        Transaction(
                            org_id=org_a,
                            transaction_id=f"SQL-A-{index}",
                            sender_account_id=f"SQL-S{index}",
                            receiver_account_id="SQL-HUB",
                            amount=Decimal("10.0000") * (index + 1),
                            currency="USD",
                            timestamp=base + timedelta(minutes=index),
                            metadata_json={"device_id": "SQL-DEV", "beneficiary_id": "SQL-BEN"},
                        )
                    )
                db.add(
                    Transaction(
                        org_id=org_b,
                        transaction_id="SQL-B-1",
                        sender_account_id="SQL-S",
                        receiver_account_id="SQL-HUB",
                        amount=Decimal("999.0000"),
                        currency="USD",
                        timestamp=base + timedelta(minutes=9),
                        metadata_json={},
                    )
                )
                await db.commit()

            await graph.clear_tenant_graph(org_a)
            await graph.clear_tenant_graph(org_b)

            backed = await graph.backfill_transactions(factory, org_a, batch_size=2)
            assert backed["transactions_scanned"] == 4
            assert backed["transactions_projected"] == 4
            assert backed["pages"] == 2
            status_a = await graph.graph_status(org_id=org_a)
            assert status_a["nodes"]["transactions"] == 4
            status_b = await graph.graph_status(org_id=org_b)
            assert status_b["nodes"]["transactions"] == 0

            # Re-running backfill is idempotent.
            again = await graph.backfill_transactions(factory, org_a, batch_size=10)
            assert again["transactions_projected"] == 4
            unchanged = await graph.graph_status(org_id=org_a)
            assert unchanged["nodes"]["transactions"] == 4
            assert unchanged["nodes"]["accounts"] == status_a["nodes"]["accounts"]

            corrected = await graph.correct_transaction_projection(
                factory, org_a, "SQL-A-0", actor_id="live-test"
            )
            assert corrected["status"] == "CORRECTED"
            assert corrected["corrected"] == 1
            after_correct = await graph.graph_status(org_id=org_a)
            assert after_correct["nodes"]["transactions"] == 4
            assert after_correct["checkpoint"]["corrections"] >= 1

            rebuilt = await graph.rebuild_tenant_graph(
                factory, org_a, batch_size=2, actor_id="live-test"
            )
            assert rebuilt["status"] == "REBUILT"
            assert rebuilt["transactions_projected"] == 4
            after_rebuild = await graph.graph_status(org_id=org_a)
            assert after_rebuild["nodes"]["transactions"] == 4
            findings = await graph.query_findings(org_a, "SQL-HUB")
            assert findings["in_degree"] == 4

            cleared = await graph.clear_tenant_graph(org_a)
            assert cleared["deleted_nodes"] > 0
            after_clear = await graph.graph_status(org_id=org_a)
            assert after_clear["nodes"]["transactions"] == 0
            assert after_clear["nodes"]["accounts"] == 0
        finally:
            try:
                await graph.clear_tenant_graph(org_a)
                await graph.clear_tenant_graph(org_b)
            finally:
                await graph.close_graph_driver()

    try:
        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())
