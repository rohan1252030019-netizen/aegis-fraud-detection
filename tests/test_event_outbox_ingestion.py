"""v3 Phase 1b integration: ingestion batches, rollback, and the pipeline hook."""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events.outbox import envelope_from_row  # noqa: E402
from app.events.policy import BatchEventContext  # noqa: E402
from app.models.audit import IngestionJob  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import ingestion_pipeline  # noqa: E402
from app.services.ingestion import persist_transactions  # noqa: E402


def _make_df(rows: int, *, prefix: str = "TX") -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "transaction_id": f"{prefix}-{i:05d}",
                "sender_account_id": f"ACC_S{i % 4}",
                "receiver_account_id": f"ACC_R{i % 3}",
                "amount": 100.0 + i,
                "currency": "INR",
                "timestamp": f"2026-12-13T10:{i % 60:02d}:00Z",
                "transaction_type": "TRANSFER",
            }
            for i in range(rows)
        ]
    )


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'ingest_events.db').as_posix()}"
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


def _enable(monkeypatch, *, ingestion: bool = True) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INGESTION_ENABLED", ingestion)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_SCORING_ENABLED", True)


def _outbox(factory, org_id=None) -> list[EventOutbox]:
    async def run():
        async with factory() as db:
            stmt = select(EventOutbox).order_by(EventOutbox.created_at)
            if org_id is not None:
                stmt = stmt.where(EventOutbox.org_id == uuid.UUID(str(org_id)))
            return (await db.execute(stmt)).scalars().all()

    return asyncio.run(run())


def _count(factory, model, org_id=None) -> int:
    async def run():
        async with factory() as db:
            stmt = select(func.count()).select_from(model)
            if org_id is not None:
                stmt = stmt.where(model.org_id == uuid.UUID(str(org_id)))
            return int((await db.execute(stmt)).scalar_one())

    return asyncio.run(run())


# --------------------------------------------------------------------- persistence


def test_persist_transactions_emits_one_event_per_batch(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id),
            job_id=str(uuid.uuid4()),
            source="dataframe",
            actor_id="analyst-1",
            max_events=10,
        )

        async def run():
            async with factory() as db:
                meta = await persist_transactions(
                    db,
                    org_id,
                    _make_df(25),
                    batch_size=10,
                    event_context=context,
                )
                await db.commit()
                return meta

        meta = asyncio.run(run())
        assert meta["inserted"] == 25
        assert _count(factory, Transaction) == 25

        events = _outbox(factory)
        assert [e.event_type for e in events] == ["ingestion.batch.persisted"] * 3
        assert [e.payload["batch_index"] for e in events] == [0, 1, 2]
        assert sum(e.payload["rows_inserted"] for e in events) == 25
        for event in events:
            assert str(event.org_id) == str(org_id)
            assert event.aggregate_id == context.job_id
            envelope_from_row(event).validate_against_registry()
        # 25 rows did not become 25 events.
        assert len(events) == 3
    finally:
        asyncio.run(engine.dispose())


def test_rollback_removes_rows_and_events(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        context = BatchEventContext(
            org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
        )

        async def run():
            async with factory() as db:
                await persist_transactions(
                    db, org_id, _make_df(12), batch_size=5, event_context=context
                )
                await db.rollback()

        asyncio.run(run())
        assert _count(factory, Transaction) == 0
        assert _outbox(factory) == []
    finally:
        asyncio.run(engine.dispose())


def test_a_rerun_counts_duplicates_and_does_not_duplicate_events(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        frame = _make_df(8)

        def context(job_id):
            return BatchEventContext(
                org_id=str(org_id), job_id=str(job_id), source="dataframe"
            )

        async def run(job_id):
            async with factory() as db:
                meta = await persist_transactions(
                    db, org_id, frame, batch_size=5, event_context=context(job_id)
                )
                await db.commit()
                return meta

        first_job, second_job = uuid.uuid4(), uuid.uuid4()
        first = asyncio.run(run(first_job))
        second = asyncio.run(run(second_job))

        assert first["inserted"] == 8
        assert second["inserted"] == 0
        assert second["skipped_existing"] == 8
        assert _count(factory, Transaction) == 8

        second_events = _outbox(factory, org_id)[2:]
        assert all(e.payload["rows_inserted"] == 0 for e in second_events)
        assert sum(e.payload["rows_skipped_existing"] for e in second_events) == 8
    finally:
        asyncio.run(engine.dispose())


def test_disabled_events_keep_the_persist_contract(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", False)
    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)

        async def run():
            async with factory() as db:
                meta = await persist_transactions(
                    db, org_id, _make_df(7), batch_size=3, event_context=None
                )
                await db.commit()
                return meta

        meta = asyncio.run(run())
        assert set(meta) == {
            "requested",
            "eligible",
            "inserted",
            "skipped_existing",
            "skipped_duplicate_in_file",
            "truncated",
            "max_rows",
            "batch_size",
            "activity",
        }
        assert meta["inserted"] == 7
        assert _outbox(factory) == []
    finally:
        asyncio.run(engine.dispose())


# ------------------------------------------------------------------------- pipeline


class _FakeOrchestrator:
    def build_context(self, frame, **kwargs):
        return {"rows": len(frame)}

    def run_account_investigation(self, account_id, frame, *args, **kwargs) -> dict[str, Any]:
        return {
            "account_id": account_id,
            "risk_profile": {
                "account_id": account_id,
                "composite_score": 12.0,
                "risk_level": "LOW",
                "classification": "NORMAL",
            },
            "temporal_evidence": {"score": 4.0},
            "behavioral_evidence": {"score": 3.0},
            "graph_evidence": {"score": 2.0},
            "model_provenance": {"source": "test-double"},
        }


def _job(org_id, filename: str) -> IngestionJob:
    return IngestionJob(
        org_id=org_id, filename=filename, file_type="csv", file_size_bytes=1024
    )


def _run_pipeline(factory, org_id, df, *, actor: bool, batch_size: int = 5):
    async def run():
        async with factory() as db:
            job = _job(org_id, "ledger.csv")
            db.add(job)
            await db.commit()
            result = await ingestion_pipeline.run_ingestion_pipeline(
                db,
                job=job,
                org_id=org_id,
                filename="ledger.csv",
                total_bytes=1024,
                df=df,
                actor_id="actor-3" if actor else None,
                actor_email="analyst@aegis.local" if actor else None,
                commit_every_accounts=100,
            )
            return result

    return asyncio.run(run())


def test_pipeline_emits_completion_and_audit_events_in_one_job(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    monkeypatch.setattr(
        ingestion_pipeline, "pipeline_orchestrator", _FakeOrchestrator()
    )
    monkeypatch.setattr(settings, "MAX_ANALYZED_ACCOUNTS", 2)
    monkeypatch.setattr(settings, "INGESTION_ANALYSIS_MAX_ACCOUNTS", 2)
    monkeypatch.setattr(settings, "INGESTION_BATCH_SIZE", 4)

    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        result = _run_pipeline(factory, org_id, _make_df(9), actor=True)
        assert result["metrics"]["transactions_inserted"] == 9

        events = _outbox(factory, org_id)
        types = [e.event_type for e in events]
        assert "ingestion.job.completed" in types
        assert "audit.event.appended" in types
        assert types.count("ingestion.batch.persisted") >= 2

        completed = next(e for e in events if e.event_type == "ingestion.job.completed")
        assert completed.payload["transactions_inserted"] == 9
        assert completed.payload["actor_id"] == "actor-3"
        assert completed.payload["accounts_analyzed"] == 2
        assert completed.payload["batches_total"] >= 2
        assert completed.payload["source"] == "dataframe"
        envelope_from_row(completed).validate_against_registry()

        audit = next(e for e in events if e.event_type == "audit.event.appended")
        assert audit.payload["action"] == "DATA_INGESTION"
        # The completion event is written in the audit transaction.
        assert abs(
            (completed.created_at - audit.created_at).total_seconds()
        ) < 5
    finally:
        asyncio.run(engine.dispose())


def test_pipeline_without_an_actor_still_records_completion(
    tmp_path: Path, monkeypatch
):
    _enable(monkeypatch)
    monkeypatch.setattr(
        ingestion_pipeline, "pipeline_orchestrator", _FakeOrchestrator()
    )
    monkeypatch.setattr(settings, "MAX_ANALYZED_ACCOUNTS", 1)
    monkeypatch.setattr(settings, "INGESTION_ANALYSIS_MAX_ACCOUNTS", 1)

    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        _run_pipeline(factory, org_id, _make_df(4), actor=False)
        events = _outbox(factory, org_id)
        assert [e.event_type for e in events].count("ingestion.job.completed") == 1
        assert "audit.event.appended" not in [e.event_type for e in events]
        completed = next(e for e in events if e.event_type == "ingestion.job.completed")
        assert completed.payload["actor_id"] == "system"
    finally:
        asyncio.run(engine.dispose())


def test_flags_off_pipeline_regression(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", False)
    monkeypatch.setattr(
        ingestion_pipeline, "pipeline_orchestrator", _FakeOrchestrator()
    )
    monkeypatch.setattr(settings, "MAX_ANALYZED_ACCOUNTS", 1)
    monkeypatch.setattr(settings, "INGESTION_ANALYSIS_MAX_ACCOUNTS", 1)

    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        result = _run_pipeline(factory, org_id, _make_df(6), actor=True)
        assert result["status"] == "success"
        assert result["metrics"]["transactions_inserted"] == 6
        assert set(result) >= {"status", "metrics", "ingestion", "analysis", "warnings"}
        assert _outbox(factory) == []
    finally:
        asyncio.run(engine.dispose())


def test_csv_stream_path_emits_batch_events(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(
        ingestion_pipeline, "pipeline_orchestrator", _FakeOrchestrator()
    )
    monkeypatch.setattr(settings, "MAX_ANALYZED_ACCOUNTS", 1)
    monkeypatch.setattr(settings, "INGESTION_ANALYSIS_MAX_ACCOUNTS", 1)
    monkeypatch.setattr(settings, "INGESTION_CSV_CHUNK_ROWS", 4)
    monkeypatch.setattr(settings, "INGESTION_BATCH_SIZE", 4)

    engine, factory = _factory(tmp_path)
    try:
        org_id = _new_org(factory)
        csv_path = tmp_path / "small.csv"
        _make_df(9, prefix="CSV").to_csv(csv_path, index=False)

        async def run():
            async with factory() as db:
                job = _job(org_id, "small.csv")
                db.add(job)
                await db.commit()
                return await ingestion_pipeline.run_ingestion_pipeline(
                    db,
                    job=job,
                    org_id=org_id,
                    filename="small.csv",
                    total_bytes=csv_path.stat().st_size,
                    csv_path=str(csv_path),
                    actor_id="actor-csv",
                    actor_email="analyst@aegis.local",
                    commit_every_accounts=100,
                )

        result = asyncio.run(run())
        assert result["metrics"]["transactions_inserted"] == 9
        events = _outbox(factory, org_id)
        batch_events = [
            e for e in events if e.event_type == "ingestion.batch.persisted"
        ]
        assert batch_events, "CSV ingestion must emit batch events"
        assert all(e.payload["source"] == "csv_stream" for e in batch_events)
        assert all(e.payload["actor_id"] == "actor-csv" for e in batch_events)
        assert sum(e.payload["rows_inserted"] for e in batch_events) == 9
    finally:
        asyncio.run(engine.dispose())


def test_events_are_tenant_scoped(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a = _new_org(factory, "Alpha")
        org_b = _new_org(factory, "Beta")

        async def run(org_id):
            async with factory() as db:
                ctx = BatchEventContext(
                    org_id=str(org_id), job_id=str(uuid.uuid4()), source="dataframe"
                )
                await persist_transactions(
                    db, org_id, _make_df(3, prefix=str(org_id)[:4]),
                    batch_size=2, event_context=ctx,
                )
                await db.commit()

        asyncio.run(run(org_a))
        asyncio.run(run(org_b))
        assert {str(e.org_id) for e in _outbox(factory, org_a)} == {str(org_a)}
        assert {str(e.org_id) for e in _outbox(factory, org_b)} == {str(org_b)}
    finally:
        asyncio.run(engine.dispose())
