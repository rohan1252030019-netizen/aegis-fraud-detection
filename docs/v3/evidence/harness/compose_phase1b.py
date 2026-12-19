"""Phase 1b Docker Compose closure harness.

Runs against an isolated Compose project (default: ``aegis_p1b_verify``) using
the repository's ``docker-compose.yml`` plus a caller-supplied override/env file
that remaps host ports and enables the event-plane flags. It verifies:

* the nine-service topology (including the ``observability`` Prometheus profile);
* PostgreSQL migration completion, schema version and required event tables;
* real API/ML/Web/Prometheus/Redis/Postgres health endpoints;
* a transactional outbox round trip produced inside the API container and
  consumed by the real Celery beat + worker via Redis;
* persistence across a graceful restart and across ``down`` (without volumes)
  followed by ``up`` for PostgreSQL rows, event projection and Redis data.

No secrets or access tokens are written to the JSON report. The caller is
responsible for ``docker compose down -v`` on the isolated project afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PROJECT = "aegis_p1b_verify"
PUBLIC_SERVICES = {"postgres", "redis", "api", "worker", "beat", "web", "ml-service", "prometheus"}
HEALTHED_SERVICES = {"postgres", "redis", "api", "worker", "beat", "web"}


class Compose:
    def __init__(self, args: argparse.Namespace) -> None:
        self.base = [
            "docker",
            "compose",
            "-p",
            args.project,
            "--env-file",
            str(Path(args.env_file).resolve()),
            "-f",
            str((ROOT / "docker-compose.yml").resolve()),
            "-f",
            str(Path(args.override_file).resolve()),
            "--profile",
            "observability",
        ]

    def run(
        self,
        args: list[str],
        *,
        input_text: str | None = None,
        timeout: int = 240,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [*self.base, *args],
            cwd=str(ROOT),
            env={**os.environ},
            input=input_text,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
        )
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"docker compose {' '.join(args)} failed ({proc.returncode})\n"
                f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
            )
        return proc

    def ps(self) -> list[dict]:
        proc = self.run(["ps", "-a", "--format", "json"], timeout=60)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def exec_json(self, service: str, script: str, timeout: int = 180) -> dict:
        proc = self.run(["exec", "-T", service, "python", "-"], input_text=script, timeout=timeout)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        if not lines:
            raise RuntimeError(f"{service} python probe returned no output; stderr={proc.stderr[-1000:]}")
        return json.loads(lines[-1])


def _http(url: str, *, timeout: int = 10, data: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, headers=headers or {})  # nosec B310 - localhost verification only
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        return resp.status, resp.read()


def wait_for_healthy(compose: Compose, timeout_sec: int = 240) -> dict:
    deadline = time.monotonic() + timeout_sec
    last: dict = {}
    while time.monotonic() < deadline:
        rows = compose.ps()
        by_service = {row["Service"]: row for row in rows}
        last = {
            svc: {
                "state": row.get("State"),
                "health": row.get("Health"),
                "exit_code": row.get("ExitCode"),
            }
            for svc, row in sorted(by_service.items())
        }
        migrate = by_service.get("migrate")
        migrate_ok = bool(
            migrate
            and migrate.get("State") == "exited"
            and int(migrate.get("ExitCode") if migrate.get("ExitCode") is not None else 1) == 0
        )
        services_ok = all(
            svc in by_service
            and by_service[svc].get("State") == "running"
            and (
                svc not in HEALTHED_SERVICES
                or by_service[svc].get("Health") == "healthy"
            )
            for svc in PUBLIC_SERVICES
        )
        if migrate_ok and services_ok:
            return last
        time.sleep(3)
    raise TimeoutError(f"Compose stack did not become healthy: {json.dumps(last, indent=2)}")


def check_http(api_port: int, web_port: int, ml_port: int, prom_port: int) -> dict:
    api_status, api_body = _http(f"http://127.0.0.1:{api_port}/health/ready")
    api_ready = json.loads(api_body.decode("utf-8"))
    web_status, _ = _http(f"http://127.0.0.1:{web_port}/login")
    ml_status, ml_body = _http(f"http://127.0.0.1:{ml_port}/health")
    ml_health = json.loads(ml_body.decode("utf-8"))
    prom_status, prom_body = _http(f"http://127.0.0.1:{prom_port}/-/ready")
    metrics_status, metrics_body = _http(f"http://127.0.0.1:{api_port}/metrics")
    assert api_status == 200 and api_ready.get("status") == "READY", api_ready
    assert web_status == 200
    assert ml_status == 200 and ml_health.get("status") in {"ok", "no_model_loaded"}, ml_health
    assert prom_status == 200 and b"Prometheus Server is Ready" in prom_body
    assert metrics_status == 200 and b"aegis_" in metrics_body

    targets_up = False
    targets: dict = {}
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        status, body = _http(f"http://127.0.0.1:{prom_port}/api/v1/targets")
        targets = json.loads(body.decode("utf-8"))
        active = targets.get("data", {}).get("activeTargets", [])
        app_targets = [t for t in active if t.get("labels", {}).get("job") == "aegis-api"]
        if status == 200 and any(t.get("health") == "up" for t in app_targets):
            targets_up = True
            break
        time.sleep(2)
    assert targets_up, targets

    return {
        "api_ready": {"http": api_status, "status": api_ready.get("status"), "database": api_ready.get("database", {}).get("status"), "broker": api_ready.get("broker", {}).get("status")},
        "api_metrics": {"http": metrics_status, "contains_aegis_metric": True},
        "web_login": {"http": web_status},
        "ml_health": {"http": ml_status, "status": ml_health.get("status")},
        "prometheus_ready": {"http": prom_status},
        "prometheus_target_aegis_api_up": targets_up,
    }


def seed_script(email: str, password: str, tag: str) -> str:
    return f"""
import asyncio, json, uuid
import pandas as pd
from sqlalchemy import select
from app.db.database import AsyncSessionLocal, engine
from app.models.user import Organization, User
from app.models.enums import UserRole
from app.core.security import get_password_hash
from app.core.config import settings
from app.services.ingestion import persist_transactions
from app.events.producers import new_ingestion_context, emit_ingestion_completed
from app.models.event import EventOutbox

async def run():
    assert settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_INGESTION_ENABLED
    async with AsyncSessionLocal() as db:
        org = Organization(name="P1B Verify {tag}", slug="p1b-{tag}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email={email!r},
            hashed_password=get_password_hash({password!r}),
            full_name="P1B Verify Admin",
            role=UserRole.ADMIN,
            is_verified=True,
        )
        db.add(user)
        await db.flush()
        job_id = str(uuid.uuid4())
        frame = pd.DataFrame([
            {{
                "transaction_id": "P1B-TX-1",
                "sender_account_id": "P1B-ACC-A",
                "receiver_account_id": "P1B-ACC-B",
                "amount": 1250.0,
                "currency": "INR",
                "timestamp": "2026-12-16T10:00:00Z",
                "transaction_type": "TRANSFER",
            }},
            {{
                "transaction_id": "P1B-TX-2",
                "sender_account_id": "P1B-ACC-B",
                "receiver_account_id": "P1B-ACC-C",
                "amount": 2500.0,
                "currency": "INR",
                "timestamp": "2026-12-16T10:01:00Z",
                "transaction_type": "TRANSFER",
            }},
            {{
                "transaction_id": "P1B-TX-3",
                "sender_account_id": "P1B-ACC-C",
                "receiver_account_id": "P1B-ACC-A",
                "amount": 3750.0,
                "currency": "INR",
                "timestamp": "2026-12-16T10:02:00Z",
                "transaction_type": "TRANSFER",
            }},
        ])
        ctx = new_ingestion_context(
            org_id=org.id,
            job_id=job_id,
            actor_id=str(user.id),
            filename="p1b_verify.csv",
            source="dataframe",
        )
        assert ctx is not None
        meta = await persist_transactions(db, org.id, frame, batch_size=100, event_context=ctx)
        emitted = await emit_ingestion_completed(db, ctx, totals=meta, accounts_created=0)
        assert emitted
        await db.commit()
        rows = (await db.execute(select(EventOutbox).where(EventOutbox.org_id == org.id))).scalars().all()
        print(json.dumps({{
            "org_id": str(org.id),
            "user_id": str(user.id),
            "job_id": job_id,
            "outbox_rows": len(rows),
            "event_types": sorted(r.event_type for r in rows),
            "statuses_after_commit": sorted(r.status for r in rows),
        }}))
    await engine.dispose()

asyncio.run(run())
"""


def state_script(org_id: str) -> str:
    return f"""
import asyncio, json
from collections import Counter
from sqlalchemy import func, select
from app.db.database import AsyncSessionLocal, engine
from app.models.transaction import Transaction
from app.models.event import EventDeadLetter, EventOutbox, EventProcessed, EventProjection
from app.models.user import User

async def run():
    async with AsyncSessionLocal() as db:
        outbox_rows = (await db.execute(select(EventOutbox).where(EventOutbox.org_id == {org_id!r}))).scalars().all()
        processed = int((await db.execute(select(func.count()).select_from(EventProcessed).where(EventProcessed.org_id == {org_id!r}))).scalar_one())
        projections = (await db.execute(select(EventProjection).where(EventProjection.org_id == {org_id!r}))).scalars().all()
        tx_count = int((await db.execute(select(func.count()).select_from(Transaction).where(Transaction.org_id == {org_id!r}))).scalar_one())
        users = int((await db.execute(select(func.count()).select_from(User).where(User.org_id == {org_id!r}))).scalar_one())
        dead = int((await db.execute(select(func.count()).select_from(EventDeadLetter).where(EventDeadLetter.org_id == {org_id!r}))).scalar_one())
        print(json.dumps({{
            "outbox_counts": dict(Counter(r.status for r in outbox_rows)),
            "outbox_total": len(outbox_rows),
            "processed": processed,
            "projection_rows": len(projections),
            "projection_counts": {{p.event_type: int(p.event_count) for p in projections}},
            "transactions": tx_count,
            "users": users,
            "dead_letters": dead,
        }}))
    await engine.dispose()

asyncio.run(run())
"""


def wait_for_outbox(compose: Compose, org_id: str, timeout_sec: int = 90) -> dict:
    deadline = time.monotonic() + timeout_sec
    last: dict = {}
    while time.monotonic() < deadline:
        last = compose.exec_json("api", state_script(org_id), timeout=60)
        if (
            last.get("outbox_counts", {}).get("PUBLISHED", 0) == last.get("outbox_total", -1)
            and last.get("outbox_total", 0) >= 2
            and last.get("processed", 0) == last.get("outbox_total", -1)
            and last.get("projection_rows", 0) >= 2
            and last.get("dead_letters", 0) == 0
        ):
            return last
        time.sleep(2)
    raise TimeoutError(f"Outbox was not drained by the Compose consumer: {last}")


def login_and_health(api_port: int, email: str, password: str) -> dict:
    body = urllib.parse.urlencode({"username": email, "password": password}).encode("utf-8")
    status, raw = _http(
        f"http://127.0.0.1:{api_port}/api/v1/auth/login",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert status == 200, status
    token = json.loads(raw.decode("utf-8")).get("access_token")
    assert token

    # Logging in itself appends an audit event to the outbox (flag-gated), so
    # poll briefly for the Celery consumer to drain it before asserting zero
    # pending rows.
    deadline = time.monotonic() + 45
    summary: dict = {}
    while time.monotonic() < deadline:
        status, raw = _http(
            f"http://127.0.0.1:{api_port}/api/v1/system/pipeline-health",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200, status
        payload = json.loads(raw.decode("utf-8"))
        eb = payload["services"]["event_outbox"]
        summary = {
            "http": status,
            "status": eb.get("status"),
            "counts": eb.get("counts"),
            "pending": eb.get("pending"),
            "processing": eb.get("processing"),
            "published": eb.get("published"),
            "dead_letter": eb.get("dead_letter"),
            "consumer_enabled": eb.get("consumer_enabled"),
            "delivery_semantics": eb.get("delivery_semantics"),
        }
        if (
            summary["status"] == "OPERATIONAL"
            and summary["pending"] == 0
            and summary["processing"] == 0
            and summary["dead_letter"] == 0
            and summary["published"] >= 2
            and summary["consumer_enabled"] is True
        ):
            return summary
        time.sleep(2)
    raise AssertionError(f"pipeline-health did not settle after login: {summary}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--override-file", required=True)
    parser.add_argument("--api-port", type=int, default=58000)
    parser.add_argument("--web-port", type=int, default=53000)
    parser.add_argument("--ml-port", type=int, default=58080)
    parser.add_argument("--prom-port", type=int, default=59090)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    compose = Compose(args)
    report: dict = {
        "project": args.project,
        "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "compose_services": [s for s in compose.run(["config", "--services"], timeout=60).stdout.splitlines() if s.strip()],
    }
    assert len(report["compose_services"]) == 9, report["compose_services"]
    assert set(report["compose_services"]) == PUBLIC_SERVICES | {"migrate"}, report["compose_services"]

    report["initial_health"] = wait_for_healthy(compose, timeout_sec=240)
    report["http"] = check_http(args.api_port, args.web_port, args.ml_port, args.prom_port)

    pg_row = compose.run([
        "exec", "-T", "postgres", "psql", "-U", "aegis", "-d", "aegis", "-Atc",
        "select version_num from alembic_version; "
        "select count(*) from information_schema.tables where table_schema='public'; "
        "select table_name from information_schema.tables where table_schema='public' "
        "and table_name in ('event_outbox','event_processed','event_projection','event_dead_letter') "
        "order by table_name;",
    ], timeout=60)
    pg_lines = [line.strip() for line in pg_row.stdout.splitlines() if line.strip()]
    report["postgres"] = {
        "alembic_version": pg_lines[0] if pg_lines else None,
        "public_table_count": int(pg_lines[1]) if len(pg_lines) > 1 else None,
        "event_tables": pg_lines[2:] if len(pg_lines) > 2 else [],
    }
    assert report["postgres"]["alembic_version"] == "0009_event_outbox", report["postgres"]
    assert report["postgres"]["public_table_count"] == 22, report["postgres"]
    assert set(report["postgres"]["event_tables"]) == {
        "event_outbox", "event_processed", "event_projection", "event_dead_letter"
    }, report["postgres"]
    redis_ping = compose.run(["exec", "-T", "redis", "redis-cli", "ping"], timeout=30).stdout.strip()
    assert redis_ping == "PONG", redis_ping
    report["redis_ping"] = redis_ping

    tag = uuid.uuid4().hex[:10]
    email = f"p1b-{tag}@example.test"
    password = f"P1b_{uuid.uuid4().hex}{uuid.uuid4().hex}"
    seed = compose.exec_json("api", seed_script(email, password, tag), timeout=120)
    org_id = seed["org_id"]
    report["seed"] = seed
    assert seed["outbox_rows"] >= 2, seed
    assert seed["statuses_after_commit"] == ["PENDING"] * seed["outbox_rows"], seed

    started = time.monotonic()
    report["outbox_round_trip"] = wait_for_outbox(compose, org_id, timeout_sec=90)
    report["outbox_round_trip"]["drain_wait_seconds"] = round(time.monotonic() - started, 3)
    report["pipeline_health_http"] = login_and_health(args.api_port, email, password)

    beat_log = compose.run(["logs", "--no-color", "beat"], timeout=60).stdout
    worker_log = compose.run(["logs", "--no-color", "worker"], timeout=60).stdout
    report["celery_evidence"] = {
        "beat_log_mentions_outbox_schedule": "aegis-consume-event-outbox" in beat_log,
        "beat_log_mentions_send": "Sending due task aegis-consume-event-outbox" in beat_log,
        "worker_log_mentions_consume_task": "aegis.consume_event_outbox" in worker_log,
        "worker_log_mentions_succeeded": "aegis.consume_event_outbox" in worker_log and "succeeded" in worker_log,
    }
    assert report["celery_evidence"]["worker_log_mentions_consume_task"], report["celery_evidence"]

    volumes_proc = subprocess.run(
        ["docker", "volume", "ls", "--filter", f"label=com.docker.compose.project={args.project}", "--format", "{{.Name}}"],
        capture_output=True, text=True, timeout=30, check=True,
    )
    volumes = sorted(v.strip() for v in volumes_proc.stdout.splitlines() if v.strip())
    report["volumes"] = volumes
    assert len(volumes) >= 4, volumes

    compose.run(["exec", "-T", "redis", "redis-cli", "set", "aegis:p1b:persist", "keep"], timeout=30)
    compose.run(["restart", "postgres", "redis", "api", "worker", "beat", "web"], timeout=180)
    report["restart_health"] = wait_for_healthy(compose, timeout_sec=180)
    report["after_restart"] = {
        "db_state": compose.exec_json("api", state_script(org_id), timeout=60),
        "redis_key": compose.run(["exec", "-T", "redis", "redis-cli", "get", "aegis:p1b:persist"], timeout=30).stdout.strip(),
        "pipeline_health_http": login_and_health(args.api_port, email, password),
    }
    assert report["after_restart"]["redis_key"] == "keep", report["after_restart"]
    assert report["after_restart"]["db_state"]["transactions"] == 3, report["after_restart"]

    # Remove containers/network while keeping named volumes, then start again.
    compose.run(["down"], timeout=180)
    compose.run(["up", "-d"], timeout=240)
    report["after_down_up_health"] = wait_for_healthy(compose, timeout_sec=240)
    report["after_down_up"] = {
        "db_state": compose.exec_json("api", state_script(org_id), timeout=60),
        "redis_key": compose.run(["exec", "-T", "redis", "redis-cli", "get", "aegis:p1b:persist"], timeout=30).stdout.strip(),
        "pipeline_health_http": login_and_health(args.api_port, email, password),
        "http": check_http(args.api_port, args.web_port, args.ml_port, args.prom_port),
    }
    assert report["after_down_up"]["redis_key"] == "keep", report["after_down_up"]
    assert report["after_down_up"]["db_state"]["transactions"] == 3, report["after_down_up"]
    assert report["after_down_up"]["db_state"]["outbox_counts"].get("PUBLISHED", 0) == report["after_down_up"]["db_state"]["outbox_total"], report["after_down_up"]
    report["volumes_after_recreate"] = sorted(
        v.strip()
        for v in subprocess.run(
            ["docker", "volume", "ls", "--filter", f"label=com.docker.compose.project={args.project}", "--format", "{{.Name}}"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout.splitlines()
        if v.strip()
    )
    assert report["volumes_after_recreate"] == volumes, (report["volumes"], report["volumes_after_recreate"])
    report["finished_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report["status"] = "PASS"
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "output": str(out), "outbox_round_trip": report["outbox_round_trip"], "postgres": report["postgres"]}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - CLI harness should print the failure clearly
        print(f"COMPOSE PHASE 1B VERIFY FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
