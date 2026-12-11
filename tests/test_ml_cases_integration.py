"""Regression tests for ML alert / cluster -> Case creation, briefing fallback, and claim verification."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app import main as main_mod  # noqa: E402
from app.api.v1 import ml_live as ml_live_mod  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import get_db  # noqa: E402
from app.models.ml_scored_event import MlScoredEvent  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services.ml_case_service import verify_ml_case_briefing  # noqa: E402
from app.services.ml_client import get_ml_client  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

_GW_SPEC = importlib.util.spec_from_file_location(
    "test_ml_gateway_integration_helper",
    REPO_ROOT / "tests" / "test_ml_gateway_integration.py",
)
_GW_MOD = importlib.util.module_from_spec(_GW_SPEC)
assert _GW_SPEC and _GW_SPEC.loader
_GW_SPEC.loader.exec_module(_GW_MOD)
_FakeMLClient = _GW_MOD._FakeMLClient


def _setup_app(tmp_path: Path):
    db_file = tmp_path / "ml_cases_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def init_and_seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            org1 = Organization(name="Org One", slug="org-one")
            org2 = Organization(name="Org Two", slug="org-two")
            session.add_all([org1, org2])
            await session.flush()

            u1 = User(
                org_id=org1.id,
                email="analyst1@aegis.local",
                full_name="Analyst One",
                hashed_password=get_password_hash("Pass123!"),
                role="ADMIN",
                is_active=True,
            )
            u2 = User(
                org_id=org2.id,
                email="analyst2@aegis.local",
                full_name="Analyst Two",
                hashed_password=get_password_hash("Pass123!"),
                role="ADMIN",
                is_active=True,
            )
            session.add_all([u1, u2])
            await session.flush()

            flagged_ev = MlScoredEvent(
                id=uuid.uuid4(),
                org_id=str(org1.id),
                dataset="ibm_aml",
                mode="replay",
                model_name="lightgbm",
                model_version="ibm_aml/lightgbm:v2.1.0",
                score=0.9123,
                threshold=0.08,
                flagged=True,
                risk_band="CRITICAL",
                latency_ms=12.5,
                top_reasons_json=[
                    {"feature": "fan_out_count", "value": 14, "shap_impact": 0.42},
                    {"feature": "amount_paid", "value": 95000.0, "shap_impact": 0.31},
                ],
                record_summary_json={"dataset": "ibm_aml", "mode": "replay", "field_count": 8},
                created_by=u1.email,
            )
            unflagged_ev = MlScoredEvent(
                id=uuid.uuid4(),
                org_id=str(org1.id),
                dataset="baf",
                mode="realtime",
                model_name="lightgbm",
                model_version="baf/lightgbm:v2.1.0",
                score=0.01,
                threshold=0.1125,
                flagged=False,
                risk_band="LOW",
                latency_ms=5.0,
                top_reasons_json=[],
                record_summary_json={"dataset": "baf", "mode": "realtime", "field_count": 5},
                created_by=u1.email,
            )
            other_org_ev = MlScoredEvent(
                id=uuid.uuid4(),
                org_id=str(org2.id),
                dataset="paysim",
                mode="realtime",
                model_name="lightgbm",
                model_version="paysim/lightgbm:v2.1.0",
                score=0.99,
                threshold=0.05,
                flagged=True,
                risk_band="CRITICAL",
                latency_ms=4.0,
                top_reasons_json=[{"feature": "full_drain_flag", "value": 1, "shap_impact": 0.8}],
                record_summary_json={"dataset": "paysim", "mode": "realtime", "field_count": 5},
                created_by=u2.email,
            )
            session.add_all([flagged_ev, unflagged_ev, other_org_ev])
            await session.commit()

            tok1 = create_access_token(
                {
                    "sub": str(u1.id),
                    "org_id": str(org1.id),
                    "email": u1.email,
                    "role": u1.role,
                }
            )
            return tok1, str(flagged_ev.id), str(unflagged_ev.id), str(other_org_ev.id)

    tok1, flagged_id, unflagged_id, other_org_id = asyncio.run(init_and_seed())

    async def override_get_db():
        async with session_factory() as session:
            yield session

    main_mod.app.dependency_overrides[get_db] = override_get_db
    return engine, tok1, flagged_id, unflagged_id, other_org_id


def test_ml_alert_and_cluster_to_case_lifecycle(tmp_path: Path):
    engine, tok1, flagged_id, unflagged_id, other_org_id = _setup_app(tmp_path)
    fake_client = _FakeMLClient()
    main_mod.app.dependency_overrides[get_ml_client] = lambda: fake_client
    ml_live_mod.reset_rate_limiter()
    headers = {"Authorization": f"Bearer {tok1}"}

    try:
        with TestClient(main_mod.app) as client:
            # 1. Unauthorized rejected
            r_unauth = client.post(f"/api/v1/ml/alerts/{flagged_id}/case")
            assert r_unauth.status_code == 401

            # 2. Non-flagged rejected cleanly
            r_unflagged = client.post(f"/api/v1/ml/alerts/{unflagged_id}/case", headers=headers)
            assert r_unflagged.status_code == 422

            # 3. Cross-org event returns 404
            r_other = client.post(f"/api/v1/ml/alerts/{other_org_id}/case", headers=headers)
            assert r_other.status_code == 404

            # 4. Create case from flagged alert (idempotent)
            r_c1 = client.post(f"/api/v1/ml/alerts/{flagged_id}/case", headers=headers)
            assert r_c1.status_code == 200
            b1 = r_c1.json()
            assert b1["created"] is True
            assert b1["source"] == "ml_score"
            assert b1["severity"] == "CRITICAL"

            r_c2 = client.post(f"/api/v1/ml/alerts/{flagged_id}/case", headers=headers)
            assert r_c2.status_code == 200
            b2 = r_c2.json()
            assert b2["created"] is False
            assert b2["case_id"] == b1["case_id"]

            # 5. GET /ml/alerts returns case_id
            r_alerts = client.get("/api/v1/ml/alerts", headers=headers)
            assert r_alerts.status_code == 200
            item = next(x for x in r_alerts.json()["items"] if x["id"] == flagged_id)
            assert item["case_id"] == b1["case_id"]
            assert item["case_number"] == b1["case_number"]

            # 6. Update status, assign, add note
            r_patch = client.patch(
                f"/api/v1/cases/{b1['case_id']}",
                headers=headers,
                json={"status": "INVESTIGATING", "assigned_to": "lead@aegis.local", "note": "Verified fan-out ring."},
            )
            assert r_patch.status_code == 200
            patched = r_patch.json()
            assert patched["status"] == "INVESTIGATING"
            assert patched["assigned_to"] == "lead@aegis.local"
            assert len(patched["notes_json"]) == 1

            # 7. Generate deterministic briefing (Ollama absent) & verify claims
            r_brief = client.post(f"/api/v1/cases/{b1['case_id']}/briefing", headers=headers, json={})
            assert r_brief.status_code == 200
            brief = r_brief.json()
            assert brief["provider"] == "deterministic_fallback"
            assert "0.9123" in brief["briefing"]
            assert "ibm_aml" in brief["briefing"]
            assert "synthetic" in brief["briefing"].lower()
            assert brief["verification"]["is_grounded"] is True
            assert brief["verification"]["overall_status"] == "VERIFIED"

            # 8. Fabricated claim rejected by verifier
            bad_verify = verify_ml_case_briefing(
                "Dataset: paysim | Model Version: wrong:v9 | Score: 0.1234 vs Threshold: 0.9999. Top SHAP Drivers: fake_feature (shap_impact=+0.9000).",
                patched["evidence_json"],
            )
            assert bad_verify["is_grounded"] is False
            assert bad_verify["overall_status"] == "REJECTED"
            assert bad_verify["rejected_count"] >= 4

            # 9. Cluster -> Case (idempotent)
            r_cl1 = client.post("/api/v1/ml/clusters/ibm-cycle-1/case", headers=headers)
            assert r_cl1.status_code == 200
            assert r_cl1.json()["created"] is True
            assert r_cl1.json()["source"] == "ml_cluster"

            r_cl2 = client.post("/api/v1/ml/clusters/ibm-cycle-1/case", headers=headers)
            assert r_cl2.status_code == 200
            assert r_cl2.json()["created"] is False
            assert r_cl2.json()["case_id"] == r_cl1.json()["case_id"]

            # 10. Audit trail recorded all actions
            r_audit = client.get("/api/v1/audit/events?limit=20", headers=headers)
            assert r_audit.status_code == 200
            actions = {e["action"] for e in r_audit.json()["items"]}
            assert "CASE_CREATED_FROM_ML_ALERT" in actions
            assert "CASE_UPDATED" in actions
            assert "CASE_BRIEFING_GENERATED" in actions
            assert "CASE_CREATED_FROM_ML_CLUSTER" in actions
    finally:
        main_mod.app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_ml_auto_case_risk_band_flag(tmp_path: Path):
    engine, tok1, _, _, _ = _setup_app(tmp_path)
    fake_client = _FakeMLClient()
    main_mod.app.dependency_overrides[get_ml_client] = lambda: fake_client
    ml_live_mod.reset_rate_limiter()
    headers = {"Authorization": f"Bearer {tok1}"}
    orig_band = settings.ML_AUTO_CASE_RISK_BAND
    settings.ML_AUTO_CASE_RISK_BAND = "CRITICAL"

    try:
        with TestClient(main_mod.app) as client:
            r = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "mode": "realtime", "record": {"amount": 25000.0}},
            )
            assert r.status_code == 200
            body = r.json()
            assert body["risk_band"] == "CRITICAL"
            assert body["case_id"] is not None
            assert body["case_number"] is not None
    finally:
        settings.ML_AUTO_CASE_RISK_BAND = orig_band
        main_mod.app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
