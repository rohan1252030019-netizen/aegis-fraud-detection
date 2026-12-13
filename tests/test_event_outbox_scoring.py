"""v3 Phase 1b scoring producers: realtime and batch persistence paths."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.api.v1.ml_live import (  # noqa: E402
    _persist_batch_flagged_events,
    _persist_scored_event,
)
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events.outbox import envelope_from_row  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.ml_scored_event import MlScoredEvent  # noqa: E402
from app.models.user import Organization  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'scoring_events.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _new_org(factory) -> uuid.UUID:
    async def run():
        async with factory() as db:
            org = Organization(name="Bank", slug=f"bank-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            return org.id

    return asyncio.run(run())


def _rows(factory, model):
    async def run():
        async with factory() as db:
            return (await db.execute(select(model))).scalars().all()

    return asyncio.run(run())


def _scored_event(org_id, *, event_id=None) -> MlScoredEvent:
    return MlScoredEvent(
        id=event_id or uuid.uuid4(),
        org_id=str(org_id),
        dataset="baf",
        mode="realtime",
        model_name="xgboost",
        model_version="baf:v2.1.0",
        score=0.91,
        threshold=0.5,
        flagged=True,
        risk_band="HIGH",
        latency_ms=12.0,
        top_reasons_json=[{"feature": "amount", "impact": 0.2}],
        record_summary_json={"dataset": "baf", "mode": "realtime"},
        created_by="investigator-1",
        created_at=datetime.now(UTC),
    )


def _enable_scoring(monkeypatch, enabled: bool = True) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_SCORING_ENABLED", enabled)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INGESTION_ENABLED", True)


def test_realtime_score_persists_row_and_event_together(tmp_path: Path, monkeypatch):
    _enable_scoring(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        event = _scored_event(org_id)

        asyncio.run(
            _persist_scored_event(
                factory, event, org_id=str(org_id), actor_id="investigator-1"
            )
        )

        assert len(_rows(factory, MlScoredEvent)) == 1
        events = _rows(factory, EventOutbox)
        assert len(events) == 1
        row = events[0]
        assert row.event_type == "scoring.event.persisted"
        assert row.aggregate_type == "ml_scored_event"
        assert row.aggregate_id == str(event.id)
        assert row.payload["actor_id"] == "investigator-1"
        assert row.payload["flagged"] is True
        assert str(row.org_id) == str(org_id)
        envelope_from_row(row).validate_against_registry()
    finally:
        asyncio.run(engine.dispose())


def test_realtime_score_events_are_inert_when_scoring_is_off(
    tmp_path: Path, monkeypatch
):
    _enable_scoring(monkeypatch, enabled=False)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        event = _scored_event(org_id)
        asyncio.run(
            _persist_scored_event(
                factory, event, org_id=str(org_id), actor_id="investigator-1"
            )
        )
        assert len(_rows(factory, MlScoredEvent)) == 1
        assert _rows(factory, EventOutbox) == []
    finally:
        asyncio.run(engine.dispose())


def test_a_failed_score_insert_leaves_no_orphan_event(tmp_path: Path, monkeypatch):
    """Both writes share one transaction, so a rejected row rejects the event."""
    _enable_scoring(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        first = _scored_event(org_id)
        asyncio.run(
            _persist_scored_event(
                factory, first, org_id=str(org_id), actor_id="investigator-1"
            )
        )
        assert len(_rows(factory, EventOutbox)) == 1

        # Reusing the primary key makes the commit fail after the event was
        # enqueued: the rollback must take the event with it.
        duplicate = _scored_event(org_id, event_id=first.id)
        asyncio.run(
            _persist_scored_event(
                factory, duplicate, org_id=str(org_id), actor_id="investigator-2"
            )
        )

        assert len(_rows(factory, MlScoredEvent)) == 1
        events = _rows(factory, EventOutbox)
        assert len(events) == 1
        assert events[0].payload["actor_id"] == "investigator-1"
    finally:
        asyncio.run(engine.dispose())


def test_batch_upload_emits_one_digest_keyed_event(tmp_path: Path, monkeypatch):
    _enable_scoring(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        digest = "c" * 64

        kwargs = dict(
            org_id=str(org_id),
            created_by="analyst-4",
            dataset="ibm_aml",
            model_name="xgboost",
            model_version="ibm_aml:v2.1.0",
            threshold=0.5,
            flagged_rows=[
                {"row_index": 3, "score": 0.97, "risk_band": "HIGH"},
                {"row_index": 8, "score": 0.81, "risk_band": "HIGH"},
            ],
            batch_key=digest,
            row_count=1200,
            flagged_count=2,
        )
        asyncio.run(_persist_batch_flagged_events(factory, **kwargs))
        asyncio.run(_persist_batch_flagged_events(factory, **kwargs))  # retry

        # Flagged rows are persisted once per call but the batch event is
        # deduplicated by the upload digest.
        assert len(_rows(factory, MlScoredEvent)) == 4
        events = _rows(factory, EventOutbox)
        assert len(events) == 1
        row = events[0]
        assert row.event_type == "scoring.batch.completed"
        assert row.aggregate_id == digest
        assert row.payload["row_count"] == 1200
        assert row.payload["flagged_count"] == 2
        assert row.payload["actor_id"] == "analyst-4"
        envelope_from_row(row).validate_against_registry()
    finally:
        asyncio.run(engine.dispose())


def test_batch_upload_without_a_digest_keeps_legacy_behaviour(
    tmp_path: Path, monkeypatch
):
    _enable_scoring(monkeypatch, enabled=False)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        asyncio.run(
            _persist_batch_flagged_events(
                factory,
                org_id=str(org_id),
                created_by="analyst-4",
                dataset="baf",
                model_name="m",
                model_version="v",
                threshold=0.5,
                flagged_rows=[{"row_index": 0, "score": 0.99, "risk_band": "HIGH"}],
            )
        )
        assert len(_rows(factory, MlScoredEvent)) == 1
        assert _rows(factory, EventOutbox) == []
    finally:
        asyncio.run(engine.dispose())


def test_event_count_does_not_scale_with_flagged_rows(tmp_path: Path, monkeypatch):
    _enable_scoring(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        asyncio.run(
            _persist_batch_flagged_events(
                factory,
                org_id=str(org_id),
                created_by="analyst-4",
                dataset="paysim",
                model_name="m",
                model_version="v",
                threshold=0.5,
                flagged_rows=[
                    {"row_index": i, "score": 0.9, "risk_band": "HIGH"}
                    for i in range(400)
                ],
                batch_key="d" * 64,
                row_count=5000,
                flagged_count=400,
            )
        )

        async def count_events():
            async with factory() as db:
                return int(
                    (
                        await db.execute(
                            select(func.count()).select_from(EventOutbox)
                        )
                    ).scalar_one()
                )

        assert asyncio.run(count_events()) == 1
        assert len(_rows(factory, MlScoredEvent)) == 400
    finally:
        asyncio.run(engine.dispose())
