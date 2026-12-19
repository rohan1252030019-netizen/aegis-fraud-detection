"""SQLite outbox throughput baseline at 500/1,000/5,000/10,000 events.

Kept deliberately separate from the PostgreSQL results: SQLite has no
``FOR UPDATE SKIP LOCKED`` and serialises writers, so the numbers describe the
local development profile only. Nothing here touches the project database.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(r"C:\Users\ADMIN\AppData\Local\Temp\opencode\aegis-live")
DB = HERE / "bench_sqlite.db"
ROOT = Path(r"C:\Users\ADMIN\Documents\EDI PROJECT\aegis")
os.environ.update(
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{DB.as_posix()}",
        "EVENT_OUTBOX_ENABLED": "1",
        "EVENT_OUTBOX_WORKER_ENABLED": "1",
        "CUDA_VISIBLE_DEVICES": "",
    }
)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import psutil  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.events.envelope import EventEnvelope  # noqa: E402
from app.events.outbox import consume_outbox, enqueue_event  # noqa: E402
from app.models.event import EventOutbox, EventProcessed, EventProjection  # noqa: E402
from app.models.user import Organization  # noqa: E402

PAYLOAD = {
    "alert_id": "bench",
    "from_status": "OPEN",
    "to_status": "ACKNOWLEDGED",
    "actor_id": "sqlite-bench",
}


def _pct(samples: list[float], q: float) -> float:
    if not samples:
        return 0.0
    s = sorted(samples)
    return round(s[min(len(s) - 1, int(q * len(s)))], 3)


def _ts(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


async def run_case(events: int, workers: int) -> dict:
    engine = build_async_engine(f"sqlite+aiosqlite:///{DB.as_posix()}")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        suffix = uuid.uuid4().hex[:8]
        org = None
        async with factory() as db:
            row = (
                await db.execute(select(Organization).where(Organization.slug == f"bench-{suffix}"))
            ).scalar_one_or_none()
            if row is None:
                row = Organization(name=f"bench-{suffix}", slug=f"bench-{suffix}")
                db.add(row)
                await db.commit()
            org = row.id

        proc = psutil.Process()
        peak = 0

        async def sample() -> None:
            nonlocal peak
            while True:
                peak = max(peak, proc.memory_info().rss)
                await asyncio.sleep(0.2)

        sampler = asyncio.create_task(sample())
        seed_start = time.perf_counter()
        async with factory() as db:
            for i in range(events):
                await enqueue_event(
                    db,
                    EventEnvelope(
                        event_type="alert.acknowledged",
                        event_id=str(uuid.uuid4()),
                        org_id=str(org),
                        aggregate_type="alert",
                        aggregate_id=f"bench-{events}-{i}",
                        payload=PAYLOAD,
                        correlation_id=f"bench-{events}",
                        producer="sqlite-bench",
                        occurred_at=datetime.now(timezone.utc),
                    ),
                )
                if (i + 1) % 250 == 0:
                    await db.commit()
            await db.commit()
        seed_seconds = time.perf_counter() - seed_start

        stop = asyncio.Event()

        async def worker() -> dict:
            slot = {"claimed": 0, "published": 0, "duplicates": 0, "dead_lettered": 0, "failed": 0}
            empty = 0
            while not stop.is_set():
                result = await consume_outbox(factory, limit=100, org_id=str(org))
                for key in slot:
                    slot[key] += getattr(result, key)
                if result.claimed == 0:
                    empty += 1
                    if empty >= 2:
                        stop.set()
                    await asyncio.sleep(0.02)
                else:
                    empty = 0
            return slot

        drain_start = time.perf_counter()
        slots = await asyncio.gather(*(worker() for _ in range(workers)))
        drain_seconds = time.perf_counter() - drain_start
        sampler.cancel()
        try:
            await sampler
        except asyncio.CancelledError:
            pass

        conn = sqlite3.connect(DB, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            rows = list(
                conn.execute(
                    "select occurred_at, claimed_at, published_at from event_outbox "
                    "where org_id=? and status='PUBLISHED'",
                    (org.hex,),
                )
            )
            statuses = {
                str(r["status"]): int(r["n"])
                for r in conn.execute(
                    "select status, count(*) n from event_outbox where org_id=? group by status",
                    (org.hex,),
                )
            }
            processed = int(
                conn.execute(
                    "select count(*) n from event_processed where org_id=?", (org.hex,)
                ).fetchone()["n"]
            )
            projection = int(
                conn.execute(
                    "select coalesce(sum(event_count),0) n from event_projection where org_id=?",
                    (org.hex,),
                ).fetchone()["n"]
            )
        finally:
            conn.close()

        e2e, queue, exec_ms = [], [], []
        for row in rows:
            occurred, claimed, published = (_ts(row[k]) for k in ("occurred_at", "claimed_at", "published_at"))
            e2e.append((published - occurred).total_seconds() * 1000.0)
            if claimed:
                queue.append((claimed - occurred).total_seconds() * 1000.0)
                exec_ms.append((published - claimed).total_seconds() * 1000.0)

        totals = {key: sum(s[key] for s in slots) for key in slots[0]}
        return {
            "events": events,
            "workers": workers,
            "seed_seconds": round(seed_seconds, 3),
            "producer_events_per_second": round(events / seed_seconds, 2) if seed_seconds else None,
            "drain_seconds": round(drain_seconds, 3),
            "consumer_events_per_second": round(events / drain_seconds, 2) if drain_seconds else None,
            "stage_latency_ms": {
                "p50_queue": _pct(queue, 0.50),
                "p95_queue": _pct(queue, 0.95),
                "p50_exec": _pct(exec_ms, 0.50),
                "p95_exec": _pct(exec_ms, 0.95),
                "p99_exec": _pct(exec_ms, 0.99),
                "p50_e2e": _pct(e2e, 0.50),
                "p95_e2e": _pct(e2e, 0.95),
                "max_e2e": round(max(e2e), 3) if e2e else None,
            },
            "peak_rss_mb": round(peak / (1024 * 1024), 2),
            "totals": totals,
            "counts": {
                "statuses": statuses,
                "processed": processed,
                "projection_events": projection,
            },
            "invariants": {
                "all_published": statuses.get("PUBLISHED") == events,
                "processed_equals_events": processed == events,
                "projection_equals_events": projection == events,
                "no_dead_letters": statuses.get("DEAD_LETTER", 0) == 0,
            },
        }
    finally:
        await engine.dispose()


def main() -> int:
    results = []
    for events in (500, 1000, 5000, 10000):
        for workers in (1, 4):
            started = time.time()
            payload = asyncio.run(run_case(events, workers))
            payload["elapsed_seconds"] = round(time.time() - started, 2)
            results.append(payload)
            print(json.dumps({k: payload[k] for k in ("events", "workers", "producer_events_per_second", "consumer_events_per_second", "peak_rss_mb", "invariants")}), flush=True)
    out = HERE / "sqlite_bench_results.json"
    out.write_text(
        json.dumps(
            {
                "environment": {
                    "database": "SQLite (isolated bench_sqlite.db, WAL)",
                    "note": "No SKIP LOCKED; writers serialise. Not comparable to PostgreSQL throughput.",
                },
                "cases": results,
                "captured_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
