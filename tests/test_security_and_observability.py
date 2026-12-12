"""Security hardening, RBAC user management, upload traversal, observability & MLOps HTTP tests."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import io
from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


def _isolated_client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / f"sec_{uuid.uuid4().hex[:8]}.db"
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
    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), eng, factory


def test_observability_probes_metrics_and_security_headers(tmp_path: Path, monkeypatch):
    client, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with client:
            live = client.get("/health/live", headers={"X-Request-ID": "corr-abc-123"})
            assert live.status_code == 200
            assert live.json()["status"] == "LIVE"
            assert live.headers["X-Request-ID"] == "corr-abc-123"
            assert live.headers["X-Content-Type-Options"] == "nosniff"
            assert live.headers["X-Frame-Options"] == "DENY"

            startup = client.get("/health/startup")
            assert startup.status_code == 200
            assert startup.json()["status"] == "STARTED"

            metrics = client.get("/metrics")
            assert metrics.status_code == 200
            assert "aegis_http_requests_total" in metrics.text
            assert "aegis_database_connected" in metrics.text
    finally:
        asyncio.run(eng.dispose())


def test_rbac_user_management_403_auditing_upload_traversal_and_analytics(tmp_path: Path, monkeypatch):
    client, eng, factory = _isolated_client(tmp_path, monkeypatch)
    try:
        async def _seed():
            async with factory() as db:
                org = Organization(name="SecBank", slug=f"sb-{uuid.uuid4().hex[:6]}")
                db.add(org)
                await db.flush()
                admin = User(
                    org_id=org.id,
                    email="admin@sec.test",
                    hashed_password=get_password_hash("AdminPass!123"),
                    full_name="Admin Sec",
                    role=UserRole.ADMIN.value,
                )
                viewer = User(
                    org_id=org.id,
                    email="viewer@sec.test",
                    hashed_password=get_password_hash("ViewerPass!123"),
                    full_name="Viewer Sec",
                    role=UserRole.VIEWER.value,
                )
                super_admin = User(
                    org_id=org.id, email="super@sec.test", hashed_password=admin.hashed_password,
                    full_name="Super Admin Sec", role=UserRole.SUPER_ADMIN.value,
                )
                db.add_all([admin, viewer, super_admin])
                db.add(Account(org_id=org.id, account_id="ACC_A1", risk_level="CRITICAL", composite_risk_score=91.0))
                db.add(Account(org_id=org.id, account_id="ACC_A2", risk_level="LOW", composite_risk_score=10.0))
                db.add(
                    Transaction(
                        org_id=org.id,
                        transaction_id="TX_SEC_1",
                        sender_account_id="ACC_A1",
                        receiver_account_id="ACC_A2",
                        amount=Decimal("500.0"),
                        timestamp=datetime.now(timezone.utc),
                    )
                )
                await db.commit()
                return org.id, admin.id, viewer.id, super_admin.id

        org_id, admin_id, viewer_id, super_admin_id = asyncio.run(_seed())
        admin_tok = create_access_token({"sub": str(admin_id), "org_id": str(org_id), "role": "ADMIN", "email": "admin@sec.test"})
        viewer_tok = create_access_token({"sub": str(viewer_id), "org_id": str(org_id), "role": "VIEWER", "email": "viewer@sec.test"})
        super_tok = create_access_token({"sub": str(super_admin_id), "org_id": str(org_id)})

        with client:
            # 1. VIEWER blocked from audit and user management -> emits audited 403 AUTHZ_DENIED!
            r403 = client.get("/api/v1/audit/events", headers={"Authorization": f"Bearer {viewer_tok}"})
            assert r403.status_code == 403

            r403_users = client.get("/api/v1/auth/users", headers={"Authorization": f"Bearer {viewer_tok}"})
            assert r403_users.status_code == 403
            for action, body in (("role", {"role": "VIEWER"}), ("status", {"is_active": False})):
                denied = client.patch(
                    f"/api/v1/auth/users/{super_admin_id}/{action}",
                    headers={"Authorization": f"Bearer {admin_tok}"}, json=body,
                )
                assert denied.status_code == 403

            # 2. Upload path traversal blocked cleanly with HTTP 400
            bad_upload = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {admin_tok}"},
                files={"file": ("../../etc/passwd.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
            )
            assert bad_upload.status_code == 400

            # 3. Admin creates, updates role, and disables a user -> audited
            created = client.post(
                "/api/v1/auth/users",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={
                    "email": "investigator@sec.test",
                    "full_name": "Inv One",
                    "password": "StrongPassword!123",
                    "role": "ANALYST",
                },
            )
            assert created.status_code == 201
            uid = created.json()["id"]

            r_role = client.patch(
                f"/api/v1/auth/users/{uid}/role",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"role": "INVESTIGATOR"},
            )
            assert r_role.status_code == 200 and r_role.json()["role"] == "INVESTIGATOR"

            r_stat = client.patch(
                f"/api/v1/auth/users/{uid}/status",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"is_active": False},
            )
            assert r_stat.status_code == 200 and r_stat.json()["is_active"] is False

            # 4. Analytics overview includes real risk breakdown counts
            ov = client.get("/api/v1/analytics/overview", headers={"Authorization": f"Bearer {admin_tok}"})
            assert ov.status_code == 200
            ov_data = ov.json()
            assert ov_data["total_accounts"] == 2
            assert ov_data["total_transactions"] == 1
            assert ov_data["risk_breakdown"]["CRITICAL"] == 1
            assert ov_data["risk_breakdown"]["LOW"] == 1

            # 5. Model lifecycle endpoint refuses unverified temporal_transformer
            m_list = client.get("/api/v1/models", headers={"Authorization": f"Bearer {admin_tok}"})
            assert m_list.status_code == 200
            denied_act = client.post(
                "/api/v1/models/temporal_transformer/approve",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json={"version": "1.0.0"},
            )
            assert denied_act.status_code == 403
            bad_act = client.post(
                "/api/v1/models/temporal_transformer/approve",
                headers={"Authorization": f"Bearer {super_tok}"},
                json={"version": "1.0.0"},
            )
            assert bad_act.status_code == 400

        async def _verify_audits():
            async with factory() as db:
                events = (
                    await db.execute(select(AuditEvent).where(AuditEvent.chain_id == str(org_id)))
                ).scalars().all()
                actions = {e.action for e in events}
                assert "AUTHZ_DENIED" in actions
                assert "USER_CREATED" in actions
                assert "USER_ROLE_CHANGED" in actions
                assert "USER_STATUS_CHANGED" in actions
                assert "MODEL_INTEGRITY_REJECTED" in actions

        asyncio.run(_verify_audits())
    finally:
        asyncio.run(eng.dispose())
