"""Phase 5/6: continuous event-driven ML fast/deep path (SQLite/unit).

Uses a fake async ML client to verify idempotent decision persistence, review
alerts, deep-investigation triggers, sanitized summaries and graceful handling
of ML outages. No live ML service or production decision is claimed.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope, consume_outbox, enqueue_event  # noqa: E402
from app.models.audit import Alert  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.continuous_ml import ContinuousMlDecision  # noqa: E402
from app.models.event import EventDeadLetter, EventOutbox, EventProcessed  # noqa: E402
from app.models.job import InvestigationJobRecord  # noqa: E402
from app.models.ml_scored_event import MlScoredEvent  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import continuous_ml as cml  # noqa: E402
from app.services.ml_client import MLServiceUnavailableError  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'continuous_ml.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "MlBank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def _enable(monkeypatch, **overrides):
    defaults = {
        "CONTINUOUS_ML_ENABLED": True,
        "CONTINUOUS_ML_DATASET": "paysim",
        "CONTINUOUS_ML_ALERT_ENABLED": False,
        "CONTINUOUS_ML_ALERT_THRESHOLD": 60.0,
        "CONTINUOUS_ML_DEEP_ENABLED": False,
        "CONTINUOUS_ML_DEEP_THRESHOLD": 80.0,
        "EVENT_OUTBOX_ENABLED": True,
        "EVENT_OUTBOX_ALERT_ENABLED": True,
        "EVENT_OUTBOX_SCORING_ENABLED": True,
        "EVENT_OUTBOX_INVESTIGATION_ENABLED": True,
        "EXECUTION_BACKEND": "local",
    }
    defaults.update(overrides)
    for key, value in defaults.items():
        monkeypatch.setattr(settings, key, value)


def _tx_envelope(org_id, tx_id: str = "TX-CML-1", **payload_overrides):
    occurred = datetime.now(timezone.utc)
    payload = {
        "transaction_id": tx_id,
        "sender_account_id": "ACC-SRC-1",
        "receiver_account_id": "ACC-DST-1",
        "amount": 987.65,
        "currency": "USD",
        "occurred_at": occurred.isoformat(),
        "source": "stream",
        "channel": "mobile",
        "customer_note": "must-not-be-copied-into-summary",
    }
    payload.update(payload_overrides)
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id="ACC-SRC-1",
        occurred_at=occurred,
        payload=payload,
    )


class FakeMlClient:
    def __init__(self, *, score=0.91, error=None):
        self.calls: list[dict] = []
        self.score = score
        self.error = error

    async def score_transaction(
        self, *, record, dataset, mode="realtime", top_k=5, explain=True, **kwargs
    ):
        self.calls.append(
            {
                "dataset": dataset,
                "mode": mode,
                "explain": explain,
                "record": record,
            }
        )
        if self.error is not None:
            raise self.error
        return {
            "fraud_score": self.score,
            "threshold": 0.5,
            "flagged": self.score >= 0.5,
            "risk_band": "CRITICAL" if self.score >= 0.8 else "MEDIUM",
            "model_name": "lightgbm",
            "model_version": "paysim:lightgbm:v-test",
            "top_reasons": [
                {"feature": "full_drain_flag", "value": 1, "shap_impact": 0.42}
            ],
        }


def test_continuous_ml_scores_alerts_and_sanitizes_output(tmp_path: Path, monkeypatch):
    _enable(
        monkeypatch,
        CONTINUOUS_ML_ALERT_ENABLED=True,
        CONTINUOUS_ML_ALERT_THRESHOLD=60.0,
    )
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory))
        fake = FakeMlClient(score=0.93)
        monkeypatch.setattr(cml, "get_ml_client", lambda: fake)

        envelope = _tx_envelope(org_id)

        async def seed():
            async with factory() as db:
                assert await enqueue_event(db, envelope) is not None
                await db.commit()

        asyncio.run(seed())

        async def consume():
            result = await consume_outbox(
                factory,
                limit=50,
                org_id=str(org_id),
                max_attempts=3,
                retry_base_seconds=0.1,
            )
            return result

        asyncio.run(consume())
        assert len(fake.calls) == 1
        assert fake.calls[0]["dataset"] == "paysim"

        async def inspect():
            async with factory() as db:
                decisions = (
                    await db.execute(
                        select(ContinuousMlDecision).where(
                            ContinuousMlDecision.org_id == org_id
                        )
                    )
                ).scalars().all()
                assert len(decisions) == 1
                decision = decisions[0]
                assert decision.status == "SCORED"
                assert decision.event_id == str(envelope.event_id)
                assert decision.score == 0.93 and decision.flagged is True
                assert decision.risk_band == "CRITICAL"
                assert decision.alert_id is not None
                assert decision.ml_scored_event_id is not None
                assert decision.latency_ms >= 0.0

                scored = (
                    await db.execute(select(MlScoredEvent))
                ).scalars().all()
                assert len(scored) == 1
                assert scored[0].mode == "stream"
                assert scored[0].org_id == str(org_id)
                assert scored[0].score == 0.93
                # Only whitelisted operational fields; customer_note is dropped.
                assert scored[0].record_summary_json["transaction_id"] == "TX-CML-1"
                assert "customer_note" not in scored[0].record_summary_json
                assert "customer_note" not in str(decision_to_dict(decision))

                alert = await db.get(Alert, decision.alert_id)
                assert alert is not None
                assert alert.alert_type == "CONTINUOUS_ML_TRANSACTION_RISK"
                assert alert.entity_id == "ACC-SRC-1"
                assert alert.status == "NEW"

                processed = (
                    await db.execute(
                        select(EventProcessed).where(
                            EventProcessed.event_id == envelope.event_uuid
                        )
                    )
                ).scalar_one_or_none()
                assert processed is not None
                dead = (
                    await db.execute(select(EventDeadLetter))
                ).scalars().all()
                assert dead == []
                audit_actions = {
                    row.action
                    for row in (
                        await db.execute(
                            select(AuditEvent).where(AuditEvent.org_id == org_id)
                        )
                    ).scalars().all()
                }
                assert "CONTINUOUS_ML_ALERT_RAISED" in audit_actions

                # Re-applying the same validated envelope is idempotent.
                again = await cml.score_transaction_event_from_envelope(db, envelope)
                await db.commit()
                assert again is not None and again.id == decision.id
                assert len(fake.calls) == 1
                count = (
                    await db.execute(
                        select(func.count()).select_from(ContinuousMlDecision)
                    )
                ).scalar_one()
                assert count == 1
                alert_count = (
                    await db.execute(select(func.count()).select_from(Alert))
                ).scalar_one()
                assert alert_count == 1

                status = await cml.continuous_ml_status(db, org_id)
                assert status["status"] == "OPERATIONAL"
                assert status["total_decisions"] == 1
                assert status["flagged"] == 1
                assert status["alerts_created"] == 1
                assert status["synthetic_dataset"] is True
                listed = await cml.list_decisions(db, org_id)
                assert len(listed) == 1
                assert cml.decision_to_dict(listed[0])["status"] == "SCORED"
                return decision

        decision = asyncio.run(inspect())
        # Second consumer pass has no new transaction decision.
        asyncio.run(consume())
        assert len(fake.calls) == 1
        assert decision is not None
    finally:
        asyncio.run(engine.dispose())


def test_continuous_ml_deep_trigger_and_idempotency(tmp_path: Path, monkeypatch):
    _enable(
        monkeypatch,
        CONTINUOUS_ML_DEEP_ENABLED=True,
        CONTINUOUS_ML_DEEP_THRESHOLD=80.0,
    )
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory, "DeepBank"))
        fake = FakeMlClient(score=0.97)
        monkeypatch.setattr(cml, "get_ml_client", lambda: fake)
        envelope = _tx_envelope(org_id, tx_id="TX-DEEP-1")

        async def run():
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.commit()
            await consume_outbox(factory, limit=20, org_id=str(org_id), max_attempts=2)
            async with factory() as db:
                decision = (
                    await db.execute(
                        select(ContinuousMlDecision).where(
                            ContinuousMlDecision.org_id == org_id
                        )
                    )
                ).scalar_one()
                assert decision.status == "SCORED"
                assert decision.deep_job_id is not None
                jobs = (
                    await db.execute(
                        select(InvestigationJobRecord).where(
                            InvestigationJobRecord.org_id == org_id
                        )
                    )
                ).scalars().all()
                assert len(jobs) == 1
                assert jobs[0].job_id == decision.deep_job_id
                assert jobs[0].idempotency_key == f"continuous-ml:{envelope.event_id}"
                assert jobs[0].status == "PENDING"
                # Re-applying must not create a second job.
                await cml.score_transaction_event_from_envelope(db, envelope)
                await db.commit()
                jobs2 = (
                    await db.execute(
                        select(InvestigationJobRecord).where(
                            InvestigationJobRecord.org_id == org_id
                        )
                    )
                ).scalars().all()
                assert len(jobs2) == 1

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_continuous_ml_outage_does_not_dead_letter_transaction(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory, "OutageBank"))
        fake = FakeMlClient(error=MLServiceUnavailableError("ml-service unreachable at http://x"))
        monkeypatch.setattr(cml, "get_ml_client", lambda: fake)
        envelope = _tx_envelope(org_id, tx_id="TX-OUTAGE-1")

        async def run():
            async with factory() as db:
                row = await enqueue_event(db, envelope)
                assert row is not None
                await db.commit()
            result = await consume_outbox(
                factory,
                limit=20,
                org_id=str(org_id),
                max_attempts=2,
                retry_base_seconds=0.1,
            )
            assert result.dead_lettered == 0
            async with factory() as db:
                decision = (
                    await db.execute(
                        select(ContinuousMlDecision).where(
                            ContinuousMlDecision.org_id == org_id
                        )
                    )
                ).scalar_one()
                assert decision.status == "UNAVAILABLE"
                assert decision.score is None
                assert decision.error is not None and "MLServiceUnavailableError" in decision.error
                outbox = await db.get(EventOutbox, envelope.event_uuid)
                assert outbox is not None and outbox.status == "PUBLISHED"
                processed = await db.get(EventProcessed, envelope.event_uuid)
                assert processed is not None
                dead = (await db.execute(select(EventDeadLetter))).scalars().all()
                assert dead == []
                # The uploaded payload is never copied into the error text.
                assert "customer_note" not in (decision.error or "")
                assert "must-not-be-copied" not in (decision.error or "")

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_alert_failure_does_not_hide_persisted_score(tmp_path: Path, monkeypatch):
    _enable(
        monkeypatch,
        CONTINUOUS_ML_ALERT_ENABLED=True,
        CONTINUOUS_ML_ALERT_THRESHOLD=60.0,
    )
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory, "AlertFailBank"))
        fake = FakeMlClient(score=0.88)
        monkeypatch.setattr(cml, "get_ml_client", lambda: fake)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("alert store failed")

        monkeypatch.setattr(cml, "_create_review_alert", _boom)
        envelope = _tx_envelope(org_id, tx_id="TX-ALERTFAIL-1")

        async def run():
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.commit()
            await consume_outbox(
                factory, limit=20, org_id=str(org_id), max_attempts=2, retry_base_seconds=0.1
            )
            async with factory() as db:
                decision = (
                    await db.execute(
                        select(ContinuousMlDecision).where(
                            ContinuousMlDecision.org_id == org_id
                        )
                    )
                ).scalar_one()
                assert decision.status == "SCORED"
                assert decision.score == 0.88
                assert decision.alert_id is None
                assert decision.error is not None
                assert "alert_failed:RuntimeError" in decision.error
                scored = (await db.execute(select(MlScoredEvent))).scalars().all()
                assert len(scored) == 1
                outbox = await db.get(EventOutbox, envelope.event_uuid)
                assert outbox is not None and outbox.status == "PUBLISHED"

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def decision_to_dict(decision: ContinuousMlDecision) -> dict:
    return cml.decision_to_dict(decision)
