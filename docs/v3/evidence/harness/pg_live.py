"""Live PostgreSQL + Redis/Celery outbox verification (Phase 1b).

Real Redis broker, real Celery worker processes, real PostgreSQL 16 database.
Nothing is eager or mocked. The project's development database is never used.

Usage:
    python pg_live.py            # run every scenario
    python pg_live.py smoke      # run one scenario by name
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(r"C:\Users\ADMIN\AppData\Local\Temp\opencode\aegis-live")
PG_DIR = HERE / "pg"
PG_DIR.mkdir(parents=True, exist_ok=True)
ROOT = Path(r"C:\Users\ADMIN\Documents\EDI PROJECT\aegis")
PY = sys.executable
WSL = ["wsl", "-d", "Ubuntu-24.04", "-u", "root", "--"]

PG_HOST = os.environ["AEGIS_PG_HOST"]
PG_USER = os.environ.get("AEGIS_PG_USER", "aegis")
PG_PASSWORD = os.environ["AEGIS_PG_PASSWORD"]
PG_DB = os.environ.get("AEGIS_PG_DB", "aegis_verify_20261215")
SQLALCHEMY_DSN = (
    f"postgresql+asyncpg://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:5432/{PG_DB}?ssl=disable"
)
RAW_DSN = f"postgresql://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:5432/{PG_DB}"

os.environ.update(
    {
        "DATABASE_URL": SQLALCHEMY_DSN,
        "EVENT_OUTBOX_ENABLED": "1",
        "EVENT_OUTBOX_WORKER_ENABLED": "1",
        "EVENT_OUTBOX_POLL_INTERVAL_SECONDS": "1",
        "EVENT_OUTBOX_WORKER_BATCH_SIZE": "100",
        "EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS": "3",
        "EVENT_OUTBOX_RETRY_BASE_SECONDS": "1",
        "EVENT_OUTBOX_RETRY_MAX_SECONDS": "4",
        "REDIS_HOST": "127.0.0.1",
        "CELERY_BROKER_URL": "redis://127.0.0.1:6379/3",
        "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6379/3",
        "PYTHONPATH": f"{ROOT};{ROOT / 'apps' / 'api'}",
        "PYTHONUNBUFFERED": "1",
        "CUDA_VISIBLE_DEVICES": "",
    }
)

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import asyncio  # noqa: E402

import asyncpg  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.db.database import build_async_engine  # noqa: E402
from app.events.envelope import EventEnvelope  # noqa: E402
from app.events.outbox import enqueue_event  # noqa: E402
from app.models.event import EventDeadLetter, EventOutbox, EventProcessed, EventProjection  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.worker.outbox_consumer import consume_event_outbox_task  # noqa: E402

PAYLOAD = {
    "alert_id": "live-pg-alert",
    "from_status": "OPEN",
    "to_status": "ACKNOWLEDGED",
    "actor_id": "pg-live-verifier",
}
RESULTS: list[dict] = []
WORKERS: list[dict] = []


def record(name: str, passed: bool, data: dict) -> None:
    RESULTS.append({"scenario": name, "passed": bool(passed), "data": data})
    print(f"[{'PASS' if passed else 'FAIL'}] {name}: {json.dumps(data, default=str)[:400]}", flush=True)


def utc() -> datetime:
    return datetime.now(timezone.utc)


def _run(coro):
    return asyncio.run(coro)


async def _engine_factory():
    engine = build_async_engine(SQLALCHEMY_DSN)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _ensure_org(slug: str) -> uuid.UUID:
    engine, factory = await _engine_factory()
    try:
        async with factory() as db:
            row = (
                await db.execute(select(Organization).where(Organization.slug == slug))
            ).scalar_one_or_none()
            if row is None:
                row = Organization(name=slug, slug=slug)
                db.add(row)
                await db.commit()
            return row.id
    finally:
        await engine.dispose()


def ensure_org(slug: str) -> str:
    return str(_run(_ensure_org(slug)))


async def _seed(org: str, count: int, tag: str) -> list[str]:
    engine, factory = await _engine_factory()
    ids: list[str] = []
    try:
        async with factory() as db:
            for i in range(count):
                envelope = EventEnvelope(
                    event_type="alert.acknowledged",
                    event_id=str(uuid.uuid4()),
                    org_id=org,
                    aggregate_type="alert",
                    aggregate_id=f"alert-{tag}-{i}",
                    payload=PAYLOAD,
                    correlation_id=tag,
                    producer="pg-live-verifier",
                    occurred_at=utc(),
                )
                result = await enqueue_event(db, envelope)
                if result is not None:
                    ids.append(str(result.event_id))
            await db.commit()
    finally:
        await engine.dispose()
    return ids


def seed(org: str, count: int, tag: str) -> list[str]:
    return _run(_seed(org, count, tag))


async def _query(sql: str, *args):
    conn = await asyncpg.connect(RAW_DSN, ssl=False, timeout=15)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def query(sql: str, *args):
    return _run(_query(sql, *args))


def execute(sql: str, *args) -> None:
    async def _do():
        conn = await asyncpg.connect(RAW_DSN, ssl=False, timeout=15)
        try:
            await conn.execute(sql, *args)
        finally:
            await conn.close()

    _run(_do())


def counts(org: str) -> dict:
    rows = query(
        "select status, count(*) n from event_outbox where org_id=$1 group by status", uuid.UUID(org)
    )
    out = {"statuses": {r["status"]: int(r["n"]) for r in rows}}
    out["processed"] = int(
        query("select count(*) n from event_processed where org_id=$1", uuid.UUID(org))[0]["n"]
    )
    out["dead_letter"] = int(
        query("select count(*) n from event_dead_letter where org_id=$1", uuid.UUID(org))[0]["n"]
    )
    out["projection_events"] = int(
        query(
            "select coalesce(sum(event_count),0) n from event_projection where org_id=$1",
            uuid.UUID(org),
        )[0]["n"]
    )
    out["projection_rows"] = int(
        query("select count(*) n from event_projection where org_id=$1", uuid.UUID(org))[0]["n"]
    )
    return out


def latency(tag: str) -> dict:
    rows = query(
        "select occurred_at, claimed_at, published_at from event_outbox "
        "where correlation_id=$1 and status='PUBLISHED'",
        tag,
    )
    samples = []
    for row in rows:
        occurred = row["occurred_at"]
        published = row["published_at"]
        if occurred and published:
            samples.append((published - occurred).total_seconds() * 1000.0)
    if not samples:
        return {}
    samples.sort()
    n = len(samples)
    return {
        "count": n,
        "min_ms": round(samples[0], 3),
        "p50_ms": round(samples[min(n - 1, int(0.50 * n))], 3),
        "p95_ms": round(samples[min(n - 1, int(0.95 * n))], 3),
        "p99_ms": round(samples[min(n - 1, int(0.99 * n))], 3),
        "max_ms": round(samples[-1], 3),
        "avg_ms": round(sum(samples) / n, 3),
    }


def wait_until(fn, timeout: float, interval: float = 0.2):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    return last


# --------------------------------------------------------------------- workers


def _worker_cmd(name: str, queue: str) -> list[str]:
    return [
        PY, "-m", "celery", "-A", "app.worker.celery_app.celery_app", "worker",
        "--loglevel=INFO", "--pool=solo", "--concurrency=1",
        f"--hostname={name}@host", "--without-gossip", "--without-mingle",
        "-Q", queue,
    ]


def start_worker(name: str, *, queue: str, extra_env: dict | None = None) -> dict:
    log_path = PG_DIR / f"worker_{name}.log"
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    log = log_path.open("w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        _worker_cmd(name, queue),
        cwd=str(ROOT),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    entry = {"name": name, "proc": proc, "log": log, "path": log_path, "queue": queue}
    WORKERS.append(entry)

    def ready() -> bool:
        if proc.poll() is not None:
            return True
        try:
            return "ready." in log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    wait_until(ready, 90, 0.25)
    if proc.poll() is not None:
        raise RuntimeError(f"worker {name} exited during startup, see {log_path}")
    return entry


def stop_worker(entry: dict) -> None:
    proc = entry["proc"]
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)
    try:
        entry["log"].close()
    except Exception:  # noqa: BLE001
        pass


def stop_all_workers() -> None:
    while WORKERS:
        stop_worker(WORKERS.pop())


def send(limit: int | None = None, *, queue: str = "celery", timeout: float = 180) -> dict:
    return consume_event_outbox_task.apply_async(args=[limit], queue=queue).get(timeout=timeout)


def send_async(limit: int | None = None, *, queue: str = "celery"):
    return consume_event_outbox_task.apply_async(args=[limit], queue=queue)


# --------------------------------------------------------------------- scenarios


def scenario_smoke() -> None:
    org = ensure_org(f"pg-live-smoke-{uuid.uuid4().hex[:8]}")
    worker = start_worker("smoke", queue="pgq-smoke")
    try:
        seed(org, 25, "smoke")
        before = counts(org)
        result = send(100, queue="pgq-smoke")
        after = counts(org)
        record(
            "smoke_1_worker",
            after["statuses"].get("PUBLISHED") == 25
            and after["processed"] == 25
            and after["projection_events"] == 25
            and result.get("published") == 25,
            {
                "workers": 1,
                "before": before,
                "after": after,
                "task": result,
                "latency": latency("smoke"),
            },
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_multi() -> None:
    for n in (2, 4):
        suffix = uuid.uuid4().hex[:8]
        org = ensure_org(f"pg-live-{n}w-{suffix}")
        workers = []
        try:
            for i in range(n):
                workers.append(start_worker(f"{n}w{i}", queue=f"pgq-{n}w-{i}"))
            seed(org, 120, f"{n}w")
            async_results = [send_async(100, queue=f"pgq-{n}w-{i}") for i in range(n)]
            # Second round so each worker drains what the first round left behind.
            first = [r.get(timeout=300) for r in async_results]
            second = [send(100, queue=f"pgq-{n}w-{i}") for i in range(n)]
            after = counts(org)
            record(
                f"concurrent_{n}_workers",
                after["statuses"].get("PUBLISHED") == 120
                and after["processed"] == 120
                and after["projection_events"] == 120
                and after["projection_rows"] == 1
                and after["dead_letter"] == 0,
                {
                    "workers": n,
                    "counts": after,
                    "first_round": [
                        {k: r.get(k) for k in ("claimed", "published", "duplicates", "dead_lettered")}
                        for r in first
                    ],
                    "second_round": [
                        {k: r.get(k) for k in ("claimed", "published", "duplicates", "dead_lettered")}
                        for r in second
                    ],
                    "latency": latency(f"{n}w"),
                },
            )
        finally:
            for worker in workers:
                stop_worker(worker)
                if worker in WORKERS:
                    WORKERS.remove(worker)


def scenario_rollback() -> None:
    org = ensure_org(f"pg-live-rollback-{uuid.uuid4().hex[:8]}")

    async def _do():
        engine, factory = await _engine_factory()
        try:
            async with factory() as db:
                envelope = EventEnvelope(
                    event_type="alert.acknowledged",
                    event_id=str(uuid.uuid4()),
                    org_id=org,
                    aggregate_type="alert",
                    aggregate_id="rollback-1",
                    payload=PAYLOAD,
                    correlation_id="rollback",
                    producer="pg-live-verifier",
                    occurred_at=utc(),
                )
                await enqueue_event(db, envelope)
                await db.rollback()
        finally:
            await engine.dispose()

    _run(_do())
    after = counts(org)
    record(
        "producer_rollback",
        after["statuses"].get("PENDING", 0) == 0 and after["processed"] == 0,
        {"counts": after},
    )


def scenario_redelivery() -> None:
    org = ensure_org(f"pg-live-redeliver-{uuid.uuid4().hex[:8]}")
    worker = start_worker("redeliver", queue="pgq-redeliver")
    try:
        seed(org, 1, "redeliver")
        first = send(10, queue="pgq-redeliver")
        before = counts(org)
        execute(
            "update event_outbox set status='PENDING', claimed_at=null, "
            "available_at=now()-interval '2 seconds' where org_id=$1",
            uuid.UUID(org),
        )
        second = send(10, queue="pgq-redeliver")
        after = counts(org)
        record(
            "redelivery_idempotent",
            before["processed"] == 1
            and second.get("duplicates") == 1
            and after["processed"] == 1
            and after["projection_events"] == before["projection_events"],
            {
                "first": first,
                "second": second,
                "before": before,
                "after": after,
            },
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_stale_lease() -> None:
    org = ensure_org(f"pg-live-lease-{uuid.uuid4().hex[:8]}")
    worker = start_worker("lease", queue="pgq-lease")
    try:
        seed(org, 1, "lease")
        execute(
            "update event_outbox set status='PROCESSING', claimed_at=now()-interval '10 minutes', "
            "attempts=1 where org_id=$1",
            uuid.UUID(org),
        )
        result = send(10, queue="pgq-lease")
        after = counts(org)
        record(
            "stale_lease_recovery",
            after["statuses"].get("PUBLISHED") == 1 and after["processed"] == 1,
            {"task": result, "counts": after},
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_dead_letter() -> None:
    org = ensure_org(f"pg-live-dead-{uuid.uuid4().hex[:8]}")
    worker = start_worker("dead", queue="pgq-dead")
    try:
        execute(
            "insert into event_outbox (event_id, org_id, event_type, event_version, aggregate_type,"
            " aggregate_id, producer, payload, status, attempts, occurred_at, available_at)"
            " values ($1,$2,'alert.unknown_type',1,'alert','dead-1','pg-live-verifier',"
            "'{}'::jsonb,'PENDING',0,now()-interval '2 seconds',now()-interval '2 seconds')",
            uuid.uuid4(),
            uuid.UUID(org),
        )
        result = send(10, queue="pgq-dead")
        after = counts(org)
        error = query(
            "select left(error,160) e from event_dead_letter where org_id=$1", uuid.UUID(org)
        )
        record(
            "unknown_event_dead_letter",
            after["dead_letter"] == 1 and after["statuses"].get("DEAD_LETTER") == 1,
            {"task": result, "counts": after, "error": error[0]["e"] if error else None},
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_retry() -> None:
    org = ensure_org(f"pg-live-retry-{uuid.uuid4().hex[:8]}")
    worker = start_worker("retry", queue="pgq-retry")
    try:
        seed(org, 5, "retry")
        # Break the projection table briefly so the apply step raises inside a
        # real worker task, then restore it and let the same worker retry.
        execute("alter table event_projection rename to event_projection_off")
        try:
            first = send(100, queue="pgq-retry")
            rows = query(
                "select status, attempts, last_error, "
                "(available_at > now()) as delayed from event_outbox where org_id=$1",
                uuid.UUID(org),
            )
        finally:
            execute("alter table event_projection_off rename to event_projection")
        delayed_count = sum(1 for r in rows if r["delayed"])
        attempts = sorted({int(r["attempts"]) for r in rows})
        # While the backoff window is open the same task must not claim them.
        early = send(100, queue="pgq-retry")
        wait_until(
            lambda: query(
                "select count(*) n from event_outbox "
                "where org_id=$1 and status='PENDING' and available_at <= now()",
                uuid.UUID(org),
            )[0]["n"]
            == 5,
            15,
            0.25,
        )
        recovered = send(100, queue="pgq-retry")
        after = counts(org)
        record(
            "retry_backoff_recovery",
            first.get("failed") == 5
            and first.get("retries_scheduled") == 5
            and first.get("dead_lettered") == 0
            and {r["status"] for r in rows} == {"PENDING"}
            and attempts == [1]
            and delayed_count == 5
            and early.get("claimed") == 0
            and recovered.get("published") == 5
            and after["statuses"].get("PUBLISHED") == 5
            and after["processed"] == 5
            and after["dead_letter"] == 0,
            {
                "first": {
                    k: first.get(k)
                    for k in ("claimed", "published", "failed", "retries_scheduled", "dead_lettered")
                },
                "rows_at_backoff": {
                    "statuses": sorted({r["status"] for r in rows}),
                    "attempts": attempts,
                    "delayed_count": delayed_count,
                    "last_error": (rows[0]["last_error"] or "")[:120] if rows else None,
                },
                "early_dispatch_claimed": early.get("claimed"),
                "recovered": {
                    k: recovered.get(k)
                    for k in ("claimed", "published", "failed", "dead_lettered")
                },
                "after": after,
            },
        )
    finally:
        try:
            execute(
                "alter table if exists event_projection_off rename to event_projection"
            )
        except Exception:  # noqa: BLE001
            pass
        stop_worker(worker)
        if worker in WORKERS:
            WORKERS.remove(worker)


def scenario_tenant() -> None:
    suffix = uuid.uuid4().hex[:8]
    org_a = ensure_org(f"pg-live-tenant-a-{suffix}")
    org_b = ensure_org(f"pg-live-tenant-b-{suffix}")
    worker = start_worker(
        "tenant", queue="pgq-tenant", extra_env={"EVENT_OUTBOX_WORKER_ORG_ID": org_a}
    )
    try:
        seed(org_a, 5, "tenant-a")
        seed(org_b, 5, "tenant-b")
        send(100, queue="pgq-tenant")
        send(100, queue="pgq-tenant")
        a, b = counts(org_a), counts(org_b)
        record(
            "tenant_scope",
            a["statuses"].get("PUBLISHED") == 5
            and b["statuses"].get("PENDING") == 5
            and b["processed"] == 0,
            {"tenant_a": a, "tenant_b": b},
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_interrupt() -> None:
    org = ensure_org(f"pg-live-interrupt-{uuid.uuid4().hex[:8]}")
    worker = start_worker("interrupt", queue="pgq-interrupt")
    try:
        seed(org, 80, "interrupt")
        pending = send_async(100, queue="pgq-interrupt")
        time.sleep(1.2)
        worker["proc"].kill()
        worker["proc"].wait(timeout=15)
        try:
            worker["log"].close()
        except Exception:  # noqa: BLE001
            pass
        WORKERS.remove(worker)
        mid = counts(org)
        replacement = start_worker("interrupt2", queue="pgq-interrupt2")
        try:
            # A stale PROCESSING lease is not reclaimed until it expires; release it
            # explicitly so the replacement worker can continue without waiting 5 min.
            execute(
                "update event_outbox set status='PENDING', claimed_at=null, "
                "available_at=now()-interval '2 seconds' where org_id=$1 and status='PROCESSING'",
                uuid.UUID(org),
            )
            for _ in range(4):
                send(100, queue="pgq-interrupt2")
            after = counts(org)
            record(
                "worker_interruption",
                after["statuses"].get("PUBLISHED") == 80
                and after["processed"] == 80
                and after["projection_events"] == 80,
                {"mid": mid, "after": after},
            )
        finally:
            stop_worker(replacement)
            WORKERS.remove(replacement)
    finally:
        for entry in list(WORKERS):
            if entry["name"] == "interrupt":
                stop_worker(entry)
                WORKERS.remove(entry)


def scenario_broker() -> None:
    org = ensure_org(f"pg-live-broker-{uuid.uuid4().hex[:8]}")
    worker = start_worker("broker", queue="pgq-broker")
    try:
        seed(org, 10, "broker")
        subprocess.run(WSL + ["systemctl", "stop", "redis-server"], check=False, timeout=60)
        time.sleep(1.0)
        dispatch_error = None
        try:
            consume_event_outbox_task.apply_async(args=[100], queue="pgq-broker").get(timeout=8)
        except Exception as exc:  # noqa: BLE001
            dispatch_error = f"{type(exc).__name__}: {exc}"[:200]
        subprocess.run(WSL + ["systemctl", "start", "redis-server"], check=False, timeout=60)
        recovered = wait_until(
            lambda: subprocess.run(
                WSL + ["redis-cli", "ping"], capture_output=True, text=True, timeout=30
            ).stdout.strip() == "PONG",
            30,
            0.5,
        )
        time.sleep(2.0)
        result = send(100, queue="pgq-broker", timeout=240)
        after = counts(org)
        record(
            "broker_disconnect_reconnect",
            recovered
            and after["statuses"].get("PUBLISHED") == 10
            and after["processed"] == 10,
            {
                "dispatch_while_down_error": dispatch_error,
                "redis_recovered": bool(recovered),
                "task_after_reconnect": result,
                "counts": after,
            },
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_db_interrupt() -> None:
    org = ensure_org(f"pg-live-dbint-{uuid.uuid4().hex[:8]}")
    worker = start_worker("dbint", queue="pgq-dbint")
    try:
        seed(org, 20, "dbint")
        execute(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname=current_database() and pid<>pg_backend_pid()"
        )
        time.sleep(1.0)
        error = None
        try:
            send(100, queue="pgq-dbint", timeout=30)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"[:200]
        # The worker must recover on the next dispatch through pool_pre_ping.
        result = send(100, queue="pgq-dbint", timeout=180)
        after = counts(org)
        record(
            "db_interruption_recovery",
            after["statuses"].get("PUBLISHED") == 20
            and after["processed"] == 20
            and after["projection_events"] == 20,
            {"first_error": error, "recovery_task": result, "counts": after},
        )
    finally:
        stop_worker(worker)
        WORKERS.remove(worker)


def scenario_graceful() -> None:
    org = ensure_org(f"pg-live-grace-{uuid.uuid4().hex[:8]}")
    worker = start_worker("grace", queue="pgq-grace")
    try:
        seed(org, 40, "grace")
        send_async(100, queue="pgq-grace")
        time.sleep(0.6)
        try:
            worker["proc"].send_signal(signal.CTRL_BREAK_EVENT)
        except Exception:  # noqa: BLE001
            worker["proc"].terminate()
        try:
            exit_code = worker["proc"].wait(timeout=30)
        except subprocess.TimeoutExpired:
            worker["proc"].kill()
            exit_code = worker["proc"].wait(timeout=10)
        try:
            worker["log"].close()
        except Exception:  # noqa: BLE001
            pass
        WORKERS.remove(worker)
        mid = counts(org)
        replacement = start_worker("grace2", queue="pgq-grace2")
        try:
            execute(
                "update event_outbox set status='PENDING', claimed_at=null, "
                "available_at=now()-interval '2 seconds' where org_id=$1 and status='PROCESSING'",
                uuid.UUID(org),
            )
            for _ in range(3):
                send(100, queue="pgq-grace2")
            after = counts(org)
            record(
                "graceful_shutdown",
                after["statuses"].get("PUBLISHED") == 40
                and after["processed"] == 40
                and after["projection_events"] == 40,
                {"exit_code": exit_code, "mid": mid, "after": after},
            )
        finally:
            stop_worker(replacement)
            WORKERS.remove(replacement)
    finally:
        for entry in list(WORKERS):
            if entry["name"] == "grace":
                stop_worker(entry)
                WORKERS.remove(entry)


SCENARIOS = {
    "smoke": scenario_smoke,
    "multi": scenario_multi,
    "rollback": scenario_rollback,
    "redelivery": scenario_redelivery,
    "stale_lease": scenario_stale_lease,
    "dead_letter": scenario_dead_letter,
    "retry": scenario_retry,
    "tenant": scenario_tenant,
    "interrupt": scenario_interrupt,
    "broker": scenario_broker,
    "db_interrupt": scenario_db_interrupt,
    "graceful": scenario_graceful,
}


def cleanup_previous() -> int:
    """Remove event rows left by earlier verification tenants (isolated DB only)."""

    async def _do() -> int:
        conn = await asyncpg.connect(RAW_DSN, ssl=False, timeout=20)
        try:
            removed = 0
            for table in (
                "event_outbox",
                "event_processed",
                "event_dead_letter",
                "event_projection",
            ):
                status = await conn.execute(
                    f"delete from {table} where org_id in "
                    "(select id from organizations where slug like 'pg-%')"
                )
                if status:
                    removed += int(status.split()[-1])
            return removed
        finally:
            await conn.close()

    return _run(_do())


def main(argv: list[str]) -> int:
    selected = argv[1:] or list(SCENARIOS)
    started = time.time()
    try:
        removed = cleanup_previous()
        print(f"cleanup: removed {removed} prior test event rows", flush=True)
        for name in selected:
            print(f"--- {name}", flush=True)
            try:
                SCENARIOS[name]()
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                record(name, False, {"exception": f"{type(exc).__name__}: {exc}"})
            finally:
                stop_all_workers()
    finally:
        stop_all_workers()
    payload = {
        "environment": {
            "database": "PostgreSQL 16 (WSL2, isolated aegis_verify_20261215)",
            "broker": os.environ["CELERY_BROKER_URL"],
            "workers": "celery --pool=solo",
            "host_os": "Windows",
        },
        "scenarios": RESULTS,
        "passed": sum(1 for r in RESULTS if r["passed"]),
        "failed": sum(1 for r in RESULTS if not r["passed"]),
        "elapsed_seconds": round(time.time() - started, 2),
        "captured_at": utc().isoformat(),
    }
    out = PG_DIR / "pg_live_results.json"
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"passed": payload["passed"], "failed": payload["failed"], "out": str(out)}))
    return 0 if payload["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
