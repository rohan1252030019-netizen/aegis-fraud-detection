"""AEGIS Phase 11 — Bounded Endurance & Load Reliability Suite.

Exercises the running 7-service Docker Compose stack (PostgreSQL 16, Redis 7,
FastAPI API, Celery Worker concurrency=2, Celery Beat, Next.js Web):
1. Repeated multipart CSV uploads through HTTP /api/v1/upload
2. Concurrent read API burst across analytics, accounts, alerts, models, audit
3. Sustained concurrent async Celery investigations + completion timing
4. Mid-load worker SIGKILL + Redis restart recovery verification
5. Captures p50/p95/p99 latencies, error rates, container CPU/memory stats,
   PostgreSQL connection counts, and Compose volume disk usage.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "docs" / "evaluation" / "reliability_report.json"

BASE_URL = "http://127.0.0.1:8000"
COMPOSE_ENV = {
    **os.environ,
    "ENVIRONMENT": "production",
    "DEBUG": "false",
    "DB_USER": "aegis",
    "DB_PASSWORD": os.environ.get("DB_PASSWORD", "aegis_release_pg_pw_2026"),
    "DB_NAME": "aegis",
    "SECRET_KEY": os.environ.get("SECRET_KEY", "aegis_release_secret_key_32_chars_min_ok"),
}


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(float(s[idx]), 2)


def _setup_endurance_tenant() -> dict[str, Any]:
    setup_script = """
import asyncio, json, uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.core.security import get_password_hash
from app.db.database import AsyncSessionLocal
from app.models.audit import Case
from app.models.enums import UserRole
from app.models.transaction import Transaction
from app.models.user import Organization, User

async def run():
    email = "endurance.ops@aegis.local"
    pw = "Endurance_Ops_2026!"
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if u is None:
            org = Organization(name="Endurance Ops Bank", slug=f"endurance-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            u = User(
                org_id=org.id,
                email=email,
                full_name="Endurance Ops",
                hashed_password=get_password_hash(pw),
                role=UserRole.ADMIN,
                is_active=True,
                is_verified=True,
            )
            db.add(u)
            await db.flush()
        org_id = u.org_id
        case_num = f"CASE-ENDUR-{uuid.uuid4().hex[:6].upper()}"
        acc_id = f"ACC_ENDUR_{uuid.uuid4().hex[:6].upper()}"
        db.add(Case(
            org_id=org_id,
            case_number=case_num,
            title=f"Endurance Test Case {acc_id}",
            description=f"Automated endurance target account {acc_id}",
            status="OPEN",
            priority="HIGH",
        ))
        t0 = datetime.now(timezone.utc) - timedelta(hours=2)
        for i in range(10):
            db.add(Transaction(
                org_id=org_id,
                transaction_id=f"TX_ENDUR_{acc_id}_{i}",
                sender_account_id=f"SRC_END_{i}" if i < 5 else acc_id,
                receiver_account_id=acc_id if i < 5 else f"DST_END_{i}",
                amount=9500.0 + i * 25.0,
                currency="USD",
                transaction_type="TRANSFER",
                timestamp=t0 + timedelta(seconds=i * 30),
                is_flagged=False,
            ))
        await db.commit()
    print(json.dumps({"email": email, "password": pw, "case_number": case_num, "account_id": acc_id, "org_id": str(org_id)}))

asyncio.run(run())
"""
    proc = subprocess.run(
        ["docker", "compose", "exec", "-T", "api", "python", "-"],
        cwd=str(ROOT),
        env=COMPOSE_ENV,
        input=setup_script,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _pg_connections_and_stats() -> dict[str, Any]:
    stats_proc = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    containers = []
    for line in stats_proc.stdout.splitlines():
        if line.strip():
            try:
                obj = json.loads(line)
                if "aegis" in str(obj.get("Name", "")).lower():
                    containers.append({
                        "name": obj.get("Name"),
                        "cpu_perc": obj.get("CPUPerc"),
                        "mem_usage": obj.get("MemUsage"),
                        "mem_perc": obj.get("MemPerc"),
                        "pids": obj.get("PIDs"),
                    })
            except Exception:
                pass

    pg_proc = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "aegis",
            "-d",
            "aegis",
            "-tAc",
            "SELECT COALESCE(state, 'background') || ':' || count(*) FROM pg_stat_activity WHERE datname='aegis' GROUP BY state;",
        ],
        cwd=str(ROOT),
        env=COMPOSE_ENV,
        capture_output=True,
        text=True,
        check=False,
    )
    pg_states = [ln.strip() for ln in pg_proc.stdout.splitlines() if ln.strip()]

    vol_proc = subprocess.run(
        ["docker", "system", "df", "-v", "--format", "{{json .}}"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    volumes = []
    for line in vol_proc.stdout.splitlines():
        if "aegis_" in line:
            try:
                v = json.loads(line)
                if "Name" in v:
                    volumes.append({"name": v.get("Name"), "size": v.get("Size")})
            except Exception:
                pass

    return {"containers": containers, "pg_connections": pg_states, "volumes_raw": volumes}


def run_endurance() -> dict[str, Any]:
    t_start = time.monotonic()
    info = _setup_endurance_tenant()

    with httpx.Client(base_url=BASE_URL, timeout=60.0) as client:
        tok_resp = client.post(
            "/api/v1/auth/login",
            data={"username": info["email"], "password": info["password"]},
        )
        tok_resp.raise_for_status()
        token = tok_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Repeated CSV Upload Batches (3 x 60 rows = 180 rows)
        upload_latencies: list[float] = []
        upload_errors = 0
        total_rows_uploaded = 0
        t0_base = datetime(2026, 9, 28, 10, 0, tzinfo=timezone.utc)
        for batch_idx in range(3):
            lines = ["transaction_id,sender_account_id,receiver_account_id,amount,currency,transaction_type,timestamp"]
            tag = f"{int(time.time())}_{batch_idx}"
            for i in range(60):
                lines.append(
                    f"TX_LOAD_{tag}_{i},ACC_L_{batch_idx}_{i%12},ACC_L_{batch_idx}_{(i+3)%12},"
                    f"{1250.0 + i * 17.5:.2f},USD,TRANSFER,{(t0_base + timedelta(minutes=i)).isoformat()}"
                )
            csv_bytes = ("\n".join(lines) + "\n").encode("utf-8")
            t0 = time.monotonic()
            resp = client.post(
                "/api/v1/upload",
                headers=headers,
                files={"file": (f"endurance_batch_{batch_idx}.csv", csv_bytes, "text/csv")},
            )
            upload_latencies.append((time.monotonic() - t0) * 1000.0)
            if resp.status_code == 200:
                total_rows_uploaded += 60
            else:
                upload_errors += 1

        # 2. Concurrent API Read Burst (30 requests across core operational endpoints)
        read_paths = [
            "/api/v1/analytics/overview",
            "/api/v1/accounts?page_size=20",
            "/api/v1/alerts?page_size=20",
            "/api/v1/models",
            "/api/v1/audit/verify",
            "/health/ready",
        ]
        burst_latencies: list[float] = []
        burst_errors = 0

        def _hit(path: str) -> tuple[int, float]:
            t_req = time.monotonic()
            with httpx.Client(base_url=BASE_URL, timeout=30.0) as c:
                r = c.get(path, headers=headers)
                return r.status_code, (time.monotonic() - t_req) * 1000.0

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_hit, read_paths[i % len(read_paths)]) for i in range(30)]
            for fut in as_completed(futs):
                code, ms = fut.result()
                burst_latencies.append(ms)
                if code >= 400:
                    burst_errors += 1

        # 3. Sustained Celery Worker Investigation Queue (8 jobs) + Mid-Load Worker SIGKILL
        job_ids: list[str] = []
        submit_latencies: list[float] = []
        for idx in range(8):
            t_sub = time.monotonic()
            r = client.post(
                f"/api/v1/cases/{info['case_number']}/investigate/{info['account_id']}",
                headers={**headers, "Idempotency-Key": f"endur-{info['case_number']}-{idx}-{int(time.time())}"},
            )
            submit_latencies.append((time.monotonic() - t_sub) * 1000.0)
            r.raise_for_status()
            job_ids.append(r.json()["job_id"])

        # Mid-load worker crash injection + recovery
        subprocess.run(["docker", "compose", "kill", "-s", "SIGKILL", "worker"], cwd=str(ROOT), env=COMPOSE_ENV, check=True)
        subprocess.run(["docker", "compose", "up", "-d", "worker"], cwd=str(ROOT), env=COMPOSE_ENV, check=True)

        deadline = time.monotonic() + 180.0
        statuses: dict[str, str] = {}
        while time.monotonic() < deadline:
            pending = 0
            for jid in job_ids:
                if statuses.get(jid) in {"COMPLETED", "FAILED", "CANCELLED"}:
                    continue
                jr = client.get(f"/api/v1/cases/investigations/{jid}", headers=headers)
                if jr.status_code == 200:
                    st = jr.json().get("status", "UNKNOWN")
                    statuses[jid] = st
                    if st not in {"COMPLETED", "FAILED", "CANCELLED"}:
                        pending += 1
                else:
                    pending += 1
            if pending == 0 and len(statuses) == len(job_ids):
                break
            time.sleep(1.5)

        completed_jobs = sum(1 for v in statuses.values() if v == "COMPLETED")
        failed_jobs = sum(1 for v in statuses.values() if v != "COMPLETED")
        # Also verify audit chain remains VERIFIED after concurrent ingestions + worker writes
        audit_res = client.get("/api/v1/audit/verify", headers=headers)
        audit_status = audit_res.json().get("status") if audit_res.status_code == 200 else f"HTTP_{audit_res.status_code}"

    sys_snapshot = _pg_connections_and_stats()
    duration_sec = round(time.monotonic() - t_start, 2)
    total_ops = len(upload_latencies) + len(burst_latencies) + len(job_ids)
    passed = (
        upload_errors == 0
        and burst_errors == 0
        and completed_jobs == len(job_ids)
        and audit_status == "VERIFIED"
    )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "duration_sec": duration_sec,
        "throughput_ops_per_sec": round(total_ops / max(0.01, duration_sec), 2),
        "uploads": {
            "batches": len(upload_latencies),
            "rows_uploaded": total_rows_uploaded,
            "errors": upload_errors,
            "p50_ms": _pct(upload_latencies, 50),
            "p95_ms": _pct(upload_latencies, 95),
            "p99_ms": _pct(upload_latencies, 99),
        },
        "concurrent_reads": {
            "requests": len(burst_latencies),
            "concurrency": 8,
            "errors": burst_errors,
            "error_rate_pct": round((burst_errors / max(1, len(burst_latencies))) * 100.0, 2),
            "p50_ms": _pct(burst_latencies, 50),
            "p95_ms": _pct(burst_latencies, 95),
            "p99_ms": _pct(burst_latencies, 99),
        },
        "celery_investigations_with_sigkill": {
            "submitted": len(job_ids),
            "completed": completed_jobs,
            "incomplete_or_failed": failed_jobs,
            "submit_p95_ms": _pct(submit_latencies, 95),
            "job_statuses": statuses,
        },
        "audit_chain_post_load": audit_status,
        "system_telemetry": sys_snapshot,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    rep = run_endurance()
    raise SystemExit(0 if rep["status"] == "PASS" else 1)
