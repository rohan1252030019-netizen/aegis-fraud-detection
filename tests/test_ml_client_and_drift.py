"""Regression tests for the ML client fail-fast behaviour and the drift cache."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.api.v1 import system_health  # noqa: E402
from app.services.ml_client import MLServiceClient, MLServiceUnavailableError  # noqa: E402


class _OfflineHTTPClient:
    def __init__(self) -> None:
        self.calls = 0

    async def request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.calls += 1
        raise httpx.ConnectError("connection refused")


def _offline_client(max_retries: int = 2) -> tuple[MLServiceClient, _OfflineHTTPClient]:
    client = MLServiceClient(
        base_url="http://127.0.0.1:8080",
        timeout_seconds=1.0,
        max_retries=max_retries,
    )
    fake = _OfflineHTTPClient()
    client._get_client = lambda: fake  # type: ignore[method-assign]
    return client, fake


def test_health_check_fails_fast_without_retries():
    client, fake = _offline_client(max_retries=2)
    with pytest.raises(MLServiceUnavailableError):
        asyncio.run(client.health_check())
    assert fake.calls == 1


def test_metadata_reads_and_clusters_do_not_retry():
    for call in (
        lambda c: c.fetch_schema("baf"),
        lambda c: c.fetch_replay_samples("baf", limit=1),
        lambda c: c.fetch_clusters(limit=1),
    ):
        client, fake = _offline_client(max_retries=2)
        with pytest.raises(MLServiceUnavailableError):
            asyncio.run(call(client))
        assert fake.calls == 1


def test_realtime_scoring_retries_once_but_batch_keeps_its_budget():
    client, fake = _offline_client(max_retries=2)
    with pytest.raises(MLServiceUnavailableError):
        asyncio.run(
            client.score_transaction(
                record={"amount": 10.0}, dataset="paysim", mode="realtime"
            )
        )
    assert fake.calls == 2

    batch_client, batch_fake = _offline_client(max_retries=2)
    with pytest.raises(MLServiceUnavailableError):
        asyncio.run(
            batch_client.score_batch(
                file_bytes=b"step,amount\n1,10\n",
                filename="batch.csv",
                dataset="paysim",
            )
        )
    assert batch_fake.calls == 3


class _Rows:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self) -> list[tuple]:
        return self._rows


class _FakeDB:
    def __init__(self, rows: list[tuple]) -> None:
        self.rows = rows

    async def execute(self, *_args, **_kwargs) -> _Rows:
        return _Rows(self.rows)


def _rows(count: int = 40) -> list[tuple]:
    return [
        (f"tx-{i}", f"ACC_{i % 6}", f"ACC_{(i + 1) % 6}", 100.0 + i, None)
        for i in range(count)
    ]


def test_drift_cache_returns_cached_payload_until_invalidated(monkeypatch):
    system_health._DRIFT_CACHE.clear()
    calls: list[int] = []

    def _fake_compute(rows: list[tuple]) -> dict:
        calls.append(len(rows))
        return {"status": "STABLE", "transactions_evaluated": len(rows)}

    monkeypatch.setattr(system_health, "_compute_drift_payload", _fake_compute)
    monkeypatch.setattr(system_health, "require_org", lambda _auth: "org-cache-test")
    db = _FakeDB(_rows())

    try:
        first = asyncio.run(system_health.get_model_drift(auth=None, db=db))
        assert first["cached"] is False
        assert calls == [40]

        second = asyncio.run(system_health.get_model_drift(auth=None, db=db))
        assert second["cached"] is True
        assert second["cache_age_seconds"] >= 0
        assert calls == [40], "a cache hit must not recompute drift"

        system_health.invalidate_drift_cache("org-cache-test")
        third = asyncio.run(system_health.get_model_drift(auth=None, db=db))
        assert third["cached"] is False
        assert calls == [40, 40]
    finally:
        system_health._DRIFT_CACHE.clear()


def test_drift_reports_insufficient_data_below_threshold(monkeypatch):
    system_health._DRIFT_CACHE.clear()
    monkeypatch.setattr(system_health, "require_org", lambda _auth: "org-cache-short")
    db = _FakeDB(_rows(count=5))
    try:
        first = asyncio.run(system_health.get_model_drift(auth=None, db=db))
        assert first["status"] == "INSUFFICIENT_DATA"
        assert first["transactions_evaluated"] == 5
    finally:
        system_health._DRIFT_CACHE.clear()
