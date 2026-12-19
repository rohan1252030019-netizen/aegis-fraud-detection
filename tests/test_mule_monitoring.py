"""Phase 6: stateful mule monitoring, evidence timeline and leases (SQLite unit)."""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import uuid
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
from app.events import EventEnvelope  # noqa: E402
from app.models.audit import Case  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.monitoring import MuleEntityState  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import mule_monitoring as mm  # noqa: E402


def _alembic_cfg(url: str | None = None):
    from alembic.config import Config

    cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(ROOT / "apps" / "api" / "alembic")
    )
    if url:
        cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'monitoring.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "MonitorBank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def _enable(monkeypatch, *, policy: bool = True) -> None:
    monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "MULE_MONITORING_POLICY_ENABLED", policy)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "MULE_MONITORING_RISK_SUSPICIOUS", 60.0)
    monkeypatch.setattr(settings, "MULE_MONITORING_RISK_HIGH", 80.0)
    monkeypatch.setattr(settings, "MULE_MONITORING_WINDOW_DAYS", 30)


def _alert_envelope(org_id, account="ACC-1", risk=95.0, event_id=None):
    return EventEnvelope(
        event_id=event_id or str(uuid.uuid4()),
        event_type="alert.raised",
        org_id=str(org_id),
        aggregate_type="alert",
        aggregate_id="AL-1",
        occurred_at=datetime.now(timezone.utc),
        payload={
            "alert_id": "AL-1",
            "account_id": account,
            "severity": "HIGH",
            "risk_score": risk,
            "source": "test",
        },
    )


def _tx_envelope(org_id, account="ACC-1", event_id=None):
    return EventEnvelope(
        event_id=event_id or str(uuid.uuid4()),
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id=account,
        occurred_at=datetime.now(timezone.utc),
        payload={
            "transaction_id": "TX-1",
            "sender_account_id": account,
            "receiver_account_id": "ACC-2",
            "amount": "12.50",
            "currency": "USD",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "source": "stream",
        },
    )


def test_migration_0011_round_trip_on_sqlite(tmp_path: Path):
    from alembic import command

    db_file = tmp_path / f"mule_migration_{uuid.uuid4().hex[:8]}.db"
    cfg = _alembic_cfg(f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "0011_mule_monitoring")
    con = sqlite3.connect(db_file)
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables_up = {
        row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert version == "0011_mule_monitoring"
    assert {"mule_entity_states", "mule_evidence"}.issubset(tables_up)
    assert {"transactions", "organizations", "audit_events"}.issubset(tables_up)

    command.downgrade(cfg, "0010_timescale_timeseries")
    con = sqlite3.connect(db_file)
    version_down = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables_down = {
        row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert version_down == "0010_timescale_timeseries"
    assert "mule_entity_states" not in tables_down
    assert "mule_evidence" not in tables_down
    assert "transactions" in tables_down

    command.upgrade(cfg, "0011_mule_monitoring")
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0011_mule_monitoring"
    con.close()


def test_evidence_is_idempotent_append_only_and_tenant_scoped(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a = asyncio.run(_new_org(factory, "A"))
        org_b = asyncio.run(_new_org(factory, "B"))
        event_id = str(uuid.uuid4())

        async def run():
            async with factory() as db:
                first = await mm.append_evidence(
                    db,
                    org_id=org_a,
                    entity_type="ACCOUNT",
                    entity_id="ACC-1",
                    evidence_type="ALERT",
                    source="test",
                    summary="first",
                    payload={"risk_score": 10},
                    event_id=event_id,
                )
                again = await mm.append_evidence(
                    db,
                    org_id=org_a,
                    entity_type="ACCOUNT",
                    entity_id="ACC-1",
                    evidence_type="ALERT",
                    source="test",
                    summary="duplicate",
                    payload={"risk_score": 99},
                    event_id=event_id,
                )
                second = await mm.append_evidence(
                    db,
                    org_id=org_a,
                    entity_type="ACCOUNT",
                    entity_id="ACC-1",
                    evidence_type="ALERT",
                    source="test",
                    summary="second",
                    payload={"risk_score": 20},
                    event_id=str(uuid.uuid4()),
                )
                other = await mm.append_evidence(
                    db,
                    org_id=org_b,
                    entity_type="ACCOUNT",
                    entity_id="ACC-1",
                    evidence_type="ALERT",
                    source="test",
                    summary="other tenant",
                    event_id=str(uuid.uuid4()),
                )
                await db.commit()
                return first, again, second, other

        first, again, second, other = asyncio.run(run())
        assert first["appended"] is True
        assert again["appended"] is False and again["duplicate"] is True
        assert again["evidence_id"] == first["evidence_id"]
        assert second["appended"] is True
        assert other["appended"] is True

        async def verify():
            async with factory() as db:
                state_a = await mm.get_entity_state(db, org_a, "ACCOUNT", "ACC-1")
                state_b = await mm.get_entity_state(db, org_b, "ACCOUNT", "ACC-1")
                timeline_a = await mm.list_entity_evidence(db, org_a, "ACCOUNT", "ACC-1")
                timeline_b = await mm.list_entity_evidence(db, org_b, "ACCOUNT", "ACC-1")
                return state_a, state_b, timeline_a, timeline_b

        state_a, state_b, timeline_a, timeline_b = asyncio.run(verify())
        assert state_a.evidence_count == 2
        assert state_b.evidence_count == 1
        assert len(timeline_a) == 2
        assert len(timeline_b) == 1
        assert timeline_a[0].summary == "first"
        assert timeline_a[1].summary == "second"
        # The duplicate never overwrote the first row's payload/summary.
        assert timeline_a[0].payload["risk_score"] == 10
        assert state_a.id != state_b.id
    finally:
        asyncio.run(engine.dispose())


def test_explicit_transitions_audit_events_and_reversibility(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, policy=False)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                state = await mm.get_or_create_entity_state(db, org, "ACCOUNT", "ACC-1")
                with pytest.raises(ValueError):
                    await mm.transition_entity_state(
                        db,
                        state,
                        to_state="UNDER_INVESTIGATION",
                        actor_id="analyst-1",
                        reason="skip states",
                    )
                forward = await mm.transition_entity_state(
                    db,
                    state,
                    to_state="MONITORED",
                    actor_id="analyst-1",
                    actor_email="a@example.test",
                    reason="watch",
                )
                reverse = await mm.transition_entity_state(
                    db,
                    state,
                    to_state="UNASSESSED",
                    actor_id="analyst-1",
                    reason="no longer watching",
                )
                with pytest.raises(ValueError):
                    await mm.transition_entity_state(
                        db, state, to_state="MONITORED", reason="no actor"
                    )
                await db.commit()
                return forward, reverse, state

        forward, reverse, state = asyncio.run(run())
        assert forward["changed"] is True
        assert forward["from_state"] == "UNASSESSED"
        assert forward["to_state"] == "MONITORED"
        assert forward["monitoring_event_id"]
        assert reverse["changed"] is True and reverse["to_state"] == "UNASSESSED"

        async def verify():
            async with factory() as db:
                audits = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.org_id == org,
                            AuditEvent.action == "MULE_STATE_CHANGED",
                        )
                    )
                ).scalars().all()
                outbox = (
                    await db.execute(
                        select(EventOutbox).where(
                            EventOutbox.org_id == org,
                            EventOutbox.event_type == "monitoring.state_changed",
                        )
                    )
                ).scalars().all()
                evidence = await mm.list_entity_evidence(db, org, "ACCOUNT", "ACC-1")
                return audits, outbox, evidence

        audits, outbox, evidence = asyncio.run(verify())
        assert len(audits) == 2
        assert len(outbox) == 2
        assert [e.evidence_type for e in evidence] == ["STATE_TRANSITION", "STATE_TRANSITION"]
        assert {str(e.event_id) for e in evidence} == {
            str(e.event_id) for e in outbox
        }
    finally:
        asyncio.run(engine.dispose())


def test_policy_assessment_and_analyst_hold(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, policy=True)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                state = await mm.get_or_create_entity_state(db, org, "ACCOUNT", "ACC-1")
                first = await mm.record_monitoring_from_envelope(
                    db, _alert_envelope(org, risk=95.0)
                )
                await db.commit()
                return state, first

        state, first = asyncio.run(run())
        assert first["processed"] is True
        assert first["appended"] == 1
        assert state.monitoring_state == "HIGH_RISK"

        async def hold():
            async with factory() as db:
                state = await mm.get_entity_state(db, org, "ACCOUNT", "ACC-1")
                await mm.transition_entity_state(
                    db,
                    state,
                    to_state="UNDER_INVESTIGATION",
                    actor_id="analyst-1",
                    reason="manual review",
                )
                await db.commit()
                held = await mm.assess_entity_state(db, state)
                await db.commit()
                return held, state

        held, state = asyncio.run(hold())
        assert held["changed"] is False
        assert held["reason"] == "analyst_held_state"
        assert state.monitoring_state == "UNDER_INVESTIGATION"
    finally:
        asyncio.run(engine.dispose())


def test_lease_prevents_double_processing_and_expires_after_restart(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, policy=False)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                await mm.get_or_create_entity_state(db, org, "ACCOUNT", "ACC-1")
                await db.commit()
                owner1 = await mm.claim_entity_lease(
                    db, org, "ACCOUNT", "ACC-1", owner="worker-1", lease_seconds=60
                )
                owner2 = await mm.claim_entity_lease(
                    db, org, "ACCOUNT", "ACC-1", owner="worker-2", lease_seconds=60
                )
                state = await mm.get_entity_state(db, org, "ACCOUNT", "ACC-1")
                state.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                await db.commit()
                owner2_after_expiry = await mm.claim_entity_lease(
                    db, org, "ACCOUNT", "ACC-1", owner="worker-2", lease_seconds=60
                )
                wrong_release = await mm.release_entity_lease(
                    db, org, "ACCOUNT", "ACC-1", owner="worker-1"
                )
                right_release = await mm.release_entity_lease(
                    db, org, "ACCOUNT", "ACC-1", owner="worker-2"
                )
                await db.commit()
                return owner1, owner2, owner2_after_expiry, wrong_release, right_release

        owner1, owner2, owner2_after_expiry, wrong_release, right_release = asyncio.run(run())
        assert owner1 is True
        assert owner2 is False
        assert owner2_after_expiry is True
        assert wrong_release is False
        assert right_release is True
    finally:
        asyncio.run(engine.dispose())


def test_duplicate_event_and_case_linkage_survive_reload(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, policy=True)
    engine, factory = _factory(tmp_path)
    try:
        org = asyncio.run(_new_org(factory))
        other_org = asyncio.run(_new_org(factory, "Other"))

        async def run():
            async with factory() as db:
                case = Case(
                    org_id=org,
                    case_number="CASE-1",
                    title="Review",
                    status="OPEN",
                    priority="HIGH",
                    source="test",
                )
                other_case = Case(
                    org_id=other_org,
                    case_number="CASE-2",
                    title="Other",
                    status="OPEN",
                    priority="HIGH",
                    source="test",
                )
                db.add_all([case, other_case])
                await db.flush()
                envelope = _alert_envelope(org, risk=70.0)
                first = await mm.record_monitoring_from_envelope(db, envelope)
                duplicate = await mm.record_monitoring_from_envelope(db, envelope)
                tx = await mm.record_monitoring_from_envelope(db, _tx_envelope(org))
                state = await mm.get_entity_state(db, org, "ACCOUNT", "ACC-1")
                linked = await mm.link_case_to_entity(
                    db,
                    state,
                    case_id=case.id,
                    actor_id="analyst-1",
                    reason="manual review",
                )
                with pytest.raises(LookupError):
                    await mm.link_case_to_entity(
                        db,
                        state,
                        case_id=other_case.id,
                        actor_id="analyst-1",
                    )
                await db.commit()
                return first, duplicate, tx, linked, state.id

        first, duplicate, tx, linked, state_id = asyncio.run(run())
        assert first["appended"] == 1
        assert duplicate["duplicates"] == 1
        # Sender and receiver accounts each get a TRANSACTION evidence row.
        assert tx["appended"] == 2
        assert linked["changed"] is True

        async def reload():
            async with factory() as db:
                state = await db.get(MuleEntityState, state_id)
                evidence = await mm.list_entity_evidence(db, org, "ACCOUNT", "ACC-1")
                audits = (
                    await db.execute(
                        select(AuditEvent.action).where(AuditEvent.org_id == org)
                    )
                ).scalars().all()
                return state, evidence, audits

        state, evidence, audits = asyncio.run(reload())
        assert state.case_id is not None
        assert state.monitoring_state in {"MONITORED", "SUSPICIOUS", "HIGH_RISK"}
        assert [e.evidence_type for e in evidence].count("ALERT") == 1
        assert "TRANSACTION" in [e.evidence_type for e in evidence]
        assert "CASE_LINK" in [e.evidence_type for e in evidence]
        assert "MULE_CASE_LINKED" in audits
    finally:
        asyncio.run(engine.dispose())


def test_monitoring_routes_fail_closed_when_disabled(monkeypatch):
    from app.api.v1 import monitoring as routes

    class FakeAuth:
        org_id = uuid.uuid4()
        role = "ANALYST"
        user = type("User", (), {"id": uuid.uuid4(), "email": "a@example.test"})()

    monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", False)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(routes.get_monitoring_status(FakeAuth(), db=None))
    assert exc_info.value.status_code == 503
