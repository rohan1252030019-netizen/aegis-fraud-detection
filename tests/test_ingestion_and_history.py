"""Ingestion, schema portability and grounded timeline tests."""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.db.base import Base  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.ingestion import (  # noqa: E402
    persist_transactions,
    select_analysis_accounts,
    upsert_accounts,
    validate_upload_filename,
)
from app.services.investigation_store import (  # noqa: E402
    list_investigations,
    persist_investigation,
    to_timeline_entry,
)


def _frame(rows: int = 20) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "transaction_id": f"TX_{i:04d}",
                "sender_account_id": "ACC_SENDER",
                "receiver_account_id": f"ACC_R{i % 4}",
                "amount": 100.0 + i,
                "currency": "INR",
                "transaction_type": "TRANSFER",
                "timestamp": f"2026-01-{1 + (i % 28):02d}T10:00:00Z",
            }
            for i in range(rows)
        ]
    )


def _session_factory(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return async_sessionmaker(engine, expire_on_commit=False)

    factory = asyncio.run(setup())
    return engine, factory


def test_models_create_on_sqlite(tmp_path):
    engine, _ = _session_factory(tmp_path)

    async def inspect_tables():
        async with engine.connect() as conn:
            return await conn.run_sync(lambda sync: inspect(sync).get_table_names())

    tables = asyncio.run(inspect_tables())
    assert {"organizations", "users", "accounts", "transactions", "investigations"} <= set(tables)
    asyncio.run(engine.dispose())


def test_persist_is_idempotent_and_reports_truncation(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Test Bank", slug=f"test-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()

            first = await persist_transactions(db, org.id, _frame(20), batch_size=7)
            assert first["inserted"] == 20
            assert first["truncated"] == 0
            accounts = await upsert_accounts(db, org.id, first["activity"], batch_size=7)
            assert accounts["created"] == 5  # sender + four receivers
            await db.commit()

            second = await persist_transactions(db, org.id, _frame(20), batch_size=7)
            assert second["inserted"] == 0
            assert second["skipped_existing"] == 20
            accounts_again = await upsert_accounts(
                db, org.id, second["activity"], batch_size=7
            )
            assert accounts_again == {"created": 0, "updated": 0}
            await db.commit()

            total = (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
            assert total == 20

            limited = await persist_transactions(
                db, org.id, _frame(20), batch_size=7, max_rows=5
            )
            assert limited["truncated"] == 15
            assert limited["eligible"] == 5

        async with factory() as db:
            row = (await db.execute(select(Transaction))).scalars().first()
            assert row is not None

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_investigation_history_is_grounded_and_empty_is_explicit(tmp_path):
    engine, factory = _session_factory(tmp_path)

    result = {
        "account_id": "ACC_SENDER",
        "risk_profile": {
            "composite_score": 71.5,
            "risk_level": "HIGH",
            "classification": "POTENTIAL_MULE",
            "layer_scores": {"threat_memory": {"score": 12.0}},
            "confidence": 0.62,
        },
        "temporal_evidence": {"score": 55.0, "transformer_score": 0.0},
        "behavioral_evidence": {"score": 60.0},
        "graph_evidence": {"score": 80.0},
        "explainability": {
            "model_used": "IsolationForest_TreeExplainer",
            "explanation_status": "VERIFIED",
            "additivity_verified": True,
            "top_risk_drivers": ["tx_velocity_per_day"],
        },
        "model_provenance": {
            "behavioral": {"status": "VERIFIED"},
            "transformer": {"status": "MISSING_METADATA"},
        },
        "pipeline_trace": [{"stage": "DATA_INGESTION", "status": "COMPLETED"}],
    }

    async def run():
        async with factory() as db:
            org = Organization(name="Test Bank", slug=f"test-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()

            assert await list_investigations(db, org.id, "ACC_SENDER") == []

            first = await persist_investigation(db, org.id, result, case_id="CASE-1")
            await db.commit()
            second = await persist_investigation(
                db, org.id, {**result, "risk_profile": {**result["risk_profile"], "composite_score": 64.0}}
            )
            await db.commit()

            history = await list_investigations(db, org.id, "ACC_SENDER")
            assert len(history) == 2
            entries = []
            previous = None
            for record in history:
                entries.append(to_timeline_entry(record, previous))
                previous = record.composite_score

            assert entries[0]["composite_score"] == 71.5
            assert entries[0]["risk_delta"] is None
            assert entries[1]["risk_delta"] == pytest.approx(-7.5)
            assert entries[0]["investigation_id"] == first.investigation_id
            assert entries[0]["engine_scores"]["temporal"] == 55.0
            assert entries[0]["evidence"]["explainability"]["explanation_status"] == "VERIFIED"
            assert second.investigation_id != first.investigation_id

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_analysis_limit_is_explicit():
    accounts = [f"ACC_{i}" for i in range(10)]
    selected, truncated = select_analysis_accounts(accounts, max_accounts=3)
    assert selected == ["ACC_0", "ACC_1", "ACC_2"]
    assert truncated is True

    everything, not_truncated = select_analysis_accounts(accounts, max_accounts=0)
    assert len(everything) == 10
    assert not_truncated is False


def test_upload_filename_validation():
    assert validate_upload_filename("transactions.csv")[0] is True
    assert validate_upload_filename("data.json")[0] is True
    assert validate_upload_filename("../etc/passwd.csv")[0] is False
    assert validate_upload_filename("evil.exe")[0] is False
    assert validate_upload_filename("")[0] is False
