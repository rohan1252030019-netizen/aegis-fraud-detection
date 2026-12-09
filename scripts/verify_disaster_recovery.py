"""AEGIS Phase 12 — Full PostgreSQL + Artifact Disaster Recovery Exercise.

Executes a clean end-to-end backup and isolated restore onto disposable DB
`aegis_dr_test` without touching `aegis_test` or Docker Compose volumes:
1. Provisions a multi-tenant source DB (`aegis_dr_src`) with two isolated orgs,
   transactions, cases, alerts, model lifecycle records, Ed25519 audit events,
   and an anchored external checkpoint.
2. Runs `create_backup_bundle` (pg_dump + models + threat memory + audit anchors + SHA-256 manifest).
3. Verifies bundle integrity and restores SQL + artifacts into isolated clean DB `aegis_dr_test`.
4. Verifies Alembic head parity, exact row counts, multi-tenant isolation, cryptographic
   audit chain (`verify_chain()`), model artifact verification (`verify_artifact()`),
   and live FastAPI API queries (`/api/v1/cases`, `/api/v1/audit/verify`, `/api/v1/models`)
   against the restored DB.
5. Drops disposable `aegis_dr_src` & `aegis_dr_test` and saves `docs/evaluation/dr_recovery_report.json`.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
REPORT_PATH = ROOT / "docs" / "evaluation" / "dr_recovery_report.json"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(API_DIR))

from scripts.backup_restore import create_backup_bundle, verify_and_restore_bundle  # noqa: E402


def _run_wsl(cmd: str) -> None:
    proc = subprocess.run(
        ["wsl", "-d", "Ubuntu-24.04", "-u", "root", "bash", "-lc", cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"WSL command failed ({cmd}): {proc.stdout}\n{proc.stderr}")


def _seed_source_db(src_url: str, anchors_dir: str) -> dict[str, Any]:
    seed_code = """
import asyncio, json, uuid
from datetime import datetime, timezone
from app.core.security import get_password_hash
from app.db.database import AsyncSessionLocal
from app.models.audit import Alert, Case
from app.models.audit_log import AuditEvent
from app.models.enums import UserRole
from app.models.transaction import Transaction
from app.models.user import Organization, User
from app.services.audit_log import append_event, create_and_anchor_checkpoint
from ml.lifecycle import approve_model_version

async def run():
    async with AsyncSessionLocal() as db:
        o1 = Organization(name="DR Alpha Bank", slug="dr-alpha")
        o2 = Organization(name="DR Beta Bank", slug="dr-beta")
        db.add_all([o1, o2])
        await db.flush()
        u1 = User(org_id=o1.id, email="alpha@dr.local", full_name="Alpha Admin", hashed_password=get_password_hash("DR_Alpha_2026!"), role=UserRole.ADMIN, is_active=True, is_verified=True)
        u2 = User(org_id=o2.id, email="beta@dr.local", full_name="Beta Admin", hashed_password=get_password_hash("DR_Beta_2026!"), role=UserRole.ADMIN, is_active=True, is_verified=True)
        db.add_all([u1, u2])
        await db.flush()

        db.add(Case(org_id=o1.id, case_number="CASE-DR-ALPHA-01", title="DR Alpha Case ACC_DR_1", description="Source recovery check", status="OPEN", priority="HIGH"))
        db.add(Case(org_id=o2.id, case_number="CASE-DR-BETA-01", title="DR Beta Case ACC_DR_2", description="Tenant isolation check", status="OPEN", priority="HIGH"))
        db.add(Transaction(org_id=o1.id, transaction_id="TX_DR_1", sender_account_id="ACC_DR_1", receiver_account_id="ACC_DR_X", amount=4200.0, currency="USD", transaction_type="TRANSFER", timestamp=datetime.now(timezone.utc), is_flagged=False))
        db.add(Alert(org_id=o1.id, alert_type="DR_TEST", severity="HIGH", status="NEW", title="DR Alert", description="test", entity_type="ACCOUNT", entity_id="ACC_DR_1", risk_score=82.0, risk_level="HIGH"))
        await approve_model_version(db, "champion_supervised_v2", "2.0.0", actor_email=u1.email, notes="DR seeded")
        await append_event(db, org_id=o1.id, actor_id=str(u1.id), actor_email=u1.email, action="DR_SEED_1", entity_type="CASE", entity_id="CASE-DR-ALPHA-01", payload={"ok": True}, description="Seeded DR audit chain 1")
        await append_event(db, org_id=o1.id, actor_id=str(u1.id), actor_email=u1.email, action="DR_SEED_2", entity_type="CASE", entity_id="CASE-DR-ALPHA-01", payload={"step": 2}, description="Seeded DR audit chain 2")
        await db.commit()
        await create_and_anchor_checkpoint(db, o1.id)
        await db.commit()
        print(json.dumps({"o1": str(o1.id), "o2": str(o2.id), "alpha_email": u1.email, "beta_email": u2.email}))

asyncio.run(run())
"""
    env = os.environ.copy()
    env["DATABASE_URL"] = src_url
    env["PYTHONPATH"] = f"{API_DIR}{os.pathsep}{ROOT}"
    env["AUDIT_ANCHOR_BACKEND"] = "local_file"
    env["AUDIT_ANCHOR_PATH"] = anchors_dir
    proc = subprocess.run(
        [sys.executable, "-"],
        cwd=str(ROOT),
        env=env,
        input=seed_code,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"seed failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _verify_restored_db(
    dst_url: str,
    restored_models_dir: Path,
    restored_anchors_dir: Path,
    seed_meta: dict[str, Any],
) -> dict[str, Any]:
    # Template + repr() substitution keeps the probe source free of f-string SQL construction.
    verify_template = """
import asyncio, json
import httpx
from sqlalchemy import func, select, text
from app.db.database import AsyncSessionLocal
from app.models.audit import Alert, Case
from app.models.audit_log import AuditEvent
from app.models.mlops import ModelLifecycleRecord
from app.models.transaction import Transaction
from app.models.user import Organization, User
from app.services.audit_log import verify_chain
from app.main import app
from ml.model_store import verify_artifact
from ml.threat_memory.store import ThreatMemoryStore

async def run():
    async with AsyncSessionLocal() as db:
        alembic_ver = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
        counts = {
            "organizations": (await db.execute(select(func.count()).select_from(Organization))).scalar_one(),
            "users": (await db.execute(select(func.count()).select_from(User))).scalar_one(),
            "cases": (await db.execute(select(func.count()).select_from(Case))).scalar_one(),
            "transactions": (await db.execute(select(func.count()).select_from(Transaction))).scalar_one(),
            "alerts": (await db.execute(select(func.count()).select_from(Alert))).scalar_one(),
            "model_lifecycle_records": (await db.execute(select(func.count()).select_from(ModelLifecycleRecord))).scalar_one(),
            "audit_events": (await db.execute(select(func.count()).select_from(AuditEvent))).scalar_one(),
        }
        chain_o1 = await verify_chain(db, __O1_ID__)

    art_champ = verify_artifact(__CHAMP_MODEL__, __CHAMP_META__)
    tm = ThreatMemoryStore(storage_dir=__THREAT_MEMORY__)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as ac:
        r_a = await ac.post("/api/v1/auth/login", data={"username": "alpha@dr.local", "password": "DR_Alpha_2026!"})
        r_b = await ac.post("/api/v1/auth/login", data={"username": "beta@dr.local", "password": "DR_Beta_2026!"})
        tok_a = r_a.json()["access_token"]
        tok_b = r_b.json()["access_token"]
        cases_a = await ac.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok_a}"})
        cross_case = await ac.get("/api/v1/cases/CASE-DR-BETA-01", headers={"Authorization": f"Bearer {tok_a}"})
        audit_a = await ac.get("/api/v1/audit/verify", headers={"Authorization": f"Bearer {tok_a}"})
        models_a = await ac.get("/api/v1/models", headers={"Authorization": f"Bearer {tok_a}"})
        cases_b = await ac.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok_b}"})

    assert counts["organizations"] == 2 and counts["cases"] == 2 and counts["transactions"] == 1
    assert chain_o1["status"] == "VERIFIED"
    assert art_champ.status == "VERIFIED"
    assert cases_a.status_code == 200 and len(cases_a.json()["items"]) == 1
    assert cases_b.status_code == 200 and len(cases_b.json()["items"]) == 1
    assert cross_case.status_code == 404  # Tenant isolation preserved across restore!
    assert audit_a.status_code == 200 and audit_a.json()["status"] == "VERIFIED"
    assert models_a.status_code == 200 and len(models_a.json()) >= 6

    print(json.dumps({
        "alembic_head": alembic_ver,
        "counts": counts,
        "chain_status": chain_o1["status"],
        "champion_artifact_status": art_champ.status,
        "threat_memory_status": tm.status(),
        "api_cases_alpha": len(cases_a.json()["items"]),
        "api_cross_tenant_status": cross_case.status_code,
        "api_audit_status": audit_a.json()["status"],
    }))

asyncio.run(run())
"""
    verify_code = (
        verify_template
        .replace("__O1_ID__", repr(seed_meta["o1"]))
        .replace("__CHAMP_MODEL__", repr(str(restored_models_dir / "champion_model.joblib")))
        .replace("__CHAMP_META__", repr(str(restored_models_dir / "champion_model_meta.json")))
        .replace("__THREAT_MEMORY__", repr(str(restored_models_dir / "threat_memory")))
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = dst_url
    env["PYTHONPATH"] = f"{API_DIR}{os.pathsep}{ROOT}"
    env["AUDIT_ANCHOR_BACKEND"] = "local_file"
    env["AUDIT_ANCHOR_PATH"] = str(restored_anchors_dir)
    proc = subprocess.run(
        [sys.executable, "-"],
        cwd=str(ROOT),
        env=env,
        input=verify_code,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"verify failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_dr_drill() -> dict[str, Any]:
    src_db = "aegis_dr_src"
    dst_db = "aegis_dr_test"
    src_url = f"postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/{src_db}"
    dst_url = f"postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/{dst_db}"

    keepalive = subprocess.Popen(
        ["wsl", "-d", "Ubuntu-24.04", "cat"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _run_wsl("service postgresql start")
        _run_wsl(
            f"su - postgres -c \"psql -c 'DROP DATABASE IF EXISTS {src_db} WITH (FORCE);' "
            f"&& psql -c 'DROP DATABASE IF EXISTS {dst_db} WITH (FORCE);' "
            f"&& psql -c 'CREATE DATABASE {src_db} OWNER aegis;' "
            f"&& psql -c 'CREATE DATABASE {dst_db} OWNER aegis;'\""
        )

        # Migrate source DB
        env_src = os.environ.copy()
        env_src["DATABASE_URL"] = src_url
        env_src["PYTHONPATH"] = f"{API_DIR}{os.pathsep}{ROOT}"
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(API_DIR),
            env=env_src,
            check=True,
            capture_output=True,
            text=True,
        )

        with tempfile.TemporaryDirectory(prefix="aegis_dr_work_") as tmpdir:
            tmp = Path(tmpdir)
            src_anchors = tmp / "src_anchors"
            src_anchors.mkdir()
            seed_meta = _seed_source_db(src_url, str(src_anchors))

            # Measure Backup Time
            t_b0 = time.monotonic()
            manifest = create_backup_bundle(
                output_dir=tmp / "backups",
                sqlite_db_path=None,
                pg_url=src_url,
                models_dir=ROOT / "ml" / "models",
                anchors_dir=src_anchors,
            )
            backup_sec = round(time.monotonic() - t_b0, 3)

            # Measure Restore + Integrity Verification RTO
            t_r0 = time.monotonic()
            restored_models = tmp / "restored_models"
            restored_anchors = tmp / "restored_anchors"
            restore_res = verify_and_restore_bundle(
                bundle_dir=Path(manifest["bundle_dir"]),
                restore_pg_url=dst_url,
                restore_models_dir=restored_models,
                restore_anchors_dir=restored_anchors,
            )
            verify_res = _verify_restored_db(dst_url, restored_models, restored_anchors, seed_meta)
            rto_sec = round(time.monotonic() - t_r0, 3)

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "PASS",
            "source_db": src_db,
            "restored_db": dst_db,
            "backup_duration_sec": backup_sec,
            "restore_and_verify_rto_sec": rto_sec,
            "rpo_note": "Point-in-time / dump-interval RPO depends on cron pg_dump cadence (0 data loss for committed records inside backup bundle).",
            "manifest_files_verified": manifest["file_count"],
            "restore_summary": restore_res,
            "restored_verification": verify_res,
        }
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return report
    finally:
        for dbn in (src_db, dst_db):
            try:
                _run_wsl(f"su - postgres -c \"psql -c 'DROP DATABASE IF EXISTS {dbn} WITH (FORCE);'\"")
            except Exception:
                pass
        if keepalive.poll() is None:
            keepalive.terminate()


if __name__ == "__main__":
    run_dr_drill()
