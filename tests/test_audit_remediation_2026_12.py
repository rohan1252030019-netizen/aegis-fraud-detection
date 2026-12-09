"""Regression tests for the whole-project audit (2026-12-09).

Covers:
- In-process rate-limiter memory bound (unauthenticated key-spray DoS).
- Prometheus label-cardinality bound for attacker-controlled request paths.
- XRPL connector single-tenant ownership (cross-tenant status leak / stop DoS).
- XRPL account-list bound on the start request.
- XRPL mapping tolerance for non-numeric ``ledger_index`` values.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from prometheus_client import generate_latest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.api.v1.xrpl import XrplStartRequest  # noqa: E402
from app.core.rate_limit import RateLimiter  # noqa: E402
from app.services.xrpl_ingestor import XrplIngestionService  # noqa: E402
from ml.ingestion.xrpl_adapter import map_xrpl_payment  # noqa: E402

# Mirror of the intended hard bound; the implementation must expose and honour it.
MAX_IN_PROCESS_BUCKETS = 4096


def test_in_process_rate_limiter_bounds_bucket_growth():
    """An unauthenticated attacker can submit unlimited login keys; memory must stay bounded."""
    limiter = RateLimiter(namespace=f"audit-cap-{uuid.uuid4().hex[:8]}")
    for i in range(10_000):
        limiter.record(f"203.0.113.9:user{i}@example.com", window_seconds=60)

    assert limiter.bucket_count() <= MAX_IN_PROCESS_BUCKETS


def test_unmatched_request_paths_are_collapsed_in_metric_labels():
    """Unknown paths must not create unbounded Prometheus label values."""
    token = f"probe{uuid.uuid4().hex}"
    client = TestClient(main_mod.create_app())

    for _ in range(3):
        resp = client.get(f"/api/v1/{token}")
        assert resp.status_code == 404

    text = generate_latest().decode("utf-8")
    assert token not in text, "attacker-controlled path leaked into metric labels"
    assert "__unmatched__" in text


def test_xrpl_connector_refuses_cross_tenant_control(monkeypatch):
    """The connector is a process-wide singleton; another org must not read or stop it."""

    async def _idle_loop(self) -> None:  # pragma: no cover - cancelled by stop()
        await asyncio.sleep(3600)

    monkeypatch.setattr(XrplIngestionService, "_run_loop", _idle_loop)

    service = XrplIngestionService()
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()

    async def _run() -> None:
        await service.start(org_a, overrides={"accounts": ["rOwnerAccount111111111111111111"]})
        try:
            with pytest.raises(HTTPException) as start_exc:
                await service.start(org_b, overrides={"accounts": ["rAttackerAccount1111111111111"]})
            assert start_exc.value.status_code in (403, 409)

            with pytest.raises(HTTPException) as stop_exc:
                await service.stop(org_id=org_b)
            assert stop_exc.value.status_code in (403, 409)

            status_b = await service.get_status(org_id=org_b)
            assert "rOwnerAccount111111111111111111" not in str(status_b)
            assert status_b.get("running") is True
        finally:
            await service.stop(org_id=org_a)

    asyncio.run(_run())


def test_xrpl_start_request_rejects_unbounded_account_lists():
    with pytest.raises(ValidationError):
        XrplStartRequest(accounts=[f"r{i:040d}" for i in range(500)])


def test_map_xrpl_payment_tolerates_non_numeric_ledger_index():
    entry = {
        "validated": True,
        "ledger_index": "validated",
        "tx_json": {
            "TransactionType": "Payment",
            "Account": "rSender111111111111111111111111",
            "Destination": "rReceiver11111111111111111111111",
            "Amount": "2500000",
            "hash": "A" * 64,
            "date": 789_004_800,
            "ledger_index": "validated",
        },
        "meta": {"TransactionResult": "tesSUCCESS", "delivered_amount": "2500000"},
    }

    record, reason = map_xrpl_payment(entry)

    assert reason is None
    assert record is not None
    assert record["transaction_id"] == "A" * 64
    assert record["amount"] == 2.5
