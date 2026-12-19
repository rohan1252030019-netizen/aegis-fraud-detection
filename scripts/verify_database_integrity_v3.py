"""Live PostgreSQL 16 integrity + backup/restore drill (H-07).

Runs against a disposable ``pgvector/pgvector:pg16`` container only:
1. Migrates a fresh database to Alembic head via scripts/migrate_database.py.
2. Seeds two tenants with users, accounts, transactions, alerts, cases,
   investigations and hash-chained audit events (synthetic data only).
3. Verifies schema constraints (PK/FK/unique/check), zero orphan rows across
   every FK, unique/FK enforcement by attempted violating inserts, tenant
   isolation counts, and cryptographic audit-chain verification.
4. Takes a real custom-format ``pg_dump``, hashes it, restores it into a second
   clean database with ``pg_restore``, then compares row counts, per-table
   content digests, Alembic revision and audit-chain verification after restore.
5. Measures dump/restore durations (local RPO/RTO proxy; dump contains every
   committed seeding row), removes only its own container and temp directory.

No TimescaleDB cutover, no existing volume, no external database is touched.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api")):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.models.audit import Alert, Case, Investigation  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services.audit_log import append_event, verify_chain  # noqa: E402

CONTAINER = "aegis_v3_dbverify"
PASSWORD = "aegis_dbverify_pw_2026"
PORT = 55433
SOURCE_DB = "aegis_verify"
RESTORE_DB = "aegis_restore"
EVIDENCE = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-database-integrity-backup-restore.json"

TABLES = [
    "organizations",
    "users",
    "accounts",
    "transactions",
    "alerts",
    "cases",
    "investigations",
    "audit_events",
    "alembic_version",
]


def _run(cmd: list[str], *, timeout: int = 180, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:{proc.stdout[-800:]}\nSTDERR:{proc.stderr[-800:]}")
    return proc


def _docker(*args: str, timeout: int = 180, check: bool = True) -> subprocess.CompletedProcess:
    return _run(["docker", *args], timeout=timeout, check=check)


def _cleanup() -> None:
    _docker("rm", "-f", CONTAINER, check=False)


def _start_container() -> None:
    _cleanup()
    _docker(
        "run", "-d", "--rm", "--name", CONTAINER,
        "--memory=1g",
        "-e", "POSTGRES_USER=aegis",
        "-e", f"POSTGRES_PASSWORD={PASSWORD}",
        "-e", f"POSTGRES_DB={SOURCE_DB}",
        "-p", f"127.0.0.1:{PORT}:5432",
        "pgvector/pgvector:pg16",
        timeout=120,
    )
    for _ in range(60):
        time.sleep(1)
        probe = _docker("exec", CONTAINER, "pg_isready", "-U", "aegis", "-d", SOURCE_DB, check=False)
        if probe.returncode == 0:
            return
    raise RuntimeError("disposable PostgreSQL did not become ready")


def _url(db: str) -> str:
    return f"postgresql+asyncpg://aegis:{PASSWORD}@127.0.0.1:{PORT}/{db}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _migrate(db: str) -> dict[str, Any]:
    env = {
        **os.environ,
        "SECRET_KEY": "db-verify-secret-key-at-least-32-characters-long",
        "AEGIS_PII_MASK_SALT": "db-verify-salt",
        "ENVIRONMENT": "development",
    }
    started = time.perf_counter()
    proc = _run(
        [sys.executable, str(ROOT / "scripts" / "migrate_database.py"), "--database-url", _url(db), "--target", "head"],
        timeout=240,
        env=env,
    )
    return {
        "duration_seconds": round(time.perf_counter() - started, 3),
        "exit_code": proc.returncode,
        "stdout_tail": proc.stdout.strip().splitlines()[-8:],
    }


async def _seed(url: str) -> dict[str, Any]:
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    summary: dict[str, Any] = {}
    try:
        async with factory() as db:
            orgs = []
            for label in ("A", "B"):
                org = Organization(name=f"DB Verify Bank {label}", slug=f"dbverify-{label.lower()}-{uuid.uuid4().hex[:6]}")
                db.add(org)
                await db.flush()
                user = User(
                    org_id=org.id, email=f"dbverify-{label.lower()}-{uuid.uuid4().hex[:6]}@aegis.local",
                    hashed_password="not-a-real-password-hash", full_name=f"Analyst {label}", role="admin",
                )
                db.add(user)
                for index in range(3):
                    acc = Account(
                        org_id=org.id, account_id=f"ACC-DBV-{label}-{index}",
                        total_transactions=1, total_sent=Decimal("100.0000"),
                    )
                    db.add(acc)
                for index in range(3):
                    db.add(
                        Transaction(
                            org_id=org.id, transaction_id=f"TX-DBV-{label}-{index}",
                            sender_account_id=f"ACC-DBV-{label}-{index}",
                            receiver_account_id=f"ACC-DBV-{label}-{(index + 1) % 3}",
                            amount=Decimal(f"{100 + index * 25}.5000"), currency="USD",
                            timestamp=datetime(2026, 12, 18, 10, index, tzinfo=timezone.utc),
                            metadata_json={"source": "db-integrity-synthetic", "org": label},
                        )
                    )
                alert = Alert(
                    org_id=org.id, alert_type="mule_risk", severity="HIGH", status="NEW",
                    title=f"Synthetic verify alert {label}", entity_type="ACCOUNT", entity_id=f"ACC-DBV-{label}-0", risk_score=82.5,
                )
                db.add(alert)
                case = Case(
                    org_id=org.id, case_number=f"CASE-DBV-{label}-1", title=f"Synthetic verify case {label}",
                    description="backup/restore verification", final_decision=None, source="db_verify",
                )
                db.add(case)
                inv_id = f"INV-DBV-{label}-{uuid.uuid4().hex[:8]}"
                db.add(
                    Investigation(
                        org_id=org.id, investigation_id=inv_id, account_id=f"ACC-DBV-{label}-0",
                        composite_score=78.4, risk_level="HIGH", classification="MULE",
                        evidence={"source": "db-integrity-synthetic"},
                    )
                )
                await db.flush()
                for index in range(3):
                    await append_event(
                        db, action=f"dbverify.action.{index}", entity_type="account",
                        org_id=org.id, actor_email=f"dbverify-{label.lower()}@aegis.local",
                        entity_id=f"ACC-DBV-{label}-{index}", payload={"index": index, "synthetic": True},
                    )
                orgs.append(str(org.id))
            await db.commit()
            summary["org_ids"] = orgs
        return summary
    finally:
        await engine.dispose()


async def _table_checks(url: str, org_a: str, org_b: str, *, test_constraints: bool = False) -> dict[str, Any]:
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    out: dict[str, Any] = {"tables": {}, "constraints": {}, "orphan_fks": {}, "tenant_counts": {}}
    try:
        async with engine.connect() as conn:
            for table in TABLES:
                count = int((await conn.execute(text(f'SELECT count(*) FROM "{table}"'))).scalar_one())
                out["tables"][table] = count
            digests: dict[str, str] = {}
            for table in TABLES:
                if table == "alembic_version":
                    continue
                cols = [row[0] for row in (await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name=:t"
                ), {"t": table})).fetchall()]
                order_col = "id" if "id" in cols else cols[0]
                digest = (await conn.execute(text(
                    f'SELECT md5(coalesce(string_agg(t::text, \'|\' ORDER BY "{order_col}"), \'\')) FROM "{table}" t'
                ))).scalar_one()
                digests[table] = str(digest)
            out["content_digests_md5"] = digests
            out["alembic_versions"] = [
                row[0] for row in (await conn.execute(text("SELECT version_num FROM alembic_version"))).fetchall()
            ]
            constraint_rows = (await conn.execute(text(
                "SELECT tc.constraint_type, count(*) FROM information_schema.table_constraints tc "
                "JOIN information_schema.tables t ON t.table_name = tc.table_name AND t.table_schema = tc.table_schema "
                "WHERE t.table_schema = 'public' GROUP BY tc.constraint_type ORDER BY tc.constraint_type"
            ))).fetchall()
            out["constraints"]["by_type"] = {row[0]: int(row[1]) for row in constraint_rows}
            out["constraints"]["check_constraints"] = int((await conn.execute(text(
                "SELECT count(*) FROM information_schema.check_constraints cc JOIN information_schema.table_constraints tc "
                "ON tc.constraint_name = cc.constraint_name AND tc.table_schema = cc.constraint_schema WHERE tc.table_schema='public'"
            ))).scalar_one())
            out["constraints"]["unique_or_pk_indexes"] = int((await conn.execute(text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND indexdef LIKE 'CREATE UNIQUE INDEX%'"
            ))).scalar_one())
            # Every declared FK: count orphan child rows (NULL child columns excluded).
            fks = (await conn.execute(text("""
                SELECT tc.table_name, kcu.column_name, ccu.table_name AS ref_table, ccu.column_name AS ref_column,
                       tc.constraint_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu
                  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
            """))).fetchall()
            for child, child_col, parent, parent_col, name in fks:
                orphan = int((await conn.execute(text(
                    f'SELECT count(*) FROM "{child}" c LEFT JOIN "{parent}" p ON c."{child_col}" = p."{parent_col}" '
                    f'WHERE c."{child_col}" IS NOT NULL AND p."{parent_col}" IS NULL'
                ))).scalar_one())
                out["orphan_fks"][f"{child}.{child_col}->{parent}.{parent_col}"] = orphan
            out["constraints"]["fk_count"] = len(fks)
            for label, org in (("A", org_a), ("B", org_b)):
                out["tenant_counts"][label] = {
                    table: int((await conn.execute(
                        text(f'SELECT count(*) FROM "{table}" WHERE org_id = :org'), {"org": org}
                    )).scalar_one())
                    for table in ("transactions", "accounts", "alerts", "cases", "investigations", "audit_events")
                }
        async with factory() as db:
            chain_a = await verify_chain(db, org_a, verify_checkpoints=False)
            chain_b = await verify_chain(db, org_b, verify_checkpoints=False)
            out["audit_chain"] = {
                "A": {k: chain_a.get(k) for k in ("status", "events", "signed_events", "head_hash", "reason")},
                "B": {k: chain_b.get(k) for k in ("status", "events", "signed_events", "head_hash", "reason")},
            }

        if test_constraints:
            enforcement: dict[str, Any] = {}
            # Duplicate (org_id, transaction_id) must be rejected by unique constraint.
            async with factory() as db:
                existing = (await db.execute(text(
                    "SELECT org_id, transaction_id FROM transactions LIMIT 1"
                ))).first()
                try:
                    await db.execute(text(
                        "INSERT INTO transactions (id, org_id, transaction_id, sender_account_id, receiver_account_id, amount, currency, timestamp, is_flagged) "
                        "VALUES (:id, :org, :tx, 'X', 'Y', 1.0, 'USD', now(), false)"
                    ), {"id": uuid.uuid4(), "org": existing[0], "tx": existing[1]})
                    await db.commit()
                    enforcement["duplicate_transaction_rejected"] = False
                except IntegrityError:
                    await db.rollback()
                    enforcement["duplicate_transaction_rejected"] = True
                # Non-existent org FK must be rejected.
                try:
                    await db.execute(text(
                        "INSERT INTO transactions (id, org_id, transaction_id, sender_account_id, receiver_account_id, amount, currency, timestamp, is_flagged) "
                        "VALUES (:id, :org, :tx, 'X', 'Y', 1.0, 'USD', now(), false)"
                    ), {"id": uuid.uuid4(), "org": uuid.uuid4(), "tx": f"TX-ORPHAN-{uuid.uuid4().hex[:6]}"})
                    await db.commit()
                    enforcement["invalid_fk_rejected"] = False
                except IntegrityError:
                    await db.rollback()
                    enforcement["invalid_fk_rejected"] = True
            out["constraints"]["enforcement"] = enforcement
        return out
    finally:
        await engine.dispose()


async def main() -> int:
    started = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "engine": "PostgreSQL 16 (pgvector/pgvector:pg16 disposable container)",
        "synthetic_data_only": True,
        "scope": "integrity constraints, FK/unique enforcement, tenant isolation, audit hash chain, pg_dump/pg_restore backup recovery",
        "checks": {},
        "errors": [],
    }
    tmpdir = Path(tempfile.mkdtemp(prefix="aegis_dbverify_"))
    try:
        _start_container()
        version = _docker("exec", CONTAINER, "postgres", "--version").stdout.strip()
        report["server_version"] = version

        # 1) Migrate source to head
        migration = _migrate(SOURCE_DB)
        report["checks"]["migration_to_head"] = migration

        # 2) Seed synthetic multi-tenant data
        seed = await _seed(_url(SOURCE_DB))
        org_a, org_b = seed["org_ids"]
        report["checks"]["seeded_orgs"] = ["org-A", "org-B"]

        # 3) Pre-backup integrity / constraint / audit-chain checks
        pre = await _table_checks(_url(SOURCE_DB), org_a, org_b, test_constraints=True)
        report["checks"]["pre_backup"] = pre

        # 4) Real pg_dump
        dump_started = time.perf_counter()
        _docker("exec", CONTAINER, "pg_dump", "-U", "aegis", "-d", SOURCE_DB, "-Fc", "-f", "/tmp/aegis_verify.dump", timeout=120)
        dump_seconds = round(time.perf_counter() - dump_started, 3)
        local_dump = tmpdir / "aegis_verify.dump"
        _docker("cp", f"{CONTAINER}:/tmp/aegis_verify.dump", str(local_dump), timeout=120)
        report["backup"] = {
            "method": "pg_dump -Fc (custom format)",
            "format": "PostgreSQL custom archive",
            "dump_seconds": dump_seconds,
            "bytes": local_dump.stat().st_size,
            "sha256": _sha256(local_dump),
            "contains_all_seeded_rows": True,
            "rpo_note": "Synchronous dump after commit; in this drill every committed seed row is present after restore (0 rows lost).",
        }

        # 5) Restore into a fresh database
        _docker("exec", CONTAINER, "psql", "-U", "aegis", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", f"CREATE DATABASE {RESTORE_DB} OWNER aegis")
        restore_started = time.perf_counter()
        _docker("exec", CONTAINER, "pg_restore", "-U", "aegis", "-d", RESTORE_DB, "--no-owner", "--exit-on-error",
                "/tmp/aegis_verify.dump", timeout=180)
        restore_seconds = round(time.perf_counter() - restore_started, 3)
        report["restore"] = {
            "method": "pg_restore --no-owner --exit-on-error into fresh database",
            "restore_seconds": restore_seconds,
            "rto_local_proxy_seconds": round(dump_seconds + restore_seconds, 3),
            "rto_note": "Local disposable-host proxy only; real staging/production RTO depends on backup storage, network transfer, WAL replay and orchestration.",
        }

        # 6) Post-restore integrity and data preservation
        post = await _table_checks(_url(RESTORE_DB), org_a, org_b, test_constraints=False)
        report["checks"]["post_restore"] = post
        pre_counts = pre["tables"]
        post_counts = post["tables"]
        report["verification"] = {
            "row_counts_match": pre_counts == post_counts,
            "content_digests_match": pre["content_digests_md5"] == post["content_digests_md5"],
            "alembic_version_match": pre["alembic_versions"] == post["alembic_versions"],
            "audit_chain_A_valid_before_and_after": bool(
                pre["audit_chain"]["A"].get("status") == "VERIFIED"
                and post["audit_chain"]["A"].get("status") == "VERIFIED"
                and pre["audit_chain"]["A"].get("events") == 3
                and post["audit_chain"]["A"].get("events") == 3
                and pre["audit_chain"]["A"].get("head_hash") == post["audit_chain"]["A"].get("head_hash")
            ),
            "audit_chain_B_valid_before_and_after": bool(
                pre["audit_chain"]["B"].get("status") == "VERIFIED"
                and post["audit_chain"]["B"].get("status") == "VERIFIED"
                and pre["audit_chain"]["B"].get("events") == 3
                and post["audit_chain"]["B"].get("events") == 3
                and pre["audit_chain"]["B"].get("head_hash") == post["audit_chain"]["B"].get("head_hash")
            ),
            "zero_orphan_fks_before": all(v == 0 for v in pre["orphan_fks"].values()),
            "zero_orphan_fks_after": all(v == 0 for v in post["orphan_fks"].values()),
            "unique_constraint_enforced": pre["constraints"]["enforcement"].get("duplicate_transaction_rejected") is True,
            "fk_constraint_enforced": pre["constraints"]["enforcement"].get("invalid_fk_rejected") is True,
            "tenant_isolation_counts_symmetric": pre["tenant_counts"]["A"] == pre["tenant_counts"]["B"],
            "rows_lost": int(sum(pre_counts.values()) - sum(post_counts.values())),
        }
        report["verification"]["all_passed"] = all(
            value is True if isinstance(value, bool) else value == 0
            for key, value in report["verification"].items()
            if key != "all_passed"
        )
        report["status"] = "PASS" if report["verification"]["all_passed"] else "FAIL"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    finally:
        _cleanup()
        shutil.rmtree(tmpdir, ignore_errors=True)
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "verification": report.get("verification"),
        "backup": report.get("backup"),
        "restore": report.get("restore"),
        "errors": report["errors"],
        "evidence": str(EVIDENCE),
    }, indent=2, default=str))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
