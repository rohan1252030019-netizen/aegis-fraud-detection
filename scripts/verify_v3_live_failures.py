"""Live failure-drill verification against real isolated services.

Runs against the live stack (PostgreSQL/API/ML + disposable Redis, Neo4j and
ClickHouse containers). Stops/restarts ONLY the named aegis_v3_* disposable
containers created for verification. Verifies explicit degradation, outbox
rollback/retry without false PUBLISHED, recovery after restart, reconciliation
mismatch detection and rebuild recovery. Writes structured evidence JSON.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.database import AsyncSessionLocal  # noqa: E402
from app.events.outbox import consume_outbox, envelope_from_row  # noqa: E402
from app.models.event import EventOutbox, EventProcessed  # noqa: E402
from app.services import clickhouse_analytics as ch  # noqa: E402
from app.services import feature_store, neo4j_graph  # noqa: E402
from app.services.reconciliation import reconcile_tenant  # noqa: E402


def _docker(*args: str, timeout: int = 90, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
    )


def _docker_rm(name: str) -> None:
    _docker("rm", "-f", name)


def _stop(name: str) -> None:
    _docker("stop", name, timeout=60)


def _start_redis() -> None:
    _docker_rm("aegis_v3_redis")
    res = _docker(
        "run", "-d", "--rm", "--name", "aegis_v3_redis",
        "-p", "127.0.0.1:56379:6379",
        "redis:7-alpine", "redis-server", "--save", "", "--appendonly", "no",
    )
    for _ in range(30):
        time.sleep(0.5)
        ping = _docker("exec", "aegis_v3_redis", "redis-cli", "ping")
        if ping.returncode == 0 and "PONG" in ping.stdout:
            return
    raise RuntimeError(f"Redis failed to start: {res.stdout} {res.stderr}")


def _start_neo4j() -> None:
    _docker_rm("aegis_v3_neo4j")
    res = _docker(
        "run", "-d", "--rm", "--memory=1g", "--name", "aegis_v3_neo4j",
        "-e", "NEO4J_AUTH=neo4j/aegis_neo4j_pw",
        "-e", "NEO4J_server_memory_heap_max__size=512m",
        "-e", "NEO4J_server_memory_pagecache_size=256m",
        "-p", "127.0.0.1:57687:7687", "-p", "127.0.0.1:57474:7474",
        "neo4j:5-community",
    )
    for _ in range(60):
        time.sleep(2)
        check = _docker(
            "exec", "aegis_v3_neo4j", "cypher-shell", "-u", "neo4j",
            "-p", "aegis_neo4j_pw", "RETURN 1;", timeout=20,
        )
        if check.returncode == 0:
            return
    raise RuntimeError(f"Neo4j failed to start: {res.stdout} {res.stderr}")


def _start_clickhouse() -> None:
    _docker_rm("aegis_v3_clickhouse")
    _docker(
        "run", "-d", "--rm", "--name", "aegis_v3_clickhouse",
        "-e", "CLICKHOUSE_USER=aegis",
        "-e", "CLICKHOUSE_PASSWORD=clickhouse_pw",
        "-e", "CLICKHOUSE_DB=aegis_analytics",
        "-e", "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1",
        "-p", "127.0.0.1:58123:8123", "-p", "127.0.0.1:59000:9000",
        "clickhouse/clickhouse-server:24.8",
    )
    for _ in range(45):
        time.sleep(2)
        try:
            resp = httpx.get("http://127.0.0.1:58123/ping", timeout=3.0)
            if resp.status_code == 200:
                ch._schema_ready.clear()
                return
        except Exception:
            pass
    raise RuntimeError("ClickHouse failed to start")


async def _outbox_row_for_sender(org_id: str, sender: str) -> tuple[EventOutbox | None, int]:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(EventOutbox)
                .where(
                    EventOutbox.org_id == org_id,
                    EventOutbox.event_type == "transaction.ingested",
                    EventOutbox.aggregate_id == sender,
                )
                .order_by(EventOutbox.created_at.desc())
            )
        ).scalars().all()
        row = rows[0] if rows else None
        if row is None:
            return None, 0
        processed = len(
            (
                await db.execute(
                    select(EventProcessed).where(EventProcessed.event_id == row.event_id)
                )
            ).scalars().all()
        )
        return row, processed


async def _make_available(sender: str, org_id: str) -> None:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(EventOutbox).where(
                    EventOutbox.org_id == org_id,
                    EventOutbox.event_type == "transaction.ingested",
                    EventOutbox.aggregate_id == sender,
                    EventOutbox.status == "PENDING",
                )
            )
        ).scalars().all()
        for row in rows:
            row.available_at = datetime.now(timezone.utc)
        await db.commit()


async def _replay_redis_from_outbox(org_id: str) -> int:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(EventOutbox)
                .where(
                    EventOutbox.org_id == org_id,
                    EventOutbox.event_type == "transaction.ingested",
                    EventOutbox.status == "PUBLISHED",
                )
                .order_by(EventOutbox.occurred_at.asc())
            )
        ).scalars().all()
    replayed = 0
    for row in rows:
        envelope = envelope_from_row(row)
        result = await feature_store.apply_transaction_event_from_envelope(envelope)
        if result.get("applied"):
            replayed += 1
    return replayed


async def _drain(org_id: str, max_rounds: int = 8) -> dict[str, Any]:
    published = duplicates = failed = dead = claimed = 0
    for _ in range(max_rounds):
        result = await consume_outbox(
            AsyncSessionLocal,
            limit=100,
            org_id=org_id,
            max_attempts=3,
            retry_base_seconds=0.2,
            retry_max_seconds=2.0,
        )
        claimed += result.claimed
        published += result.published
        duplicates += result.duplicates
        failed += result.failed
        dead += result.dead_lettered
        if result.claimed == 0:
            break
        if result.failed and result.published == 0 and result.duplicates == 0:
            break
    return {
        "claimed": claimed,
        "published": published,
        "duplicates": duplicates,
        "failed": failed,
        "dead_lettered": dead,
    }


def _record(tx_id: str, sender: str, receiver: str) -> dict[str, Any]:
    occurred = datetime.now(timezone.utc)
    return {
        "transaction_id": tx_id,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": 185000.0,
        "currency": "USD",
        "occurred_at": occurred.isoformat(),
        "source": "failure-drill",
        "transaction_type": "TRANSFER",
        "type": "TRANSFER",
        "step": 320,
        "nameOrig": sender,
        "nameDest": receiver,
        "oldbalanceOrg": 185000.0,
        "newbalanceOrig": 0.0,
        "oldbalanceDest": 0.0,
        "newbalanceDest": 185000.0,
        "channel": "mobile",
        "country": "US",
        "location": "New York",
        "device_id": "DEV-FAIL",
        "ip_address": "10.88.0.1",
    }


async def main() -> int:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    admin_email = os.environ.get("AEGIS_VERIFY_ADMIN_EMAIL", "live.admin@aegis.local")
    admin_password = os.environ.get(
        "AEGIS_VERIFY_ADMIN_PASSWORD", "Live_Admin_Pass_2026!"
    )
    evidence_path = Path(
        os.environ.get(
            "AEGIS_FAILURE_EVIDENCE",
            str(
                ROOT
                / "docs"
                / "v3"
                / "evidence"
                / "2026-12-18-live-failure-drills.json"
            ),
        )
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checks": {},
        "status": "RUNNING",
    }
    checks = report["checks"]
    suffix = uuid.uuid4().hex[:8]

    async with httpx.AsyncClient(base_url=base_url, timeout=90.0) as client:
        login = await client.post(
            "/api/v1/auth/login",
            data={"username": admin_email, "password": admin_password},
        )
        login.raise_for_status()
        token = login.json().get("access_token")
        admin_headers = {"Authorization": f"Bearer {token}"}
        me = (await client.get("/api/v1/auth/me", headers=admin_headers)).json()
        org_id = str(me["org_id"])
        report["org_id"] = org_id
        created = await client.post(
            "/api/v1/service-clients",
            headers=admin_headers,
            json={
                "name": f"failure-drill-{suffix}",
                "scopes": ["ingest:write", "events:read"],
                "ttl_days": 1,
            },
        )
        created.raise_for_status()
        service_headers = {
            "X-AEGIS-Service-Id": created.json()["client"]["id"],
            "X-AEGIS-Service-Secret": created.json()["secret"],
        }

        async def ingest(tag: str) -> tuple[str, str, str, httpx.Response]:
            tx_id = f"TX-FAIL-{tag}-{suffix}"
            sender = f"ACC_FAIL_{tag}_{suffix}"
            receiver = f"ACC_FAIL_R_{tag}_{suffix}"
            resp = await client.post(
                "/api/v1/stream/transactions",
                headers=service_headers,
                json={
                    "transactions": [_record(tx_id, sender, receiver)],
                    "source": "failure-drill",
                },
            )
            return tx_id, sender, receiver, resp

        # ------------------------------------------------------------------
        # 1. Redis outage -> explicit UNAVAILABLE + outbox retry/recovery
        # ------------------------------------------------------------------
        _stop("aegis_v3_redis")
        await asyncio.sleep(0.5)
        redis_status_down = await feature_store.feature_store_status()
        health_down = await client.get(
            "/api/v1/system/pipeline-health", headers=admin_headers
        )
        health_down.raise_for_status()
        tx_r, sender_r, receiver_r, ingest_r = await ingest("REDIS")
        assert ingest_r.status_code == 200 and ingest_r.json()["accepted"] == 1
        drain_r1 = await _drain(org_id)
        row_r, processed_r = await _outbox_row_for_sender(org_id, sender_r)
        checks["redis_down"] = {
            "feature_store_status": redis_status_down.get("status"),
            "health_feature_store_status": health_down.json()
            .get("services", {})
            .get("feature_store", {})
            .get("status"),
            "ingest_status": ingest_r.status_code,
            "drain": drain_r1,
            "outbox_status": row_r.status if row_r else None,
            "outbox_attempts": int(row_r.attempts) if row_r else None,
            "processed_rows": processed_r,
        }
        assert redis_status_down.get("status") == "UNAVAILABLE"
        assert checks["redis_down"]["health_feature_store_status"] == "UNAVAILABLE"
        assert row_r is not None and row_r.status == "PENDING" and processed_r == 0

        _start_redis()
        await _make_available(sender_r, org_id)
        drain_r2 = await _drain(org_id)
        row_r2, processed_r2 = await _outbox_row_for_sender(org_id, sender_r)
        redis_replayed = await _replay_redis_from_outbox(org_id)
        online_r = await feature_store.get_entity_features(org_id, sender_r)
        checks["redis_recovered"] = {
            "drain": drain_r2,
            "outbox_status": row_r2.status if row_r2 else None,
            "processed_rows": processed_r2,
            "replayed_events_after_restart": redis_replayed,
            "feature_status": online_r.get("status"),
            "feature_tx_count": online_r.get("features", {}).get("tx_count_total"),
        }
        assert row_r2 is not None and row_r2.status == "PUBLISHED"
        assert processed_r2 == 1
        assert online_r.get("status") == "FRESH"
        assert online_r["features"]["tx_count_total"] == 1

        # ------------------------------------------------------------------
        # 2. Neo4j outage -> graph status UNAVAILABLE, SQL fallback, retry
        # ------------------------------------------------------------------
        _stop("aegis_v3_neo4j")
        await asyncio.sleep(1.0)
        graph_down = await neo4j_graph.graph_status(org_id=org_id)
        tx_n, sender_n, receiver_n, ingest_n = await ingest("NEO4J")
        graph_api_down = await client.get(
            f"/api/v1/graph/subgraph/{sender_n}", headers=admin_headers
        )
        drain_n1 = await _drain(org_id)
        row_n, processed_n = await _outbox_row_for_sender(org_id, sender_n)
        online_n = await feature_store.get_entity_features(org_id, sender_n)
        checks["neo4j_down"] = {
            "graph_status": graph_down.get("status"),
            "graph_api_status": graph_api_down.status_code,
            "graph_api_source": graph_api_down.json().get("source")
            if graph_api_down.status_code == 200
            else None,
            "graph_api_degraded": graph_api_down.json().get("degraded")
            if graph_api_down.status_code == 200
            else None,
            "drain": drain_n1,
            "outbox_status": row_n.status if row_n else None,
            "outbox_attempts": int(row_n.attempts) if row_n else None,
            "processed_rows": processed_n,
            "redis_already_applied": online_n.get("status"),
        }
        assert graph_down.get("status") == "UNAVAILABLE"
        if graph_api_down.status_code == 200:
            assert graph_api_down.json().get("source") == "sql"
            assert graph_api_down.json().get("degraded") is True
        assert row_n is not None and row_n.status == "PENDING" and processed_n == 0
        assert online_n.get("status") == "FRESH"

        _start_neo4j()
        await _make_available(sender_n, org_id)
        drain_n2 = await _drain(org_id)
        row_n2, processed_n2 = await _outbox_row_for_sender(org_id, sender_n)
        sub_n = await neo4j_graph.query_account_subgraph(org_id, sender_n, limit=10)
        graph_backfill = await neo4j_graph.backfill_transactions(
            AsyncSessionLocal, org_id, batch_size=100
        )
        graph_api_up = await client.get(
            f"/api/v1/graph/subgraph/{sender_n}", headers=admin_headers
        )
        checks["neo4j_recovered"] = {
            "drain": drain_n2,
            "outbox_status": row_n2.status if row_n2 else None,
            "processed_rows": processed_n2,
            "backfill_transactions": graph_backfill.get("transactions_projected"),
            "graph_api_status": graph_api_up.status_code,
            "graph_api_source": graph_api_up.json().get("source")
            if graph_api_up.status_code == 200
            else None,
            "edges": len(sub_n.get("edges") or []),
        }
        assert row_n2 is not None and row_n2.status == "PUBLISHED"
        assert processed_n2 == 1
        assert any(edge["transaction_id"] == tx_n for edge in sub_n["edges"])
        if graph_api_up.status_code == 200:
            assert graph_api_up.json().get("source") == "neo4j"

        # ------------------------------------------------------------------
        # 3. ClickHouse outage -> retry/recovery + live backfill/reconciliation
        # ------------------------------------------------------------------
        _start_clickhouse()
        # enable clickhouse for this verification process only
        settings.CLICKHOUSE_ENABLED = True
        settings.CLICKHOUSE_READS_ENABLED = True
        settings.CLICKHOUSE_URL = "http://127.0.0.1:58123"
        settings.CLICKHOUSE_DATABASE = "aegis_analytics"
        settings.CLICKHOUSE_USER = "aegis"
        settings.CLICKHOUSE_PASSWORD = "clickhouse_pw"
        settings.CLICKHOUSE_TIMEOUT_SECONDS = 5.0
        ch._schema_ready.clear()
        await ch.ensure_schema()
        status_up = await ch.clickhouse_status()
        assert status_up["status"] == "OPERATIONAL", status_up
        _stop("aegis_v3_clickhouse")
        await asyncio.sleep(1.0)
        ch_status_down = await ch.clickhouse_status()
        tx_c, sender_c, receiver_c, ingest_c = await ingest("CLICKHOUSE")
        drain_c1 = await _drain(org_id)
        row_c, processed_c = await _outbox_row_for_sender(org_id, sender_c)
        checks["clickhouse_down"] = {
            "status": ch_status_down.get("status"),
            "ingest_status": ingest_c.status_code,
            "drain": drain_c1,
            "outbox_status": row_c.status if row_c else None,
            "outbox_attempts": int(row_c.attempts) if row_c else None,
            "processed_rows": processed_c,
        }
        assert ch_status_down.get("status") == "UNAVAILABLE"
        assert row_c is not None and row_c.status == "PENDING" and processed_c == 0

        _start_clickhouse()
        await ch.ensure_schema()
        await _make_available(sender_c, org_id)
        drain_c2 = await _drain(org_id)
        row_c2, processed_c2 = await _outbox_row_for_sender(org_id, sender_c)
        # Backfill all historically published rows into the fresh ClickHouse,
        # then verify live reconciliation against SQL/Redis/Neo4j/ClickHouse.
        backfill = await ch.backfill_outbox_events(
            AsyncSessionLocal, org_id=org_id, batch_size=50
        )
        recon = await reconcile_tenant(
            AsyncSessionLocal,
            org_id,
            max_ids=1000,
            check_clickhouse=True,
            check_neo4j=True,
            check_feature_store=True,
        )
        ch_ids = await ch.list_event_ids_for_org(org_id, limit=1000)
        checks["clickhouse_recovered"] = {
            "drain": drain_c2,
            "outbox_status": row_c2.status if row_c2 else None,
            "processed_rows": processed_c2,
            "backfill": backfill,
            "projected_event_ids": len(ch_ids["event_ids"]),
            "reconciliation_status": recon.get("status"),
            "stores": {
                key: value.get("status")
                for key, value in (recon.get("stores") or {}).items()
            },
            "mismatches": recon.get("mismatches"),
        }
        assert row_c2 is not None and row_c2.status == "PUBLISHED"
        assert processed_c2 == 1
        assert recon.get("status") == "OK", checks["clickhouse_recovered"]

        # ------------------------------------------------------------------
        # 4. Reconciliation mismatch (delete Redis tenant keys) + rebuild recovery
        # ------------------------------------------------------------------
        settings.CLICKHOUSE_ENABLED = False
        settings.CLICKHOUSE_READS_ENABLED = False
        cleared = await feature_store.clear_tenant_features(org_id)
        recon_mismatch = await reconcile_tenant(
            AsyncSessionLocal,
            org_id,
            max_ids=1000,
            check_clickhouse=False,
            check_neo4j=True,
            check_feature_store=True,
        )
        # Rebuild Redis from published SQL transaction events (real replay).
        replayed = await _replay_redis_from_outbox(org_id)
        recon_repaired = await reconcile_tenant(
            AsyncSessionLocal,
            org_id,
            max_ids=1000,
            check_clickhouse=False,
            check_neo4j=True,
            check_feature_store=True,
        )
        checks["reconciliation_drill"] = {
            "cleared_keys": cleared.get("deleted_keys"),
            "mismatch_status": recon_mismatch.get("status"),
            "mismatch_stores": {
                key: value.get("status")
                for key, value in (recon_mismatch.get("stores") or {}).items()
            },
            "mismatch_issues": recon_mismatch.get("mismatches"),
            "replayed_events": replayed,
            "repaired_status": recon_repaired.get("status"),
            "repaired_stores": {
                key: value.get("status")
                for key, value in (recon_repaired.get("stores") or {}).items()
            },
        }
        assert recon_mismatch.get("status") == "MISMATCH"
        assert recon_mismatch["stores"]["feature_store"]["status"] == "MISMATCH"
        assert replayed >= 1
        assert recon_repaired.get("status") == "OK", checks["reconciliation_drill"]

    # Leave ClickHouse stopped after the drill; Redis/Neo4j remain available for
    # subsequent frontend verification if needed.
    _stop("aegis_v3_clickhouse")
    report["status"] = "PASS"
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "evidence": str(evidence_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
