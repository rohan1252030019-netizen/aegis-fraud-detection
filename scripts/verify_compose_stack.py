"""End-to-end Docker Compose runtime, healthcheck, parity, and failure-recovery verifier.

Assumes the Compose stack is up (`docker compose up -d`) without touching any
unrelated containers or Docker volumes. Runs against live Postgres 16, Redis 7,
FastAPI API, Celery Worker, Celery Beat, and Next.js Web containers.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

COMPOSE_ENV = {
    **os.environ,
    "ENVIRONMENT": "production",
    "DEBUG": "false",
    "DB_USER": "aegis",
    "DB_PASSWORD": os.environ.get("DB_PASSWORD", "aegis_release_pg_pw_2026"),
    "DB_NAME": "aegis",
    "SECRET_KEY": os.environ.get("SECRET_KEY", "aegis_release_secret_key_32_chars_min_ok"),
}


def _run(cmd: list[str], *, input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=COMPOSE_ENV,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=180,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc


def _compose_ps() -> list[dict]:
    out = _run(["docker", "compose", "ps", "-a", "--format", "json"]).stdout.strip()
    rows = []
    for line in out.splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def wait_for_healthy(timeout_sec: int = 120) -> dict:
    deadline = time.monotonic() + timeout_sec
    expected_healthy = {"postgres", "redis", "api", "worker", "beat", "web"}
    while time.monotonic() < deadline:
        ps = {r["Service"]: r for r in _compose_ps()}
        migrate = ps.get("migrate")
        mig_ok = migrate and migrate.get("State") == "exited" and migrate.get("ExitCode", 1) == 0
        services_ok = all(
            svc in ps and ps[svc].get("State") == "running" and ps[svc].get("Health") == "healthy"
            for svc in expected_healthy
        )
        if mig_ok and services_ok:
            return {
                svc: {"state": ps[svc].get("State"), "health": ps[svc].get("Health"), "exit_code": ps[svc].get("ExitCode")}
                for svc in ["migrate", *sorted(expected_healthy)]
            }
        time.sleep(3)
    snapshot = {r["Service"]: {"State": r.get("State"), "Health": r.get("Health"), "ExitCode": r.get("ExitCode")} for r in _compose_ps()}
    raise TimeoutError(f"Compose services did not all become healthy within {timeout_sec}s: {json.dumps(snapshot, indent=2)}")


def check_http_endpoints() -> dict:
    with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=5) as resp:  # nosec B310
        api_ready = json.loads(resp.read().decode("utf-8"))
        api_status = resp.status
    with urllib.request.urlopen("http://127.0.0.1:3000/login", timeout=5) as resp:  # nosec B310
        web_status = resp.status
    assert api_status == 200 and web_status == 200
    return {"api_ready_status": api_status, "api_ready_body": api_ready, "web_login_status": web_status}


def check_cross_env_prediction_parity() -> dict:
    import pandas as pd
    from ml.behavioral.detector import BehavioralAnomalyDetector
    from ml.supervised.champion import ChampionDetector
    from ml.temporal.transformer import TemporalTransformerEngine

    # Synthetic deterministic mini-cohort for exact cross-environment prediction parity
    base = datetime(2026, 9, 25, 10, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(6):
        rows.append({
            "transaction_id": f"TX_PARITY_{i}",
            "sender_account_id": "ACC_PARITY_1" if i < 4 else f"PEER_{i}",
            "receiver_account_id": f"PEER_{i}" if i < 4 else "ACC_PARITY_1",
            "amount": float(2500 + i * 750),
            "timestamp": (base + timedelta(minutes=i * 12)).isoformat(),
        })
    df = pd.DataFrame(rows)

    with warnings.catch_warnings(record=True) as host_warns:
        warnings.simplefilter("always")
        champ = ChampionDetector()
        champ_res = champ.predict_account("ACC_PARITY_1", df)
        beh = BehavioralAnomalyDetector()
        beh_res = beh.assess_account("ACC_PARITY_1", df)
        tt = TemporalTransformerEngine()
        tt_res = tt.predict_account("ACC_PARITY_1", df)
        host_warn_msgs = [f"{w.category.__name__}: {w.message}" for w in host_warns if "InconsistentVersionWarning" in f"{w.category.__name__}{w.message}"]

    host_scores = {
        "python": sys.version.split()[0],
        "champion_status": champ.model_status,
        "champion_prob": round(float(champ_res.calibrated_probability), 8),
        "champion_score": round(float(champ_res.risk_score), 8),
        "shap_top_factor": champ_res.shap_drivers[0]["feature"] if champ_res.shap_drivers else None,
        "shap_top_contrib": round(float(champ_res.shap_drivers[0]["contribution"]), 6) if champ_res.shap_drivers else 0.0,
        "behavioral_status": beh.model_status,
        "behavioral_score": round(float(beh_res.behavioral_score), 8),
        "transformer_status": tt.model_status,
        "transformer_score": round(float(tt_res["temporal_transformer_score"]), 8),
        "inconsistent_version_warnings": host_warn_msgs,
    }

    container_script = """
import json, sys, warnings
from datetime import datetime, timedelta, timezone
import pandas as pd
from ml.behavioral.detector import BehavioralAnomalyDetector
from ml.supervised.champion import ChampionDetector
from ml.temporal.transformer import TemporalTransformerEngine

base = datetime(2026, 9, 25, 10, 0, tzinfo=timezone.utc)
rows = []
for i in range(6):
    rows.append({
        "transaction_id": f"TX_PARITY_{i}",
        "sender_account_id": "ACC_PARITY_1" if i < 4 else f"PEER_{i}",
        "receiver_account_id": f"PEER_{i}" if i < 4 else "ACC_PARITY_1",
        "amount": float(2500 + i * 750),
        "timestamp": (base + timedelta(minutes=i * 12)).isoformat(),
    })
df = pd.DataFrame(rows)
with warnings.catch_warnings(record=True) as cw:
    warnings.simplefilter("always")
    champ = ChampionDetector()
    champ_res = champ.predict_account("ACC_PARITY_1", df)
    beh = BehavioralAnomalyDetector()
    beh_res = beh.assess_account("ACC_PARITY_1", df)
    tt = TemporalTransformerEngine()
    tt_res = tt.predict_account("ACC_PARITY_1", df)
    c_warns = [f"{w.category.__name__}: {w.message}" for w in cw if "InconsistentVersionWarning" in f"{w.category.__name__}{w.message}"]
print(json.dumps({
    "python": sys.version.split()[0],
    "champion_status": champ.model_status,
    "champion_prob": round(float(champ_res.calibrated_probability), 8),
    "champion_score": round(float(champ_res.risk_score), 8),
    "shap_top_factor": champ_res.shap_drivers[0]["feature"] if champ_res.shap_drivers else None,
    "shap_top_contrib": round(float(champ_res.shap_drivers[0]["contribution"]), 6) if champ_res.shap_drivers else 0.0,
    "behavioral_status": beh.model_status,
    "behavioral_score": round(float(beh_res.behavioral_score), 8),
    "transformer_status": tt.model_status,
    "transformer_score": round(float(tt_res["temporal_transformer_score"]), 8),
    "inconsistent_version_warnings": c_warns,
}))
"""
    c_proc = _run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=container_script)
    c_scores = json.loads(c_proc.stdout.strip().splitlines()[-1])

    champ_diff = abs(host_scores["champion_prob"] - c_scores["champion_prob"])
    shap_diff = abs(host_scores["shap_top_contrib"] - c_scores["shap_top_contrib"])
    beh_diff = abs(host_scores["behavioral_score"] - c_scores["behavioral_score"])
    tt_diff = abs(host_scores["transformer_score"] - c_scores["transformer_score"])
    assert not host_scores["inconsistent_version_warnings"], host_scores
    assert not c_scores["inconsistent_version_warnings"], c_scores
    assert host_scores["champion_status"] == "VERIFIED" == c_scores["champion_status"]
    assert host_scores["behavioral_status"] == "VERIFIED" == c_scores["behavioral_status"]
    assert host_scores["transformer_status"] == "VERIFIED" == c_scores["transformer_status"]
    assert host_scores["shap_top_factor"] == c_scores["shap_top_factor"]
    assert champ_diff <= 1e-6 and shap_diff <= 1e-5 and beh_diff <= 1e-6 and tt_diff <= 1e-5, (champ_diff, shap_diff, beh_diff, tt_diff)
    return {
        "status": "PASS",
        "host": host_scores,
        "container": c_scores,
        "max_abs_diff_sklearn_prob": champ_diff,
        "max_abs_diff_shap_contrib": shap_diff,
        "max_abs_diff_behavioral": beh_diff,
        "max_abs_diff_transformer": tt_diff,
    }


def run_distributed_probe_inside_api() -> dict:
    script_text = (ROOT / "scripts" / "verify_live_distributed_runtime.py").read_text(encoding="utf-8")
    proc = _run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=script_text)
    return json.loads(proc.stdout)


def run_worker_kill_and_broker_restart_tests(org_id: str, acc: str) -> dict:
    # 1. Create a running leased job with short expiry, SIGKILL live worker, restart worker, and recover cleanly
    setup_kill_script = f"""
import asyncio, json, uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy import update
from app.db.database import AsyncSessionLocal
from app.models.job import InvestigationJobRecord
from app.services.job_store import claim_job_lease, create_job_with_outbox
from ml.pipeline_stages import PIPELINE_STAGES

stages = [{{"stage": s["stage"], "label": s["label"], "status": "PENDING"}} for s in PIPELINE_STAGES]

async def run():
    job_id = f"job_kill_{{uuid.uuid4().hex[:8]}}"
    case_id = f"CASE_KILL_{{uuid.uuid4().hex[:6]}}"
    async with AsyncSessionLocal() as db:
        await create_job_with_outbox(db, job_id=job_id, org_id={org_id!r}, case_id=case_id, account_id={acc!r}, stages=stages, execution_backend="celery")
        await db.commit()
    token = await claim_job_lease(job_id, "worker-killed")
    async with AsyncSessionLocal() as db:
        await db.execute(update(InvestigationJobRecord).where(InvestigationJobRecord.job_id == job_id).values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5), next_retry_at=None))
        await db.commit()
    print(json.dumps({{"job_id": job_id, "stale_token": token}}))
asyncio.run(run())
"""
    kill_meta = json.loads(_run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=setup_kill_script).stdout.strip())
    job_kill = kill_meta["job_id"]

    _run(["docker", "compose", "kill", "-s", "SIGKILL", "worker"])
    _run(["docker", "compose", "up", "-d", "worker"])
    wait_for_healthy(timeout_sec=90)

    recover_kill_script = f"""
import asyncio, json
from datetime import datetime, timezone
from sqlalchemy import update
from app.db.database import AsyncSessionLocal
from app.models.job import InvestigationJobRecord
from app.services.job_store import load_job_record, recover_stale_distributed_jobs, dispatch_pending_outbox
from app.worker.tasks import _enqueue_celery_task

async def run():
    rec_sum = await recover_stale_distributed_jobs()
    async with AsyncSessionLocal() as db:
        await db.execute(update(InvestigationJobRecord).where(InvestigationJobRecord.job_id == {job_kill!r}).values(next_retry_at=datetime.now(timezone.utc)))
        await db.commit()
    disp = await dispatch_pending_outbox(_enqueue_celery_task, batch_size=20)
    final = None
    for _ in range(90):
        rec = await load_job_record({job_kill!r})
        if rec and rec.status == "COMPLETED":
            final = {{"status": rec.status, "attempt_count": rec.attempt_count}}
            break
        await asyncio.sleep(0.5)
    assert final is not None, "Restarted worker did not complete recovered job"
    print(json.dumps({{"recovered": rec_sum, "dispatched": disp, "final": final}}))
asyncio.run(run())
"""
    kill_res = json.loads(_run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=recover_kill_script).stdout.strip())

    # 2. Outbox persistence across live Redis broker restart
    outbox_setup = f"""
import asyncio, json, uuid
from app.db.database import AsyncSessionLocal
from app.services.job_store import create_job_with_outbox
from ml.pipeline_stages import PIPELINE_STAGES

stages = [{{"stage": s["stage"], "label": s["label"], "status": "PENDING"}} for s in PIPELINE_STAGES]

async def run():
    job_id = f"job_broker_{{uuid.uuid4().hex[:8]}}"
    case_id = f"CASE_BRK_{{uuid.uuid4().hex[:6]}}"
    async with AsyncSessionLocal() as db:
        await create_job_with_outbox(db, job_id=job_id, org_id={org_id!r}, case_id=case_id, account_id={acc!r}, stages=stages, execution_backend="celery")
        await db.commit()
    print(json.dumps({{"job_id": job_id}}))
asyncio.run(run())
"""
    job_brk = json.loads(_run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=outbox_setup).stdout.strip())["job_id"]
    _run(["docker", "compose", "restart", "redis"])
    wait_for_healthy(timeout_sec=90)

    outbox_finish = f"""
import asyncio, json
from app.services.job_store import dispatch_pending_outbox, load_job_record
from app.worker.tasks import _enqueue_celery_task

async def run():
    disp = await dispatch_pending_outbox(_enqueue_celery_task, batch_size=20)
    final = None
    for _ in range(90):
        rec = await load_job_record({job_brk!r})
        if rec and rec.status == "COMPLETED":
            final = {{"status": rec.status, "attempt_count": rec.attempt_count}}
            break
        await asyncio.sleep(0.5)
    assert final is not None, "Outbox job did not complete after broker restart"
    print(json.dumps({{"dispatched": disp, "final": final}}))
asyncio.run(run())
"""
    brk_res = json.loads(_run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=outbox_finish).stdout.strip())

    # 3. Full graceful stack restart & persistent volume verification
    _run(["docker", "compose", "restart", "api", "worker", "beat", "web"])
    post_restart_health = wait_for_healthy(timeout_sec=120)

    # Template + repr() substitution keeps the probe source free of f-string SQL construction.
    persist_template = """
import asyncio, json
from sqlalchemy import select
from app.db.database import AsyncSessionLocal
from app.models.audit import Investigation
from app.services.audit_log import verify_chain
from app.services.job_store import load_job_record

async def run():
    async with AsyncSessionLocal() as db:
        invs = (await db.execute(select(Investigation).where(Investigation.account_id == __ACCOUNT__))).scalars().all()
        chain = await verify_chain(db, __ORG_ID__)
    r1 = await load_job_record(__JOB_KILL__)
    r2 = await load_job_record(__JOB_BRK__)
    assert len(invs) >= 1 and r1.status == "COMPLETED" and r2.status == "COMPLETED" and chain["status"] == "VERIFIED"
    print(json.dumps({"investigations_count": len(invs), "audit_chain_status": chain["status"], "audit_events": chain["events"], "kill_job_status": r1.status, "broker_job_status": r2.status}))
asyncio.run(run())
"""
    persist_check = (
        persist_template
        .replace("__ACCOUNT__", repr(acc))
        .replace("__ORG_ID__", repr(org_id))
        .replace("__JOB_KILL__", repr(job_kill))
        .replace("__JOB_BRK__", repr(job_brk))
    )
    persist_res = json.loads(_run(["docker", "compose", "exec", "-T", "api", "python", "-"], input_text=persist_check).stdout.strip())

    return {
        "worker_sigkill_recovery": {"job_id": job_kill, **kill_res},
        "redis_restart_outbox_recovery": {"job_id": job_brk, **brk_res},
        "graceful_restart_health": post_restart_health,
        "persistence_after_restart": persist_res,
    }


def main() -> int:
    report = {
        "initial_health": wait_for_healthy(timeout_sec=150),
        "http_endpoints": check_http_endpoints(),
        "model_parity": check_cross_env_prediction_parity(),
    }
    probe = run_distributed_probe_inside_api()
    report["distributed_probe"] = probe
    report["failure_and_restart_recovery"] = run_worker_kill_and_broker_restart_tests(
        probe["org_id"], probe["account_id"]
    )
    out = ROOT / "docs" / "evaluation" / "compose_runtime_report.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
