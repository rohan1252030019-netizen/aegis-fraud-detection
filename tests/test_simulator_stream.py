"""Phase 7: durable streaming simulator contracts (SQLite/unit + ASGI).

These tests verify durable checkpoints, deterministic/idempotent outbox
emission, separate event/arrival timestamps, control updates, explicit error
state and tenant-scoped API behaviour. They do not claim a production load
generator or a live external broker.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import uuid
from datetime import timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import get_db  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.simulator import SimulatorRun  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services import simulator as sim  # noqa: E402


def _alembic_cfg(url: str):
    from alembic.config import Config

    cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _factory(tmp_path: Path, name: str = "simulator.db"):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "SimBank") -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email=f"admin-{uuid.uuid4().hex[:8]}@aegis.local",
            hashed_password=get_password_hash("SimPass!1"),
            full_name="Sim Admin",
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        db.add(user)
        await db.commit()
        return org.id, user.id


def _enable(monkeypatch, *, enabled: bool = True) -> None:
    monkeypatch.setattr(settings, "SIMULATOR_ENABLED", enabled)
    monkeypatch.setattr(settings, "UNIFIED_INGESTION_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "UNIFIED_INGESTION_MAX_BATCH", 1000)
    monkeypatch.setattr(settings, "SIMULATOR_MAX_BATCH_PER_TICK", 100)
    monkeypatch.setattr(settings, "SIMULATOR_MAX_TOTAL_EVENTS", 100_000)
    monkeypatch.setattr(settings, "SIMULATOR_TICK_INTERVAL_SECONDS", 5.0)
    monkeypatch.setattr(settings, "SIMULATOR_DEFAULT_TPS", 5.0)


def test_migration_0014_simulator_and_continuous_ml_round_trip(tmp_path: Path):
    from alembic import command

    db_file = tmp_path / f"sim_mig_{uuid.uuid4().hex[:8]}.db"
    cfg = _alembic_cfg(f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "0014_continuous_ml")
    con = sqlite3.connect(db_file)
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert version == "0014_continuous_ml"
    assert {"simulator_runs", "continuous_ml_decisions", "service_clients"}.issubset(tables)

    command.downgrade(cfg, "0012_service_clients")
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0012_service_clients"
    down_tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert "simulator_runs" not in down_tables
    assert "continuous_ml_decisions" not in down_tables
    assert "service_clients" in down_tables

    command.upgrade(cfg, "0014_continuous_ml")
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0014_continuous_ml"
    con.close()


def test_simulator_checkpoint_controls_idempotency_and_audit(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                created = await sim.create_run(
                    db,
                    org_id=org,
                    actor_id=str(user_id),
                    name="Synthetic burst",
                    mode="synthetic",
                    tps=5.0,
                    speed=1.0,
                    batch_size=2,
                    total_events=5,
                )
                await db.commit()
                run_id = created.id
                assert created.status == sim.RUNNING
                assert created.cursor == 0 and created.emitted_events == 0
                assert created.source == "simulator/synthetic"

            # Tick 1 -> 2 events, durable checkpoint advances.
            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                out1 = await sim.tick_run(db, run_row, actor_id=str(user_id))
                await db.commit()
                assert out1["ticked"] is True and out1["batch"] == 2
                assert out1["accepted"] == 2 and out1["status"] == sim.RUNNING
                outbox = (
                    await db.execute(
                        select(EventOutbox)
                        .where(
                            EventOutbox.org_id == org,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                        .order_by(EventOutbox.created_at.asc())
                    )
                ).scalars().all()
                assert len(outbox) == 2
                assert all(row.payload["source"] == "simulator/synthetic" for row in outbox)
                assert all("transaction_id" in row.payload for row in outbox)

            # Fresh session simulates a worker restart: checkpoint persists.
            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                assert run_row.cursor == 2 and run_row.emitted_events == 2
                paused = await sim.pause_run(db, run_row, actor_id=str(user_id))
                await db.commit()
                assert paused.status == sim.PAUSED
                no_tick = await sim.tick_run(db, paused, actor_id=str(user_id))
                assert no_tick["ticked"] is False and no_tick["status"] == sim.PAUSED

            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                resumed = await sim.resume_run(db, run_row, actor_id=str(user_id))
                updated = await sim.update_run_controls(
                    db,
                    resumed,
                    actor_id=str(user_id),
                    tps=9.0,
                    speed=2.0,
                    batch_size=2,
                )
                await db.commit()
                assert updated.tps == 9.0 and updated.speed == 2.0
                assert updated.cursor == 2

            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                out2 = await sim.tick_run(db, run_row, actor_id=str(user_id))
                await db.commit()
                assert out2["batch"] == 2 and out2["status"] == sim.RUNNING

            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                out3 = await sim.tick_run(db, run_row, actor_id=str(user_id))
                await db.commit()
                assert out3["batch"] == 1
                assert out3["status"] == sim.COMPLETED
                assert out3["run"]["cursor"] == 5
                assert out3["run"]["emitted_events"] == 5
                assert out3["run"]["progress_pct"] == 100.0

            # Idempotency: completed run cannot emit again; outbox has 5 rows.
            async with factory() as db:
                run_row = await db.get(SimulatorRun, run_id)
                again = await sim.tick_run(db, run_row, actor_id=str(user_id))
                assert again["ticked"] is False and again["status"] == sim.COMPLETED
                rows = (
                    await db.execute(
                        select(EventOutbox).where(
                            EventOutbox.org_id == org,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                    )
                ).scalars().all()
                assert len(rows) == 5
                txs = {row.payload["transaction_id"] for row in rows}
                assert len(txs) == 5
                events = (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.org_id == org)
                    )
                ).scalars().all()
                actions = {row.action for row in events}
                assert {
                    "SIMULATOR_RUN_STARTED",
                    "SIMULATOR_TICK",
                    "SIMULATOR_RUN_PAUSED",
                    "SIMULATOR_RUN_RESUMED",
                    "SIMULATOR_CONTROLS_UPDATED",
                    "SIMULATOR_RUN_COMPLETED",
                }.issubset(actions)
                # Audit payloads never contain raw transaction payload fields.
                for row in events:
                    if row.action.startswith("SIMULATOR_"):
                        payload = row.payload or {}
                        assert "amount" not in payload
                        assert "ip_address" not in payload

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_simulator_accelerated_time_separation_and_error_resume(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "SIMULATOR_MAX_BATCH_PER_TICK", 10)
    engine, factory = _factory(tmp_path)
    try:
        org, user_id = asyncio.run(_new_org(factory, "TimeBank"))
        fixture = [
            {
                "transaction_id": "FIX-1",
                "sender_account_id": "A1",
                "receiver_account_id": "A2",
                "amount": 11.25,
                "currency": "USD",
                "occurred_at": "2026-01-01T00:00:00+00:00",
                "source": "fixture",
            },
            {
                "transaction_id": "FIX-2",
                "sender_account_id": "A2",
                "receiver_account_id": "A3",
                "amount": 22.5,
                "currency": "USD",
                "occurred_at": "2026-01-01T01:00:00+00:00",
                "source": "fixture",
            },
        ]

        async def run():
            async with factory() as db:
                acc = await sim.create_run(
                    db,
                    org_id=org,
                    actor_id=str(user_id),
                    name="Accelerated hour",
                    mode="accelerated",
                    tps=10.0,
                    speed=3600.0,
                    batch_size=2,
                    fixture_records=fixture,
                )
                await db.commit()
                assert acc.total_events == 2
                acc_id = acc.id

            async with factory() as db:
                row = await db.get(SimulatorRun, acc_id)
                out = await sim.tick_run(db, row, actor_id=str(user_id))
                await db.commit()
                assert out["ticked"] and out["status"] == sim.COMPLETED

            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox)
                        .where(
                            EventOutbox.org_id == org,
                            EventOutbox.event_type == "transaction.ingested",
                        )
                        .order_by(EventOutbox.occurred_at.asc())
                    )
                ).scalars().all()
                assert len(rows) == 2
                # Original fixture events were 3600 seconds apart; speed=3600
                # compresses them to ~1 second while arrival time stays "now".
                event_span = (
                    rows[-1].occurred_at - rows[0].occurred_at
                ).total_seconds()
                assert 0.9 <= event_span <= 1.1
                for row in rows:
                    arrival = row.created_at
                    if arrival.tzinfo is None:
                        arrival = arrival.replace(tzinfo=timezone.utc)
                    occurred = row.occurred_at
                    if occurred.tzinfo is None:
                        occurred = occurred.replace(tzinfo=timezone.utc)
                    assert occurred <= arrival + timedelta(seconds=1)

            # Inject an ingestion failure: checkpoint must be preserved, run
            # marked FAILED and error must not expose payload content.
            async with factory() as db:
                failing = await sim.create_run(
                    db,
                    org_id=org,
                    actor_id=str(user_id),
                    name="Will fail once",
                    mode="synthetic",
                    tps=5.0,
                    batch_size=2,
                    total_events=2,
                )
                await db.commit()
                fail_id = failing.id

            import app.services.simulator as simulator_mod

            original_ingest = simulator_mod.ingest_records

            async def _boom(*_args, **_kwargs):
                raise ValueError("sensitive-value-SHOULD-NOT-LEAK")

            monkeypatch.setattr(simulator_mod, "ingest_records", _boom)
            async with factory() as db:
                row = await db.get(SimulatorRun, fail_id)
                failed = await sim.tick_run(db, row, actor_id=str(user_id))
                await db.commit()
                assert failed["ticked"] is False
                assert failed["status"] == sim.FAILED
                assert row.last_error == "ValueError"
                assert row.cursor == 0 and row.emitted_events == 0
                assert "SHOULD-NOT-LEAK" not in (row.last_error or "")
                audits = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.org_id == org,
                            AuditEvent.action == "SIMULATOR_RUN_FAILED",
                        )
                    )
                ).scalars().all()
                assert len(audits) == 1
                assert "SHOULD-NOT-LEAK" not in str(audits[0].payload)

            monkeypatch.setattr(simulator_mod, "ingest_records", original_ingest)
            async with factory() as db:
                row = await db.get(SimulatorRun, fail_id)
                resumed = await sim.resume_run(db, row, actor_id=str(user_id))
                await db.commit()
                assert resumed.status == sim.RUNNING
            async with factory() as db:
                row = await db.get(SimulatorRun, fail_id)
                recovered = await sim.tick_run(db, row, actor_id=str(user_id))
                await db.commit()
                assert recovered["ticked"] is True
                assert recovered["status"] == sim.COMPLETED
                assert recovered["run"]["cursor"] == 2

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def _http_client(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EXECUTION_BACKEND", "local")
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'simulator_http.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    async def init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    import app.main as main_mod

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), eng, factory


def test_simulator_api_controls_tenant_isolation_and_disabled(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    client, eng, factory = _http_client(tmp_path, monkeypatch)
    try:
        org_a, _ = asyncio.run(_new_org(factory, "SimAlpha"))
        org_b, _ = asyncio.run(_new_org(factory, "SimBeta"))

        async def tokens():
            out = {}
            async with factory() as db:
                users = (
                    await db.execute(select(User).where(User.org_id.in_([org_a, org_b])))
                ).scalars().all()
                for user in users:
                    out[user.org_id] = create_access_token(
                        {"sub": str(user.id), "email": user.email}
                    )
            return out

        token_map = asyncio.run(tokens())
        headers_a = {"Authorization": f"Bearer {token_map[org_a]}"}
        headers_b = {"Authorization": f"Bearer {token_map[org_b]}"}

        with client:
            r = client.post(
                "/api/v1/simulator/runs",
                headers=headers_a,
                json={
                    "name": "API stream",
                    "mode": "synthetic",
                    "tps": 4.0,
                    "speed": 1.0,
                    "batch_size": 2,
                    "total_events": 4,
                },
            )
            assert r.status_code == 201, r.text
            run_id = r.json()["run"]["id"]
            assert r.json()["run"]["cursor"] == 0

            # Tenant B cannot read or tick tenant A's run.
            assert client.get(f"/api/v1/simulator/runs/{run_id}", headers=headers_b).status_code == 404
            assert client.post(f"/api/v1/simulator/runs/{run_id}/tick", headers=headers_b).status_code == 404

            # Missing auth rejected.
            assert client.get("/api/v1/simulator/status").status_code == 401

            r = client.post(f"/api/v1/simulator/runs/{run_id}/tick", headers=headers_a)
            assert r.status_code == 200, r.text
            assert r.json()["batch"] == 2 and r.json()["accepted"] == 2

            r = client.post(
                f"/api/v1/simulator/runs/{run_id}/controls",
                headers=headers_a,
                json={"tps": 12.0, "speed": 3.0, "batch_size": 1},
            )
            assert r.status_code == 200, r.text
            assert r.json()["run"]["tps"] == 12.0
            assert r.json()["run"]["speed"] == 3.0
            assert r.json()["run"]["batch_size"] == 1

            r = client.post(f"/api/v1/simulator/runs/{run_id}/pause", headers=headers_a)
            assert r.status_code == 200 and r.json()["run"]["status"] == "PAUSED"
            r = client.post(f"/api/v1/simulator/runs/{run_id}/tick", headers=headers_a)
            assert r.status_code == 200 and r.json()["ticked"] is False
            r = client.post(f"/api/v1/simulator/runs/{run_id}/resume", headers=headers_a)
            assert r.status_code == 200 and r.json()["run"]["status"] == "RUNNING"

            r = client.get("/api/v1/simulator/status", headers=headers_a)
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "OPERATIONAL"
            assert body["counts"].get("RUNNING") == 1

            # Invalid controls rejected without changing state.
            r = client.post(
                f"/api/v1/simulator/runs/{run_id}/controls",
                headers=headers_a,
                json={"tps": -1},
            )
            assert r.status_code == 422

            r = client.get("/api/v1/simulator/runs", headers=headers_a)
            assert r.status_code == 200 and len(r.json()["items"]) == 1
            assert client.get("/api/v1/simulator/runs", headers=headers_b).json()["items"] == []

            # Stop, then controls on a stopped run conflict.
            r = client.post(f"/api/v1/simulator/runs/{run_id}/stop", headers=headers_a)
            assert r.status_code == 200 and r.json()["run"]["status"] == "STOPPED"
            r = client.post(
                f"/api/v1/simulator/runs/{run_id}/controls",
                headers=headers_a,
                json={"tps": 5.0},
            )
            assert r.status_code == 409

            # Disabled flag returns explicit 503 on start/tick.
            monkeypatch.setattr(settings, "SIMULATOR_ENABLED", False)
            r = client.post(
                "/api/v1/simulator/runs",
                headers=headers_a,
                json={"name": "Disabled", "mode": "synthetic", "total_events": 1},
            )
            assert r.status_code == 503
            r = client.get("/api/v1/simulator/status", headers=headers_a)
            assert r.status_code == 200 and r.json()["status"] == "DISABLED"
    finally:
        asyncio.run(eng.dispose())
