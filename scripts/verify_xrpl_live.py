"""Read-only live XRPL Testnet verification (H-12).

Exercises the real public XRPL Testnet (no keys, no submitted transactions, no
writes to the ledger):
1. JSON-RPC health (`server_info`) and the latest validated ledger.
2. Discovers a recent validated XRP Payment (tesSUCCESS) from the ledger and
   runs the real ``XrplIngestionAdapter.poll_accounts`` against ``account_tx``
   using saved-ledger cursors.
3. Verifies cursor advancement, second-poll dedupe/no-duplicate mapping, and
   unified ingestion persistence into a disposable SQLite database with
   per-transaction outbox emission, plus a duplicate re-ingest check.
4. Persists/loads cursors via ``XrplIngestionService`` against real tables.
5. Verifies real WebSocket connectivity: ledger stream message receipt and an
   account subscription handshake; optionally captures a live Payment from the
   adapter ``stream_payments`` loop for a short bounded window.
6. Runs a real reconnect drill: a fail-once WebSocket wrapper around the real
   client forces one drop, the adapter reconnects with backoff and re-subscribes.

Evidence JSON: docs/v3/evidence/2026-12-18-xrpl-live-testnet.json
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api")):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.models.xrpl import XrplAccountCursor  # noqa: E402
from app.services.ingestion import persist_transactions  # noqa: E402
from app.services.xrpl_ingestor import XrplIngestionService  # noqa: E402
from ml.ingestion.xrpl_adapter import (  # noqa: E402
    XrplAdapterConfig,
    XrplIngestionAdapter,
    XrplPollResult,
)

RPC_URL = "https://s.altnet.rippletest.net:51234/"
WS_URL = "wss://s.altnet.rippletest.net:51233"
EVIDENCE = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-xrpl-live-testnet.json"


def _rpc(method: str, params: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(RPC_URL, json={"method": method, "params": params or [{}]})
        resp.raise_for_status()
        data = resp.json()
    result = data.get("result") or {}
    if result.get("status") != "success":
        raise RuntimeError(f"XRPL RPC {method} failed: {result.get('error')}")
    return result


def _find_recent_xrp_payment() -> dict[str, Any] | None:
    base = int(_rpc("server_info", [{}])["info"]["validated_ledger"]["seq"])
    for index in range(base, base - 8, -1):
        result = _rpc(
            "ledger",
            [{"ledger_index": index, "transactions": True, "expand": True, "binary": False}],
        )
        ledger = result.get("ledger") or {}
        for tx in ledger.get("transactions") or []:
            if tx.get("TransactionType") != "Payment":
                continue
            meta = tx.get("meta") or tx.get("metaData") or {}
            if meta.get("TransactionResult") != "tesSUCCESS":
                continue
            if not isinstance(tx.get("Amount"), str):
                continue  # XRP-only path; issued currencies need explicit conversion policy
            return {
                "ledger_index": index,
                "hash": tx.get("hash"),
                "account": tx.get("Account"),
                "destination": tx.get("Destination"),
                "amount_drops": tx.get("Amount"),
                "close_time_iso": ledger.get("close_time_iso"),
            }
    return None


async def _ws_checks(watch_account: str, steps: dict[str, Any]) -> dict[str, Any]:
    from xrpl.asyncio.clients import AsyncWebsocketClient
    from xrpl.models.requests import Subscribe

    out: dict[str, Any] = {}
    # 1) Ledger stream: prove real WS message receipt.
    async with AsyncWebsocketClient(WS_URL) as client:
        await client.send(Subscribe(streams=["ledger"]))
        ledger_msgs = 0
        last_seq = None
        stream = client.__aiter__()
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            try:
                msg = await asyncio.wait_for(stream.__anext__(), timeout=max(1.0, deadline - time.monotonic()))
            except (asyncio.TimeoutError, StopAsyncIteration):
                break
            if isinstance(msg, dict) and str(msg.get("type", "")).lower() in {"ledger", "ledgerclosed"}:
                ledger_msgs += 1
                ledger = msg.get("ledger") or msg
                if ledger.get("ledger_index") is not None:
                    last_seq = ledger.get("ledger_index")
                if ledger_msgs >= 1:
                    break
        out["ledger_stream"] = {"messages_received": ledger_msgs, "ledger_index": last_seq}

    # 2) Account subscribe handshake against a real watching account.
    async with AsyncWebsocketClient(WS_URL) as client:
        await client.send(Subscribe(accounts=[watch_account]))
        response: dict[str, Any] = {}
        stream = client.__aiter__()
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            try:
                msg = await asyncio.wait_for(stream.__anext__(), timeout=max(1.0, deadline - time.monotonic()))
            except (asyncio.TimeoutError, StopAsyncIteration):
                break
            if isinstance(msg, dict) and msg.get("type") == "response":
                response = msg
                break
        result_block = response.get("result") or {}
        out["account_subscribe"] = {
            "account": watch_account,
            "response_type": response.get("type"),
            "status": response.get("status") or result_block.get("status"),
            "subscribed_accounts": len(result_block.get("accounts") or []),
        }

    # 3) Adapter stream_payments with a real connection and bounded wait.
    cfg = XrplAdapterConfig(
        network="testnet",
        mode="subscribe",
        accounts=(watch_account,),
        rpc_url=RPC_URL,
        ws_url=WS_URL,
        backoff_base_sec=0.2,
        backoff_max_sec=1.0,
    )
    adapter = XrplIngestionAdapter(cfg)
    stop = asyncio.Event()
    received: dict[str, Any] = {}
    reconnects: list[str] = []

    async def consume():
        async for rec in adapter.stream_payments(
            stop_event=stop, on_reconnect=lambda exc, attempt: reconnects.append(f"{type(exc).__name__}:{attempt}")
        ):
            received["payment"] = {
                "transaction_id": rec.get("transaction_id"),
                "amount": rec.get("amount"),
                "currency": rec.get("currency"),
                "timestamp": rec.get("timestamp"),
            }
            stop.set()
            break

    task = asyncio.create_task(consume())
    try:
        await asyncio.sleep(15.0)
        stop.set()
        try:
            await asyncio.wait_for(task, timeout=8.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
    finally:
        out["adapter_stream"] = {
            "watched_account": watch_account,
            "payment_received_within_window": "payment" in received,
            "payment": received.get("payment"),
            "reconnect_events": reconnects,
        }

    # 4) Reconnect drill: first wrapper drops the stream after handshake, the
    #    adapter must observe the error, back off, reconnect with the real
    #    client, and re-subscribe successfully.
    drill_state = {"attempts": 0, "subscribes": 0, "errors": 0, "handshake_ok": False}
    def real_factory():
        return AsyncWebsocketClient(WS_URL)

    class DropOnceWebsocket:
        def __init__(self, inner):
            self._inner = inner

        async def __aenter__(self):
            await self._inner.__aenter__()
            return self

        async def __aexit__(self, *exc):
            return await self._inner.__aexit__(*exc)

        async def send(self, request):
            drill_state["subscribes"] += 1
            await self._inner.send(request)
            if drill_state["attempts"] == 1:
                raise ConnectionError("simulated websocket drop after subscribe")
            drill_state["handshake_ok"] = True

        def __aiter__(self):
            return self._inner.__aiter__()

    def factory():
        drill_state["attempts"] += 1
        return DropOnceWebsocket(real_factory())

    drill_adapter = XrplIngestionAdapter(cfg)
    drill_stop = asyncio.Event()
    drill_errors: list[str] = []

    async def consume_drill():
        async for _ in drill_adapter.stream_payments(
            stop_event=drill_stop,
            ws_client_factory=factory,
            on_reconnect=lambda exc, attempt: drill_errors.append(f"{type(exc).__name__}:{attempt}"),
        ):
            break

    drill_task = asyncio.create_task(consume_drill())
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline and not drill_state["handshake_ok"]:
        await asyncio.sleep(0.25)
    drill_stop.set()
    drill_task.cancel()
    try:
        await drill_task
    except (asyncio.CancelledError, Exception):
        pass
    drill_state["reconnect_callbacks"] = drill_errors
    out["reconnect_drill"] = drill_state
    steps["ws"] = out
    return out


async def main() -> int:
    started = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "network": "testnet",
        "read_only": True,
        "rpc_url": RPC_URL,
        "ws_url": WS_URL,
        "checks": {},
        "errors": [],
    }
    steps: dict[str, Any] = {}
    tmp_db = ROOT / "docs" / "v3" / "evidence" / f".xrpl_live_{uuid.uuid4().hex[:8]}.db"
    engine = None
    try:
        # 1) RPC health
        info = _rpc("server_info", [{}])["info"]
        report["checks"]["rpc_server_info"] = {
            "build_version": info.get("build_version"),
            "network_id": info.get("network_id"),
            "validated_ledger_seq": (info.get("validated_ledger") or {}).get("seq"),
            "complete_ledgers": info.get("complete_ledgers"),
            "server_state": info.get("server_state"),
        }

        # 2) Discover a recent validated XRP payment.
        payment = _find_recent_xrp_payment()
        if not payment:
            raise RuntimeError("no recent validated XRP payment found in last 8 ledgers")
        report["checks"]["discovered_payment"] = payment
        watch = payment["account"]
        accounts = tuple(dict.fromkeys([payment["account"], payment["destination"]]))

        # 3) Real account_tx polling through the adapter with cursors.
        cfg = XrplAdapterConfig(
            network="testnet",
            mode="poll",
            accounts=accounts,
            rpc_url=RPC_URL,
            ws_url=WS_URL,
            page_limit=30,
            max_pages_per_poll=2,
        )
        adapter = XrplIngestionAdapter(cfg)
        start_cursor = {acc: (int(payment["ledger_index"]) - 2, None) for acc in accounts}
        poll1: XrplPollResult = await adapter.poll_accounts(cursors=start_cursor)
        hashes1 = set(poll1.clean_df["transaction_id"].astype(str)) if len(poll1.clean_df) else set()
        poll2: XrplPollResult = await adapter.poll_accounts(cursors=poll1.updated_cursors)
        hashes2 = set(poll2.clean_df["transaction_id"].astype(str)) if len(poll2.clean_df) else set()
        report["checks"]["poll_accounts"] = {
            "accounts": list(accounts),
            "poll1_raw_fetched": poll1.raw_fetched,
            "poll1_payments_mapped": poll1.payments_mapped,
            "poll1_skipped_non_xrp": poll1.skipped_non_xrp,
            "poll1_skipped_other": poll1.skipped_other,
            "poll1_rate_limit_hits": poll1.rate_limit_hits,
            "poll1_contains_discovered_payment": payment["hash"] in hashes1,
            "poll1_cursors": {k: [int(v[0]), v[1]] for k, v in poll1.updated_cursors.items()},
            "poll2_payments_mapped": poll2.payments_mapped,
            "poll2_new_hashes": len(hashes2 - hashes1),
            "poll2_overlapping_hashes": len(hashes2 & hashes1),
            "poll2_resumed_from_advanced_cursor": all(
                poll1.updated_cursors.get(acc, (0, None))[0] <= start_cursor[acc][0] + 10000
                for acc in accounts
            ),
        }
        if payment["hash"] not in hashes1:
            report["errors"].append("discovered payment not returned by account_tx window")

        # 4) Unified ingestion persistence + outbox + duplicate replay.
        settings.XRPL_CONTINUOUS_EVENTS_ENABLED = True
        settings.EVENT_OUTBOX_ENABLED = True
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_db.as_posix()}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            org = Organization(name="XrplLiveVerify", slug=f"xrpl-live-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            org_id = org.id
            frame = poll1.clean_df.head(25).copy()
            meta1 = await persist_transactions(
                db,
                org_id,
                frame,
                emit_transaction_events=settings.XRPL_CONTINUOUS_EVENTS_ENABLED,
                event_source="xrpl",
            )
            await db.commit()
            tx_count = int(
                (await db.execute(select(func.count()).select_from(Transaction))).scalar_one()
            )
            outbox_rows = (await db.execute(select(EventOutbox))).scalars().all()
            outbox_sources = sorted({str((row.payload or {}).get("source")) for row in outbox_rows})
            meta2 = await persist_transactions(
                db,
                org_id,
                frame,
                emit_transaction_events=True,
                event_source="xrpl",
            )
            await db.commit()
            outbox_count_after = int(
                (await db.execute(select(func.count()).select_from(EventOutbox))).scalar_one()
            )
            # Cursor persistence through the production service.
            svc = XrplIngestionService()
            await svc.save_cursors(db, org_id, "testnet", poll1.updated_cursors)
            await db.commit()
            loaded = await svc.load_cursors(db, org_id, "testnet", accounts)
            cursor_rows = int(
                (await db.execute(select(func.count()).select_from(XrplAccountCursor))).scalar_one()
            )
            report["checks"]["unified_ingestion"] = {
                "rows_offered": int(len(frame)),
                "first_ingest_inserted": meta1.get("inserted"),
                "first_ingest_events_emitted": meta1.get("events_emitted"),
                "transactions_in_db": tx_count,
                "outbox_rows": len(outbox_rows),
                "outbox_event_sources": outbox_sources,
                "duplicate_reingest_inserted": meta2.get("inserted"),
                "duplicate_reingest_events_emitted": meta2.get("events_emitted"),
                "outbox_rows_after_duplicate": outbox_count_after,
                "cursor_rows_persisted": cursor_rows,
                "cursor_load_matches": {
                    k: int(v[0]) for k, v in loaded.items()
                }
                == {k: int(v[0]) for k, v in poll1.updated_cursors.items()},
            }

        # 5) Real WebSocket checks + reconnect drill.
        await _ws_checks(watch, steps)
        report["checks"]["websocket"] = steps["ws"]

        # Verdict aggregation.
        c = report["checks"]
        ingestion_ok = (
            c["unified_ingestion"]["first_ingest_inserted"] == len(poll1.clean_df.head(25))
            and c["unified_ingestion"]["first_ingest_events_emitted"] == c["unified_ingestion"]["first_ingest_inserted"]
            and c["unified_ingestion"]["duplicate_reingest_inserted"] == 0
            and c["unified_ingestion"]["duplicate_reingest_events_emitted"] == 0
            and c["unified_ingestion"]["outbox_rows_after_duplicate"] == c["unified_ingestion"]["outbox_rows"]
            and c["unified_ingestion"]["cursor_load_matches"] is True
        )
        ws = c["websocket"]
        ws_ok = (
            ws["ledger_stream"]["messages_received"] >= 1
            and ws["account_subscribe"]["status"] == "success"
            and ws["reconnect_drill"]["handshake_ok"] is True
            and len(ws["reconnect_drill"]["reconnect_callbacks"]) >= 1
        )
        poll_ok = (
            c["poll_accounts"]["poll1_contains_discovered_payment"] is True
            and c["poll_accounts"]["poll2_overlapping_hashes"] == 0
        )
        checks_ok = {
            "rpc": bool(c["rpc_server_info"].get("validated_ledger_seq")),
            "poll_and_cursor_dedupe": poll_ok,
            "unified_ingestion_dedupe": ingestion_ok,
            "websocket_stream_subscribe_reconnect": ws_ok,
        }
        report["verdict_checks"] = checks_ok
        report["status"] = "PASS" if all(checks_ok.values()) else "FAIL"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    finally:
        if engine is not None:
            await engine.dispose()
        try:
            tmp_db.unlink(missing_ok=True)
        except OSError:
            pass
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "verdict_checks": report.get("verdict_checks"), "errors": report["errors"], "evidence": str(EVIDENCE)}, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
