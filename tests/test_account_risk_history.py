"""Account risk-history endpoint tests (SQLite/API, no live infra needed)."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.api.v1.accounts_transactions import get_account_risk_history  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models.audit import Alert, Investigation  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import mule_monitoring as mm  # noqa: E402


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'risk_history.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_account_risk_history_combines_investigations_alerts_transactions_and_monitoring(
    tmp_path: Path, monkeypatch
):
    engine, factory = _factory(tmp_path)
    try:
        async def seed():
            async with factory() as db:
                org = Organization(name="RiskBank", slug=f"rb-{uuid.uuid4().hex[:8]}")
                other = Organization(name="OtherBank", slug=f"ob-{uuid.uuid4().hex[:8]}")
                db.add_all([org, other])
                await db.flush()
                db.add(
                    Account(
                        org_id=org.id,
                        account_id="ACC_RISK_1",
                        classification="MULE_SUSPECT",
                        risk_level="HIGH",
                        composite_risk_score=82.5,
                        total_transactions=2,
                        total_sent=Decimal("150.00"),
                        total_received=Decimal("50.00"),
                    )
                )
                base = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
                db.add_all(
                    [
                        Investigation(
                            org_id=org.id,
                            investigation_id="INV-1",
                            account_id="ACC_RISK_1",
                            composite_score=60.0,
                            risk_level="MEDIUM",
                            classification="NORMAL",
                            created_at=base,
                        ),
                        Investigation(
                            org_id=org.id,
                            investigation_id="INV-2",
                            account_id="ACC_RISK_1",
                            composite_score=82.5,
                            risk_level="HIGH",
                            classification="MULE_SUSPECT",
                            created_at=base + timedelta(hours=1),
                        ),
                    ]
                )
                db.add(
                    Alert(
                        org_id=org.id,
                        alert_type="CONTINUOUS_ML_TRANSACTION_RISK",
                        severity="HIGH",
                        status="NEW",
                        title="Review alert for ACC_RISK_1",
                        entity_type="ACCOUNT",
                        entity_id="ACC_RISK_1",
                        risk_score=0.93,
                        risk_level="HIGH",
                    )
                )
                db.add(
                    Transaction(
                        org_id=org.id,
                        transaction_id="TX-RISK-1",
                        sender_account_id="ACC_RISK_1",
                        receiver_account_id="ACC_OTHER",
                        amount=Decimal("150.00"),
                        currency="USD",
                        timestamp=base,
                        is_flagged=True,
                        risk_score=0.93,
                        risk_level="HIGH",
                    )
                )
                # Same account id in another tenant must never be returned.
                db.add(
                    Alert(
                        org_id=other.id,
                        alert_type="OTHER_TENANT_ALERT",
                        severity="CRITICAL",
                        status="NEW",
                        title="Other tenant secret alert",
                        entity_type="ACCOUNT",
                        entity_id="ACC_RISK_1",
                    )
                )
                await db.commit()
                return org.id, other.id

        org_id, other_id = asyncio.run(seed())
        auth = SimpleNamespace(
            org_id=org_id,
            role="ANALYST",
            user=SimpleNamespace(id=uuid.uuid4(), email="analyst@risk.test"),
        )
        other_auth = SimpleNamespace(
            org_id=other_id,
            role="ANALYST",
            user=SimpleNamespace(id=uuid.uuid4(), email="other@risk.test"),
        )

        # Monitoring disabled -> explicit DISABLED block.
        monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", False)
        current_settings = settings
        monkeypatch.setattr(settings, "CONTINUOUS_ML_ENABLED", False)

        async def call_disabled():
            async with factory() as db:
                return await get_account_risk_history(
                    "ACC_RISK_1", auth, db, limit=50
                )

        assert current_settings.MULE_MONITORING_ENABLED is False
        baseline = asyncio.run(call_disabled())
        assert baseline["org_id"] == str(org_id)
        assert baseline["account"]["composite_risk_score"] == 82.5
        assert [entry["composite_score"] for entry in baseline["risk_timeline"]] == [60.0, 82.5]
        assert baseline["risk_timeline"][0]["risk_delta"] is None
        assert baseline["risk_timeline"][1]["risk_delta"] == 22.5
        assert len(baseline["alerts"]) == 1
        assert baseline["alerts"][0]["title"] == "Review alert for ACC_RISK_1"
        assert all(a["title"] != "Other tenant secret alert" for a in baseline["alerts"])
        assert baseline["recent_transactions"][0]["direction"] == "OUT"
        assert baseline["monitoring"]["status"] == "DISABLED"
        assert baseline["continuous_ml"]["status"] == "DISABLED"
        assert baseline["insufficient_data"] is False

        # Monitoring enabled -> state + evidence, payload stripped.
        monkeypatch.setattr(settings, "MULE_MONITORING_ENABLED", True)

        async def seed_evidence():
            async with factory() as db:
                await mm.append_evidence(
                    db,
                    org_id=org_id,
                    entity_type="ACCOUNT",
                    entity_id="ACC_RISK_1",
                    evidence_type="RISK_SIGNAL",
                    source="test",
                    summary="Rapid pass-through detected",
                    payload={"risk_score": 91.0, "raw_customer_note": "sensitive"},
                    event_id="evt-risk-1",
                )
                await db.commit()

        asyncio.run(seed_evidence())

        async def call_enabled():
            async with factory() as db:
                return await get_account_risk_history(
                    "ACC_RISK_1", auth, db, limit=50
                )

        enriched = asyncio.run(call_enabled())
        assert enriched["monitoring"]["status"] == "OPERATIONAL"
        assert enriched["monitoring"]["state"]["entity_id"] == "ACC_RISK_1"
        assert enriched["monitoring"]["state"]["evidence_count"] == 1
        assert enriched["monitoring"]["evidence"][0]["summary"] == "Rapid pass-through detected"
        assert "payload" not in enriched["monitoring"]["evidence"][0]

        # Tenant isolation and missing account 404.
        async def call_missing():
            async with factory() as db:
                with pytest.raises(HTTPException) as exc:
                    await get_account_risk_history("ACC_NOT_THERE", auth, db, limit=50)
                return exc.value.status_code

        assert asyncio.run(call_missing()) == 404

        async def call_other_tenant():
            async with factory() as db:
                with pytest.raises(HTTPException) as exc:
                    await get_account_risk_history(
                        "ACC_RISK_1", other_auth, db, limit=50
                    )
                return exc.value.status_code

        assert asyncio.run(call_other_tenant()) == 404
    finally:
        asyncio.run(engine.dispose())
