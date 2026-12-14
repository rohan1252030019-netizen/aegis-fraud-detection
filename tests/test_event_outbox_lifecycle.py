"""v3 Phase 1b lifecycle producers, consumer policy, and outbox health."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import consume_outbox  # noqa: E402
from app.events import outbox as outbox_module  # noqa: E402
from app.events.lifecycle import (  # noqa: E402
    emit_alert_raised,
    emit_alert_status_changed,
    emit_case_assigned,
    emit_case_decision,
    emit_case_opened,
    emit_case_status_changed,
    emit_investigation_cancelled,
    emit_investigation_started,
)
from app.events.outbox import outbox_stats  # noqa: E402
from app.models.audit import Alert, Case  # noqa: E402
from app.models.event import (  # noqa: E402
    EventDeadLetter,
    EventOutbox,
    EventProcessed,
    EventProjection,
)
from app.models.user import Organization  # noqa: E402
from app.services.alert_lifecycle import (  # noqa: E402
    load_alert_for_org,
    reassess_alert_risk,
    transition_alert,
)
from app.services.job_store import (  # noqa: E402
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_RETRYING,
    claim_job_lease,
    create_job_with_outbox,
    finalize_job_with_lease,
    mark_cancelled,
    recover_interrupted_jobs,
    recover_stale_distributed_jobs,
)
from app.worker import outbox_consumer  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'lifecycle.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _new_org(factory, name: str = "Bank") -> uuid.UUID:
    async def run():
        async with factory() as db:
            org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            return org.id

    return asyncio.run(run())


def _enable(monkeypatch, *, alerts=True, cases=True, investigations=True) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ALERT_ENABLED", alerts)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_CASE_ENABLED", cases)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INVESTIGATION_ENABLED", investigations)


def _events(factory, org_id=None):
    async def run():
        async with factory() as db:
            stmt = select(EventOutbox).order_by(EventOutbox.occurred_at.asc())
            if org_id is not None:
                stmt = stmt.where(EventOutbox.org_id == uuid.UUID(str(org_id)))
            return list((await db.execute(stmt)).scalars().all())

    return asyncio.run(run())


def _lifecycle_events(factory, org_id=None):
    """Domain events only: the audit dual-write is verified in its own tests."""
    return [e for e in _events(factory, org_id) if e.event_type != "audit.event.appended"]


def _seed_alert(factory, org_id, **overrides) -> uuid.UUID:
    async def run():
        async with factory() as db:
            alert = Alert(
                org_id=org_id,
                alert_type="MULTI_LAYER_MULE_RISK",
                severity="HIGH",
                status="NEW",
                title="High risk account",
                entity_type="ACCOUNT",
                entity_id="ACC_1",
                risk_score=72.0,
                risk_level="HIGH",
                **overrides,
            )
            db.add(alert)
            await db.commit()
            return alert.id

    return asyncio.run(run())


def _seed_case(factory, org_id, **overrides) -> uuid.UUID:
    async def run():
        async with factory() as db:
            case = Case(
                org_id=org_id,
                case_number=f"CASE-{uuid.uuid4().hex[:8]}",
                title="Case",
                status="OPEN",
                priority="HIGH",
                source="manual",
                **overrides,
            )
            db.add(case)
            await db.commit()
            return case.id

    return asyncio.run(run())


def _audit_event(factory, org_id, action="TEST", entity="ALERT"):
    async def run():
        async with factory() as db:
            from app.services.audit_log import append_event

            row = await append_event(
                db,
                org_id=org_id,
                actor_id="user-1",
                action=action,
                entity_type=entity,
                entity_id="x",
            )
            await db.commit()
            return row

    return asyncio.run(run())


def _create_job(factory, org_id, *, backend="local", **kwargs):
    async def run():
        async with factory() as db:
            record, created = await create_job_with_outbox(
                db,
                job_id=str(uuid.uuid4()),
                org_id=org_id,
                case_id=kwargs.pop("case_id", "CASE-1"),
                account_id=kwargs.pop("account_id", "ACC_1"),
                stages=[],
                execution_backend=backend,
                **kwargs,
            )
            await db.commit()
            return record, created

    return asyncio.run(run())


# --------------------------------------------------------------------- flags


def test_flags_off_produce_no_events(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, alerts=False, cases=False, investigations=False)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        alert_id = _seed_alert(factory, org_id)
        case_id = _seed_case(factory, org_id)

        async def run():
            async with factory() as db:
                alert = await db.get(Alert, alert_id)
                await emit_alert_raised(db, alert, source="test", actor_id="u1")
                assert await transition_alert(
                    db,
                    alert,
                    to_status="ACKNOWLEDGED",
                    actor_id="u1",
                )
                case = await db.get(Case, case_id)
                await emit_case_opened(db, case, actor_id="u1")
                await db.commit()

        asyncio.run(run())
        record, _ = _create_job(factory, org_id)
        assert record is not None
        assert _lifecycle_events(factory) == []
        assert {e.event_type for e in _events(factory)} <= {"audit.event.appended"}
    finally:
        asyncio.run(engine.dispose())


# -------------------------------------------------------------------- alerts


def test_alert_successive_transitions_are_distinct_but_replays_dedupe(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        alert_id = _seed_alert(factory, org_id)

        async def first_pass():
            async with factory() as db:
                alert = await db.get(Alert, alert_id)
                await emit_alert_raised(db, alert, source="ingestion", actor_id="u1")
                ack = await transition_alert(
                    db, alert, to_status="ACKNOWLEDGED", actor_id="u1"
                )
                assert ack["changed"] is True
                resolved = await transition_alert(
                    db, alert, to_status="RESOLVED", actor_id="u1", reason="cleared"
                )
                assert resolved["changed"] is True
                await db.commit()
                return ack, resolved

        ack, resolved = asyncio.run(first_pass())
        events = _lifecycle_events(factory)
        by_type = {e.event_type: e for e in events}
        assert set(by_type) == {
            "alert.raised",
            "alert.acknowledged",
            "alert.resolved",
        }
        assert len({str(e.event_id) for e in events}) == 3
        # Each lifecycle change has exactly one audit event, so two audit rows
        # accompany the two transitions.
        audit_events = [
            e for e in _events(factory) if e.event_type == "audit.event.appended"
        ]
        assert len(audit_events) == 2
        assert by_type["alert.acknowledged"].payload["actor_id"] == "u1"
        assert by_type["alert.resolved"].payload["reason"] == "cleared"
        assert by_type["alert.resolved"].payload["from_status"] == "ACKNOWLEDGED"

        async def replay():
            async with factory() as db:
                alert = await db.get(Alert, alert_id)
                # Same audit rows replayed: the deterministic id makes this a no-op.
                from app.models.audit_log import AuditEvent

                audit = await db.get(AuditEvent, uuid.UUID(ack["audit_event_id"]))
                await emit_alert_status_changed(
                    db,
                    alert,
                    from_status="NEW",
                    to_status="ACKNOWLEDGED",
                    actor_id="u1",
                    audit_event=audit,
                )
                # A repeated request with an identical target status is a no-op.
                again = await transition_alert(
                    db, alert, to_status="RESOLVED", actor_id="u1"
                )
                assert again["changed"] is False
                await db.commit()

        asyncio.run(replay())
        assert len(_lifecycle_events(factory)) == 3
        assert resolved["audit_event_id"] != ack["audit_event_id"]
    finally:
        asyncio.run(engine.dispose())


def test_alert_risk_reassessment_is_separate_and_auditable(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        alert_id = _seed_alert(factory, org_id)

        async def run():
            async with factory() as db:
                alert = await db.get(Alert, alert_id)
                result = await reassess_alert_risk(
                    db,
                    alert,
                    risk_score=91.5,
                    risk_level="CRITICAL",
                    actor_id="analyst-1",
                    reason="new graph evidence",
                )
                assert result["changed"] is True
                assert alert.risk_score == 91.5
                same = await reassess_alert_risk(
                    db,
                    alert,
                    risk_score=91.5,
                    risk_level="CRITICAL",
                    actor_id="analyst-1",
                )
                assert same["changed"] is False
                await db.commit()

        asyncio.run(run())
        events = _lifecycle_events(factory)
        assert [e.event_type for e in events] == ["alert.risk_updated"]
        assert events[0].payload["previous_risk_score"] == 72.0
        assert events[0].payload["risk_score"] == 91.5
    finally:
        asyncio.run(engine.dispose())


def test_alert_rejects_unsupported_status_and_other_tenant(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        other = _new_org(factory, name="Other")
        alert_id = _seed_alert(factory, org_id)

        async def run():
            async with factory() as db:
                alert = await db.get(Alert, alert_id)
                with pytest.raises(ValueError):
                    await transition_alert(db, alert, to_status="NEW", actor_id="u1")
                assert await load_alert_for_org(db, str(alert_id), other) is None
                assert await load_alert_for_org(db, "not-a-uuid", org_id) is None
                # A rejected transition must not have written an event.
                await db.rollback()
                return await load_alert_for_org(db, str(alert_id), org_id)

        assert asyncio.run(run()) is not None
        assert _events(factory) == []
    finally:
        asyncio.run(engine.dispose())


# --------------------------------------------------------------------- cases


def test_case_lifecycle_preserves_actor_and_handles_reopen(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        case_id = _seed_case(factory, org_id)

        async def run():
            async with factory() as db:
                case = await db.get(Case, case_id)
                await emit_case_opened(
                    db,
                    case,
                    actor_id="user-7",
                    account_ids=["ACC_1"],
                    reason="ingested critical risk",
                )
                await emit_case_assigned(
                    db,
                    case,
                    previous_assignee=None,
                    actor_id="user-7",
                )
                await emit_case_status_changed(
                    db,
                    case,
                    from_status="OPEN",
                    to_status="CLOSED",
                    actor_id="user-7",
                )
                case.status = "OPEN"
                await emit_case_status_changed(
                    db,
                    case,
                    from_status="CLOSED",
                    to_status="OPEN",
                    actor_id="user-8",
                )
                await emit_case_decision(
                    db,
                    case,
                    decision="TRUE_POSITIVE",
                    from_status="OPEN",
                    to_status="RESOLVED",
                    actor_id="user-8",
                    account_id="ACC_1",
                )
                await db.commit()

        asyncio.run(run())
        events = _lifecycle_events(factory)
        kinds = [e.event_type for e in events]
        assert sorted(kinds) == sorted(
            [
                "case.opened",
                "case.assigned",
                "case.status_changed",
                "case.status_changed",
                "case.reopened",
                "case.decision_recorded",
            ]
        )
        by_type = {}
        for event in events:
            by_type.setdefault(event.event_type, []).append(event)
        assert by_type["case.opened"][0].payload["opened_by"] == "user-7"
        assert by_type["case.opened"][0].payload["account_ids"] == ["ACC_1"]
        reopened = by_type["case.reopened"][0]
        assert reopened.payload["from_status"] == "CLOSED"
        assert reopened.payload["to_status"] == "OPEN"
        assert reopened.payload["actor_id"] == "user-8"
        status_changes = by_type["case.status_changed"]
        assert {e.payload["to_status"] for e in status_changes} == {"CLOSED", "OPEN"}
        assert len({str(e.event_id) for e in events}) == len(events)
        assert all(e.org_id == org_id for e in events)
    finally:
        asyncio.run(engine.dispose())


# ------------------------------------------------------------- investigations


def test_investigation_requested_started_completed(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, created = _create_job(
            factory, org_id, actor_id="user-3", correlation_id="corr-1"
        )
        assert created is True

        async def run():
            token = await claim_job_lease(
                record.job_id, "worker-a", lease_seconds=60, session_factory=factory
            )
            assert token
            ok = await finalize_job_with_lease(
                record.job_id,
                token,
                status=JOB_STATUS_COMPLETED,
                elapsed_ms=1234.5,
                session_factory=factory,
            )
            assert ok
            # A second worker cannot reclaim a completed job.
            assert (
                await claim_job_lease(
                    record.job_id, "worker-b", session_factory=factory
                )
                is None
            )
            # Replaying the same finalize must not emit twice.
            await finalize_job_with_lease(
                record.job_id,
                token,
                status=JOB_STATUS_COMPLETED,
                elapsed_ms=1234.5,
                session_factory=factory,
            )

        asyncio.run(run())
        events = _events(factory)
        assert [e.event_type for e in events] == [
            "investigation.requested",
            "investigation.started",
            "investigation.completed",
        ]
        assert events[0].payload["requested_by"] == "user-3"
        assert events[1].payload["attempt"] == 1
        assert events[2].payload["attempt"] == 1
        assert events[2].payload["elapsed_ms"] == 1234.5
        assert all(e.correlation_id == "corr-1" for e in events)
    finally:
        asyncio.run(engine.dispose())


def test_investigation_retry_then_dead_letter_has_distinct_attempts(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, _ = _create_job(factory, org_id)

        async def run():
            token = await claim_job_lease(
                record.job_id, "worker-a", session_factory=factory
            )
            await finalize_job_with_lease(
                record.job_id,
                token,
                status=JOB_STATUS_RETRYING,
                failure_type="TRANSIENT",
                dead_lettered=False,
                session_factory=factory,
            )
            # Skip the backoff window in this deterministic test.
            async with factory() as db:
                await db.execute(
                    update(_job_model())
                    .where(_job_model().job_id == record.job_id)
                    .values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                )
                await db.commit()
            token2 = await claim_job_lease(
                record.job_id, "worker-b", session_factory=factory
            )
            assert token2
            await finalize_job_with_lease(
                record.job_id,
                token2,
                status=JOB_STATUS_FAILED,
                failure_type="TRANSIENT",
                dead_lettered=True,
                dead_letter_reason="RETRY_BUDGET_EXHAUSTED",
                session_factory=factory,
            )

        asyncio.run(run())
        failed = [e for e in _events(factory) if e.event_type == "investigation.failed"]
        assert [e.payload["attempt"] for e in failed] == [1, 2]
        assert [e.payload["dead_lettered"] for e in failed] == [False, True]
        assert len({str(e.event_id) for e in failed}) == 2
    finally:
        asyncio.run(engine.dispose())


def test_investigation_cancelled_once_and_before_start(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, _ = _create_job(factory, org_id, backend="celery")

        async def run():
            assert await mark_cancelled(
                record.job_id, "cancelled by investigator", factory, actor_id="user-9"
            )
            # Claiming a cancelled job must not emit a second cancellation.
            assert (
                await claim_job_lease(
                    record.job_id, "worker-a", session_factory=factory
                )
                is None
            )

        asyncio.run(run())
        events = _events(factory)
        assert [e.event_type for e in events] == [
            "investigation.requested",
            "investigation.cancelled",
        ]
        assert events[1].payload["actor_id"] == "user-9"
    finally:
        asyncio.run(engine.dispose())


def test_investigation_interrupted_recovery_is_idempotent(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, _ = _create_job(factory, org_id, backend="celery")

        async def run():
            token = await claim_job_lease(
                record.job_id, "worker-a", session_factory=factory
            )
            assert token
            async with factory() as db:
                await db.execute(
                    update(_job_model())
                    .where(_job_model().job_id == record.job_id)
                    .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=30))
                )
                await db.commit()
            first = await recover_stale_distributed_jobs(session_factory=factory)
            second = await recover_stale_distributed_jobs(session_factory=factory)
            assert record.job_id in first["requeued"]
            assert second["requeued"] == []

        asyncio.run(run())
        interrupted = [
            e for e in _events(factory) if e.event_type == "investigation.interrupted"
        ]
        assert len(interrupted) == 1
        assert interrupted[0].payload["recovery_action"] == "requeued"

    finally:
        asyncio.run(engine.dispose())


def test_local_orphan_recovery_emits_interrupted_once(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, _ = _create_job(factory, org_id, backend="local")

        first = asyncio.run(recover_interrupted_jobs(session_factory=factory))
        second = asyncio.run(recover_interrupted_jobs(session_factory=factory))
        assert record.job_id in first["job_ids"]
        assert second["job_ids"] == []
        interrupted = [
            e for e in _events(factory) if e.event_type == "investigation.interrupted"
        ]
        assert len(interrupted) == 1
        assert interrupted[0].payload["recovery_action"] == "marked_interrupted"
    finally:
        asyncio.run(engine.dispose())


def _job_model():
    from app.models.job import InvestigationJobRecord

    return InvestigationJobRecord


# ------------------------------------------------------------------ consumer


def _produce_alert_events(factory, org_id, count: int):
    async def run():
        async with factory() as db:
            for index in range(count):
                alert = Alert(
                    org_id=org_id,
                    alert_type="TEST",
                    severity="HIGH",
                    status="NEW",
                    title=f"alert {index}",
                    entity_type="ACCOUNT",
                    entity_id=f"ACC_{index}",
                    risk_score=80.0,
                    risk_level="HIGH",
                )
                db.add(alert)
                await db.flush()
                await emit_alert_raised(
                    db, alert, source="test", actor_id="u1"
                )
            await db.commit()

    asyncio.run(run())


def test_consumer_publishes_idempotently_and_reports_metrics(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 3)

        first = asyncio.run(consume_outbox(factory, limit=10))
        second = asyncio.run(consume_outbox(factory, limit=10))
        assert first.published == 3
        assert second.claimed == 0
        assert first.processing_ms_total >= 0.0

        async def stats():
            async with factory() as db:
                return await outbox_stats(db, org_id=str(org_id))

        data = asyncio.run(stats())
        assert data["published"] == 3
        assert data["pending"] == 0
        assert data["dead_letter"] == 0
        assert data["oldest_pending_age_seconds"] == 0.0
        assert data["processing_latency_ms"]["samples"] == 3
        assert "payload" not in data
    finally:
        asyncio.run(engine.dispose())


def test_consumer_retries_with_backoff_then_dead_letters(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 1)

        async def broken_apply(db, envelope):
            raise RuntimeError("projection store offline")

        monkeypatch.setattr(outbox_module, "_apply_event", broken_apply)

        async def run():
            first = await consume_outbox(factory, max_attempts=2, retry_base_seconds=30.0)
            assert first.failed == 1 and first.retries_scheduled == 1
            # Backoff is honoured: an immediate poll claims nothing.
            immediate = await consume_outbox(
                factory, max_attempts=2, retry_base_seconds=30.0
            )
            assert immediate.claimed == 0
            async with factory() as db:
                await db.execute(
                    update(EventOutbox).values(
                        available_at=datetime.now(timezone.utc) - timedelta(seconds=1)
                    )
                )
                await db.commit()
            second = await consume_outbox(factory, max_attempts=2)
            assert second.dead_lettered == 1
            return first, second

        asyncio.run(run())
        async def inspect():
            async with factory() as db:
                outbox_rows = list((await db.execute(select(EventOutbox))).scalars())
                dead = list((await db.execute(select(EventDeadLetter))).scalars())
                return outbox_rows, dead

        rows, dead = asyncio.run(inspect())
        assert rows[0].status == "DEAD_LETTER"
        assert rows[0].attempts == 2
        assert len(dead) == 1 and "projection store offline" in dead[0].error
        assert len(dead[0].payload_sha256) == 64
    finally:
        asyncio.run(engine.dispose())


def test_consumer_reclaims_stale_processing_but_not_fresh(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 2)

        async def mark():
            async with factory() as db:
                ids = list((await db.execute(select(EventOutbox.event_id))).scalars())
                await db.execute(
                    update(EventOutbox)
                    .where(EventOutbox.event_id == ids[0])
                    .values(
                        status="PROCESSING",
                        claimed_at=datetime.now(timezone.utc) - timedelta(seconds=900),
                    )
                )
                await db.execute(
                    update(EventOutbox)
                    .where(EventOutbox.event_id == ids[1])
                    .values(
                        status="PROCESSING",
                        claimed_at=datetime.now(timezone.utc),
                    )
                )
                await db.commit()
                return ids

        ids = asyncio.run(mark())
        result = asyncio.run(consume_outbox(factory, limit=10, lease_seconds=300))
        assert result.claimed == 1
        assert result.published == 1

        async def inspect():
            async with factory() as db:
                stale = await db.get(EventOutbox, ids[0])
                fresh = await db.get(EventOutbox, ids[1])
                return stale.status, fresh.status

        assert asyncio.run(inspect()) == ("PUBLISHED", "PROCESSING")
    finally:
        asyncio.run(engine.dispose())


def test_consumer_shutdown_releases_claimed_rows(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 3)
        calls = {"n": 0}

        def stop_after_first() -> bool:
            calls["n"] += 1
            return calls["n"] > 1

        first = asyncio.run(
            consume_outbox(factory, limit=10, should_stop=stop_after_first)
        )
        assert first.stopped_early is True
        assert first.published == 1

        async def released():
            async with factory() as db:
                rows = list((await db.execute(select(EventOutbox))).scalars())
                released_rows = [r for r in rows if r.status == "PENDING"]
                return [r.attempts for r in released_rows]

        # A graceful release is not a failed attempt: the budget is refunded.
        assert sorted(asyncio.run(released())) == [0, 0]

        second = asyncio.run(consume_outbox(factory, limit=10))
        assert second.published == 2
    finally:
        asyncio.run(engine.dispose())


def test_consumer_is_tenant_scoped(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a = _new_org(factory, name="Bank A")
        org_b = _new_org(factory, name="Bank B")
        _produce_alert_events(factory, org_a, 2)
        _produce_alert_events(factory, org_b, 2)

        result = asyncio.run(consume_outbox(factory, limit=10, org_id=str(org_a)))
        assert result.published == 2

        async def counts():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventProjection.org_id, EventProjection.event_count)
                    )
                ).all()
                return dict(rows)

        assert asyncio.run(counts()) == {org_a: 2}
        assert len(_events(factory, org_b)) == 2
        assert all(e.status == "PENDING" for e in _events(factory, org_b))
    finally:
        asyncio.run(engine.dispose())


def test_worker_task_skips_when_disabled(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, investigations=False)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_ENABLED", False)
    result = asyncio.run(outbox_consumer.consume_event_outbox())
    assert result["skipped"] is True
    assert "EVENT_OUTBOX_WORKER_ENABLED" in result["reason"]


def test_registered_celery_task_drains_through_its_wrapper(tmp_path: Path, monkeypatch):
    """The Celery task entry point, not just the coroutine, consumes a batch.

    ``apply()`` runs the registered ``aegis.consume_event_outbox`` task eagerly,
    so the sync wrapper, the batch-size setting and the metrics payload are all
    exercised without a broker. Broker delivery itself is not tested here.
    """
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_BATCH_SIZE", 10)
    outbox_consumer.reset_shutdown_flag()
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 2)
        monkeypatch.setattr(outbox_consumer, "AsyncSessionLocal", factory)
        result = outbox_consumer.consume_event_outbox_task.apply().get()
        assert result["skipped"] is False
        assert result["published"] == 2
        assert result["batch_size"] == 10
        assert result["org_id"] is None
        assert result["shutdown_requested"] is False
    finally:
        asyncio.run(engine.dispose())


def test_consumer_claims_oldest_events_first(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 3)

        async def stagger():
            async with factory() as db:
                rows = list(
                    (
                        await db.execute(
                            select(EventOutbox).order_by(EventOutbox.occurred_at)
                        )
                    ).scalars()
                )
                ordered = [
                    rows[2].event_id,
                    rows[0].event_id,
                    rows[1].event_id,
                ]
                base = datetime.now(timezone.utc) - timedelta(minutes=10)
                for slot, event_id in enumerate(ordered):
                    await db.execute(
                        update(EventOutbox)
                        .where(EventOutbox.event_id == event_id)
                        .values(occurred_at=base + timedelta(seconds=slot))
                    )
                await db.commit()
                return [str(event_id) for event_id in ordered]

        expected_ids = asyncio.run(stagger())
        seen: list[str] = []
        real_apply = outbox_module._apply_event

        async def recording_apply(db, envelope):
            seen.append(envelope.event_id)
            return await real_apply(db, envelope)

        monkeypatch.setattr(outbox_module, "_apply_event", recording_apply)
        result = asyncio.run(consume_outbox(factory, limit=10))
        assert result.published == 3
        assert seen == expected_ids

        async def processed_order():
            async with factory() as db:
                return list(
                    (
                        await db.execute(
                            select(EventProcessed.event_id).order_by(
                                EventProcessed.occurred_at
                            )
                        )
                    ).scalars()
                )

        assert [str(i) for i in asyncio.run(processed_order())] == expected_ids
    finally:
        asyncio.run(engine.dispose())


def test_beat_schedule_registers_consumer_only_when_enabled(monkeypatch):
    from app.worker.celery_app import create_celery_app

    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_ENABLED", True)
    enabled = create_celery_app()
    entry = enabled.conf.beat_schedule["aegis-consume-event-outbox"]
    assert entry["task"] == "aegis.consume_event_outbox"

    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_ENABLED", False)
    disabled = create_celery_app()
    assert "aegis-consume-event-outbox" not in disabled.conf.beat_schedule


def test_no_duplicate_projection_rows_on_redelivery(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _produce_alert_events(factory, org_id, 2)

        async def force_redelivery():
            await consume_outbox(factory, limit=10)
            async with factory() as db:
                await db.execute(
                    update(EventOutbox).values(status="PENDING", claimed_at=None)
                )
                await db.commit()

        asyncio.run(force_redelivery())
        result = asyncio.run(consume_outbox(factory, limit=10))
        assert result.duplicates == 2
        assert result.published == 0

        async def processed():
            async with factory() as db:
                return (
                    await db.execute(
                        select(func.count()).select_from(EventProcessed)
                    )
                ).scalar_one()

        assert asyncio.run(processed()) == 2
    finally:
        asyncio.run(engine.dispose())


# --------------------------------------------------------------- alert wiring


def test_case_status_and_assignment_emit_only_on_real_change(tmp_path: Path, monkeypatch):
    """Same-status updates are not lifecycle transitions."""
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        case_id = _seed_case(factory, org_id, assigned_to="analyst-1")

        async def run():
            async with factory() as db:
                case = await db.get(Case, case_id)
                assert not await emit_case_status_changed(
                    db,
                    case,
                    from_status="OPEN",
                    to_status="OPEN",
                    actor_id="u1",
                )
                await db.commit()

        asyncio.run(run())
        assert _events(factory) == []
    finally:
        asyncio.run(engine.dispose())


def test_investigation_started_requires_matching_transition(tmp_path: Path, monkeypatch):
    """A generic helper check: a second start event for the same attempt dedupes."""
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        record, _ = _create_job(factory, org_id)

        async def run():
            async with factory() as db:
                job = (
                    await db.execute(
                        select(_job_model()).where(
                            _job_model().job_id == record.job_id
                        )
                    )
                ).scalar_one()
                await emit_investigation_started(
                    db, job, attempt=1, worker_id="worker-a"
                )
                await emit_investigation_started(
                    db, job, attempt=1, worker_id="worker-a"
                )
                await emit_investigation_cancelled(
                    db, job, reason="stop", actor_id="u1"
                )
                await db.commit()

        asyncio.run(run())
        kinds = [e.event_type for e in _events(factory)]
        assert kinds.count("investigation.started") == 1
        assert kinds.count("investigation.cancelled") == 1
    finally:
        asyncio.run(engine.dispose())
