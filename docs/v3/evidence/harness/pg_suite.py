"""PostgreSQL outbox concurrency, semantics, and throughput harness.

Runs against an isolated PostgreSQL database (never the primary dev DB) and
records raw JSON evidence. Connection is direct to the WSL VM IP with TLS
disabled because the Windows localhost relay drops long DDL sessions.

Usage:
    python pg_suite.py schema
    python pg_suite.py semantics
    python pg_suite.py concurrency --workers 4 --events 2000
    python pg_suite.py bench --events 1000 --workers 4
    python pg_suite.py interrupt
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\ADMIN\Documents\EDI PROJECT\aegis")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import asyncpg  # noqa: E402
from sqlalchemy import func, select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, check_database  # noqa: E402
from app.events.envelope import EventEnvelope  # noqa: E402
from app.events.outbox import (  # noqa: E402
    consume_outbox,
    enqueue_event,
    outbox_stats,
)
from app.models.event import EventDeadLetter, EventOutbox, EventProcessed, EventProjection  # noqa: E402
from app.models.user import Organization  # noqa: E402

DSN = os.environ["AEGIS_PG_DSN"]
RAW_DSN = os.environ["AEGIS_PG_RAW_DSN"]
OUT_DIR = Path(r"C:\Users\ADMIN\AppData\Local\Temp\opencode\aegis-live\pg")
OUT_DIR.mkdir(parents=True, exist_ok=True)
PAYLOAD = {
    "alert_id": "pg-alert",
    "from_status": "OPEN",
    "to_status": "ACKNOWLEDGED",
    "actor_id": "pg-verifier",
}


def _utc() -> datetime:
    return datetime.now(timezone.utc)


class _ResourceSampler:
    """Sample process RSS and CPU while a benchmark runs."""

    def __init__(self, interval: float = 0.2) -> None:
        self.interval = interval
        self.peak_rss = 0
        self.cpu_user = 0.0
        self.cpu_system = 0.0
        self.samples = 0
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def _run(self) -> None:
        import psutil

        proc = psutil.Process()
        while not self._stop.is_set():
            try:
                self.peak_rss = max(self.peak_rss, proc.memory_info().rss)
                times = proc.cpu_times()
                self.cpu_user = max(self.cpu_user, times.user)
                self.cpu_system = max(self.cpu_system, times.system)
                self.samples += 1
            except Exception:  # noqa: BLE001 - sampling must never fail the run
                pass
            await asyncio.sleep(self.interval)

    async def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._run())
        await asyncio.sleep(0)

    async def stop(self) -> dict:
        self._stop.set()
        if self._task is not None:
            await self._task
        cpu = self.cpu_user + self.cpu_system
        return {
            "peak_rss_mb": round(self.peak_rss / (1024 * 1024), 2),
            "cpu_seconds": round(cpu, 3),
            "samples": self.samples,
        }


def _engine():
    return build_async_engine(DSN)


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _ensure_org(factory, slug: str) -> uuid.UUID:
    async with factory() as db:
        row = (
            await db.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if row is None:
            row = Organization(name=slug, slug=slug)
            db.add(row)
            await db.commit()
        return row.id


async def _seed(factory, org_id: uuid.UUID, count: int, tag: str) -> float:
    """Insert ``count`` events in batches of 250. Returns elapsed seconds."""
    started = time.perf_counter()
    batch: list[EventEnvelope] = []
    async with factory() as db:
        for i in range(count):
            batch.append(
                EventEnvelope(
                    event_type="alert.acknowledged",
                    event_id=str(uuid.uuid4()),
                    org_id=str(org_id),
                    aggregate_type="alert",
                    aggregate_id=f"alert-{tag}-{i}",
                    payload=PAYLOAD,
                    correlation_id=tag,
                    producer="pg-verifier",
                    occurred_at=_utc(),
                )
            )
            if len(batch) == 250:
                for envelope in batch:
                    await enqueue_event(db, envelope)
                await db.commit()
                batch.clear()
        if batch:
            for envelope in batch:
                await enqueue_event(db, envelope)
            await db.commit()
    return time.perf_counter() - started


async def _stats(factory, org_id: uuid.UUID) -> dict:
    async with factory() as db:
        return await outbox_stats(db, org_id=str(org_id), latency_sample=5000)


async def _drain(factory, org_id: uuid.UUID, *, workers: int, limit: int = 100, tag: str = "") -> dict:
    """Run ``workers`` concurrent consumers until the tenant outbox is empty."""
    per_worker: list[dict] = [{"batches": 0, "claimed": 0, "published": 0, "duplicates": 0,
                               "dead_lettered": 0, "failed": 0, "retries": 0,
                               "errors": 0, "exec_ms": 0.0} for _ in range(workers)]
    stop = asyncio.Event()

    async def worker(idx: int) -> None:
        while not stop.is_set():
            started = time.perf_counter()
            try:
                result = await consume_outbox(factory, limit=limit, org_id=str(org_id))
            except Exception as exc:  # connection loss etc.
                per_worker[idx]["errors"] += 1
                per_worker[idx].setdefault("last_error", f"{type(exc).__name__}: {exc}"[:300])
                await asyncio.sleep(0.25)
                continue
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            slot = per_worker[idx]
            slot["batches"] += 1
            slot["exec_ms"] += elapsed_ms
            slot["claimed"] += result.claimed
            slot["published"] += result.published
            slot["duplicates"] += result.duplicates
            slot["dead_lettered"] += result.dead_lettered
            slot["failed"] += result.failed
            slot["retries"] += result.retries_scheduled
            if result.claimed == 0:
                # Two empty polls in a row means the queue is drained.
                empty = slot.get("_empty", 0) + 1
                slot["_empty"] = empty
                if empty >= 2:
                    stop.set()
                await asyncio.sleep(0.02)
            else:
                slot["_empty"] = 0

    started = time.perf_counter()
    await asyncio.gather(*(worker(i) for i in range(workers)))
    wall = time.perf_counter() - started
    for slot in per_worker:
        slot.pop("_empty", None)
        slot["exec_ms"] = round(slot["exec_ms"], 3)
    totals = {
        key: sum(slot[key] for slot in per_worker)
        for key in ("batches", "claimed", "published", "duplicates", "dead_lettered", "failed", "retries", "errors")
    }
    totals["wall_seconds"] = round(wall, 3)
    return {"workers": workers, "per_worker": per_worker, "totals": totals}


async def _counts(factory, org_id: uuid.UUID) -> dict:
    async with factory() as db:
        out = {}
        for label, model in (
            ("outbox", EventOutbox),
            ("processed", EventProcessed),
            ("dead_letter", EventDeadLetter),
            ("projection", EventProjection),
        ):
            out[label] = int(
                (
                    await db.execute(
                        select(func.count()).select_from(model).where(model.org_id == org_id)
                    )
                ).scalar_one()
            )
        out["statuses"] = {
            str(status): int(count)
            for status, count in (
                await db.execute(
                    select(EventOutbox.status, func.count())
                    .where(EventOutbox.org_id == org_id)
                    .group_by(EventOutbox.status)
                )
            ).all()
        }
        out["projection_events"] = int(
            (
                await db.execute(
                    select(func.coalesce(func.sum(EventProjection.event_count), 0)).where(
                        EventProjection.org_id == org_id
                    )
                )
            ).scalar_one()
        )
        out["projection_rows"] = int(
            (
                await db.execute(
                    select(func.count()).select_from(EventProjection).where(
                        EventProjection.org_id == org_id
                    )
                )
            ).scalar_one()
        )
        return out


def _write(name: str, payload: dict) -> None:
    payload["captured_at"] = _utc().isoformat()
    path = OUT_DIR / name
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in payload.items() if k != "rows"}, indent=2, default=str))


# --------------------------------------------------------------------------- schema


async def scenario_schema() -> dict:
    engine = _engine()
    factory = _factory(engine)
    try:
        health = await check_database(engine)
        async with engine.connect() as conn:
            tables = [
                row[0]
                for row in (
                    await conn.execute(
                        text(
                            "select tablename from pg_tables where schemaname='public' order by 1"
                        )
                    )
                ).all()
            ]
            version = (
                await conn.execute(text("select version_num from alembic_version"))
            ).scalar_one_or_none()
            version_len = (
                await conn.execute(
                    text(
                        "select character_maximum_length from information_schema.columns "
                        "where table_name='alembic_version' and column_name='version_num'"
                    )
                )
            ).scalar_one_or_none()
            missing = []
            for name, table in Base.metadata.tables.items():
                actual = {
                    row[0]
                    for row in (
                        await conn.execute(
                            text(
                                "select column_name from information_schema.columns "
                                "where table_name=:t and table_schema='public'"
                            ),
                            {"t": name},
                        )
                    ).all()
                }
                expected = {c.name for c in table.columns}
                if expected - actual:
                    missing.append({"table": name, "missing": sorted(expected - actual)})
        return {
            "health": health,
            "table_count": len(tables),
            "tables": tables,
            "alembic_version": version,
            "alembic_version_len": version_len,
            "missing_columns": missing,
        }
    finally:
        await engine.dispose()


# --------------------------------------------------------------------------- semantics


async def scenario_semantics() -> dict:
    engine = _engine()
    factory = _factory(engine)
    raw = await asyncpg.connect(RAW_DSN, ssl=False)
    out: dict = {}
    try:
        suffix = uuid.uuid4().hex[:8]
        org = await _ensure_org(factory, f"pg-semantics-{suffix}")
        other = await _ensure_org(factory, f"pg-semantics-other-{suffix}")

        # 1. duplicate event_id insert is a no-op
        event_id = str(uuid.uuid4())
        env = EventEnvelope(
            event_type="alert.acknowledged", event_id=event_id, org_id=str(org),
            aggregate_type="alert", aggregate_id="dup-1", payload=PAYLOAD,
            correlation_id="sem-dup", producer="pg-verifier", occurred_at=_utc(),
        )
        async with factory() as db:
            first = await enqueue_event(db, env)
            second = await enqueue_event(db, env)
            await db.commit()
        out["duplicate_insert"] = {"first": first is not None, "second": second is not None}

        # 2. tenant scope: a scoped consumer must not touch the other tenant
        await _seed(factory, other, 3, "other")
        scoped = await consume_outbox(factory, limit=50, org_id=str(org))
        out["tenant_scope"] = {"claimed": scoped.claimed, "published": scoped.published}
        other_counts = await _counts(factory, other)
        out["tenant_scope"]["other_untouched"] = other_counts["statuses"]

        # 3. stale lease recovery: PROCESSING with an old claim is reclaimable,
        #    a fresh claim is not.
        async with factory() as db:
            rows = (
                await db.execute(
                    select(EventOutbox.event_id).where(EventOutbox.org_id == other).limit(2)
                )
            ).scalars().all()
        stale_id, fresh_id = rows[0], rows[1]
        await raw.execute(
            "update event_outbox set status='PROCESSING', claimed_at=now()-interval '10 minutes' where event_id=$1",
            stale_id,
        )
        await raw.execute(
            "update event_outbox set status='PROCESSING', claimed_at=now() where event_id=$1",
            fresh_id,
        )
        recovered = await consume_outbox(factory, limit=50, org_id=str(other))
        async with factory() as db:
            stale_status = (
                await db.execute(select(EventOutbox.status).where(EventOutbox.event_id == stale_id))
            ).scalar_one()
            fresh_status = (
                await db.execute(select(EventOutbox.status).where(EventOutbox.event_id == fresh_id))
            ).scalar_one()
        out["stale_lease"] = {
            "recovered_status": stale_status,
            "fresh_claim_status": fresh_status,
            "claimed": recovered.claimed,
        }

        # 4. graceful stop releases the remainder to PENDING without spending attempts
        await _seed(factory, org, 6, "graceful")
        async with factory() as db:
            before_attempts = int(
                (
                    await db.execute(
                        select(func.coalesce(func.sum(EventOutbox.attempts), 0)).where(
                            EventOutbox.org_id == org, EventOutbox.status == "PENDING"
                        )
                    )
                ).scalar_one()
            )
        seen = {"n": 0}

        def should_stop() -> bool:
            seen["n"] += 1
            return seen["n"] > 1

        stopped = await consume_outbox(factory, limit=10, org_id=str(org), should_stop=should_stop)
        async with factory() as db:
            after = {
                str(status): int(count)
                for status, count in (
                    await db.execute(
                        select(EventOutbox.status, func.count())
                        .where(EventOutbox.org_id == org)
                        .group_by(EventOutbox.status)
                    )
                ).all()
            }
            attempts_now = int(
                (
                    await db.execute(
                        select(func.coalesce(func.sum(EventOutbox.attempts), 0)).where(
                            EventOutbox.org_id == org, EventOutbox.status == "PENDING"
                        )
                    )
                ).scalar_one()
            )
        out["graceful_stop"] = {
            "stopped_early": stopped.stopped_early,
            "published": stopped.published,
            "statuses": after,
            "pending_attempts_before": before_attempts,
            "pending_attempts_after": attempts_now,
        }

        # 5. retry with exponential backoff, then dead letter at the attempt ceiling
        retry_env = EventEnvelope(
            event_type="alert.acknowledged", event_id=str(uuid.uuid4()), org_id=str(org),
            aggregate_type="alert", aggregate_id="retry-1", payload=PAYLOAD,
            correlation_id="sem-retry", producer="pg-verifier", occurred_at=_utc(),
        )
        async with factory() as db:
            await enqueue_event(db, retry_env)
            await db.commit()

        import app.events.outbox as outbox_module

        original_apply = outbox_module._apply_event
        calls = {"n": 0}

        async def failing_apply(db, envelope):
            if str(envelope.event_uuid) == retry_env.event_id:
                calls["n"] += 1
                raise RuntimeError("simulated transient apply failure")
            return await original_apply(db, envelope)

        outbox_module._apply_event = failing_apply
        backoffs: list[dict] = []
        try:
            for attempt in range(1, 4):
                result = await consume_outbox(
                    factory, limit=50, org_id=str(org), max_attempts=3,
                    retry_base_seconds=0.01, retry_max_seconds=0.05,
                )
                async with factory() as db:
                    row = (
                        await db.execute(
                            select(EventOutbox).where(EventOutbox.event_id == retry_env.event_id)
                        )
                    ).scalar_one()
                    backoffs.append({
                        "round": attempt,
                        "status": row.status,
                        "attempts": int(row.attempts or 0),
                        "last_error": (row.last_error or "")[:80],
                        "available_in_ms": round(
                            (row.available_at - _utc()).total_seconds() * 1000.0, 3
                        ) if row.available_at else None,
                        "failed": result.failed,
                        "retries": result.retries_scheduled,
                        "dead_lettered": result.dead_lettered,
                    })
                # Force the backoff to elapse so the next poll can claim again.
                await raw.execute(
                    "update event_outbox set available_at=now()-interval '2 seconds' where event_id=$1",
                    retry_env.event_id,
                )
        finally:
            outbox_module._apply_event = original_apply
        async with factory() as db:
            dead = int(
                (
                    await db.execute(
                        select(func.count()).select_from(EventDeadLetter).where(
                            EventDeadLetter.event_id == uuid.UUID(retry_env.event_id)
                        )
                    )
                ).scalar_one()
            )
        out["retry_backoff"] = {"rounds": backoffs, "dead_letter_rows": dead}

        # 6. unknown event type dead-letters immediately
        unknown_id = str(uuid.uuid4())
        await raw.execute(
            "insert into event_outbox (event_id, org_id, event_type, event_version, aggregate_type,"
            " aggregate_id, producer, payload, status, attempts, occurred_at, available_at)"
            " values ($1,$2,'alert.unknown_type',1,'alert','unknown-1','pg-verifier','{}'::jsonb,'PENDING',0,now()-interval '2 seconds',now()-interval '2 seconds')",
            uuid.UUID(unknown_id), org,
        )
        unknown_result = await consume_outbox(factory, limit=50, org_id=str(org))
        out["unknown_event"] = {
            "dead_lettered": unknown_result.dead_lettered,
            "errors": unknown_result.errors[:2],
        }

        # 7. redelivery of an already-published event is a duplicate, not double count
        async with factory() as db:
            published_id = (
                await db.execute(
                    select(EventOutbox.event_id).where(
                        EventOutbox.org_id == org, EventOutbox.status == "PUBLISHED"
                    ).limit(1)
                )
            ).scalar_one()
            before_projection = int(
                (
                    await db.execute(
                        select(func.coalesce(func.sum(EventProjection.event_count), 0)).where(
                            EventProjection.org_id == org
                        )
                    )
                ).scalar_one()
            )
        await raw.execute(
            "update event_outbox set status='PENDING', available_at=now()-interval '2 seconds', claimed_at=null where event_id=$1",
            published_id,
        )
        redelivery = await consume_outbox(factory, limit=50, org_id=str(org))
        async with factory() as db:
            after_projection = int(
                (
                    await db.execute(
                        select(func.coalesce(func.sum(EventProjection.event_count), 0)).where(
                            EventProjection.org_id == org
                        )
                    )
                ).scalar_one()
            )
        out["redelivery"] = {
            "duplicates": redelivery.duplicates,
            "published": redelivery.published,
            "projection_before": before_projection,
            "projection_after": after_projection,
        }

        # 8. final drain and integrity check
        drained = await _drain(factory, org, workers=2)
        out["final_drain"] = drained["totals"]
        out["counts"] = await _counts(factory, org)
        out["stats"] = await _stats(factory, org)
        out["integrity"] = {
            "processed_equals_published": out["counts"]["processed"]
            == out["counts"]["statuses"].get("PUBLISHED", 0),
            "projection_equals_processed": out["counts"]["projection_events"]
            == out["counts"]["processed"],
            "dead_letter_rows": out["counts"]["dead_letter"],
        }
        return out
    finally:
        await raw.close()
        await engine.dispose()


# --------------------------------------------------------------------------- concurrency


async def scenario_concurrency(workers: int, events: int) -> dict:
    engine = _engine()
    factory = _factory(engine)
    try:
        suffix = uuid.uuid4().hex[:8]
        org = await _ensure_org(factory, f"pg-conc-{workers}w-{suffix}")
        seed_seconds = await _seed(factory, org, events, f"conc-{workers}w")
        before = await _counts(factory, org)
        drain = await _drain(factory, org, workers=workers, limit=100)
        after = await _counts(factory, org)
        stats = await _stats(factory, org)
        latency = stats.get("processing_latency_ms", {})
        return {
            "workers": workers,
            "events": events,
            "seed_seconds": round(seed_seconds, 3),
            "seed_events_per_second": round(events / seed_seconds, 2) if seed_seconds else None,
            "drain": drain,
            "drain_events_per_second": round(events / drain["totals"]["wall_seconds"], 2)
            if drain["totals"]["wall_seconds"]
            else None,
            "counts_before": before,
            "counts_after": after,
            "stats": stats,
            "latency_ms": latency,
            "invariants": {
                "all_published": after["statuses"].get("PUBLISHED") == events,
                "processed_equals_events": after["processed"] == events,
                "projection_equals_events": after["projection_events"] == events,
                "no_dead_letters": after["dead_letter"] == 0,
                "no_duplicates": drain["totals"]["duplicates"] == 0,
                "no_consumer_errors": drain["totals"]["errors"] == 0,
                "single_projection_row": after["projection_rows"] == 1,
            },
        }
    finally:
        await engine.dispose()


# --------------------------------------------------------------------------- interrupt


async def scenario_interrupt() -> dict:
    engine = _engine()
    factory = _factory(engine)
    raw = await asyncpg.connect(RAW_DSN, ssl=False)
    out: dict = {}
    try:
        suffix = uuid.uuid4().hex[:8]
        org = await _ensure_org(factory, f"pg-intr-{suffix}")
        await _seed(factory, org, 120, "intr")
        # Claim one batch, then kill every other backend on this database to
        # simulate a DB interruption in the middle of consumer work.
        async with factory() as db:
            first = await consume_outbox(factory, limit=20, org_id=str(org))
        out["pre_interrupt"] = {"claimed": first.claimed, "published": first.published}

        killed = await raw.fetch(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname=current_database() and pid<>pg_backend_pid()"
        )
        out["terminated_backends"] = len(killed)
        # The engine's pooled connections are now dead; pool_pre_ping must recover.
        recovered = False
        error = None
        for _ in range(3):
            try:
                async with factory() as db:
                    await db.execute(text("select 1"))
                recovered = True
                break
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"[:200]
                await asyncio.sleep(0.5)
        out["reconnect"] = {"recovered": recovered, "last_error": error}

        drain = await _drain(factory, org, workers=2)
        after = await _counts(factory, org)
        out["post_interrupt"] = {
            "drain": drain["totals"],
            "counts": after,
            "at_least_once": after["processed"] == 120,
            "no_projection_drift": after["projection_events"] == 120,
        }
        return out
    finally:
        await raw.close()
        await engine.dispose()


# --------------------------------------------------------------------------- bench


async def scenario_bench(events: int, workers: int) -> dict:
    engine = _engine()
    factory = _factory(engine)
    raw = await asyncpg.connect(RAW_DSN, ssl=False)
    sampler = _ResourceSampler()
    queue_samples: list[int] = []
    stop_watch = asyncio.Event()

    async def _queue_watch() -> None:
        while not stop_watch.is_set():
            try:
                async with factory() as db:
                    n = await db.scalar(
                        select(func.count()).select_from(EventOutbox).where(
                            EventOutbox.org_id == org,
                            EventOutbox.status.in_(("PENDING", "PROCESSING")),
                        )
                    )
                queue_samples.append(int(n or 0))
            except Exception:  # noqa: BLE001 - sampling must never fail the run
                pass
            await asyncio.sleep(1.0)

    try:
        suffix = uuid.uuid4().hex[:8]
        org = await _ensure_org(factory, f"pg-bench-{events}-{suffix}")
        await sampler.start()
        seed_seconds = await _seed(factory, org, events, f"bench-{events}")
        async with factory() as db:
            queue = (
                await db.execute(
                    select(
                        func.min(EventOutbox.available_at),
                        func.max(EventOutbox.available_at),
                    ).where(EventOutbox.org_id == org)
                )
            ).one()
        watcher = asyncio.create_task(_queue_watch())
        try:
            drain = await _drain(factory, org, workers=workers, limit=200)
        finally:
            stop_watch.set()
            await watcher
        resources = await sampler.stop()
        stats = await _stats(factory, org)
        stages = await raw.fetchrow(
            "select "
            " percentile_cont(0.5) within group (order by extract(epoch from (claimed_at-available_at))*1000) p50_queue,"
            " percentile_cont(0.95) within group (order by extract(epoch from (claimed_at-available_at))*1000) p95_queue,"
            " percentile_cont(0.5) within group (order by extract(epoch from (published_at-claimed_at))*1000) p50_exec,"
            " percentile_cont(0.95) within group (order by extract(epoch from (published_at-claimed_at))*1000) p95_exec,"
            " percentile_cont(0.99) within group (order by extract(epoch from (published_at-claimed_at))*1000) p99_exec,"
            " percentile_cont(0.5) within group (order by extract(epoch from (published_at-occurred_at))*1000) p50_e2e,"
            " percentile_cont(0.95) within group (order by extract(epoch from (published_at-occurred_at))*1000) p95_e2e,"
            " max(extract(epoch from (published_at-occurred_at))*1000) max_e2e,"
            " count(*) samples"
            " from event_outbox where org_id=$1 and status='PUBLISHED'",
            org,
        )
        counts = await _counts(factory, org)
        return {
            "events": events,
            "workers": workers,
            "seed_seconds": round(seed_seconds, 3),
            "producer_events_per_second": round(events / seed_seconds, 2) if seed_seconds else None,
            "queue_window_seconds": round((queue[1] - queue[0]).total_seconds(), 3)
            if queue[0] and queue[1]
            else None,
            "queue_depth_samples": queue_samples[:120],
            "queue_depth_max": max(queue_samples) if queue_samples else None,
            "drain": drain,
            "consumer_events_per_second": round(events / drain["totals"]["wall_seconds"], 2)
            if drain["totals"]["wall_seconds"]
            else None,
            "stage_latency_ms": {k: round(float(v), 3) if v is not None else None for k, v in dict(stages).items()},
            "resources": resources,
            "stats": stats,
            "counts": counts,
            "invariants": {
                "all_published": counts["statuses"].get("PUBLISHED") == events,
                "processed_equals_events": counts["processed"] == events,
                "projection_equals_events": counts["projection_events"] == events,
                "no_dead_letters": counts["dead_letter"] == 0,
            },
        }
    finally:
        await raw.close()
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["schema", "semantics", "concurrency", "bench", "interrupt"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--events", type=int, default=1000)
    args = parser.parse_args()
    started = time.time()
    try:
        if args.scenario == "schema":
            payload = asyncio.run(scenario_schema())
            _write("pg_schema.json", payload)
        elif args.scenario == "semantics":
            payload = asyncio.run(scenario_semantics())
            _write("pg_semantics.json", payload)
        elif args.scenario == "concurrency":
            payload = asyncio.run(scenario_concurrency(args.workers, args.events))
            _write(f"pg_concurrency_{args.workers}w_{args.events}.json", payload)
        elif args.scenario == "bench":
            payload = asyncio.run(scenario_bench(args.events, args.workers))
            _write(f"pg_bench_{args.events}_{args.workers}w.json", payload)
        else:
            payload = asyncio.run(scenario_interrupt())
            _write("pg_interrupt.json", payload)
        print(f"elapsed_seconds={round(time.time() - started, 2)}")
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
