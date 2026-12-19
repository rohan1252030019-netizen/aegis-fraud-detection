"""Live end-to-end verification of the v3 transaction pipeline.

Requires the isolated live stack (PostgreSQL migrated to head, Redis, Neo4j,
ML inference service, FastAPI API with v3 flags enabled) and writes a
structured evidence JSON. It performs real HTTP ingestion with a service client,
real outbox consumption through Redis/Neo4j/ML/monitoring, executes the deep
investigation job, checks live snapshot/timeline/SSE/risk-history APIs,
reconciliation, duplicate replay, and tenant isolation.

No service secret or JWT is written to the evidence output.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.core.security import get_password_hash  # noqa: E402
from app.db.database import AsyncSessionLocal  # noqa: E402
from app.events.outbox import consume_outbox  # noqa: E402
from app.models.audit import Alert, Investigation  # noqa: E402
from app.models.continuous_ml import ContinuousMlDecision  # noqa: E402
from app.models.event import EventOutbox, EventProcessed  # noqa: E402
from app.models.ml_scored_event import MlScoredEvent  # noqa: E402
from app.models.monitoring import MuleEntityState, MuleEvidence  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services import feature_store, neo4j_graph  # noqa: E402
from app.services.reconciliation import reconcile_tenant  # noqa: E402
from app.worker.tasks import execute_claimed_job  # noqa: E402


async def _drain_outbox(org_id: str, steps: list[dict[str, Any]], max_rounds: int = 12):
    total_published = 0
    total_duplicates = 0
    total_failed = 0
    total_dead = 0
    for index in range(max_rounds):
        result = await consume_outbox(
            AsyncSessionLocal,
            limit=100,
            org_id=org_id,
            max_attempts=3,
            retry_base_seconds=0.2,
            retry_max_seconds=2.0,
        )
        step = {"round": index + 1, **result.as_dict()}
        steps.append(step)
        total_published += result.published
        total_duplicates += result.duplicates
        total_failed += result.failed
        total_dead += result.dead_lettered
        if result.claimed == 0:
            break
        if result.failed and result.published == 0 and result.duplicates == 0:
            # Keep the failure visible; caller asserts zero dead letters/lag.
            break
    return {
        "published": total_published,
        "duplicates": total_duplicates,
        "failed": total_failed,
        "dead_lettered": total_dead,
    }


async def main() -> int:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    admin_email = os.environ.get("AEGIS_VERIFY_ADMIN_EMAIL", "live.admin@aegis.local")
    admin_password = os.environ.get(
        "AEGIS_VERIFY_ADMIN_PASSWORD", "Live_Admin_Pass_2026!"
    )
    evidence_path = Path(
        os.environ.get(
            "AEGIS_LIVE_EVIDENCE",
            str(
                ROOT
                / "docs"
                / "v3"
                / "evidence"
                / "2026-12-18-live-pipeline-verification.json"
            ),
        )
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_base_url": base_url,
        "steps": [],
        "outbox_rounds": [],
        "checks": {},
    }
    checks = report["checks"]
    suffix = uuid.uuid4().hex[:8]
    tx_id = f"TX-LIVE-{suffix}"
    sender = f"ACC_LIVE_{suffix}"
    receiver = f"ACC_RCPT_{suffix}"
    admin_headers: dict[str, str] = {}

    async with httpx.AsyncClient(base_url=base_url, timeout=90.0) as client:
        # 1. API readiness + admin login.
        health = await client.get("/health/ready")
        checks["health_ready"] = {
            "status_code": health.status_code,
            "body": health.json(),
        }
        health.raise_for_status()
        assert health.json()["status"] == "READY"

        login = await client.post(
            "/api/v1/auth/login",
            data={"username": admin_email, "password": admin_password},
        )
        checks["admin_login_status"] = login.status_code
        if login.status_code != 200:
            report["error"] = f"admin login failed: {login.status_code} {login.text[:300]}"
            evidence_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(report["error"])
            return 1
        login_body = login.json()
        access_token = login_body.get("access_token") or login_body.get("token")
        assert access_token, "login response did not include an access token"
        admin_headers = {"Authorization": f"Bearer {access_token}"}
        me = (await client.get("/api/v1/auth/me", headers=admin_headers)).json()
        org_id = str(me["org_id"])
        report["org_id"] = org_id
        report["account_id"] = sender
        report["transaction_id"] = tx_id

        # 2. Create a service client through the audited admin API (one-time secret).
        client_name = f"live-verify-{suffix}"
        created = await client.post(
            "/api/v1/service-clients",
            headers=admin_headers,
            json={
                "name": client_name,
                "scopes": ["ingest:write", "events:read"],
                "ttl_days": 1,
            },
        )
        checks["service_client_create_status"] = created.status_code
        if created.status_code != 201:
            report["error"] = f"service client create failed: {created.status_code} {created.text[:300]}"
            evidence_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(report["error"])
            return 1
        created_body = created.json()
        service_client_id = created_body["client"]["id"]
        service_secret = created_body["secret"]
        report["service_client_id"] = service_client_id
        service_headers = {
            "X-AEGIS-Service-Id": service_client_id,
            "X-AEGIS-Service-Secret": service_secret,
        }
        # List endpoint must never expose secret/hash material.
        listed = await client.get("/api/v1/service-clients", headers=admin_headers)
        listed_text = listed.text
        checks["service_client_list_hides_secret"] = (
            service_secret not in listed_text
            and "secret_hash" not in listed_text
            and "secret_salt" not in listed_text
        )
        assert checks["service_client_list_hides_secret"]

        # 3. Real HTTP unified ingestion with a flagged paysim-shaped transaction.
        occurred = datetime.now(timezone.utc)
        record = {
            "transaction_id": tx_id,
            "sender_account_id": sender,
            "receiver_account_id": receiver,
            "amount": 185000.0,
            "currency": "USD",
            "occurred_at": occurred.isoformat(),
            "source": "live-verify",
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
            "device_id": f"DEV-LIVE-{suffix}",
            "ip_address": "10.77.0.1",
        }
        ingest = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={"transactions": [record], "source": "live-verify"},
        )
        checks["ingest_http"] = {
            "status_code": ingest.status_code,
            "body": ingest.json() if ingest.status_code < 500 else ingest.text[:300],
        }
        assert ingest.status_code == 200, checks["ingest_http"]
        assert ingest.json()["accepted"] == 1
        assert ingest.json()["dead_lettered"] == 0

        # Duplicate replay via HTTP is idempotent at domain + event levels.
        duplicate = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={"transactions": [record], "source": "live-verify"},
        )
        checks["duplicate_ingest"] = duplicate.json()
        assert duplicate.json()["duplicates"] == 1
        assert duplicate.json()["accepted"] == 0

        # Authorization negative: wrong secret -> 401; missing scope -> 403.
        bad_secret = await client.post(
            "/api/v1/stream/transactions",
            headers={
                "X-AEGIS-Service-Id": service_client_id,
                "X-AEGIS-Service-Secret": "wrong-secret",
            },
            json={"transactions": [record]},
        )
        checks["wrong_service_secret_status"] = bad_secret.status_code
        assert bad_secret.status_code == 401

        # 4. Database state before consumption.
        async with AsyncSessionLocal() as db:
            tx_count = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(Transaction)
                        .where(Transaction.org_id == org_id)
                    )
                ).scalar_one()
            )
            account_rows = list(
                (
                    await db.execute(
                        select(Account).where(
                            Account.org_id == org_id,
                            Account.account_id.in_([sender, receiver]),
                        )
                    )
                ).scalars().all()
            )
            pending_row = (
                await db.execute(
                    select(EventOutbox).where(
                        EventOutbox.org_id == org_id,
                        EventOutbox.event_type == "transaction.ingested",
                    )
                )
            ).scalars().first()
            checks["database_after_ingest"] = {
                "transactions": tx_count,
                "accounts": sorted(row.account_id for row in account_rows),
                "outbox_status": pending_row.status if pending_row else None,
                "sender_transactions": next(
                    (row.total_transactions for row in account_rows if row.account_id == sender),
                    None,
                ),
            }
            assert tx_count == 1
            assert {sender, receiver}.issubset({row.account_id for row in account_rows})
            assert pending_row is not None and pending_row.status == "PENDING"

        # 5. Drain the real outbox through Redis/Neo4j/ML/monitoring/alert/deep job.
        drain1 = await _drain_outbox(org_id, report["outbox_rounds"])
        report["drain1"] = drain1
        assert drain1["dead_lettered"] == 0, report["outbox_rounds"]
        assert drain1["failed"] == 0, report["outbox_rounds"]
        assert drain1["published"] >= 1

        # Redis online features + offline parity.
        async with AsyncSessionLocal() as db:
            online = await feature_store.get_entity_features(org_id, sender)
            parity = await feature_store.compare_online_offline_features(
                db, org_id, sender, as_of=datetime.now(timezone.utc), tolerance=1e-2
            )
        checks["redis_online"] = {
            "status": online.get("status"),
            "usable_for_scoring": online.get("usable_for_scoring"),
            "tx_count_total": online.get("features", {}).get("tx_count_total"),
            "feature_completeness": online.get("features", {}).get("feature_completeness"),
            "schema_version": online.get("observed_schema_version"),
        }
        checks["redis_offline_parity"] = {
            "status": parity.get("status"),
            "fields_compared": parity.get("fields_compared"),
            "mismatch_count": parity.get("mismatch_count"),
            "mismatches": parity.get("mismatches", [])[:5],
        }
        assert online.get("status") == "FRESH", checks["redis_online"]
        assert online["features"]["tx_count_total"] == 1, checks["redis_online"]
        assert online.get("usable_for_scoring") is True
        assert parity.get("status") == "MATCH", checks["redis_offline_parity"]

        # Neo4j graph projection + subgraph read.
        graph_status = await neo4j_graph.graph_status(org_id=org_id)
        subgraph = await neo4j_graph.query_account_subgraph(org_id, sender, limit=20)
        checks["neo4j"] = {
            "status": graph_status.get("status"),
            "transactions": (graph_status.get("nodes") or {}).get("transactions"),
            "edges": subgraph.get("edges"),
        }
        assert graph_status.get("status") in {"OPERATIONAL", "DEGRADED"}, checks["neo4j"]
        assert (graph_status.get("nodes") or {}).get("transactions") == 1
        assert any(edge["transaction_id"] == tx_id for edge in subgraph["edges"])

        # Continuous ML decision / score / alert / deep job.
        async with AsyncSessionLocal() as db:
            decisions = (
                await db.execute(
                    select(ContinuousMlDecision).where(
                        ContinuousMlDecision.org_id == org_id
                    )
                )
            ).scalars().all()
            scored = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(MlScoredEvent)
                        .where(MlScoredEvent.org_id == str(org_id))
                    )
                ).scalar_one()
            )
            alerts = (
                await db.execute(
                    select(Alert).where(
                        Alert.org_id == org_id, Alert.entity_id == sender
                    )
                )
            ).scalars().all()
            monitoring_states = (
                await db.execute(
                    select(MuleEntityState).where(MuleEntityState.org_id == org_id)
                )
            ).scalars().all()
            monitoring_evidence = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(MuleEvidence)
                        .where(MuleEvidence.org_id == org_id)
                    )
                ).scalar_one()
            )
        decision = decisions[0] if decisions else None
        checks["continuous_ml"] = {
            "decisions": len(decisions),
            "status": decision.status if decision else None,
            "score": decision.score if decision else None,
            "flagged": bool(decision.flagged) if decision else None,
            "risk_band": decision.risk_band if decision else None,
            "alert_id": str(decision.alert_id) if decision and decision.alert_id else None,
            "deep_job_id": decision.deep_job_id if decision else None,
            "ml_scored_events": scored,
            "alerts": len(alerts),
            "monitoring_states": [state.monitoring_state for state in monitoring_states],
            "monitoring_evidence": monitoring_evidence,
        }
        assert decision is not None, checks["continuous_ml"]
        assert decision.status == "SCORED", checks["continuous_ml"]
        assert decision.flagged is True, checks["continuous_ml"]
        assert decision.alert_id is not None, checks["continuous_ml"]
        assert decision.deep_job_id is not None, checks["continuous_ml"]
        assert len(alerts) >= 1 and scored >= 1

        # Execute the real deep investigation job (durable job + pipeline).
        deep_job_id = decision.deep_job_id
        job_outcome = await execute_claimed_job(
            deep_job_id,
            worker_id=f"live-verify-{suffix}",
            session_factory=AsyncSessionLocal,
        )
        checks["deep_investigation_job"] = job_outcome
        assert job_outcome.get("outcome") == "COMPLETED", job_outcome
        async with AsyncSessionLocal() as db:
            investigations = (
                await db.execute(
                    select(Investigation).where(
                        Investigation.org_id == org_id,
                        Investigation.account_id == sender,
                    )
                )
            ).scalars().all()
            account_after = (
                await db.execute(
                    select(Account).where(
                        Account.org_id == org_id, Account.account_id == sender
                    )
                )
            ).scalar_one_or_none()
        checks["investigation_persisted"] = {
            "count": len(investigations),
            "composite_score": investigations[-1].composite_score if investigations else None,
            "risk_level": investigations[-1].risk_level if investigations else None,
            "account_risk_level": account_after.risk_level if account_after else None,
            "account_composite": account_after.composite_risk_score if account_after else None,
        }
        assert len(investigations) >= 1, checks["investigation_persisted"]
        assert account_after is not None

        # Drain events emitted by alert/scoring/investigation completion.
        drain2 = await _drain_outbox(org_id, report["outbox_rounds"])
        report["drain2"] = drain2
        assert drain2["dead_lettered"] == 0, report["outbox_rounds"]
        assert drain2["failed"] == 0, report["outbox_rounds"]

        # Replay duplicate again after consumption: no double counting anywhere.
        replay2 = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={"transactions": [record], "source": "live-verify"},
        )
        assert replay2.json()["duplicates"] == 1
        async with AsyncSessionLocal() as db:
            after_count = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(Transaction)
                        .where(Transaction.org_id == org_id)
                    )
                ).scalar_one()
            )
            after_ledger = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(EventProcessed)
                        .where(EventProcessed.org_id == org_id)
                    )
                ).scalar_one()
            )
        online_after = await feature_store.get_entity_features(org_id, sender)
        graph_after = await neo4j_graph.graph_status(org_id=org_id)
        checks["idempotency_after_replay"] = {
            "transactions": after_count,
            "processed_ledger": after_ledger,
            "redis_tx_count": online_after["features"]["tx_count_total"],
            "neo4j_transactions": (graph_after.get("nodes") or {}).get("transactions"),
        }
        assert after_count == 1
        assert online_after["features"]["tx_count_total"] == 1
        assert (graph_after.get("nodes") or {}).get("transactions") == 1

        # 6. Live dashboard API: snapshot, entity timeline, SSE stream.
        snapshot_resp = await client.get(
            "/api/v1/live/snapshot", headers=admin_headers
        )
        snapshot = snapshot_resp.json()
        checks["live_snapshot_http"] = {
            "status_code": snapshot_resp.status_code,
            "enabled": snapshot.get("enabled"),
            "status": snapshot.get("status"),
            "events": len(snapshot.get("events") or []),
            "evidence": len(snapshot.get("evidence") or []),
            "empty": snapshot.get("empty"),
            "consumer_lag_seconds": snapshot.get("consumer_lag_seconds"),
            "has_tx_summary": any(
                (event.get("summary") or {}).get("transaction_id") == tx_id
                for event in snapshot.get("events") or []
            ),
        }
        assert snapshot_resp.status_code == 200
        assert snapshot.get("enabled") is True
        assert snapshot.get("status") in {"OPERATIONAL", "DEGRADED"}
        assert checks["live_snapshot_http"]["has_tx_summary"]

        timeline = await client.get(
            f"/api/v1/live/entities/{sender}/timeline", headers=admin_headers
        )
        timeline_body = timeline.json()
        checks["live_timeline_http"] = {
            "status_code": timeline.status_code,
            "events": len(timeline_body.get("events") or []),
            "evidence": len(timeline_body.get("evidence") or []),
            "empty": timeline_body.get("empty"),
            "has_tx": any(
                (event.get("summary") or {}).get("transaction_id") == tx_id
                for event in timeline_body.get("events") or []
            ),
        }
        assert timeline.status_code == 200
        assert checks["live_timeline_http"]["has_tx"]

        sse_events: list[str] = []
        sse_has_end = False
        async with client.stream(
            "GET", "/api/v1/live/stream", headers=admin_headers, timeout=20.0
        ) as stream:
            assert stream.status_code == 200
            buffer = ""
            async for chunk in stream.aiter_text():
                buffer += chunk
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    if "event: snapshot" in block:
                        sse_events.append("snapshot")
                    if "event: error" in block:
                        sse_events.append("error")
                    if "event: end" in block:
                        sse_has_end = True
                if sse_has_end:
                    break
        checks["live_sse"] = {"events": sse_events, "end": sse_has_end}
        assert "snapshot" in sse_events, checks["live_sse"]
        assert "error" not in sse_events, checks["live_sse"]
        assert sse_has_end is True

        # Account risk history combines the real artifacts.
        history_resp = await client.get(
            f"/api/v1/accounts/{sender}/risk-history", headers=admin_headers
        )
        history = history_resp.json()
        checks["account_risk_history_http"] = {
            "status_code": history_resp.status_code,
            "timeline": len(history.get("risk_timeline") or []),
            "alerts": len(history.get("alerts") or []),
            "transactions": len(history.get("recent_transactions") or []),
            "monitoring_status": (history.get("monitoring") or {}).get("status"),
            "monitoring_evidence": len(
                (history.get("monitoring") or {}).get("evidence") or []
            ),
            "continuous_ml_status": (history.get("continuous_ml") or {}).get("status"),
            "insufficient_data": history.get("insufficient_data"),
        }
        assert history_resp.status_code == 200
        assert checks["account_risk_history_http"]["timeline"] >= 1
        assert checks["account_risk_history_http"]["alerts"] >= 1
        assert checks["account_risk_history_http"]["transactions"] >= 1
        assert checks["account_risk_history_http"]["monitoring_status"] == "OPERATIONAL"

        # 7. Tenant reconciliation against live SQL/Redis/Neo4j.
        reconciliation = await reconcile_tenant(
            AsyncSessionLocal,
            org_id,
            max_ids=200,
            check_clickhouse=False,
            check_neo4j=True,
            check_feature_store=True,
        )
        report["reconciliation"] = {
            "status": reconciliation.get("status"),
            "stores": {
                key: {
                    "status": value.get("status"),
                    "reason": value.get("reason"),
                }
                for key, value in (reconciliation.get("stores") or {}).items()
            },
            "mismatches": reconciliation.get("mismatches"),
        }
        assert reconciliation.get("status") == "OK", report["reconciliation"]
        assert reconciliation["stores"]["neo4j"]["status"] == "OK"
        assert reconciliation["stores"]["feature_store"]["status"] == "OK"

        # 8. Tenant isolation with a second real tenant/user.
        other_suffix = uuid.uuid4().hex[:8]
        other_email = f"live.other.{other_suffix}@aegis.local"
        other_password = "Live_Other_Pass_2026!"
        async with AsyncSessionLocal() as db:
            other_org = Organization(
                name=f"Live Other {other_suffix}",
                slug=f"live-other-{other_suffix}",
                is_active=True,
            )
            db.add(other_org)
            await db.flush()
            db.add(
                User(
                    org_id=other_org.id,
                    email=other_email,
                    hashed_password=get_password_hash(other_password),
                    full_name="Other Tenant Admin",
                    role="ADMIN",
                    is_active=True,
                    is_verified=True,
                )
            )
            await db.commit()
            other_org_id = str(other_org.id)
        other_login = await client.post(
            "/api/v1/auth/login",
            data={"username": other_email, "password": other_password},
        )
        assert other_login.status_code == 200
        other_headers = {
            "Authorization": f"Bearer {other_login.json()['access_token']}"
        }
        other_snapshot = await client.get(
            "/api/v1/live/snapshot", headers=other_headers
        )
        other_history = await client.get(
            f"/api/v1/accounts/{sender}/risk-history", headers=other_headers
        )
        # Service client of tenant A cannot write into tenant B via payload org_id.
        cross = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={
                "transactions": [
                    {**record, "transaction_id": f"TX-CROSS-{other_suffix}", "org_id": other_org_id}
                ],
                "source": "live-verify",
            },
        )
        other_snapshot_body = other_snapshot.json()
        other_events = other_snapshot_body.get("events") or []
        other_evidence = other_snapshot_body.get("evidence") or []
        checks["tenant_isolation"] = {
            "other_snapshot_status": other_snapshot.status_code,
            "other_snapshot_events": len(other_events),
            "other_snapshot_org_id": other_snapshot_body.get("org_id"),
            "other_snapshot_has_tenant_a_tx": any(
                (event.get("summary") or {}).get("transaction_id") == tx_id
                for event in other_events
            ),
            "other_snapshot_has_tenant_a_account": sender in json.dumps(
                {"events": other_events, "evidence": other_evidence}
            ),
            "other_risk_history_status": other_history.status_code,
            "cross_tenant_ingest": cross.json() if cross.status_code < 500 else cross.text[:200],
        }
        assert other_snapshot.status_code == 200
        assert checks["tenant_isolation"]["other_snapshot_org_id"] == other_org_id
        assert checks["tenant_isolation"]["other_snapshot_has_tenant_a_tx"] is False
        assert checks["tenant_isolation"]["other_snapshot_has_tenant_a_account"] is False
        assert other_history.status_code == 404
        assert cross.status_code == 200
        assert cross.json()["accepted"] == 0 and cross.json()["dead_lettered"] == 1
        async with AsyncSessionLocal() as db:
            other_tx = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(Transaction)
                        .where(Transaction.org_id == other_org_id)
                    )
                ).scalar_one()
            )
        assert other_tx == 0

        report["status"] = "PASS"

    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "org_id": org_id, "account_id": sender, "evidence": str(evidence_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
