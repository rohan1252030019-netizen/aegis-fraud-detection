"""XRPL continuous events: opt-in per-source emission into the outbox.

Verifies that XRPL transactions emit deterministic ``transaction.ingested``
events with source ``xrpl`` only when XRPL_CONTINUOUS_EVENTS_ENABLED and
EVENT_OUTBOX_ENABLED are on, without requiring the generic batch streaming flag,
and that duplicate ingestion never emits a second event or changes cursor flow.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from xrpl.models.response import Response, ResponseStatus

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.models.xrpl import XrplAccountCursor  # noqa: E402
from app.services import xrpl_ingestor as xi  # noqa: E402
from app.services.ingestion import persist_transactions  # noqa: E402
from app.services.xrpl_ingestor import XrplIngestionService  # noqa: E402
from ml.ingestion.xrpl_adapter import (  # noqa: E402
    XrplAdapterConfig,
    XrplIngestionAdapter,
    map_xrpl_payment,
)


def _payment(
    *,
    tx_hash: str,
    sender: str,
    receiver: str,
    amount_field: str = "1500000",
    ripple_date: int = 800_000_100,
    ledger_index: int = 95_100_010,
) -> dict:
    return {
        "validated": True,
        "ledger_index": ledger_index,
        "tx_json": {
            "TransactionType": "Payment",
            "Account": sender,
            "Destination": receiver,
            "Amount": amount_field,
            "Fee": "12",
            "Sequence": 1,
            "hash": tx_hash,
            "date": ripple_date,
            "ledger_index": ledger_index,
        },
        "meta": {"TransactionResult": "tesSUCCESS", "delivered_amount": amount_field},
    }


class _FakeRpcClient:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[dict] = []

    async def request(self, req):
        payload = req.to_dict() if hasattr(req, "to_dict") else dict(req)
        self.calls.append(payload)
        return self._handler(payload, len(self.calls) - 1)


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'xrpl_events.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _new_org(factory, name: str = "XrplEventBank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"xe-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def _flags(monkeypatch, *, xrpl: bool, outbox: bool = True, generic: bool = False):
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", outbox)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", generic)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_INGESTION_ENABLED", False)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_SCORING_ENABLED", False)
    monkeypatch.setattr(settings, "XRPL_CONTINUOUS_EVENTS_ENABLED", xrpl)
    monkeypatch.setattr(settings, "CONTINUOUS_ML_ENABLED", False)
    monkeypatch.setattr(settings, "CLICKHOUSE_ENABLED", False)
    monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", False)
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", False)


def _outbox(factory, org_id):
    async def run():
        async with factory() as db:
            return (
                await db.execute(
                    select(EventOutbox)
                    .where(EventOutbox.org_id == org_id)
                    .order_by(EventOutbox.occurred_at.asc())
                )
            ).scalars().all()

    return asyncio.run(run())


def test_xrpl_flag_emits_per_transaction_events_with_source_and_dedupe(
    tmp_path: Path, monkeypatch
):
    _flags(monkeypatch, xrpl=True)
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory))
        cfg = XrplAdapterConfig(network="testnet", accounts=("rSenderA", "rReceiverB"))
        adapter = XrplIngestionAdapter(cfg)
        entries = [
            _payment(tx_hash="a" * 64, sender="rSenderA", receiver="rReceiverB"),
            _payment(tx_hash="b" * 64, sender="rReceiverB", receiver="rSenderA", ledger_index=95_100_011),
        ]
        clean_df, _report, _ = adapter.normalize_entries(entries)
        assert len(clean_df) == 2

        async def run_once():
            async with factory() as db:
                meta = await persist_transactions(
                    db,
                    org_id,
                    clean_df,
                    emit_transaction_events=settings.XRPL_CONTINUOUS_EVENTS_ENABLED,
                    event_source="xrpl",
                )
                await db.commit()
                return meta

        meta = asyncio.run(run_once())
        assert meta["inserted"] == 2
        assert meta["events_emitted"] == 2
        rows = _outbox(factory, org_id)
        assert len(rows) == 2
        assert all(row.event_type == "transaction.ingested" for row in rows)
        assert all(row.payload["source"] == "xrpl" for row in rows)
        assert {row.payload["transaction_id"] for row in rows} == {"a" * 64, "b" * 64}
        assert all(row.aggregate_id in {"rSenderA", "rReceiverB"} for row in rows)

        # Duplicate rerun emits nothing new and does not duplicate rows.
        again = asyncio.run(run_once())
        assert again["inserted"] == 0
        assert again["events_emitted"] == 0
        assert len(_outbox(factory, org_id)) == 2

        # Even if generic streaming is ON, XRPL flag OFF opts out cleanly.
        monkeypatch.setattr(settings, "XRPL_CONTINUOUS_EVENTS_ENABLED", False)
        monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", True)
        cfg2 = XrplAdapterConfig(network="testnet", accounts=("rSenderC", "rReceiverD"))
        clean2, _, _ = XrplIngestionAdapter(cfg2).normalize_entries(
            [_payment(tx_hash="c" * 64, sender="rSenderC", receiver="rReceiverD")]
        )

        async def run_opt_out():
            async with factory() as db:
                return await persist_transactions(
                    db,
                    org_id,
                    clean2,
                    emit_transaction_events=settings.XRPL_CONTINUOUS_EVENTS_ENABLED,
                    event_source="xrpl",
                )

        opt_out = asyncio.run(run_opt_out())
        assert opt_out["inserted"] == 1
        assert opt_out["events_emitted"] == 0
        assert len(_outbox(factory, org_id)) == 2
    finally:
        asyncio.run(engine.dispose())


def test_xrpl_poll_once_emits_events_and_keeps_cursor_scoring_flow(
    tmp_path: Path, monkeypatch
):
    _flags(monkeypatch, xrpl=True)
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory))
        acc_a, acc_b = "rPollSender111", "rPollReceiver222"
        cfg = XrplAdapterConfig(network="testnet", accounts=(acc_a, acc_b))
        entries = [
            _payment(tx_hash="d" * 64, sender=acc_a, receiver=acc_b),
            _payment(tx_hash="e" * 64, sender=acc_b, receiver=acc_a, ledger_index=95_100_011),
        ]

        def handler(req, _idx):
            acc = req["account"]
            selected = [
                tx for tx in entries
                if tx["tx_json"]["Account"] == acc
                or tx["tx_json"]["Destination"] == acc
            ]
            return Response(
                status=ResponseStatus.SUCCESS,
                result={
                    "account": acc,
                    "ledger_index_min": 95_000_000,
                    "ledger_index_max": 95_100_020,
                    "transactions": selected,
                },
            )

        svc = XrplIngestionService()
        client = _FakeRpcClient(handler)

        async def poll():
            async with factory() as db:
                summary = await svc.ingest_poll_once(
                    db,
                    org_id,
                    cfg=cfg,
                    rpc_client=client,
                    alert_threshold=99.0,
                    case_threshold=101.0,
                )
                cursors = (
                    await db.execute(
                        select(XrplAccountCursor).where(
                            XrplAccountCursor.org_id == org_id
                        )
                    )
                ).scalars().all()
                cursor_state = {c.xrpl_account: c.last_ledger_index for c in cursors}
                return summary, cursor_state

        summary, cursor_state = asyncio.run(poll())
        assert summary["persisted"] == 2
        assert summary["events_emitted"] == 2
        assert summary["skipped_duplicate"] == 0
        assert cursor_state == {acc_a: 95_100_020, acc_b: 95_100_020}

        rows = _outbox(factory, org_id)
        assert len(rows) == 2
        assert all(row.payload["source"] == "xrpl" for row in rows)
        assert {row.payload["transaction_id"] for row in rows} == {"d" * 64, "e" * 64}

        # Duplicate poll returns the same txs; no duplicate outbox event.
        async def poll_again():
            async with factory() as db:
                return await svc.ingest_poll_once(
                    db,
                    org_id,
                    cfg=cfg,
                    rpc_client=client,
                    alert_threshold=99.0,
                    case_threshold=101.0,
                )

        second = asyncio.run(poll_again())
        assert second["persisted"] == 0
        assert second["events_emitted"] == 0
        assert len(_outbox(factory, org_id)) == 2
    finally:
        asyncio.run(engine.dispose())


def test_xrpl_subscribe_loop_emits_events_with_source(tmp_path: Path, monkeypatch):
    _flags(monkeypatch, xrpl=True)
    engine, factory = _factory(tmp_path)
    try:
        org_id = asyncio.run(_new_org(factory))
        cfg = XrplAdapterConfig(network="testnet", accounts=("rSubSender", "rSubRecv"), mode="subscribe")
        entry = _payment(tx_hash="f" * 64, sender="rSubSender", receiver="rSubRecv")

        real_adapter = XrplIngestionAdapter(cfg)
        mapped, skip = map_xrpl_payment(entry)
        assert mapped is not None and skip is None

        async def _stream(self, *, stop_event=None, on_reconnect=None):
            yield mapped

        real_adapter.stream_payments = _stream.__get__(real_adapter, type(real_adapter))
        monkeypatch.setattr(xi, "XrplIngestionAdapter", lambda _cfg: real_adapter)
        monkeypatch.setattr(xi.db_mod, "AsyncSessionLocal", factory)

        svc = XrplIngestionService()
        svc._org_id = org_id
        svc._active_config = cfg
        svc._stop_event = asyncio.Event()

        async def run_loop():
            await svc._run_loop()

        asyncio.run(run_loop())
        rows = _outbox(factory, org_id)
        assert len(rows) == 1
        assert rows[0].payload["transaction_id"] == "f" * 64
        assert rows[0].payload["source"] == "xrpl"
        assert svc._metrics["txs_persisted"] == 1
        assert svc._metrics["events_emitted"] == 1
    finally:
        asyncio.run(engine.dispose())
