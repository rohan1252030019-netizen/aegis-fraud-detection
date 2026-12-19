"""Tests for the XRP Ledger (XRPL) international payment connector, API routes, cursor persistence,
rate-limit/reconnect backoff, and XRPL domain scoring vs non-XRPL supervised flag."""
from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from xrpl.models.response import Response, ResponseStatus

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.audit import Alert, Case  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.models.xrpl import XrplAccountCursor  # noqa: E402
from app.services.xrpl_ingestor import XrplIngestionService, score_xrpl_account, xrpl_ingestor  # noqa: E402
from ml.ingestion.xrpl_adapter import (  # noqa: E402
    XrplAdapterConfig,
    XrplIngestionAdapter,
    decode_xrpl_currency,
    map_xrpl_payment,
    ripple_epoch_to_iso8601,
)


def _make_payment_entry(
    *,
    tx_hash: str,
    sender: str,
    receiver: str,
    amount_field: str | dict,
    delivered_amount: str | dict | None = None,
    ripple_date: int = 800_000_000,
    ledger_index: int = 90_000_100,
    tx_result: str = "tesSUCCESS",
    validated: bool = True,
    tx_type: str = "Payment",
) -> dict:
    """Build a realistic xrpl-py AccountTx transaction wrapper matching v5.2.1 response structure."""
    meta: dict = {"TransactionResult": tx_result}
    if delivered_amount is not None:
        meta["delivered_amount"] = delivered_amount
    return {
        "validated": validated,
        "ledger_index": ledger_index,
        "tx_json": {
            "TransactionType": tx_type,
            "Account": sender,
            "Destination": receiver,
            "Amount": amount_field,
            "Fee": "12",
            "Sequence": 42,
            "hash": tx_hash,
            "date": ripple_date,
            "ledger_index": ledger_index,
        },
        "meta": meta,
    }


def test_xrpl_mapping_epoch_partial_payment_and_currency_modes():
    # 1. Ripple epoch 0 == 2000-01-01T00:00:00Z
    assert ripple_epoch_to_iso8601(0) == "2000-01-01T00:00:00Z"
    assert ripple_epoch_to_iso8601(789_004_800) == "2025-01-01T00:00:00Z"

    # 2. 40-hex IOU currency decoding (USD padded)
    hex_usd = "555344" + "0" * 34
    assert decode_xrpl_currency(hex_usd) == "USD"
    assert decode_xrpl_currency("xrp") == "XRP"

    # 3. Partial payment spoofing guard: tx.Amount is huge, delivered_amount is small
    spoofed = _make_payment_entry(
        tx_hash="A" * 64,
        sender="rSenderXrp1111111111111111111111",
        receiver="rReceiverXrp11111111111111111111",
        amount_field="1000000000000",  # 1,000,000 XRP claimed
        delivered_amount="2500000",  # 2.5 XRP actually delivered
        ripple_date=789_004_800,
    )
    rec, err = map_xrpl_payment(
        spoofed,
        currency_mode="xrp_only",
        account_country_map={
            "rSenderXrp1111111111111111111111": "US",
            "rReceiverXrp11111111111111111111": "SG",
        },
    )
    assert err is None and rec is not None
    assert rec["transaction_id"] == "A" * 64
    assert rec["amount"] == 2.5
    assert rec["currency"] == "XRP"
    assert rec["timestamp"] == "2025-01-01T00:00:00Z"
    assert rec["channel"] == "XRPL"
    assert rec["source_country"] == "US"
    assert rec["destination_country"] == "SG"

    # 4. Issued token handling: xrp_only skips IOU cleanly; convert uses Decimal math accurately
    iou_entry = _make_payment_entry(
        tx_hash="B" * 64,
        sender="rSenderIou1111111111111111111111",
        receiver="rReceiverIou11111111111111111111",
        amount_field={
            "currency": "USD",
            "issuer": "rIssuer1111111111111111111111111",
            "value": "123.456",
        },
        delivered_amount={
            "currency": "USD",
            "issuer": "rIssuer1111111111111111111111111",
            "value": "100.25",
        },
    )
    rec_skip, reason_skip = map_xrpl_payment(iou_entry, currency_mode="xrp_only")
    assert rec_skip is None and reason_skip == "skipped_non_xrp_iou"

    rec_conv, reason_conv = map_xrpl_payment(
        iou_entry,
        currency_mode="convert",
        reference_currency="XRP",
        conversion_rates={"USD": Decimal("2.0"), "XRP": Decimal("1")},
    )
    assert reason_conv is None and rec_conv is not None
    assert rec_conv["currency"] == "XRP"
    assert rec_conv["amount"] == float(Decimal("100.25") * Decimal("2.0"))


class _FakeRpcClient:
    """Mock matching xrpl-py AsyncJsonRpcClient `.request(AccountTx)` contract."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[dict] = []

    async def request(self, req_obj):
        payload = req_obj.to_dict() if hasattr(req_obj, "to_dict") else dict(req_obj)
        self.requests.append(payload)
        return self.handler(payload, len(self.requests))


def test_xrpl_poll_rate_limit_backoff_and_dedupe(monkeypatch):
    sleep_calls: list[float] = []

    async def _fast_sleep(delay: float):
        sleep_calls.append(delay)

    monkeypatch.setattr("ml.ingestion.xrpl_adapter.asyncio.sleep", _fast_sleep)

    r_acc = "rWatchAcc111111111111111111111111"
    tx1 = _make_payment_entry(
        tx_hash="C" * 64,
        sender=r_acc,
        receiver="rPeer111111111111111111111111111",
        amount_field="5000000",
        delivered_amount="5000000",
        ledger_index=91_000_005,
    )
    tx1_dup = _make_payment_entry(
        tx_hash="C" * 64,
        sender=r_acc,
        receiver="rPeer111111111111111111111111111",
        amount_field="5000000",
        delivered_amount="5000000",
        ledger_index=91_000_005,
    )

    def _handler(_req: dict, call_idx: int) -> Response:
        if call_idx == 1:
            return Response(
                status=ResponseStatus.ERROR,
                result={"error": "slowDown", "error_message": "429 rate limit exceeded"},
            )
        return Response(
            status=ResponseStatus.SUCCESS,
            result={
                "account": r_acc,
                "ledger_index_min": 91_000_000,
                "ledger_index_max": 91_000_010,
                "transactions": [tx1, tx1_dup],
            },
        )

    adapter = XrplIngestionAdapter(
        XrplAdapterConfig(
            network="testnet",
            accounts=(r_acc,),
            backoff_base_sec=0.25,
            backoff_max_sec=2.0,
        )
    )
    fake_client = _FakeRpcClient(_handler)
    res = asyncio.run(adapter.poll_accounts(client=fake_client))

    assert res.rate_limit_hits == 1
    assert len(sleep_calls) == 1
    assert res.raw_fetched == 2
    assert res.payments_mapped == 1
    assert len(res.clean_df) == 1
    assert res.updated_cursors[r_acc] == (91_000_010, None)


def test_xrpl_poll_clamps_cursor_when_ledger_range_ahead_of_validated():
    r_acc = "rWatchAcc111111111111111111111111"

    def _handler(payload: dict, call_idx: int) -> Response:
        if payload.get("method") == "server_info":
            return Response(
                status=ResponseStatus.SUCCESS,
                result={"info": {"validated_ledger": {"seq": 91_000_010}}},
            )
        return Response(
            status=ResponseStatus.ERROR,
            result={"error": "invalidLedgerRange", "error_message": "Ledger range is invalid."},
        )

    adapter = XrplIngestionAdapter(
        XrplAdapterConfig(network="testnet", accounts=(r_acc,), backoff_base_sec=0.01)
    )
    fake_client = _FakeRpcClient(_handler)
    # Cursor was advanced to the node's ledger_index_max; next request asks for
    # ledger_min = 91_000_012 which is ahead of the latest validated ledger.
    res = asyncio.run(
        adapter.poll_accounts(cursors={r_acc: (91_000_011, None)}, client=fake_client)
    )
    assert res.raw_fetched == 0
    assert len(res.clean_df) == 0
    assert res.updated_cursors[r_acc] == (91_000_010, None)
    methods = [req.get("method") for req in fake_client.requests]
    assert "server_info" in methods


class _FakeWsContext:
    def __init__(self, messages, fail_first: bool = True):
        self._messages = messages
        self._fail_first = fail_first

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def send(self, _req):
        if self._fail_first:
            raise ConnectionError("simulated websocket disconnect")

    def __aiter__(self):
        self._idx = 0
        return self

    async def __anext__(self):
        if self._idx >= len(self._messages):
            raise StopAsyncIteration
        item = self._messages[self._idx]
        self._idx += 1
        return item


def test_xrpl_subscribe_reconnect_backoff(monkeypatch):
    sleeps: list[float] = []

    async def _fast_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr("ml.ingestion.xrpl_adapter.asyncio.sleep", _fast_sleep)

    tx_ws = {
        "type": "transaction",
        "validated": True,
        "ledger_index": 92_000_001,
        "tx_json": {
            "TransactionType": "Payment",
            "Account": "rWsSrc11111111111111111111111111",
            "Destination": "rWsDst11111111111111111111111111",
            "Amount": "7500000",
            "hash": "D" * 64,
            "date": 790_000_000,
            "ledger_index": 92_000_001,
        },
        "meta": {"TransactionResult": "tesSUCCESS", "delivered_amount": "7500000"},
    }

    attempts = {"n": 0}
    reconnect_events: list[int] = []
    stop_evt = asyncio.Event()

    def _ws_factory():
        attempts["n"] += 1
        if attempts["n"] == 1:
            return _FakeWsContext([], fail_first=True)
        return _FakeWsContext([tx_ws], fail_first=False)

    async def _run():
        adapter = XrplIngestionAdapter(
            XrplAdapterConfig(
                network="mainnet",
                mode="subscribe",
                accounts=("rWsSrc11111111111111111111111111",),
                backoff_base_sec=0.1,
            )
        )
        assert adapter.config.resolved_ws_url() == "wss://xrplcluster.com"
        got = []
        async for rec in adapter.stream_payments(
            stop_event=stop_evt,
            ws_client_factory=_ws_factory,
            on_reconnect=lambda _e, a: reconnect_events.append(a),
        ):
            got.append(rec)
            stop_evt.set()
        return got

    received = asyncio.run(_run())
    assert len(reconnect_events) == 1
    assert len(sleeps) >= 1
    assert len(received) == 1
    assert received[0]["transaction_id"] == "D" * 64
    assert received[0]["amount"] == 7.5


def test_xrpl_cursor_persistence_threshold_alerts_and_abstention_audit(tmp_path: Path):
    """End-to-end DB cursor resumption, country metadata round-trip, threshold-gated Alerts/Cases,
    non-XRPL supervised flag verification, and XRPL accounts_scored vs accounts_abstained report."""
    db_file = tmp_path / f"xrpl_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _run():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with factory() as db:
            org = Organization(name="XrplBank", slug=f"xb-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.commit()
            org_id = org.id

        # Construct a realistic XRPL payment graph (NO device_id, ip_address, location, account_balance):
        # 1. Legitimate XRPL merchant account (4 spaced, steady-amount cross-border settlements)
        # 2. High-risk XRPL passthrough/fan-in->fan-out mule account (rapid inflows followed within minutes
        #    by ~98% passthrough outflow + circular/structured fan-out)
        # 3. Cold-start XRPL account (< 3 transactions: 1 tx)
        mule_acc = "rMuleHub111111111111111111111111"
        legit_acc = "rLegitCorp1111111111111111111111"
        cold_acc = "rColdOne111111111111111111111111"
        src_a, src_b, src_c = "rSrcA111111111111111111111111111", "rSrcB111111111111111111111111111", "rSrcC111111111111111111111111111"
        exit_a, exit_b, exit_c = "rExitA11111111111111111111111111", "rExitB11111111111111111111111111", "rExitC11111111111111111111111111"

        t0 = 795_000_000  # 2025-03-11T05:20:00Z
        poll1_txs = [
            # High-velocity mule fan-in followed within 180s by 98.5% passthrough fan-out & cycle
            _make_payment_entry(tx_hash="1" * 64, sender=src_a, receiver=mule_acc, amount_field="5000000000", delivered_amount="5000000000", ripple_date=t0, ledger_index=95_000_010),
            _make_payment_entry(tx_hash="2" * 64, sender=src_b, receiver=mule_acc, amount_field="5000000000", delivered_amount="5000000000", ripple_date=t0 + 60, ledger_index=95_000_011),
            _make_payment_entry(tx_hash="3" * 64, sender=src_c, receiver=mule_acc, amount_field="5000000000", delivered_amount="5000000000", ripple_date=t0 + 120, ledger_index=95_000_012),
            _make_payment_entry(tx_hash="4" * 64, sender=mule_acc, receiver=exit_a, amount_field="4950000000", delivered_amount="4950000000", ripple_date=t0 + 180, ledger_index=95_000_013),
            _make_payment_entry(tx_hash="5" * 64, sender=mule_acc, receiver=exit_b, amount_field="4950000000", delivered_amount="4950000000", ripple_date=t0 + 210, ledger_index=95_000_014),
            _make_payment_entry(tx_hash="6" * 64, sender=mule_acc, receiver=exit_c, amount_field="4950000000", delivered_amount="4950000000", ripple_date=t0 + 240, ledger_index=95_000_015),
            _make_payment_entry(tx_hash="7" * 64, sender=exit_a, receiver=src_a, amount_field="4900000000", delivered_amount="4900000000", ripple_date=t0 + 300, ledger_index=95_000_016),
            # Legitimate steady merchant settlements (4 spaced txs, multi-day)
            _make_payment_entry(tx_hash="8" * 64, sender="rCust111111111111111111111111111", receiver=legit_acc, amount_field="120000000", delivered_amount="120000000", ripple_date=t0, ledger_index=95_000_017),
            _make_payment_entry(tx_hash="9" * 64, sender="rCust211111111111111111111111111", receiver=legit_acc, amount_field="135000000", delivered_amount="135000000", ripple_date=t0 + 86400, ledger_index=95_000_018),
            _make_payment_entry(tx_hash="a" * 64, sender=legit_acc, receiver="rVendor111111111111111111111111", amount_field="80000000", delivered_amount="80000000", ripple_date=t0 + 172800, ledger_index=95_000_019),
            _make_payment_entry(tx_hash="b" * 64, sender=legit_acc, receiver="rVendor211111111111111111111111", amount_field="95000000", delivered_amount="95000000", ripple_date=t0 + 259200, ledger_index=95_000_020),
            # Cold-start account (only 1 tx -> insufficient temporal/graph evidence)
            _make_payment_entry(tx_hash="c" * 64, sender=cold_acc, receiver="rColdPeer1111111111111111111111", amount_field="25000000", delivered_amount="25000000", ripple_date=t0 + 300000, ledger_index=95_000_021),
        ]

        cfg = XrplAdapterConfig(
            network="testnet",
            accounts=(mule_acc, legit_acc, cold_acc, exit_a),
            account_country_map={
                mule_acc: "SG",
                exit_a: "AE",
                legit_acc: "GB",
                cold_acc: "US",
            },
        )

        # Direct batch audit for exact scored vs abstained metrics across all active XRPL accounts
        adapter = XrplIngestionAdapter(cfg)
        clean_df, report, _ = adapter.normalize_entries(poll1_txs)
        assert not clean_df.empty
        assert report.records_valid == 12
        for absent_col in ("device_id", "ip_address", "location", "account_balance"):
            if absent_col in clean_df.columns:
                assert clean_df[absent_col].isna().all()

        # Score the 3 primary accounts explicitly with score_xrpl_account
        direct_results = {
            acc: score_xrpl_account(acc, clean_df)
            for acc in (mule_acc, legit_acc, cold_acc)
        }
        assert direct_results[mule_acc]["intelligence_v2"]["abstention_state"] != "ABSTAIN_HUMAN_REVIEW"
        assert direct_results[legit_acc]["intelligence_v2"]["abstention_state"] != "ABSTAIN_HUMAN_REVIEW"
        assert direct_results[cold_acc]["intelligence_v2"]["abstention_state"] == "ABSTAIN_HUMAN_REVIEW"
        assert (
            direct_results[mule_acc]["intelligence_v2"]["xrpl_domain_scoring"]["supervised_advisory_flag"]
            == "NON_XRPL_SUPERVISED_ADVISORY"
        )
        assert (
            direct_results[mule_acc]["intelligence_v2"]["xrpl_domain_scoring"]["primary_signal_source"]
            == "TEMPORAL_AND_GRAPH_PRIMARY"
        )
        assert (
            direct_results[mule_acc]["risk_profile"]["composite_score"]
            > direct_results[legit_acc]["risk_profile"]["composite_score"]
        )

        # Score ALL unique XRPL accounts in the ingested batch (verifying no over-abstention!)
        all_accounts = sorted(set(clean_df["sender_account_id"]).union(set(clean_df["receiver_account_id"])))
        scored_accounts = 0
        abstained_accounts = 0
        active_3plus_abstained = 0
        for acc in all_accounts:
            inv = score_xrpl_account(acc, clean_df)
            tx_cnt = int(
                len(clean_df[(clean_df["sender_account_id"] == acc) | (clean_df["receiver_account_id"] == acc)])
            )
            if inv["intelligence_v2"]["abstention_state"] == "ABSTAIN_HUMAN_REVIEW":
                abstained_accounts += 1
                if tx_cnt >= 3:
                    active_3plus_abstained += 1
            else:
                scored_accounts += 1

        print(
            f"\n[XRPL AUDIT] total_accounts={len(all_accounts)}, "
            f"accounts_scored={scored_accounts}, accounts_abstained={abstained_accounts}, "
            f"active_3plus_tx_abstained={active_3plus_abstained}, "
            f"mule_score={direct_results[mule_acc]['risk_profile']['composite_score']}, "
            f"legit_score={direct_results[legit_acc]['risk_profile']['composite_score']}, "
            f"cold_state={direct_results[cold_acc]['intelligence_v2']['abstention_state']}"
        )
        assert active_3plus_abstained == 0

        # DB Poll 1 via XrplIngestionService
        def _poll1_handler(req: dict, _idx: int) -> Response:
            acc = req["account"]
            acc_txs = [
                tx for tx in poll1_txs
                if tx["tx_json"]["Account"] == acc or tx["tx_json"]["Destination"] == acc
            ]
            return Response(
                status=ResponseStatus.SUCCESS,
                result={
                    "account": acc,
                    "ledger_index_min": 95_000_000,
                    "ledger_index_max": 95_000_030,
                    "transactions": acc_txs,
                },
            )

        svc1 = XrplIngestionService()
        async with factory() as db:
            poll1_summary = await svc1.ingest_poll_once(
                db,
                org_id,
                cfg=cfg,
                rpc_client=_FakeRpcClient(_poll1_handler),
                alert_threshold=45.0,
                case_threshold=70.0,
            )
            assert poll1_summary["persisted"] == 12
            assert poll1_summary["alerts_created"] >= 1

            # Verify persisted metadata_json contains source_country & destination_country
            tx_row = (
                await db.execute(
                    select(Transaction).where(
                        Transaction.org_id == org_id,
                        Transaction.transaction_id == "4" * 64,
                    )
                )
            ).scalar_one()
            meta = (
                tx_row.metadata_json
                if isinstance(tx_row.metadata_json, dict)
                else json.loads(tx_row.metadata_json or "{}")
            )
            assert meta["source_country"] == "SG"
            assert meta["destination_country"] == "AE"

            cases = (await db.execute(select(Case).where(Case.org_id == org_id))).scalars().all()
            assert len(cases) >= 1
            print(
                f"[XRPL POLL1 DB] persisted={poll1_summary['persisted']}, "
                f"accounts_scored={poll1_summary['accounts_scored']}, "
                f"accounts_abstained={poll1_summary['accounts_abstained']}, "
                f"alerts_created={poll1_summary['alerts_created']}, "
                f"cases_created={poll1_summary['cases_created']}"
            )

            # Verify DB cursors were persisted cleanly
            cursors = (
                await db.execute(select(XrplAccountCursor).where(XrplAccountCursor.org_id == org_id))
            ).scalars().all()
            assert len(cursors) == 4
            assert all(c.last_ledger_index == 95_000_030 for c in cursors)

            alerts = (await db.execute(select(Alert).where(Alert.org_id == org_id))).scalars().all()
            assert len(alerts) >= 1
            # Low-risk cold/legit accounts must NOT receive alerts below threshold
            alerted_ids = {a.entity_id for a in alerts}
            assert cold_acc not in alerted_ids
            assert legit_acc not in alerted_ids

        # Simulate restart with fresh XrplIngestionService -> must pass ledger_index_min = 95_000_031
        poll2_requests: list[dict] = []

        def _poll2_handler(req: dict, _idx: int) -> Response:
            poll2_requests.append(req)
            # Return duplicate hash "4"*64 plus 1 brand new tx "e"*64 to verify dedupe & resumption
            return Response(
                status=ResponseStatus.SUCCESS,
                result={
                    "account": req["account"],
                    "ledger_index_min": 95_000_031,
                    "ledger_index_max": 95_000_040,
                    "transactions": [
                        poll1_txs[3],  # duplicate hash "4"*64
                        _make_payment_entry(
                            tx_hash="e" * 64,
                            sender=legit_acc,
                            receiver="rVendor3111111111111111111111111",
                            amount_field="42000000",
                            delivered_amount="42000000",
                            ripple_date=t0 + 345600,
                            ledger_index=95_000_035,
                        )
                        if req["account"] == legit_acc
                        else poll1_txs[3],
                    ],
                },
            )

        svc2 = XrplIngestionService()
        async with factory() as db:
            poll2_summary = await svc2.ingest_poll_once(
                db,
                org_id,
                cfg=cfg,
                rpc_client=_FakeRpcClient(_poll2_handler),
            )
            assert all(r.get("ledger_index_min") == 95_000_031 for r in poll2_requests)
            assert poll2_summary["persisted"] == 1  # only "e"*64 inserted; "4"*64 deduped
            assert poll2_summary["skipped_duplicate"] >= 1

    try:
        asyncio.run(_run())
    finally:
        asyncio.run(eng.dispose())


def test_xrpl_fastapi_endpoints_and_rbac(tmp_path: Path, monkeypatch):
    db_file = tmp_path / f"xrpl_api_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)

    xrpl_ingestor._metrics = xrpl_ingestor._empty_metrics()
    xrpl_ingestor._active_config = None
    xrpl_ingestor._task = None

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db

    # Mock adapter.poll_accounts inside XrplIngestionService background task so no live HTTP call occurs
    async def _fake_poll_accounts(self, *, cursors=None, client=None):
        from ml.ingestion.xrpl_adapter import XrplPollResult
        from ml.preprocessing.pipeline import PreprocessingReport
        import pandas as pd

        return XrplPollResult(
            clean_df=pd.DataFrame(),
            quality_report=PreprocessingReport(summary="mock ok"),
            updated_cursors={acc: (99_000_001, None) for acc in self.config.accounts},
        )

    monkeypatch.setattr("ml.ingestion.xrpl_adapter.XrplIngestionAdapter.poll_accounts", _fake_poll_accounts)

    client = TestClient(app)
    try:
        async def _seed():
            async with factory() as db:
                org = Organization(name="ApiXrplOrg", slug=f"axo-{uuid.uuid4().hex[:6]}")
                db.add(org)
                await db.flush()
                admin = User(
                    org_id=org.id,
                    email="xrpl_admin@test.local",
                    hashed_password=get_password_hash("AdminPass!123"),
                    full_name="XRPL Admin",
                    role=UserRole.ADMIN.value,
                )
                viewer = User(
                    org_id=org.id,
                    email="xrpl_viewer@test.local",
                    hashed_password=get_password_hash("ViewerPass!123"),
                    full_name="XRPL Viewer",
                    role=UserRole.VIEWER.value,
                )
                db.add_all([admin, viewer])
                await db.commit()
                return org.id, admin.id, viewer.id

        org_id, admin_id, viewer_id = asyncio.run(_seed())
        admin_tok = create_access_token(
            {"sub": str(admin_id), "org_id": str(org_id), "role": UserRole.ADMIN.value}
        )
        viewer_tok = create_access_token(
            {"sub": str(viewer_id), "org_id": str(org_id), "role": UserRole.VIEWER.value}
        )
        admin_hdr = {"Authorization": f"Bearer {admin_tok}"}
        viewer_hdr = {"Authorization": f"Bearer {viewer_tok}"}

        with client:
            # VIEWER cannot start or stop, can read status
            assert client.get("/api/v1/xrpl/status", headers=viewer_hdr).status_code == 200
            assert client.post("/api/v1/xrpl/start", headers=viewer_hdr, json={}).status_code == 403
            assert client.post("/api/v1/xrpl/stop", headers=viewer_hdr).status_code == 403

            # Empty accounts rejected cleanly with 400
            bad = client.post("/api/v1/xrpl/start", headers=admin_hdr, json={"accounts": []})
            assert bad.status_code == 400

            # Start XRPL testnet poller via FastAPI
            started = client.post(
                "/api/v1/xrpl/start",
                headers=admin_hdr,
                json={
                    "network": "testnet",
                    "mode": "poll",
                    "accounts": ["rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"],
                    "poll_interval_seconds": 1.0,
                    "alert_risk_threshold": 60.0,
                    "case_risk_threshold": 80.0,
                },
            )
            assert started.status_code == 200
            s_json = started.json()
            assert s_json["running"] is True
            assert s_json["network"] == "testnet"
            assert s_json["accounts"] == ["rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"]

            status_resp = client.get("/api/v1/xrpl/status", headers=admin_hdr)
            assert status_resp.status_code == 200
            assert status_resp.json()["running"] is True

            stopped = client.post("/api/v1/xrpl/stop", headers=admin_hdr)
            assert stopped.status_code == 200
            assert stopped.json()["running"] is False
    finally:
        asyncio.run(xrpl_ingestor.stop())
        asyncio.run(eng.dispose())
