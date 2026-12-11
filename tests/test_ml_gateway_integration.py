"""Tests for apps/api live ML gateway routes (/api/v1/ml/*) and src/api integration."""
from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.api.v1 import ml_live as ml_live_mod  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, decode_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.ml_scored_event import MlScoredEvent  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services.ml_client import (  # noqa: E402
    MLServiceClient,
    MLServiceUnavailableError,
    get_ml_client,
)


def _setup_test_app(tmp_path: Path):
    db_file = tmp_path / "ml_gateway_test.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init_db() -> tuple[str, str]:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_maker() as db:
            org = Organization(name="ML Gateway Org", slug=f"ml-org-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            user = User(
                org_id=org.id,
                email=f"analyst-{uuid.uuid4().hex[:6]}@aegis.local",
                hashed_password=get_password_hash("TestPass#2026"),
                full_name="ML Analyst",
                role=UserRole.ANALYST.value,
                is_active=True,
            )
            db.add(user)
            await db.commit()
            token = create_access_token(
                {
                    "sub": str(user.id),
                    "org_id": str(org.id),
                    "email": user.email,
                    "role": user.role,
                }
            )
            return token, str(org.id)

    token, org_id = asyncio.run(_init_db())

    async def _override_get_db():
        async with session_maker() as session:
            yield session

    async def _noop_init_db():
        return None

    main_mod._orig_init_db = getattr(main_mod, "_orig_init_db", main_mod.init_db)
    main_mod._orig_session_local = getattr(main_mod, "_orig_session_local", main_mod.AsyncSessionLocal)
    main_mod.init_db = _noop_init_db
    main_mod.AsyncSessionLocal = session_maker
    main_mod.app.dependency_overrides[get_db] = _override_get_db
    return engine, token, org_id


class _FakeMLClient(MLServiceClient):
    def __init__(self, *, offline: bool = False) -> None:
        super().__init__(base_url="http://127.0.0.1:8080", timeout_seconds=2.0, max_retries=0)
        self.offline = offline
        self.calls: list[tuple[str, str]] = []

    async def health_check(self) -> dict[str, Any]:
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {
            "status": "ok",
            "loaded_datasets": ["baf", "ieee_cis", "paysim", "ibm_aml"],
            "dataset": "baf",
            "model_name": "lightgbm",
        }

    async def score_transaction(
        self,
        record: dict[str, Any],
        dataset: str,
        mode: str = "realtime",
        top_k: int = 5,
        explain: bool = True,
        transaction_id: str | int | None = None,
        entity_key: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("transaction", dataset))
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {
            "dataset": dataset,
            "model_name": "xgboost",
            "model_version": f"{dataset}:xgboost:v1",
            "fraud_score": 0.87,
            "threshold": 0.50,
            "flagged": True,
            "risk_band": "CRITICAL",
            "feature_completeness": 1.0,
            "warning": None,
            "top_reasons": (
                [
                    {"feature": "amount", "value": record.get("amount", 100.0), "shap_impact": 0.42},
                    {"feature": "vel_1h", "value": 9, "shap_impact": 0.21},
                ][:top_k]
                if explain
                else []
            ),
        }

    async def score_account_onboarding(
        self,
        record: dict[str, Any],
        top_k: int = 5,
        explain: bool = True,
        mode: str = "realtime",
        transaction_id: str | int | None = None,
        entity_key: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("onboarding", "baf"))
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {
            "dataset": "baf",
            "model_name": "lightgbm",
            "model_version": "baf:lightgbm:v1",
            "fraud_score": 0.72,
            "threshold": 0.40,
            "flagged": True,
            "risk_band": "HIGH",
            "feature_completeness": 1.0,
            "warning": None,
            "top_reasons": (
                [
                    {"feature": "income", "value": record.get("income", 0.2), "shap_impact": 0.31},
                ][:top_k]
                if explain
                else []
            ),
        }

    async def fetch_clusters(self, limit: int = 6) -> dict[str, Any]:
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {
            "source": "cached_parquet_graphs",
            "clusters": [
                {
                    "cluster_id": "ibm-cycle-1",
                    "dataset": "ibm_aml",
                    "pattern_type": "CYCLE",
                    "risk_band": "CRITICAL",
                    "total_laundering_tx": 4,
                    "nodes": [
                        {"id": "ACC_1", "kind": "account", "risk_band": "CRITICAL", "risk_score": 0.92},
                        {"id": "ACC_2", "kind": "account", "risk_band": "HIGH", "risk_score": 0.81},
                    ],
                    "edges": [
                        {"source": "ACC_1", "target": "ACC_2", "amount": 9500.0, "relation": "TRANSFER"}
                    ],
                }
            ][:limit],
        }

    async def fetch_schema(self, dataset: str) -> dict[str, Any]:
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {"dataset": dataset, "required_columns": ["step", "amount"], "max_rows": 500000}

    async def score_batch(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        dataset: str,
        column_mapping: str | None = None,
    ) -> dict[str, Any]:
        self.last_column_mapping = column_mapping
        if self.offline:
            raise MLServiceUnavailableError("offline")
        return {
            "summary": {
                "dataset": dataset,
                "model_name": "lightgbm",
                "model_version": f"{dataset}/lightgbm:v2.1.0",
                "row_count": 2,
                "flagged_count": 1,
                "threshold": 0.05,
                "mean_completeness": 1.0,
                "null_rates": {},
                "score_histogram": [],
                "drift": {"status": "STABLE", "max_psi": 0.02, "top_drifted": []},
                "metrics": None,
                "warnings": [],
            },
            "top_flagged_rows": [
                {
                    "row_index": 1,
                    "score": 0.99,
                    "risk_band": "CRITICAL",
                    "flagged": True,
                    "feature_completeness": 1.0,
                    "top_reasons": [{"feature": "full_drain_flag", "value": 1.0, "shap_impact": 5.0}],
                }
            ],
            "scored_csv": "step,amount,score\n1,100,0.99\n",
        }


def test_ml_gateway_score_alerts_models_clusters(tmp_path: Path):
    engine, token, _ = _setup_test_app(tmp_path)
    fake_client = _FakeMLClient()
    main_mod.app.dependency_overrides[get_ml_client] = lambda: fake_client
    ml_live_mod.reset_rate_limiter()
    headers = {"Authorization": f"Bearer {token}"}

    try:
        with TestClient(main_mod.app) as client:
            # 1. Score BAF onboarding -> routes via score_account_onboarding
            r_baf = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "baf", "record": {"income": 0.2, "customer_age": 55}, "top_k": 3},
            )
            assert r_baf.status_code == 200
            baf_body = r_baf.json()
            assert baf_body["score"] == 0.72
            assert baf_body["risk_band"] == "HIGH"
            assert baf_body["flagged"] is True
            assert fake_client.calls[-1] == ("onboarding", "baf")

            # 2. Score PaySim -> routes via score_transaction
            r_ps = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "mode": "realtime", "record": {"amount": 25000.0}},
            )
            assert r_ps.status_code == 200
            assert r_ps.json()["risk_band"] == "CRITICAL"
            assert fake_client.calls[-1] == ("transaction", "paysim")

            # 3. Empty record validation -> 422
            r_empty = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "record": {}},
            )
            assert r_empty.status_code == 422

            # 4. Persisted alerts list + filtering
            r_alerts = client.get("/api/v1/ml/alerts?dataset=paysim", headers=headers)
            assert r_alerts.status_code == 200
            alerts_body = r_alerts.json()
            assert alerts_body["total"] == 1
            assert alerts_body["items"][0]["dataset"] == "paysim"
            assert len(alerts_body["items"][0]["top_reasons"]) == 2

            # 5. Models endpoint reads model_comparison.csv + disparity + limitations
            r_models = client.get("/api/v1/ml/models", headers=headers)
            assert r_models.status_code == 200
            models_body = r_models.json()
            assert models_body["ml_service_status"] == "ok"
            assert models_body["fairness_disparity"]["group_gte_50_fpr"] == 0.0516
            assert "full_drain_flag" in models_body["limitations"]

            # 6. Clusters endpoint
            r_clusters = client.get("/api/v1/ml/clusters?limit=2", headers=headers)
            assert r_clusters.status_code == 200
            assert r_clusters.json()["clusters"][0]["cluster_id"] == "ibm-cycle-1"

            # 7. Batch schema & upload proxy
            r_schema = client.get("/api/v1/ml/schema?dataset=paysim", headers=headers)
            assert r_schema.status_code == 200
            assert r_schema.json()["dataset"] == "paysim"

            r_batch = client.post(
                '/api/v1/ml/score-batch?dataset=paysim&column_mapping={"amt":"amount"}',
                headers=headers,
                files={"file": ("batch.csv", b"step,amt\n1,100\n", "text/csv")},
            )
            assert r_batch.status_code == 200
            assert r_batch.json()["summary"]["flagged_count"] == 1
            assert fake_client.last_column_mapping == '{"amt":"amount"}'
    finally:
        main_mod.app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_ml_gateway_offline_and_rate_limit(tmp_path: Path):
    engine, token, _ = _setup_test_app(tmp_path)
    offline_client = _FakeMLClient(offline=True)
    main_mod.app.dependency_overrides[get_ml_client] = lambda: offline_client
    ml_live_mod.reset_rate_limiter()
    headers = {"Authorization": f"Bearer {token}"}
    orig_limit = settings.ML_SCORE_RATE_LIMIT_PER_MINUTE

    try:
        with TestClient(main_mod.app) as client:
            r_off = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "ieee_cis", "record": {"TransactionAmt": 100.0}},
            )
            assert r_off.status_code == 503
            assert "offline" in r_off.json()["detail"].lower()

            r_clusters_off = client.get("/api/v1/ml/clusters", headers=headers)
            assert r_clusters_off.status_code == 503

            # Models still works gracefully when ML service is offline
            r_models_off = client.get("/api/v1/ml/models", headers=headers)
            assert r_models_off.status_code == 200
            assert r_models_off.json()["ml_service_status"] == "offline"

            # Rate limit check
            settings.ML_SCORE_RATE_LIMIT_PER_MINUTE = 2
            ok_client = _FakeMLClient(offline=False)
            main_mod.app.dependency_overrides[get_ml_client] = lambda: ok_client
            ml_live_mod.reset_rate_limiter()
            for _ in range(2):
                r = client.post(
                    "/api/v1/ml/score",
                    headers=headers,
                    json={"dataset": "paysim", "record": {"amount": 10.0}},
                )
                assert r.status_code == 200
            r_429 = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "record": {"amount": 10.0}},
            )
            assert r_429.status_code == 429
    finally:
        settings.ML_SCORE_RATE_LIMIT_PER_MINUTE = orig_limit
        main_mod.app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_ml_gateway_persists_created_by_for_all_scoring_modes(tmp_path: Path):
    """Realtime, replay, and batch scoring must attribute the event to the caller."""
    engine, token, org_id = _setup_test_app(tmp_path)
    fake_client = _FakeMLClient()
    main_mod.app.dependency_overrides[get_ml_client] = lambda: fake_client
    ml_live_mod.reset_rate_limiter()
    headers = {"Authorization": f"Bearer {token}"}
    caller_id = str(decode_token(token)["sub"])
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _persisted_events():
        async with session_maker() as db:
            return (
                await db.execute(
                    select(MlScoredEvent).where(MlScoredEvent.org_id == org_id)
                )
            ).scalars().all()

    try:
        with TestClient(main_mod.app) as client:
            r_realtime = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "mode": "realtime", "record": {"amount": 25000.0}},
            )
            assert r_realtime.status_code == 200

            r_replay = client.post(
                "/api/v1/ml/score",
                headers=headers,
                json={"dataset": "paysim", "mode": "replay", "transaction_id": "tx-replay-1"},
            )
            assert r_replay.status_code == 200

            r_batch = client.post(
                "/api/v1/ml/score-batch?dataset=paysim",
                headers=headers,
                files={"file": ("batch.csv", b"step,amount\n1,100\n", "text/csv")},
            )
            assert r_batch.status_code == 200

            alerts = client.get(
                "/api/v1/ml/alerts?flagged_only=false", headers=headers
            )
            assert alerts.status_code == 200
            items = alerts.json()["items"]
            assert {item["mode"] for item in items} == {"realtime", "replay", "batch"}
            assert {item["created_by"] for item in items} == {caller_id}

        persisted = asyncio.run(_persisted_events())
        assert {ev.mode for ev in persisted} == {"realtime", "replay", "batch"}
        assert {ev.created_by for ev in persisted} == {caller_id}
    finally:
        main_mod.app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_ml_gateway_real_src_api_integration(tmp_path: Path):
    """Integration smoke test: apps/api MLServiceClient talks over HTTP to live src.api.app."""
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_py.is_file():
        import pytest

        pytest.skip(".venv/Scripts/python.exe not found for cross-process ML service test")

    port = _find_free_port()
    proc = subprocess.Popen(
        [
            str(venv_py),
            "-m",
            "uvicorn",
            "src.api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ml_url = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(40):
            if proc.poll() is not None:
                break
            try:
                r = httpx.get(f"{ml_url}/health", timeout=1.0)
                if r.status_code == 200 and r.json().get("loaded_datasets"):
                    ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        assert ready, f"ML service on {ml_url} did not become ready in time."

        engine, token, _ = _setup_test_app(tmp_path)
        live_client = MLServiceClient(base_url=ml_url, timeout_seconds=10.0, max_retries=1)
        main_mod.app.dependency_overrides[get_ml_client] = lambda: live_client
        ml_live_mod.reset_rate_limiter()
        headers = {"Authorization": f"Bearer {token}"}

        try:
            with TestClient(main_mod.app) as api_client:
                res = api_client.post(
                    "/api/v1/ml/score",
                    headers=headers,
                    json={
                        "dataset": "paysim",
                        "mode": "realtime",
                        "top_k": 3,
                        "record": {
                            "step": 25,
                            "type": "TRANSFER",
                            "amount": 185000.0,
                            "nameOrig": "C100001",
                            "oldbalanceOrg": 185000.0,
                            "nameDest": "C200002",
                            "oldbalanceDest": 0.0,
                        },
                    },
                )
                assert res.status_code == 200, res.text
                body = res.json()
                assert 0.0 <= body["score"] <= 1.0
                assert body["dataset"] == "paysim"
                assert body["risk_band"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
                assert len(body["top_reasons"]) <= 3
        finally:
            main_mod.app.dependency_overrides.clear()
            asyncio.run(engine.dispose())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_dev_seed_user_only_created_when_env_is_dev(tmp_path: Path, monkeypatch):
    """Ensure investigator@aegis.local is ONLY seeded when ENV=dev."""
    from app.services.dev_seed import DEV_SEED_EMAIL, seed_dev_user_if_enabled
    from sqlalchemy import select

    db_file = tmp_path / "seed_test.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _run():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        monkeypatch.setenv("ENV", "production")
        async with session_maker() as db:
            assert await seed_dev_user_if_enabled(db) is False
            found = (await db.execute(select(User).where(User.email == DEV_SEED_EMAIL))).scalar_one_or_none()
            assert found is None

        monkeypatch.setenv("ENV", "dev")
        async with session_maker() as db:
            assert await seed_dev_user_if_enabled(db) is True
            found = (await db.execute(select(User).where(User.email == DEV_SEED_EMAIL))).scalar_one_or_none()
            assert found is not None
            # Idempotent on second call
            assert await seed_dev_user_if_enabled(db) is False

    try:
        asyncio.run(_run())
    finally:
        asyncio.run(engine.dispose())
