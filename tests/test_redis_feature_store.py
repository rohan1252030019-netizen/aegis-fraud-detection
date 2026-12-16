"""Phase 3: Redis online feature store, streaming producer and freshness.

Non-live tests run on SQLite with no Redis: they verify the flags-off path,
fail-closed behaviour when Redis is unreachable, producer idempotency and that
the batch scoring path is byte-for-byte independent of the feature flags.

Tests marked ``requires_redis`` run only when ``AEGIS_TEST_REDIS_URL`` points
at an isolated Redis instance (the Phase 3 evidence harness starts a dedicated
throw-away container on its own port). They are skipped otherwise.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import (  # noqa: E402
    EventEnvelope,
    consume_outbox,
    emit_transaction_ingested,
    enqueue_event,
)
from app.events.outbox import envelope_from_row  # noqa: E402
from app.events.producers import transaction_events_enabled  # noqa: E402
from app.models.event import EventOutbox, EventProcessed  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import feature_store  # noqa: E402
from app.services.feature_store import (  # noqa: E402
    FEATURE_SCHEMA_VERSION,
    FeatureStoreUnavailable,
    apply_transaction_event,
    apply_transaction_event_from_envelope,
    clear_tenant_features,
    feature_store_status,
    get_entity_features,
)
from app.services.ingestion import persist_transactions  # noqa: E402

LIVE_REDIS_URL = os.environ.get("AEGIS_TEST_REDIS_URL", "").strip()
requires_redis = pytest.mark.skipif(
    not LIVE_REDIS_URL,
    reason="AEGIS_TEST_REDIS_URL not set (isolated Redis harness not running)",
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _factory(tmp_path: Path, name: str = "features.db"):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "Bank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _disable_all(monkeypatch) -> None:
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", False)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", False)


def _tx_kwargs(
    *,
    org_id,
    event_id=None,
    amount=100.0,
    sender="ACC_S",
    receiver="ACC_R",
    occurred_at=None,
    device_id="DEV_1",
    ip_address="10.0.0.1",
    location="Mumbai",
    country="IN",
    channel="UPI",
    transaction_id=None,
):
    return {
        "org_id": org_id,
        "event_id": event_id or str(uuid.uuid4()),
        "occurred_at": occurred_at or datetime.now(timezone.utc),
        "amount": amount,
        "transaction_id": transaction_id or f"TX-{uuid.uuid4().hex[:10]}",
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "device_id": device_id,
        "ip_address": ip_address,
        "location": location,
        "country": country,
        "channel": channel,
    }


def _tx_payload(sender="ACC_S", receiver="ACC_R", amount=100.0, **extra):
    now = datetime.now(timezone.utc).isoformat()
    payload = {
        "transaction_id": extra.pop("transaction_id", f"TX-{uuid.uuid4().hex[:8]}"),
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": amount,
        "currency": "INR",
        "occurred_at": now,
        "source": "test",
    }
    payload.update(extra)
    return payload


def _parse_live_url():
    parsed = urllib.parse.urlparse(LIVE_REDIS_URL)
    return (
        parsed.hostname or "127.0.0.1",
        int(parsed.port or 6379),
        parsed.password or "",
        int((parsed.path or "/0").lstrip("/") or 0),
    )


@pytest.fixture
def live_redis(monkeypatch):
    """Point the store at the isolated Redis with a unique key prefix."""
    host, port, password, db = _parse_live_url()
    prefix = f"aegis:feat:test-{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(settings, "REDIS_HOST", host)
    monkeypatch.setattr(settings, "REDIS_PORT", port)
    monkeypatch.setattr(settings, "REDIS_PASSWORD", password)
    monkeypatch.setattr(settings, "REDIS_DB", db)
    monkeypatch.setattr(settings, "REDIS_FEATURE_KEY_PREFIX", prefix)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_FEATURE_TTL_SECONDS", 3600)
    monkeypatch.setattr(settings, "REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS", 3600)
    monkeypatch.setattr(settings, "REDIS_FEATURE_STALE_SECONDS", 300)
    monkeypatch.setattr(settings, "REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS", 2.0)
    monkeypatch.setattr(settings, "REDIS_FEATURE_SCAN_LIMIT", 1000)
    try:
        yield prefix
    finally:
        from redis.asyncio import Redis

        async def cleanup():
            client = Redis.from_url(LIVE_REDIS_URL, decode_responses=True)
            try:
                batch: list[str] = []
                async for key in client.scan_iter(match=f"{prefix}:*", count=200):
                    batch.append(key)
                    if len(batch) >= 200:
                        await client.delete(*batch)
                        batch = []
                if batch:
                    await client.delete(*batch)
            finally:
                await client.aclose()

        asyncio.run(cleanup())


# ---------------------------------------------------------------------------
# non-live: fail-closed and flag-off behaviour
# ---------------------------------------------------------------------------


def test_flags_default_off_and_disabled_store_fails_closed(monkeypatch):
    _disable_all(monkeypatch)
    assert feature_store.feature_store_enabled() is False
    assert feature_store.feature_reads_enabled() is False
    assert transaction_events_enabled() is False

    async def run():
        status = await feature_store_status(org_id="org-1")
        assert status["status"] == "DISABLED"
        assert status["enabled"] is False
        assert status["reads_enabled"] is False

        read = await get_entity_features("org-1", "ACC_S")
        assert read["status"] == "UNAVAILABLE"
        assert read["reason"] == "FEATURE_STORE_DISABLED"
        assert read["fresh"] is False
        assert read["usable_for_scoring"] is False
        assert read["features"] == {}

        with pytest.raises(FeatureStoreUnavailable):
            await apply_transaction_event(**_tx_kwargs(org_id="org-1"))

        envelope = EventEnvelope(
            event_type="transaction.ingested",
            org_id="org-1",
            aggregate_type="account",
            aggregate_id="ACC_S",
            payload=_tx_payload(),
        )
        skipped = await apply_transaction_event_from_envelope(envelope)
        assert skipped["applied"] is False
        assert skipped["reason"] == "disabled"

    asyncio.run(run())


def test_unreachable_redis_is_reported_unavailable_and_never_fresh(monkeypatch):
    _disable_all(monkeypatch)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "REDIS_PORT", _closed_port())
    monkeypatch.setattr(settings, "REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS", 0.25)

    async def run():
        status = await feature_store_status()
        assert status["status"] == "UNAVAILABLE"
        assert status["enabled"] is True
        assert status["reason"]

        read = await get_entity_features("org-1", "ACC_S")
        assert read["status"] == "UNAVAILABLE"
        assert read["fresh"] is False
        assert read["usable_for_scoring"] is False

        with pytest.raises(FeatureStoreUnavailable):
            await apply_transaction_event(**_tx_kwargs(org_id="org-1"))

    asyncio.run(run())


def test_outbox_consumer_retries_when_feature_store_is_unreachable(
    tmp_path: Path, monkeypatch
):
    _disable_all(monkeypatch)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "REDIS_PORT", _closed_port())
    monkeypatch.setattr(settings, "REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS", 0.25)

    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            envelope = EventEnvelope(
                event_type="transaction.ingested",
                org_id=str(org_id),
                aggregate_type="account",
                aggregate_id="ACC_S",
                payload=_tx_payload(),
            )
            async with factory() as db:
                await enqueue_event(db, envelope)
                await db.commit()

            result = await consume_outbox(
                factory, max_attempts=3, retry_base_seconds=0.0
            )
            assert result.claimed == 1
            assert result.published == 0
            assert result.failed == 1
            assert result.retries_scheduled == 1
            assert result.dead_lettered == 0

            async with factory() as db:
                processed = (
                    await db.execute(select(func.count()).select_from(EventProcessed))
                ).scalar_one()
                row = (await db.execute(select(EventOutbox))).scalar_one()
            assert processed == 0
            assert row.status == "PENDING"
            assert row.attempts == 1
            assert row.last_error

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


# ---------------------------------------------------------------------------
# non-live: producer + batch-pipeline regression
# ---------------------------------------------------------------------------


def test_transaction_producer_is_deterministic_and_validates_registry(
    tmp_path: Path, monkeypatch
):
    _disable_all(monkeypatch)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", True)

    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            occurred = datetime.now(timezone.utc)
            common = dict(
                org_id=org_id,
                transaction_id="TX-DET-1",
                sender_account_id="ACC_S",
                receiver_account_id="ACC_R",
                amount="250.50",
                currency="INR",
                occurred_at=occurred,
                source="test",
                device_id="DEV-1",
                ip_address="10.0.0.9",
                location="Mumbai",
                country="IN",
                channel="UPI",
                account_balance=5000.0,
            )
            async with factory() as db:
                assert await emit_transaction_ingested(db, **common) is True
                # Deterministic event id: retrying the same transaction is a
                # idempotent no-op, not a second event.
                assert await emit_transaction_ingested(db, **common) is False
                await db.commit()

            async with factory() as db:
                rows = (await db.execute(select(EventOutbox))).scalars().all()
                assert len(rows) == 1
                row = rows[0]
                envelope = envelope_from_row(row)
                envelope.validate_against_registry()
                payload = envelope.payload
                assert payload["transaction_id"] == "TX-DET-1"
                assert payload["amount"] == "250.50"
                assert payload["device_id"] == "DEV-1"
                assert payload["country"] == "IN"
                assert payload["channel"] == "UPI"
                assert payload["account_balance"] == 5000.0
                assert payload["occurred_at"].endswith("+00:00")

            # Same transaction in another tenant is a distinct event.
            other_org = await _new_org(factory, "Other")
            async with factory() as db:
                assert await emit_transaction_ingested(
                    db, **{**common, "org_id": other_org}
                ) is True
                await db.commit()
            async with factory() as db:
                total = (
                    await db.execute(select(func.count()).select_from(EventOutbox))
                ).scalar_one()
            assert total == 2

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_persist_transactions_stream_events_are_deduped_and_rollback_safe(
    tmp_path: Path, monkeypatch
):
    _disable_all(monkeypatch)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", True)

    frame = pd.DataFrame(
        [
            {
                "transaction_id": f"TX-STREAM-{i}",
                "sender_account_id": f"ACC_S{i}",
                "receiver_account_id": f"ACC_R{i}",
                "amount": 100.0 + i,
                "currency": "INR",
                "timestamp": "2026-12-17T10:00:00Z",
                "transaction_type": "TRANSFER",
                "device_id": f"DEV-{i}",
                "ip_address": f"10.0.0.{i + 1}",
                "location": "Mumbai",
                "country": "IN",
                "channel": "UPI",
                "account_balance": 1000.0 + i,
            }
            for i in range(3)
        ]
    )

    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            # Rollback must remove the rows and their events together.
            async with factory() as db:
                meta = await persist_transactions(
                    db, org_id, frame, batch_size=2, event_context=None
                )
                assert meta["inserted"] == 3
                await db.rollback()
            async with factory() as db:
                assert (
                    await db.execute(select(func.count()).select_from(EventOutbox))
                ).scalar_one() == 0

            async with factory() as db:
                meta = await persist_transactions(
                    db, org_id, frame, batch_size=2, event_context=None
                )
                assert meta["inserted"] == 3
                await db.commit()

            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox).order_by(EventOutbox.occurred_at)
                    )
                ).scalars().all()
            assert len(rows) == 3
            assert {row.event_type for row in rows} == {"transaction.ingested"}
            ids = {str(row.event_id) for row in rows}
            assert len(ids) == 3
            for row in rows:
                envelope = envelope_from_row(row)
                envelope.validate_against_registry()
                assert "device_id" in envelope.payload
                assert "country" in envelope.payload
                assert "channel" in envelope.payload

            # Re-persisting the same file skips duplicates and emits nothing new.
            async with factory() as db:
                again = await persist_transactions(
                    db, org_id, frame, batch_size=2, event_context=None
                )
                assert again["inserted"] == 0
                assert again["skipped_existing"] == 3
                await db.commit()
            async with factory() as db:
                count = (
                    await db.execute(select(func.count()).select_from(EventOutbox))
                ).scalar_one()
            assert count == 3

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


def test_batch_scoring_identical_with_feature_flags_off_and_on(monkeypatch):
    from app.services.pipeline_orchestrator import AegisPipelineOrchestrator

    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    frame = pd.DataFrame(
        [
            {
                "transaction_id": "D1",
                "sender_account_id": "A_IN",
                "receiver_account_id": "A_T",
                "amount": 10000.0,
                "currency": "INR",
                "timestamp": (now - timedelta(minutes=10)).isoformat(),
                "device_id": "DEV_1",
            },
            {
                "transaction_id": "D2",
                "sender_account_id": "A_IN2",
                "receiver_account_id": "A_T",
                "amount": 15000.0,
                "currency": "INR",
                "timestamp": (now - timedelta(minutes=8)).isoformat(),
                "device_id": "DEV_2",
            },
            {
                "transaction_id": "D3",
                "sender_account_id": "A_T",
                "receiver_account_id": "A_OUT",
                "amount": 24800.0,
                "currency": "INR",
                "timestamp": now.isoformat(),
                "device_id": "DEV_1",
            },
        ]
    )

    _disable_all(monkeypatch)
    orchestrator = AegisPipelineOrchestrator()
    baseline = orchestrator.run_account_investigation("A_T", frame)

    # Feature flags on, pointing at a closed Redis port: the batch scoring
    # path must not consult the online store and must return identical scores.
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "REDIS_PORT", _closed_port())
    monkeypatch.setattr(settings, "REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS", 0.2)
    flagged = orchestrator.run_account_investigation("A_T", frame)

    def _stable(result: dict) -> dict:
        risk = result["risk_profile"]
        return {
            "composite_score": risk["composite_score"],
            "raw_weighted_score": risk["raw_weighted_score"],
            "risk_level": risk["risk_level"],
            "classification": risk["classification"],
            "confidence": risk["confidence"],
            "score_type": risk["score_type"],
            "layer_scores": risk["layer_scores"],
            "layer_coverage": risk["layer_coverage"],
            "temporal_evidence": result["temporal_evidence"],
            "behavioral_evidence": result["behavioral_evidence"],
            "graph_evidence": result["graph_evidence"],
            "explainability": result["explainability"],
            "intelligence_v2": result["intelligence_v2"],
            "threat_memory_matches": result["threat_memory_matches"],
        }

    before = _stable(baseline)
    after = _stable(flagged)
    assert before["composite_score"] == after["composite_score"]
    assert json.dumps(before, sort_keys=True, default=str) == json.dumps(
        after, sort_keys=True, default=str
    )


# ---------------------------------------------------------------------------
# live Redis: storage invariants, features, freshness, idempotency, tenancy
# ---------------------------------------------------------------------------


@requires_redis
def test_live_key_namespace_ttl_schema_and_atomic_concurrent_updates(live_redis):
    from redis.asyncio import Redis

    prefix = live_redis
    org = "org-atomic"
    sender = "ACC_S"
    receiver = "ACC_R"
    entity_key = f"{prefix}:{org}:{sender}:v{FEATURE_SCHEMA_VERSION}"
    receiver_key = f"{prefix}:{org}:{receiver}:v{FEATURE_SCHEMA_VERSION}"

    async def run():
        client = Redis.from_url(LIVE_REDIS_URL, decode_responses=True)
        try:
            first = await apply_transaction_event(
                **_tx_kwargs(
                    org_id=org,
                    sender=sender,
                    receiver=receiver,
                    amount=10.0,
                ),
                client=client,
            )
            assert first["applied"] is True
            assert first["duplicate"] is False

            assert await client.exists(entity_key) == 1
            assert await client.exists(receiver_key) == 1
            ttl = await client.ttl(entity_key)
            assert 0 < ttl <= settings.REDIS_FEATURE_TTL_SECONDS
            assert await client.hget(entity_key, "schema_version") == str(
                FEATURE_SCHEMA_VERSION
            )
            assert await client.hget(entity_key, "updated_at")
            assert await client.hget(entity_key, "last_event_at")

            # 24 concurrent distinct events on the same pair: Lua runs each
            # script atomically, so no increment may be lost.
            results = await asyncio.gather(
                *[
                    apply_transaction_event(
                        **_tx_kwargs(
                            org_id=org,
                            sender=sender,
                            receiver=receiver,
                            amount=5.0,
                            transaction_id=f"TX-CONC-{i}",
                        ),
                        client=client,
                    )
                    for i in range(24)
                ]
            )
            assert all(result["applied"] for result in results)

            sender_raw = await client.hgetall(entity_key)
            receiver_raw = await client.hgetall(receiver_key)
            assert int(sender_raw["tx_count_total"]) == 25
            assert float(sender_raw["tx_amount_total"]) == pytest.approx(10.0 + 24 * 5.0)
            assert int(sender_raw["out_count_total"]) == 25
            assert int(sender_raw["velocity_count_1h"]) == 25
            assert float(sender_raw["velocity_amount_1h"]) == pytest.approx(130.0)
            assert int(receiver_raw["tx_count_total"]) == 25
            assert int(receiver_raw["in_count_total"]) == 25
            assert float(receiver_raw["in_amount_total"]) == pytest.approx(130.0)
            assert int(receiver_raw["inflow_count_1h"]) == 25
        finally:
            await client.aclose()

    asyncio.run(run())


@requires_redis
def test_live_velocity_passthrough_device_and_geo_features(live_redis):
    async def run():
        org = "org-features"
        now = datetime.now(timezone.utc)

        # Inflow to ACC_HUB (100), then two outflows (60 + 20) in different
        # devices/countries/locations.
        await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_SRC",
                receiver="ACC_HUB",
                amount=100.0,
                occurred_at=now - timedelta(minutes=5),
                device_id="DEV-SRC",
                country="IN",
                location="Mumbai",
            )
        )
        await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_HUB",
                receiver="ACC_DST",
                amount=60.0,
                occurred_at=now - timedelta(minutes=4),
                device_id="DEV-1",
                country="IN",
                location="Mumbai",
                channel="UPI",
            )
        )
        second = await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_HUB",
                receiver="ACC_DST2",
                amount=20.0,
                occurred_at=now - timedelta(minutes=3),
                device_id="DEV-2",
                country="US",
                location="Delhi",
                channel="CARD",
            )
        )
        assert second["applied"] is True

        read = await get_entity_features(org, "ACC_HUB")
        assert read["status"] == "FRESH"
        assert read["usable_for_scoring"] is False  # reads flag still off
        f = read["features"]
        assert f["tx_count_total"] == 3
        assert f["in_count_total"] == 1
        assert f["out_count_total"] == 2
        assert f["inflow_count_1h"] == 1
        assert f["outflow_count_1h"] == 2
        assert f["velocity_count_1h"] == 2
        assert f["velocity_amount_1h"] == pytest.approx(80.0)
        assert f["inflow_amount_24h"] == pytest.approx(100.0)
        assert f["outflow_amount_24h"] == pytest.approx(80.0)
        assert f["passthrough_ratio_24h"] == pytest.approx(0.8)
        assert f["device_count"] == 2
        assert f["is_new_device"] is True  # DEV-2 was first seen on this event
        assert f["last_device_id"] == "DEV-2"
        assert f["last_channel"] == "CARD"
        assert f["last_ip_address"] == "10.0.0.1"
        assert f["country_count"] == 2
        assert f["last_country"] == "US"
        assert f["geo_changed"] is True
        assert f["location_switch_count"] == 1
        assert f["last_location"] == "Delhi"
        assert f["previous_location"] == "Mumbai"
        assert f["last_counterparty_id"] == "ACC_DST2"

        # 2h-old event counts in totals and 24h windows but not the 1h window,
        # and does not move last_event_at backwards.
        before = read["last_event_at"]
        await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_HUB",
                receiver="ACC_DST",
                amount=40.0,
                occurred_at=now - timedelta(hours=2),
                device_id="DEV-1",
                country="IN",
                location="Mumbai",
            )
        )
        old = await get_entity_features(org, "ACC_HUB")
        g = old["features"]
        assert old["last_event_at"] == before
        assert old["event_lag_seconds"] >= 170  # event time is ~2h old -> lag shown
        assert g["tx_count_total"] == 4
        assert g["velocity_count_1h"] == 2
        assert g["velocity_amount_1h"] == pytest.approx(80.0)
        assert g["velocity_count_24h"] == 3
        assert g["velocity_amount_24h"] == pytest.approx(120.0)
        assert g["inflow_count_24h"] == 1
        assert g["passthrough_ratio_24h"] == pytest.approx(1.2)
        assert g["is_new_device"] is False

    asyncio.run(run())


@requires_redis
def test_live_device_novelty_flag_is_true_then_false(live_redis):
    org = "org-device"

    async def run():
        now = datetime.now(timezone.utc)
        first = await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_D",
                receiver="ACC_R",
                device_id="DEV-A",
                occurred_at=now,
            )
        )
        assert first["applied"]
        r1 = await get_entity_features(org, "ACC_D")
        assert r1["features"]["is_new_device"] is True
        assert r1["features"]["device_count"] == 1

        await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_D",
                receiver="ACC_R",
                device_id="DEV-A",
                occurred_at=now,
            )
        )
        r2 = await get_entity_features(org, "ACC_D")
        assert r2["features"]["is_new_device"] is False
        assert r2["features"]["device_count"] == 1

        await apply_transaction_event(
            **_tx_kwargs(
                org_id=org,
                sender="ACC_D",
                receiver="ACC_R",
                device_id="DEV-B",
                occurred_at=now,
            )
        )
        r3 = await get_entity_features(org, "ACC_D")
        assert r3["features"]["is_new_device"] is True
        assert r3["features"]["device_count"] == 2

    asyncio.run(run())


@requires_redis
def test_live_idempotency_blocks_duplicate_event_and_replay_double_count(live_redis):
    async def run():
        org = "org-idem"
        kwargs = _tx_kwargs(org_id=org, sender="ACC_I", receiver="ACC_J", amount=75.0)
        first = await apply_transaction_event(**kwargs)
        assert first["applied"] is True and first["duplicate"] is False

        replay = await apply_transaction_event(**kwargs)
        assert replay["applied"] is False and replay["duplicate"] is True

        # A different event id for the same transaction still counts as a new
        # event (idempotency is keyed by event id at the store boundary).
        other = await apply_transaction_event(
            **{**kwargs, "event_id": str(uuid.uuid4())}
        )
        assert other["applied"] is True

        read = await get_entity_features(org, "ACC_I")
        assert read["features"]["tx_count_total"] == 2
        assert read["features"]["tx_amount_total"] == pytest.approx(150.0)
        assert read["features"]["device_count"] == 1

        envelope = EventEnvelope(
            event_type="transaction.ingested",
            org_id=org,
            aggregate_type="account",
            aggregate_id="ACC_I",
            payload=_tx_payload(sender="ACC_I", receiver="ACC_J", amount=25.0),
        )
        applied = await apply_transaction_event_from_envelope(envelope)
        assert applied["applied"] is True
        again = await apply_transaction_event_from_envelope(envelope)
        assert again["applied"] is False and again["duplicate"] is True
        final = await get_entity_features(org, "ACC_I")
        assert final["features"]["tx_count_total"] == 3
        assert final["features"]["tx_amount_total"] == pytest.approx(175.0)

    asyncio.run(run())


@requires_redis
def test_live_freshness_lag_stale_schema_mismatch_and_status(live_redis):
    from redis.asyncio import Redis

    prefix = live_redis
    org = "org-fresh"

    async def run():
        client = Redis.from_url(LIVE_REDIS_URL, decode_responses=True)
        try:
            await apply_transaction_event(
                **_tx_kwargs(org_id=org, sender="ACC_F", receiver="ACC_G"),
                client=client,
            )
            read = await get_entity_features(org, "ACC_F", client=client)
            assert read["status"] == "FRESH"
            assert read["fresh"] is True and read["stale"] is False
            assert read["usable_for_scoring"] is False
            assert read["freshness_age_seconds"] is not None
            assert read["freshness_age_seconds"] < settings.REDIS_FEATURE_STALE_SECONDS
            assert read["event_lag_seconds"] is not None
            assert read["event_lag_seconds"] < 60
            assert read["ttl_seconds"] is not None and read["ttl_seconds"] > 0
            assert read["schema_version"] == FEATURE_SCHEMA_VERSION
            assert read["observed_schema_version"] == str(FEATURE_SCHEMA_VERSION)

            # Reads flag only makes fresh state usable_for_scoring.
            settings.REDIS_FEATURES_READS_ENABLED = True
            try:
                usable = await get_entity_features(org, "ACC_F", client=client)
                assert usable["status"] == "FRESH"
                assert usable["usable_for_scoring"] is True

                # Age the key beyond staleness while keeping the TTL alive.
                old_epoch = time.time() - 3600
                await client.hset(
                    f"{prefix}:{org}:ACC_F:v{FEATURE_SCHEMA_VERSION}",
                    "updated_at",
                    f"{old_epoch:.6f}",
                )
                stale = await get_entity_features(org, "ACC_F", client=client)
                assert stale["status"] == "STALE"
                assert stale["fresh"] is False and stale["stale"] is True
                assert stale["usable_for_scoring"] is False
                assert stale["freshness_age_seconds"] >= 3500

                # stale_seconds=0 makes even a just-written key stale.
                tight = await get_entity_features(
                    org, "ACC_G", client=client, stale_seconds=0
                )
                assert tight["status"] == "STALE"
                assert tight["usable_for_scoring"] is False

                # A hash with a different schema_version is rejected.
                await apply_transaction_event(
                    **_tx_kwargs(org_id=org, sender="ACC_BAD", receiver="ACC_G"),
                    client=client,
                )
                await client.hset(
                    f"{prefix}:{org}:ACC_BAD:v{FEATURE_SCHEMA_VERSION}",
                    "schema_version",
                    "999",
                )
                mismatch = await get_entity_features(org, "ACC_BAD", client=client)
                assert mismatch["status"] == "SCHEMA_MISMATCH"
                assert mismatch["usable_for_scoring"] is False
                assert mismatch["features"] == {}

                status = await feature_store_status(org_id=org, client=client)
                assert status["status"] == "DEGRADED"
                assert status["enabled"] is True
                assert status["reads_enabled"] is True
                assert status["fresh"] == 1  # ACC_G remains fresh
                assert status["stale"] >= 1  # ACC_F was aged
                assert status["schema_mismatch"] == 1
                assert status["redis_version"]
                assert status["latency_ms"] is not None
                assert status["max_freshness_age_seconds"] >= 3500
                assert status["sampled_entity_keys"] == 3
            finally:
                settings.REDIS_FEATURES_READS_ENABLED = False
        finally:
            await client.aclose()

    asyncio.run(run())


@requires_redis
def test_live_tenant_isolation_and_bounded_clear(live_redis):
    async def run():
        org_a = "org-tenant-a"
        org_b = "org-tenant-b"
        await apply_transaction_event(
            **_tx_kwargs(org_id=org_a, sender="ACC_SHARED", receiver="ACC_R1")
        )
        await apply_transaction_event(
            **_tx_kwargs(org_id=org_b, sender="ACC_SHARED", receiver="ACC_R2")
        )

        a = await get_entity_features(org_a, "ACC_SHARED")
        b = await get_entity_features(org_b, "ACC_SHARED")
        assert a["status"] == "FRESH" and b["status"] == "FRESH"
        assert a["features"]["tx_count_total"] == 1
        assert b["features"]["tx_count_total"] == 1

        cleared = await clear_tenant_features(org_a)
        assert cleared["org_id"] == org_a
        assert cleared["deleted_keys"] >= 1
        assert all(org_a in pattern for pattern in cleared["patterns"])

        a_after = await get_entity_features(org_a, "ACC_SHARED")
        b_after = await get_entity_features(org_b, "ACC_SHARED")
        assert a_after["status"] == "MISSING"
        assert b_after["status"] == "FRESH"
        assert b_after["features"]["tx_count_total"] == 1

        # Clearing A also cleared its idempotency markers, so the same event
        # can rebuild A's state from the outbox without double-counting B.
        kwargs = _tx_kwargs(
            org_id=org_a, sender="ACC_SHARED", receiver="ACC_R1", event_id="evt-rebuild"
        )
        await apply_transaction_event(**kwargs)
        await clear_tenant_features(org_a)
        applied = await apply_transaction_event(**kwargs)
        assert applied["applied"] is True
        rebuilt = await get_entity_features(org_a, "ACC_SHARED")
        assert rebuilt["features"]["tx_count_total"] == 1
        still_b = await get_entity_features(org_b, "ACC_SHARED")
        assert still_b["features"]["tx_count_total"] == 1

    asyncio.run(run())


@requires_redis
def test_live_consumer_applies_events_and_replay_does_not_double_count(
    tmp_path: Path, monkeypatch, live_redis
):
    _disable_all(monkeypatch)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_TRANSACTION_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_ENABLED", True)
    monkeypatch.setattr(settings, "REDIS_FEATURES_READS_ENABLED", True)
    monkeypatch.setattr(settings, "EVENT_OUTBOX_WORKER_ENABLED", False)

    engine, factory = _factory(tmp_path)
    try:
        async def run():
            org_id = await _new_org(factory)
            now = datetime.now(timezone.utc)
            async with factory() as db:
                for index in range(2):
                    emitted = await emit_transaction_ingested(
                        db,
                        org_id=org_id,
                        transaction_id=f"TX-CONS-{index}",
                        sender_account_id="ACC_CS",
                        receiver_account_id="ACC_CR",
                        amount=50.0 + index,
                        currency="INR",
                        occurred_at=now - timedelta(seconds=index),
                        source="test",
                        device_id=f"DEV-{index}",
                        ip_address="10.0.0.5",
                        location="Pune",
                        country="IN",
                        channel="UPI",
                    )
                    assert emitted is True
                await db.commit()

            first = await consume_outbox(factory)
            assert first.claimed == 2
            assert first.published == 2
            assert first.failed == 0 and first.duplicates == 0

            read = await get_entity_features(org_id, "ACC_CS")
            assert read["status"] == "FRESH"
            assert read["usable_for_scoring"] is True
            assert read["features"]["tx_count_total"] == 2
            assert read["features"]["velocity_count_1h"] == 2
            assert read["features"]["velocity_amount_1h"] == pytest.approx(101.0)
            assert read["features"]["device_count"] == 2
            receiver_read = await get_entity_features(org_id, "ACC_CR")
            assert receiver_read["features"]["inflow_count_1h"] == 2
            assert receiver_read["features"]["inflow_amount_1h"] == pytest.approx(101.0)

            # Force an at-least-once redelivery of exactly one event.
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(EventOutbox).order_by(EventOutbox.occurred_at)
                    )
                ).scalars().all()
                assert len(rows) == 2
                rows[0].status = "PUBLISHED"
                rows[0].published_at = now
                rows[1].status = "PENDING"
                rows[1].published_at = None
                await db.commit()
            second = await consume_outbox(factory)
            assert second.claimed == 1
            assert second.duplicates == 1
            assert second.published == 0

            after_redelivery = await get_entity_features(org_id, "ACC_CS")
            assert after_redelivery["features"]["tx_count_total"] == 2
            assert after_redelivery["features"]["velocity_amount_1h"] == pytest.approx(101.0)

            # Rebuilding the SQL projection replays both events; the Redis
            # idempotency markers keep the online counters unchanged.
            from app.events.outbox import rebuild_projection

            rebuilt = await rebuild_projection(factory, str(org_id))
            assert rebuilt["replayed"] == 2
            after_rebuild = await get_entity_features(org_id, "ACC_CS")
            assert after_rebuild["features"]["tx_count_total"] == 2
            assert after_rebuild["features"]["velocity_count_1h"] == 2

        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


@requires_redis
def test_live_feature_read_endpoint_and_pipeline_health_block(
    tmp_path: Path, monkeypatch, live_redis
):
    """Direct calls to the route functions: tenant-scoped, explicit statuses."""
    from fastapi import Response

    from app.api.v1.system_health import get_online_entity_features

    async def run():
        org_id = str(uuid.uuid4())
        await apply_transaction_event(**_tx_kwargs(org_id=org_id, sender="ACC_API"))
        auth = SimpleNamespace(org_id=uuid.UUID(org_id), role="ANALYST")

        response = Response()
        fresh = await get_online_entity_features("ACC_API", response, auth)
        assert response.status_code == 200
        assert fresh["status"] == "FRESH"
        assert fresh["usable_for_scoring"] is False
        assert fresh["org_id"] == org_id
        assert fresh["features"]["tx_count_total"] == 1

        missing_resp = Response()
        missing = await get_online_entity_features("ACC_NOPE", missing_resp, auth)
        assert missing_resp.status_code == 200
        assert missing["status"] == "MISSING"
        assert missing["usable_for_scoring"] is False

        settings.REDIS_FEATURES_ENABLED = False
        try:
            disabled_resp = Response()
            disabled = await get_online_entity_features(
                "ACC_API", disabled_resp, auth
            )
            assert disabled_resp.status_code == 503
            assert disabled["status"] == "UNAVAILABLE"
            assert disabled["usable_for_scoring"] is False
        finally:
            settings.REDIS_FEATURES_ENABLED = True

    asyncio.run(run())
