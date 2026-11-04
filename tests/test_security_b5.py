"""B5: no anonymous access, explicit RBAC, and tenant-scoped queries."""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.api.v1 import auth as auth_router  # noqa: E402
from app.api.v1.cases import _load_case_for_org  # noqa: E402
from app.core.config import DEFAULT_SECRET_KEY, Settings, validate_runtime_settings  # noqa: E402
from app.core.dependencies import (  # noqa: E402
    WRITE_ROLES,
    AuthContext,
    ensure_roles,
    get_current_auth,
    require_org,
    tenant_scope,
)
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Account  # noqa: E402
from app.services.investigation_manager import InvestigationJob  # noqa: E402


def _auth(role: str, org_id=uuid.uuid4()) -> AuthContext:
    return AuthContext(user=None, org_id=org_id, role=role)


def test_register_route_is_gone():
    paths = {route.path for route in auth_router.router.routes}
    assert "/register" not in paths


def test_missing_credentials_are_rejected():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_current_auth(None, db=None))
    assert exc.value.status_code == 401


def test_invalid_token_is_rejected():
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not-a-jwt")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_current_auth(credentials, db=None))
    assert exc.value.status_code == 401


def test_viewer_cannot_perform_write_actions():
    with pytest.raises(HTTPException) as exc:
        ensure_roles(_auth(UserRole.VIEWER.value), WRITE_ROLES)
    assert exc.value.status_code == 403


def test_investigator_and_admin_can_write():
    ensure_roles(_auth(UserRole.INVESTIGATOR.value), WRITE_ROLES)
    ensure_roles(_auth(UserRole.ADMIN.value), WRITE_ROLES)


def test_super_admin_always_passes():
    ensure_roles(_auth(UserRole.SUPER_ADMIN.value), (UserRole.VIEWER.value,))


def test_tenant_less_user_is_refused():
    with pytest.raises(HTTPException) as exc:
        require_org(_auth(UserRole.ADMIN.value, org_id=None))
    assert exc.value.status_code == 403


def test_tenant_scope_filters_by_org():
    org_id = uuid.uuid4()
    stmt = tenant_scope(Account.__table__.select(), Account, _auth(UserRole.ANALYST.value, org_id))
    assert "accounts.org_id" in str(stmt)


class _FakeResult:
    def __init__(self, case):
        self._case = case

    def scalar_one_or_none(self):
        return self._case


class _FakeDB:
    def __init__(self, case):
        self._case = case
        self.statement = None

    async def execute(self, statement):
        self.statement = statement
        return _FakeResult(self._case)


def test_case_lookup_is_tenant_scoped():
    org_id = uuid.uuid4()
    db = _FakeDB(case=object())
    asyncio.run(_load_case_for_org(db, "CASE-20260101-0001", org_id))
    assert "cases.org_id" in str(db.statement)


def test_case_lookup_hides_other_tenant_cases():
    db = _FakeDB(case=None)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_load_case_for_org(db, "CASE-20260101-0001", uuid.uuid4()))
    assert exc.value.status_code == 404


def test_investigation_job_carries_tenant():
    org_id = uuid.uuid4()
    job = InvestigationJob("CASE-1", "ACC_1", org_id)
    assert job.org_id == org_id


def test_production_rejects_development_defaults():
    unsafe = Settings(
        ENVIRONMENT="production",
        DEBUG=True,
        SECRET_KEY=DEFAULT_SECRET_KEY,
        ALLOWED_ORIGINS=["https://aegis.bank.example"],
    )
    with pytest.raises(RuntimeError) as exc:
        validate_runtime_settings(unsafe)
    message = str(exc.value)
    assert "SECRET_KEY" in message
    assert "DEBUG" in message


def test_production_accepts_hardened_settings():
    safe = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        SECRET_KEY="x" * 48,
        ALLOWED_ORIGINS=["https://aegis.bank.example"],
    )
    validate_runtime_settings(safe)


def test_no_development_auth_bypass_remains():
    source = (ROOT / "apps" / "api" / "app" / "core" / "dependencies.py").read_text(
        encoding="utf-8"
    )
    assert "Development fallback" not in source
    assert 'role="ADMIN"' not in source


def test_login_page_and_client_guard_exist():
    web = ROOT / "apps" / "web" / "src"
    assert (web / "app" / "login" / "page.tsx").exists()
    layout = (web / "app" / "(dashboard)" / "layout.tsx").read_text(encoding="utf-8")
    assert 'router.replace("/login")' in layout

