"""End-to-end coverage for API workflows that the unit suite did not exercise.

Seeds one tenant with accounts, transactions and a case, then drives the real
ASGI app through accounts, transactions, analytics, alerts, graph, cases,
investigation jobs, feedback, what-if, timeline, audit and model routes.
Regression companion to ``test_investigation_cancel_safety``: cancelling a job
must stay cooperative and the database must remain writable afterwards.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import get_db  # noqa: E402
from app.models.audit import Case  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from ml.threat_memory.store import ThreatMemoryStore  # noqa: E402


def _client(tmp_path: Path, monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine

    db_file = tmp_path / f"workflow_{uuid.uuid4().hex[:8]}.db"
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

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
    import app.services.job_store as job_store_mod
    import app.services.investigation_manager as inv_mod
    import app.worker.tasks as tasks_mod
    import app.api.v1.system_health as health_mod

    for mod in (job_store_mod, inv_mod, tasks_mod, health_mod):
        monkeypatch.setattr(mod, "AsyncSessionLocal", factory)

    import app.api.v1.cases as cases_mod

    monkeypatch.setattr(cases_mod, "threat_store", ThreatMemoryStore(storage_dir=str(tmp_path / "tm")))

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), eng, factory


async def _seed(factory):
    async with factory() as db:
        org = Organization(name="WorkflowBank", slug=f"wf-{uuid.uuid4().hex[:6]}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email="workflow@aegis.local",
            hashed_password=get_password_hash("WorkflowPass!1"),
            full_name="Workflow Admin",
            role=UserRole.SUPER_ADMIN.value,
            is_active=True,
        )
        db.add(user)
        db.add(
            Case(
                org_id=org.id,
                case_number="CASE-WORKFLOW-1",
                title="Coordinated mule ring: ACC_HUB",
                description="Workflow probe case.",
                status="OPEN",
                priority="HIGH",
            )
        )
        counterparties = [f"ACC_LEAF_{i}" for i in range(6)]
        for i, other in enumerate(counterparties):
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id=f"TX_WF_{i:03d}",
                    sender_account_id="ACC_HUB",
                    receiver_account_id=other,
                    amount=48000 + i * 100,
                    currency="INR",
                    transaction_type="TRANSFER",
                    timestamp=datetime(2026, 9, 14, 9, i, tzinfo=timezone.utc),
                )
            )
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id=f"TX_WF_R{i:03d}",
                    sender_account_id=other,
                    receiver_account_id="ACC_COLLECT",
                    amount=47000 + i * 90,
                    currency="INR",
                    transaction_type="TRANSFER",
                    timestamp=datetime(2026, 9, 14, 10, i, tzinfo=timezone.utc),
                )
            )
        db.add(
            Account(
                org_id=org.id,
                account_id="ACC_HUB",
                classification="MULE",
                risk_level="HIGH",
                composite_risk_score=88.0,
                total_transactions=6,
            )
        )
        await db.commit()
        return create_access_token({"sub": str(user.id), "email": user.email})


def test_api_workflow_routes_and_investigation_lifecycle(tmp_path: Path, monkeypatch):
    client, eng, factory = _client(tmp_path, monkeypatch)
    token = asyncio.run(_seed(factory))
    h = {"Authorization": f"Bearer {token}"}
    try:
        with client:
            # accounts + transactions + sample CSV
            r = client.get("/api/v1/accounts", headers=h)
            assert r.status_code == 200 and r.json()["total"] == 1
            r = client.get("/api/v1/accounts/ACC_HUB", headers=h)
            assert r.status_code == 200 and r.json()["account_id"] == "ACC_HUB"
            r = client.get("/api/v1/accounts/ACC_MISSING", headers=h)
            assert r.status_code == 404
            r = client.get("/api/v1/transactions?account_id=ACC_HUB", headers=h)
            assert r.status_code == 200 and r.json()["total"] == 6
            r = client.get("/api/v1/upload/sample", headers=h)
            assert r.status_code == 200 and "transaction_id" in r.text

            # analytics / alerts / graph
            assert client.get("/api/v1/analytics/overview", headers=h).status_code == 200
            r = client.get("/api/v1/alerts", headers=h)
            assert r.status_code == 200 and isinstance(r.json()["items"], list)
            r = client.get("/api/v1/graph/subgraph/ACC_HUB", headers=h)
            assert r.status_code == 200 and len(r.json()["nodes"]) >= 2
            r = client.get("/api/v1/graph/subgraph/ACC_LEAF_0?limit=1", headers=h)
            assert r.status_code == 200
            assert r.json()["truncated"] is True
            assert r.json()["edges"] == [{"source": "ACC_LEAF_0", "target": "ACC_COLLECT", "amount": 47000.0}]

            # cases
            r = client.get("/api/v1/cases", headers=h)
            assert r.status_code == 200 and r.json()["total"] == 1
            r = client.get("/api/v1/cases/CASE-WORKFLOW-1", headers=h)
            assert r.status_code == 200 and r.json()["case_number"] == "CASE-WORKFLOW-1"

            # synchronous investigation (real orchestrator over tenant data)
            r = client.get("/api/v1/cases/CASE-WORKFLOW-1/investigate/ACC_HUB", headers=h)
            assert r.status_code == 200, r.text[:300]
            body = r.json()
            assert "risk_profile" in body and "composite_score" in body["risk_profile"]
            assert body["case_id"] == "CASE-WORKFLOW-1"

            # async job: submit, observe terminal state, list
            r = client.post("/api/v1/cases/CASE-WORKFLOW-1/investigate/ACC_HUB", headers=h)
            assert r.status_code == 200, r.text[:300]
            job_id = r.json()["job_id"]
            deadline = time.monotonic() + 180
            final = {}
            while time.monotonic() < deadline:
                rr = client.get(f"/api/v1/cases/investigations/{job_id}", headers=h)
                assert rr.status_code == 200, rr.text[:300]
                final = rr.json()
                if final.get("status") in {"COMPLETED", "FAILED", "CANCELLED", "DEAD_LETTER"}:
                    break
                time.sleep(0.5)
            assert final.get("status") == "COMPLETED", final
            assert (final.get("result") or {}).get("risk_profile")

            r = client.get("/api/v1/cases/investigations", headers=h)
            assert r.status_code == 200 and any(i["job_id"] == job_id for i in r.json()["items"])

            # cooperative cancel of a second job, then the DB must stay writable
            r = client.post("/api/v1/cases/CASE-WORKFLOW-1/investigate/ACC_HUB", headers=h)
            job2 = r.json()["job_id"]
            r = client.post(f"/api/v1/cases/investigations/{job2}/cancel", headers=h)
            assert r.status_code == 200, r.text[:300]
            assert r.json()["status"] in {"CANCELLED", "COMPLETED", "FAILED", "RUNNING"}
            r = client.post(
                "/api/v1/cases/CASE-WORKFLOW-1/feedback",
                headers=h,
                json={"decision": "TRUE_POSITIVE", "notes": "probe", "analyst_name": "Probe", "account_id": "ACC_HUB"},
            )
            assert r.status_code == 200, r.text[:300]
            assert r.json()["threat_memory_updated"] is True

            # what-if + timeline
            r = client.post(
                "/api/v1/cases/CASE-WORKFLOW-1/what-if?account_id=ACC_HUB",
                headers=h,
                json={"ablations": ["TEMPORAL", "GRAPH"]},
            )
            assert r.status_code == 200, r.text[:300]
            r = client.get("/api/v1/cases/CASE-WORKFLOW-1/timeline?account_id=ACC_HUB", headers=h)
            assert r.status_code == 200 and "timeline_events" in r.json(), r.text[:300]

            # audit
            assert client.get("/api/v1/audit/events?limit=5", headers=h).status_code == 200
            r = client.get("/api/v1/audit/verify", headers=h)
            assert r.status_code == 200 and r.json()["status"] in {"VERIFIED", "EMPTY"}
            assert client.get("/api/v1/audit/checkpoints", headers=h).status_code == 200
            assert client.get("/api/v1/audit/export", headers=h).status_code == 200

            # system health + models
            r = client.get("/api/v1/system/pipeline-health", headers=h)
            assert r.status_code == 200 and isinstance(r.json(), dict)
            r = client.get("/api/v1/models", headers=h)
            assert r.status_code == 200 and isinstance(r.json(), list)
            assert client.get("/api/v1/models/drift", headers=h).status_code == 200
    finally:
        asyncio.run(eng.dispose())
