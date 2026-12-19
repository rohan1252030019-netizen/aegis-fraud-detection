"""Phase 7: live monitoring snapshot, entity timeline and SSE contracts.

Uses SQLite tables and a real FastAPI TestClient (local execution backend).
Checks tenant isolation, disabled/stale/error truthfulness, whitelisted event
summaries and absence of raw payload fields in API responses.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.monitoring import MuleEvidence  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services import live_monitoring as lm  # noqa: E402


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _factory(tmp_path: Path, name: str = "live.db"):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "LiveBank") -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email=f"analyst-{uuid.uuid4().hex[:8]}@aegis.local",
            hashed_password=get_password_hash("LivePass!1"),
            full_name="Live Analyst",
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        db.add(user)
        await db.commit()
        return org.id, user.id


async def _seed_event(
    factory,
    org_id: uuid.UUID,
    *,
    tx_id: str,
    aggregate_id: str = "ACC-SRC-1",
    sender: str | None = "ACC-SRC-1",
    receiver: str | None = "ACC-DST-1",
    status: str = "PUBLISHED",
    occurred_at: datetime | None = None,
    payload_extra: dict | None = None,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    occurred = occurred_at or _now()
    payload = {
        "transaction_id": tx_id,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": 123.45,
        "currency": "USD",
        "source": "live-test",
        "customer_note": "do-not-expose-note",
        "api_key": "sk-secret-do-not-expose",
    }
    if payload_extra:
        payload.update(payload_extra)
    async with factory() as db:
        db.add(
            EventOutbox(
                event_id=event_id,
                org_id=org_id,
                event_type="transaction.ingested",
                event_version=1,
                aggregate_type="account",
                aggregate_id=aggregate_id,
                producer="test",
                occurred_at=occurred,
                payload=payload,
                status=status,
                attempts=0,
                available_at=occurred,
                published_at=occurred if status == "PUBLISHED" else None,
                created_at=occurred,
            )
        )
        await db.commit()
    return event_id


async def _seed_evidence(
    factory, org_id: uuid.UUID, entity_id: str, *, evidence_type: str, summary: str
) -> None:
    async with factory() as db:
        db.add(
            MuleEvidence(
                org_id=org_id,
                entity_type="ACCOUNT",
                entity_id=entity_id,
                event_id=f"ev-{uuid.uuid4().hex[:12]}",
                evidence_type=evidence_type,
                source="test",
                summary=summary,
                payload={"note": "safe"},
                occurred_at=_now(),
            )
        )
        await db.commit()


def _enable(monkeypatch, **overrides):
    values = {
        "LIVE_MONITORING_ENABLED": True,
        "LIVE_MONITORING_POLL_SECONDS": 0.25,
        "LIVE_MONITORING_SSE_SECONDS": 0.35,
        "LIVE_MONITORING_MAX_EVENTS": 50,
        "EVENT_OUTBOX_ENABLED": True,
        "EVENT_OUTBOX_WORKER_ENABLED": True,
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)


def test_live_snapshot_disabled_is_explicit_not_synthetic(tmp_path: Path, monkeypatch):
    _enable(monkeypatch, LIVE_MONITORING_ENABLED=False)
    engine, factory = _factory(tmp_path)
    try:
        org_id, _ = asyncio.run(_new_org(factory))

        async def run():
            async with factory() as db:
                snap = await lm.live_snapshot(db, org_id)
                assert snap["status"] == "DISABLED"
                assert snap["enabled"] is False
                assert snap["events"] == []
                assert snap["evidence"] == []
                assert snap["empty"] is True
                assert snap["outbox"]["status"] == "DISABLED"
                assert snap["monitoring"]["status"] == "DISABLED"

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_live_snapshot_tenant_scoped_state_and_no_raw_payload(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a, _ = asyncio.run(_new_org(factory, "LiveAlpha"))
        org_b, _ = asyncio.run(_new_org(factory, "LiveBeta"))

        async def seed():
            await _seed_event(factory, org_a, tx_id="TX-A-1", status="PUBLISHED")
            await _seed_event(factory, org_a, tx_id="TX-A-2", status="DEAD_LETTER")
            await _seed_event(factory, org_b, tx_id="TX-B-1", status="PUBLISHED")
            await _seed_evidence(factory, org_a, "ACC-SRC-1", evidence_type="TRANSFER", summary="A ev")

        asyncio.run(seed())

        async def run():
            async with factory() as db:
                snap = await lm.live_snapshot(db, org_a)
                assert snap["enabled"] is True
                assert snap["status"] == "DEGRADED"  # failed outbox event present
                txs = {item["summary"].get("transaction_id") for item in snap["events"]}
                assert txs == {"TX-A-1", "TX-A-2"}
                assert "TX-B-1" not in txs
                assert len(snap["evidence"]) == 1
                assert snap["consumer_lag_seconds"] >= 0.0
                assert snap["stale_after_seconds"] >= 2.0
                assert snap["last_event_at"] is not None
                blob = json.dumps(snap)
                assert "do-not-expose-note" not in blob
                assert "sk-secret-do-not-expose" not in blob
                assert "customer_note" not in blob
                assert "api_key" not in blob

                # Tenant B snapshot never sees tenant A data.
                snap_b = await lm.live_snapshot(db, org_b)
                txs_b = {item["summary"].get("transaction_id") for item in snap_b["events"]}
                assert txs_b == {"TX-B-1"}

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_entity_timeline_matches_events_and_evidence(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    engine, factory = _factory(tmp_path)
    try:
        org_a, _ = asyncio.run(_new_org(factory, "TimelineAlpha"))
        org_b, _ = asyncio.run(_new_org(factory, "TimelineBeta"))

        async def seed():
            await _seed_event(
                factory, org_a, tx_id="TX-1", aggregate_id="ACC-1",
                sender="ACC-1", receiver="ACC-2",
            )
            await _seed_event(
                factory, org_a, tx_id="TX-2", aggregate_id="ACC-9",
                sender="ACC-9", receiver="ACC-1",
            )
            await _seed_event(
                factory, org_a, tx_id="TX-3", aggregate_id="ACC-8",
                sender="ACC-8", receiver="ACC-7",
            )
            await _seed_event(
                factory, org_b, tx_id="TX-OTHER", aggregate_id="ACC-1",
                sender="ACC-1", receiver="ACC-2",
            )
            await _seed_evidence(factory, org_a, "ACC-1", evidence_type="ALERT", summary="first")
            await _seed_evidence(factory, org_a, "ACC-9", evidence_type="ALERT", summary="other")
            await _seed_evidence(factory, org_b, "ACC-1", evidence_type="ALERT", summary="other tenant")

        asyncio.run(seed())

        async def run():
            async with factory() as db:
                out = await lm.entity_timeline(db, org_a, "ACC-1")
                txs = {item["summary"].get("transaction_id") for item in out["events"]}
                assert txs == {"TX-1", "TX-2"}
                assert "TX-3" not in txs and "TX-OTHER" not in txs
                assert len(out["evidence"]) == 1
                assert out["evidence"][0]["summary"] == "first"
                assert out["empty"] is False
                blob = json.dumps(out)
                assert "do-not-expose-note" not in blob
                assert "sk-secret-do-not-expose" not in blob

                empty = await lm.entity_timeline(db, org_a, "ACC-NOPE")
                assert empty["events"] == [] and empty["evidence"] == []
                assert empty["empty"] is True

                with pytest.raises(ValueError):
                    await lm.entity_timeline(db, org_a, "   ")

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def _http_client(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "EXECUTION_BACKEND", "local")
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'live_http.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    async def init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(init())
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    import app.main as main_mod

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), eng, factory


def test_live_monitoring_api_auth_disabled_tenant_and_sse(tmp_path: Path, monkeypatch):
    _enable(monkeypatch)
    client, eng, factory = _http_client(tmp_path, monkeypatch)
    try:
        org_a, _ = asyncio.run(_new_org(factory, "ApiAlpha"))
        org_b, _ = asyncio.run(_new_org(factory, "ApiBeta"))

        async def tokens():
            out = {}
            async with factory() as db:
                users = (
                    await db.execute(select(User).where(User.org_id.in_([org_a, org_b])))
                ).scalars().all()
                for user in users:
                    out[user.org_id] = create_access_token(
                        {"sub": str(user.id), "email": user.email}
                    )
            return out

        token_map = asyncio.run(tokens())
        headers_a = {"Authorization": f"Bearer {token_map[org_a]}"}
        headers_b = {"Authorization": f"Bearer {token_map[org_b]}"}

        asyncio.run(
            _seed_event(
                factory, org_a, tx_id="API-TX-A",
                occurred_at=_now() - timedelta(seconds=1),
            )
        )

        with client:
            # Missing auth rejected everywhere.
            assert client.get("/api/v1/live/snapshot").status_code == 401
            assert client.get("/api/v1/live/stream").status_code == 401
            assert (
                client.get("/api/v1/live/entities/ACC-SRC-1/timeline").status_code == 401
            )

            r = client.get("/api/v1/live/snapshot", headers=headers_a)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["enabled"] is True
            assert [e["summary"]["transaction_id"] for e in body["events"]] == ["API-TX-A"]

            # Tenant B sees no tenant A events.
            r = client.get("/api/v1/live/snapshot", headers=headers_b)
            assert r.status_code == 200 and r.json()["events"] == []

            # Timeline tenant-bound and whitelisted.
            r = client.get("/api/v1/live/entities/ACC-SRC-1/timeline", headers=headers_a)
            assert r.status_code == 200
            assert [e["summary"]["transaction_id"] for e in r.json()["events"]] == ["API-TX-A"]
            blob = r.text
            assert "do-not-expose-note" not in blob and "sk-secret-do-not-expose" not in blob
            r = client.get("/api/v1/live/entities/ACC-SRC-1/timeline", headers=headers_b)
            assert r.status_code == 200 and r.json()["events"] == []

            # Bounded SSE stream uses header JWT, emits snapshot then end.
            r = client.get("/api/v1/live/stream", headers=headers_a)
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert "event: snapshot" in r.text
            assert "event: end" in r.text
            assert "API-TX-A" in r.text
            assert "do-not-expose-note" not in r.text

            # Disabled feature: snapshot explicit DISABLED, timeline/stream 503.
            monkeypatch.setattr(settings, "LIVE_MONITORING_ENABLED", False)
            r = client.get("/api/v1/live/snapshot", headers=headers_a)
            assert r.status_code == 200
            assert r.json()["status"] == "DISABLED" and r.json()["events"] == []
            assert (
                client.get(
                    "/api/v1/live/entities/ACC-SRC-1/timeline", headers=headers_a
                ).status_code
                == 503
            )
            r = client.get("/api/v1/live/stream", headers=headers_a)
            assert r.status_code == 503

        # SSE error path emits an explicit error event and closes.
        monkeypatch.setattr(settings, "LIVE_MONITORING_ENABLED", True)
        import app.api.v1.live_monitoring as api_lm

        async def _boom(*args, **kwargs):
            raise RuntimeError("snapshot backend secret detail")

        monkeypatch.setattr(api_lm, "live_snapshot", _boom)
        with client:
            r = client.get("/api/v1/live/stream", headers=headers_a)
            assert r.status_code == 200
            assert "event: error" in r.text
            assert "RuntimeError" in r.text
            assert "snapshot backend secret detail" not in r.text
    finally:
        asyncio.run(eng.dispose())
