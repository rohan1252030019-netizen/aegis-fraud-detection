"""Phase 2 TimescaleDB verification harness.

Runs two isolated, loopback-only Compose projects from the repository files:

1. ``aegis_p2_verify`` - ``docker-compose.yml`` + ``docker-compose.timescale.yml``
   (``timescale/timescaledb-ha:pg16``, which ships both TimescaleDB and
   pgvector). Verifies migration 0010, hypertable/compression/retention/
   continuous-aggregate objects, downgrade/re-upgrade reversibility, the
   resumable backfill CLI, query parity against the OLTP ``transactions``
   table and the live pytest suite.
2. ``aegis_p2_plain`` - the unchanged base ``docker-compose.yml``
   (``pgvector/pgvector:pg16``). Verifies migration 0010 is a guarded no-op
   there and that downgrade/re-upgrade still work.

A caller-supplied env file (``DB_USER``, ``DB_PASSWORD``, ``DB_NAME``) is
required; no secrets are written to the JSON report. Both isolated projects are
removed with ``down -v`` when the harness finishes.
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

ROOT = Path(__file__).resolve().parents[4]
PYTHONPATH = f"{ROOT}{os.pathsep}{ROOT / 'apps' / 'api'}"


class HarnessError(RuntimeError):
    pass


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def run(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 300,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env or {**os.environ},
        input=input_text,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        raise HarnessError(
            f"command failed ({proc.returncode}): {' '.join(cmd[:8])}\n"
            f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
        )
    return proc


class Compose:
    def __init__(
        self,
        *,
        project: str,
        env_file: Path,
        override: Path,
        with_timescale: bool,
    ) -> None:
        self.project = project
        self.env_file = env_file
        self.base = [
            "docker",
            "compose",
            "-p",
            project,
            "--env-file",
            str(env_file),
            "-f",
            str(ROOT / "docker-compose.yml"),
        ]
        if with_timescale:
            self.base += ["-f", str(ROOT / "docker-compose.timescale.yml")]
        self.base += ["-f", str(override)]

    def run(self, args: list[str], *, timeout: int = 300, check: bool = True):
        return run([*self.base, *args], timeout=timeout, check=check)

    def ps(self) -> list[dict]:
        proc = self.run(["ps", "-a", "--format", "json"], timeout=60)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def up_postgres(self, timeout_sec: int = 240) -> dict:
        self.run(["up", "-d", "postgres"], timeout=300)
        deadline = time.monotonic() + timeout_sec
        last: dict = {}
        healthy_since: float | None = None
        # The Timescale HA image restarts its temporary init server before the
        # final cluster comes up; stay "healthy" for 10s so we never migrate
        # against the transient init instance.
        while time.monotonic() < deadline:
            rows = self.ps()
            last = {
                row.get("Service"): {
                    "state": row.get("State"),
                    "health": row.get("Health"),
                }
                for row in rows
            }
            pg = last.get("postgres") or {}
            if pg.get("state") == "running" and pg.get("health") == "healthy":
                if healthy_since is None:
                    healthy_since = time.monotonic()
                elif time.monotonic() - healthy_since >= 10:
                    return last
            else:
                healthy_since = None
            time.sleep(3)
        raise HarnessError(f"postgres did not become healthy and stable: {json.dumps(last)}")

    def psql(self, user: str, db: str, sql: str, *, timeout: int = 60) -> str:
        proc = self.run(
            [
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                user,
                "-d",
                db,
                "-v",
                "ON_ERROR_STOP=1",
                "-Atc",
                sql,
            ],
            timeout=timeout,
        )
        return proc.stdout.strip()

    def down_volumes(self) -> dict:
        proc = self.run(["down", "-v", "--remove-orphans"], timeout=240, check=False)
        remaining = self.run(["ps", "-aq"], timeout=60, check=False).stdout.strip()
        return {
            "exit_code": proc.returncode,
            "project_containers_remaining": bool(remaining),
        }


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def db_url(env: dict[str, str], port: int) -> str:
    user = urllib.parse.quote(env.get("DB_USER", "aegis"), safe="")
    password = urllib.parse.quote(env.get("DB_PASSWORD", ""), safe="")
    name = urllib.parse.quote(env.get("DB_NAME", "aegis"), safe="")
    return f"postgresql+asyncpg://{user}:{password}@127.0.0.1:{port}/{name}"


def py_env(url: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        **os.environ,
        "PYTHONPATH": PYTHONPATH,
        "DATABASE_URL": url,
    }
    if extra:
        env.update(extra)
    return env


def run_migrate(url: str, args: list[str]) -> dict:
    proc = run(
        [sys.executable, "scripts/migrate_database.py", *args],
        env=py_env(url),
        timeout=300,
        check=False,
    )
    logs = _lines(proc.stdout) + _lines(proc.stderr)
    return {
        "exit_code": proc.returncode,
        "command": " ".join(args) or "--target default",
        "log_tail": logs[-8:],
        "log": logs,
    }


def parse_json_output(stdout: str) -> dict:
    start = stdout.find("{")
    if start < 0:
        raise HarnessError(f"no JSON object in output: {stdout[-1000:]}")
    return json.loads(stdout[start:])


SEED_SCRIPT = r"""
import asyncio, json, sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
ROOT = r'''__ROOT__'''
for p in (ROOT, ROOT + r'\apps\api'):
    if p not in sys.path:
        sys.path.insert(0, p)
import app.models  # noqa: F401
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from app.db.database import build_async_engine
from app.models.transaction import Transaction
from app.models.user import Organization

url = __import__('os').environ['HARNESS_DB_URL']
org_a = __import__('uuid').uuid4()
org_b = __import__('uuid').uuid4()
base = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
rows = [
    ("tx-1", "acct-a", "acct-x", Decimal("100.0000"), base),
    ("tx-2", "acct-a", "acct-y", Decimal("250.5000"), base + timedelta(minutes=10)),
    ("tx-3", "acct-b", "acct-x", Decimal("50.0000"), base + timedelta(hours=1)),
    ("tx-4", "acct-a", "acct-z", Decimal("75.2500"), base + timedelta(hours=26)),
    ("tx-5", "acct-a", "acct-y", Decimal("10.0000"), base + timedelta(hours=27)),
    ("tx-6", "acct-b", "acct-z", Decimal("999.9900"), base + timedelta(hours=49)),
    ("tx-7", "acct-c", "acct-x", Decimal("1.0000"), base + timedelta(hours=50)),
]

async def main():
    engine = build_async_engine(url)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    async with sf() as db:
        db.add_all([
            Organization(id=org_a, name="Harness Timescale A", slug=f"harness-ts-a-{org_a.hex[:8]}"),
            Organization(id=org_b, name="Harness Timescale B", slug=f"harness-ts-b-{org_b.hex[:8]}"),
        ])
        await db.flush()
        for tx_id, sender, receiver, amount, ts in rows:
            db.add(Transaction(org_id=org_a, transaction_id=tx_id,
                sender_account_id=sender, receiver_account_id=receiver,
                amount=amount, currency="INR", transaction_type="TRANSFER", timestamp=ts))
        db.add(Transaction(org_id=org_b, transaction_id="tx-b-1",
            sender_account_id="acct-a", receiver_account_id="acct-x",
            amount=Decimal("7777.0000"), currency="INR",
            transaction_type="TRANSFER", timestamp=base + timedelta(hours=2)))
        await db.commit()
    await engine.dispose()
    print(json.dumps({"org_a": str(org_a), "org_b": str(org_b)}))

asyncio.run(main())
"""

CLEANUP_SCRIPT = r"""
import asyncio, json, os, sys
ROOT = r'''__ROOT__'''
for p in (ROOT, ROOT + r'\apps\api'):
    if p not in sys.path:
        sys.path.insert(0, p)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.database import build_async_engine

url = os.environ['HARNESS_DB_URL']
orgs = json.loads(os.environ.get('HARNESS_ORGS', '[]'))

async def main():
    engine = build_async_engine(url)
    async with AsyncSession(engine) as db:
        for org in orgs:
            for table in ('timeseries_backfill_chunks', 'timeseries_backfill_state'):
                exists = (await db.execute(text(
                    f"SELECT to_regclass('public.{table}') IS NOT NULL"))).scalar()
                if exists:
                    await db.execute(text(
                        f"DELETE FROM {table} WHERE job_key = :k"), {"k": f"transactions:{org}"})
            ts_exists = (await db.execute(text(
                "SELECT to_regclass('public.timeseries_transactions') IS NOT NULL"))).scalar()
            if ts_exists:
                await db.execute(text(
                    "DELETE FROM timeseries_transactions WHERE org_id = :o"), {"o": org})
                await db.execute(text(
                    "DELETE FROM timeseries_backfill_chunks WHERE job_key = :k"),
                    {"k": f"transactions:{org}"})
                await db.execute(text(
                    "DELETE FROM timeseries_backfill_state WHERE job_key = :k"),
                    {"k": f"transactions:{org}"})
            await db.execute(text("DELETE FROM transactions WHERE org_id = :o"), {"o": org})
            await db.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org})
        await db.commit()
    await engine.dispose()
    print('{"cleaned": true}')

asyncio.run(main())
"""


def seed_synthetic(url: str) -> dict:
    script = SEED_SCRIPT.replace("__ROOT__", str(ROOT))
    proc = run(
        [sys.executable, "-"],
        env=py_env(url, {"HARNESS_DB_URL": url}),
        input_text=script,
        timeout=120,
    )
    return parse_json_output(proc.stdout)


def cleanup_synthetic(url: str, orgs: list[str]) -> None:
    script = CLEANUP_SCRIPT.replace("__ROOT__", str(ROOT))
    run(
        [sys.executable, "-"],
        env=py_env(url, {"HARNESS_DB_URL": url, "HARNESS_ORGS": json.dumps(orgs)}),
        input_text=script,
        timeout=120,
    )


def backfill_cli(url: str, args: list[str]) -> tuple[int, dict]:
    proc = run(
        [sys.executable, "scripts/timescale_backfill.py", *args],
        env=py_env(url),
        timeout=180,
        check=False,
    )
    if proc.returncode not in (0, 2):
        raise HarnessError(
            f"backfill CLI exited {proc.returncode}: {proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
        )
    return proc.returncode, parse_json_output(proc.stdout)


def snapshot_timescale_facts(compose: Compose, user: str, db: str, url: str) -> dict:
    version = compose.psql(user, db, "SELECT version_num FROM alembic_version;")
    tables = _lines(compose.psql(user, db, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1;"))
    extensions = _lines(compose.psql(
        user, db,
        "SELECT extname || '=' || extversion FROM pg_extension ORDER BY extname;",
    ))
    hypertables = _lines(compose.psql(
        user, db,
        "SELECT hypertable_name || '|dims=' || num_dimensions || '|compression=' || compression_enabled "
        "FROM timescaledb_information.hypertables ORDER BY 1;",
    ))
    policies = _lines(compose.psql(
        user, db,
        "SELECT proc_name || '|' || hypertable_name || '|' || schedule_interval::text "
        "FROM timescaledb_information.jobs "
        "WHERE proc_name IN ('policy_compression','policy_retention','policy_refresh_continuous_aggregate') "
        "ORDER BY proc_name;",
    ))
    caggs = _lines(compose.psql(
        user, db,
        "SELECT view_name || '|materialized_only=' || materialized_only "
        "FROM timescaledb_information.continuous_aggregates ORDER BY 1;",
    ))
    compression_columns = _lines(compose.psql(
        user, db,
        "SELECT attname || '|segmentby=' || COALESCE(segmentby_column_index::text,'') || "
        "'|orderby=' || COALESCE(orderby_column_index::text,'') "
        "FROM timescaledb_information.compression_settings "
        "WHERE hypertable_name='timeseries_transactions' "
        "ORDER BY attname;",
    ))
    primary_dim = _lines(compose.psql(
        user, db,
        "SELECT primary_dimension || '|' || primary_dimension_type "
        "FROM timescaledb_information.hypertables WHERE hypertable_name='timeseries_transactions';",
    ))
    return {
        "alembic_version": version,
        "tables": tables,
        "timeseries_tables": [t for t in tables if t.startswith("timeseries_")],
        "extensions": extensions,
        "hypertables": hypertables,
        "primary_dimension": primary_dim[0] if primary_dim else None,
        "compression_columns": compression_columns,
        "policies": policies,
        "continuous_aggregates": caggs,
    }


def stage_timescale(
    *,
    env: dict[str, str],
    env_file: Path,
    temp_dir: Path,
    project: str,
    port: int,
) -> dict:
    user = env.get("DB_USER", "aegis")
    db = env.get("DB_NAME", "aegis")
    override = temp_dir / "timescale.override.yml"
    override.write_text(
        "services:\n  postgres:\n    ports: !override\n"
        f"      - \"127.0.0.1:{port}:5432\"\n",
        encoding="ascii",
    )
    compose = Compose(project=project, env_file=env_file, override=override, with_timescale=True)
    compose.down_volumes()  # clear any stale isolated project state
    url = db_url(env, port)
    report: dict = {
        "project": project,
        "image": "timescale/timescaledb-ha:pg16",
        "profile": "docker-compose.yml + docker-compose.timescale.yml",
        "port": f"127.0.0.1:{port}",
        "base_compose_unchanged": True,
    }
    keep_orgs: list[str] = []
    try:
        report["compose_up"] = compose.up_postgres()
        report["psql_version"] = compose.psql(user, db, "SHOW server_version;")
        available = _lines(compose.psql(
            user, db,
            "SELECT name || '|available=' || default_version || '|installed=' || "
            "COALESCE(installed_version,'') FROM pg_available_extensions "
            "WHERE name IN ('timescaledb','vector','timescaledb_toolkit') ORDER BY name;",
        ))
        # Timescale HA image ships pgvector; creating the extension proves it is usable.
        vector_create = run(
            [
                "docker", "compose", "-p", project, "--env-file", str(env_file),
                "-f", str(ROOT / "docker-compose.yml"),
                "-f", str(ROOT / "docker-compose.timescale.yml"),
                "-f", str(override),
                "exec", "-T", "postgres", "psql", "-U", user, "-d", db,
                "-v", "ON_ERROR_STOP=1", "-Atc",
                "CREATE EXTENSION IF NOT EXISTS vector;",
            ],
            timeout=60,
        )
        vector_version = compose.psql(
            user, db, "SELECT extversion FROM pg_extension WHERE extname='vector';"
        )
        report["extensions_available_before"] = available
        report["pgvector_create_exit"] = vector_create.returncode
        report["pgvector_installed_version"] = vector_version or None

        # Fresh database: upgrade to head through Alembic (0010 included).
        up = run_migrate(url, ["--target", "head"])
        report["migration_upgrade"] = {
            "exit_code": up["exit_code"],
            "log_tail": up["log_tail"],
        }
        if up["exit_code"] != 0:
            raise HarnessError("alembic upgrade head failed:\n" + "\n".join(up["log"][-80:]))
        facts = snapshot_timescale_facts(compose, user, db, url)
        report["after_upgrade"] = facts
        assert facts["alembic_version"] == "0010_timescale_timeseries", facts
        assert "timeseries_transactions" in facts["tables"]
        assert "timeseries_backfill_state" in facts["tables"]
        assert "timeseries_backfill_chunks" in facts["tables"]
        assert any(h.startswith("timeseries_transactions|") for h in facts["hypertables"])
        assert any(p.startswith("policy_compression|timeseries_transactions|") for p in facts["policies"])
        assert any(p.startswith("policy_retention|timeseries_transactions|") for p in facts["policies"])
        assert any(
            p.startswith("policy_refresh_continuous_aggregate|timeseries_daily_entity_features|")
            for p in facts["policies"]
        )
        assert any(c.startswith("timeseries_daily_entity_features|") for c in facts["continuous_aggregates"])
        assert "org_id|segmentby=1|orderby=" in facts["compression_columns"], facts["compression_columns"]
        assert any(c.startswith("timestamp|segmentby=|orderby=1") for c in facts["compression_columns"]), facts["compression_columns"]
        assert facts["primary_dimension"] == "timestamp|timestamp with time zone", facts["primary_dimension"]
        report["pgvector_available_check"] = any(a.startswith("vector|") for a in available)

        # Insert one OLTP transaction to prove downgrade preserves v2 data.
        preserved = seed_synthetic(url)
        keep_orgs.extend([preserved["org_a"], preserved["org_b"]])

        # Downgrade -1 must drop only the Phase 2 objects.
        down = run_migrate(url, ["--downgrade", "-1"])
        report["migration_downgrade"] = {"exit_code": down["exit_code"], "log_tail": down["log_tail"]}
        if down["exit_code"] != 0:
            raise HarnessError(f"alembic downgrade -1 failed: {down['log_tail']}")
        down_facts = snapshot_timescale_facts(compose, user, db, url)
        jobs_after_down = compose.psql(
            user, db,
            "SELECT count(*) FROM timescaledb_information.jobs "
            "WHERE hypertable_name LIKE 'timeseries_%' OR proc_name IN "
            "('policy_compression','policy_retention','policy_refresh_continuous_aggregate');",
        )
        tx_rows_after_down = compose.psql(
            user, db, "SELECT count(*) FROM transactions;"
        )
        report["after_downgrade"] = {
            "alembic_version": down_facts["alembic_version"],
            "timeseries_tables": down_facts["timeseries_tables"],
            "hypertables": down_facts["hypertables"],
            "continuous_aggregates": down_facts["continuous_aggregates"],
            "remaining_policy_jobs": int(jobs_after_down),
            "transactions_rows_preserved": int(tx_rows_after_down),
        }
        assert down_facts["alembic_version"] == "0009_event_outbox"
        assert down_facts["timeseries_tables"] == []
        assert down_facts["hypertables"] == []
        assert down_facts["continuous_aggregates"] == []
        assert int(jobs_after_down) == 0
        assert int(tx_rows_after_down) == 8  # 7 for org A + 1 for org B

        # Re-upgrade must recreate everything cleanly.
        reup = run_migrate(url, ["--target", "head"])
        report["migration_reupgrade"] = {"exit_code": reup["exit_code"], "log_tail": reup["log_tail"]}
        if reup["exit_code"] != 0:
            raise HarnessError(f"alembic re-upgrade failed: {reup['log_tail']}")
        reup_facts = snapshot_timescale_facts(compose, user, db, url)
        assert reup_facts["alembic_version"] == "0010_timescale_timeseries"
        assert any(h.startswith("timeseries_transactions|") for h in reup_facts["hypertables"])

        # Live pytest suite (SQLite tests + live Timescale tests).
        pytest_proc = run(
            [sys.executable, "-m", "pytest", "tests/test_timescale_timeseries.py", "-q", "-p", "no:cacheprovider"],
            env=py_env(url, {"AEGIS_TEST_TIMESCALE_URL": url}),
            timeout=300,
            check=False,
        )
        summary = [line for line in (pytest_proc.stdout + pytest_proc.stderr).splitlines() if line.strip()][-3:]
        report["pytest_live"] = {
            "exit_code": pytest_proc.returncode,
            "summary": summary,
        }
        if pytest_proc.returncode != 0:
            raise HarnessError(f"pytest failed: {summary}")
        # The test downgrades/re-upgrades; ensure we are back at head.
        post_test = snapshot_timescale_facts(compose, user, db, url)
        assert post_test["alembic_version"] == "0010_timescale_timeseries"

        # Chunked, resumable backfill CLI + parity on the seeded tenants.
        org_a = preserved["org_a"]
        partial_code, partial = backfill_cli(
            url, ["--org-id", org_a, "--chunk-size", "2", "--max-chunks", "2", "--restart"]
        )
        resumed_code, resumed = backfill_cli(
            url, ["--org-id", org_a, "--chunk-size", "2"]
        )
        idem_code, idem = backfill_cli(
            url, ["--org-id", org_a, "--chunk-size", "2"]
        )
        verify_code, verify = backfill_cli(
            url, ["--org-id", org_a, "--verify-parity"]
        )
        assert partial_code == 0 and partial["backfill"]["status"] == "IN_PROGRESS", partial
        assert partial["backfill"]["rows_copied"] == 4, partial["backfill"]
        assert partial["backfill"]["chunks_processed"] == 2, partial["backfill"]
        assert partial["parity"]["match"] is False  # only 4/7 rows shadowed so far
        assert resumed_code == 0 and resumed["backfill"]["status"] == "COMPLETED", resumed
        assert resumed["backfill"]["rows_copied"] == 7, resumed["backfill"]
        assert resumed["backfill"]["chunks_processed"] == 2, resumed["backfill"]
        assert resumed["parity"]["match"] is True, resumed["parity"]["checks"]
        assert resumed["continuous_aggregate"]["match"] is True, resumed["continuous_aggregate"]
        assert resumed["continuous_aggregate"]["aggregate_rows"] == 5
        assert idem_code == 0 and idem["backfill"]["chunks_processed"] == 0, idem
        assert idem["backfill"]["rows_copied"] == 7 and idem["backfill"]["status"] == "COMPLETED"
        assert verify_code == 0 and verify["parity"]["match"] is True, verify
        assert verify["continuous_aggregate"]["match"] is True
        chunk_rows = _lines(compose.psql(
            user, db,
            "SELECT chunk_no || '|rows=' || rows_copied || '|checksum=' || left(checksum, 12) "
            f"FROM timeseries_backfill_chunks WHERE job_key = 'transactions:{org_a}' ORDER BY chunk_no;",
        ))
        tenant_b_rows = compose.psql(
            user, db,
            f"SELECT count(*) FROM timeseries_transactions WHERE org_id = '{preserved['org_b']}';",
        )
        report["backfill_and_parity"] = {
            "partial": {
                "exit_code": partial_code,
                "status": partial["backfill"]["status"],
                "rows_copied": partial["backfill"]["rows_copied"],
                "chunks_processed": partial["backfill"]["chunks_processed"],
                "parity_match": partial["parity"]["match"],
            },
            "resumed": {
                "exit_code": resumed_code,
                "status": resumed["backfill"]["status"],
                "rows_copied": resumed["backfill"]["rows_copied"],
                "chunks_processed": resumed["backfill"]["chunks_processed"],
                "last_chunk_checksum": resumed["backfill"]["last_chunk_checksum"],
                "parity_match": resumed["parity"]["match"],
                "parity_checks": resumed["parity"]["checks"],
                "totals": resumed["parity"]["totals"],
                "hourly_velocity_rows": resumed["parity"]["hourly_velocity_rows"],
                "daily_entity_feature_rows": resumed["parity"]["daily_entity_feature_rows"],
                "continuous_aggregate_match": resumed["continuous_aggregate"]["match"],
                "continuous_aggregate_rows": resumed["continuous_aggregate"]["aggregate_rows"],
            },
            "idempotent": {
                "exit_code": idem_code,
                "status": idem["backfill"]["status"],
                "chunks_processed": idem["backfill"]["chunks_processed"],
                "rows_copied": idem["backfill"]["rows_copied"],
            },
            "verify_parity": {
                "exit_code": verify_code,
                "parity_match": verify["parity"]["match"],
                "parity_checks": verify["parity"]["checks"],
                "continuous_aggregate_match": verify["continuous_aggregate"]["match"],
            },
            "chunk_log": chunk_rows,
            "second_tenant_hypertable_rows": int(tenant_b_rows),
        }
        assert int(tenant_b_rows) == 0, "backfill leaked another tenant"

        # Quick health-style status through the service against the live store.
        proc = run(
            [sys.executable, "scripts/timescale_backfill.py", "--status-only"],
            env=py_env(url),
            timeout=60,
        )
        report["service_status"] = parse_json_output(proc.stdout)["status"]
        assert report["service_status"]["available"] is True
        assert report["service_status"]["hypertable"] is True
    finally:
        if keep_orgs:
            try:
                cleanup_synthetic(url, keep_orgs)
            except Exception as exc:  # noqa: BLE001
                report["cleanup_rows_error"] = f"{type(exc).__name__}: {exc}"
        report["compose_cleanup"] = compose.down_volumes()
    return report


def stage_plain(*, env: dict[str, str], env_file: Path, temp_dir: Path, project: str, port: int) -> dict:
    user = env.get("DB_USER", "aegis")
    db = env.get("DB_NAME", "aegis")
    override = temp_dir / "plain.override.yml"
    override.write_text(
        "services:\n  postgres:\n    ports: !override\n"
        f"      - \"127.0.0.1:{port}:5432\"\n",
        encoding="ascii",
    )
    compose = Compose(project=project, env_file=env_file, override=override, with_timescale=False)
    compose.down_volumes()
    url = db_url(env, port)
    report: dict = {
        "project": project,
        "image": "pgvector/pgvector:pg16",
        "profile": "base docker-compose.yml (unchanged default)",
        "port": f"127.0.0.1:{port}",
    }
    try:
        report["compose_up"] = compose.up_postgres()
        report["psql_version"] = compose.psql(user, db, "SHOW server_version;")
        available = _lines(compose.psql(
            user, db,
            "SELECT name FROM pg_available_extensions "
            "WHERE name IN ('timescaledb','vector') ORDER BY name;",
        ))
        report["extensions_available"] = available
        assert "vector" in available
        assert "timescaledb" not in available
        up = run_migrate(url, ["--target", "head"])
        report["migration_upgrade"] = {"exit_code": up["exit_code"], "log_tail": up["log_tail"]}
        if up["exit_code"] != 0:
            raise HarnessError(f"plain PG migration failed: {up['log_tail']}")
        version = compose.psql(user, db, "SELECT version_num FROM alembic_version;")
        tables = _lines(compose.psql(
            user, db, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1;"
        ))
        report["after_upgrade"] = {
            "alembic_version": version,
            "table_count": len(tables),
            "tables": tables,
            "timeseries_tables": [t for t in tables if t.startswith("timeseries_")],
        }
        assert version == "0010_timescale_timeseries"
        assert report["after_upgrade"]["timeseries_tables"] == []
        assert "transactions" in tables
        down = run_migrate(url, ["--downgrade", "-1"])
        version_down = compose.psql(user, db, "SELECT version_num FROM alembic_version;")
        reup = run_migrate(url, ["--target", "head"])
        version_up = compose.psql(user, db, "SELECT version_num FROM alembic_version;")
        report["migration_reversibility"] = {
            "downgrade_exit": down["exit_code"],
            "version_after_downgrade": version_down,
            "reupgrade_exit": reup["exit_code"],
            "version_after_reupgrade": version_up,
        }
        assert down["exit_code"] == 0 and version_down == "0009_event_outbox"
        assert reup["exit_code"] == 0 and version_up == "0010_timescale_timeseries"
    finally:
        report["compose_cleanup"] = compose.down_volumes()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, help="Temp env file with DB_USER/DB_PASSWORD/DB_NAME")
    parser.add_argument("--project", default="aegis_p2_verify")
    parser.add_argument("--plain-project", default="aegis_p2_plain")
    parser.add_argument("--timescale-port", type=int, default=55433)
    parser.add_argument("--plain-port", type=int, default=55434)
    parser.add_argument("--report", default=None, help="Write JSON report to this path")
    parser.add_argument("--temp-dir", default=None)
    args = parser.parse_args()

    env_file = Path(args.env_file).resolve()
    env = parse_env_file(env_file)
    for key in ("DB_USER", "DB_PASSWORD", "DB_NAME"):
        if not env.get(key):
            raise SystemExit(f"env file is missing required key: {key}")
    temp_dir = Path(args.temp_dir).resolve() if args.temp_dir else env_file.parent
    temp_dir.mkdir(parents=True, exist_ok=True)

    started_at = now_iso()
    t0 = time.monotonic()
    report = {
        "phase": "2-timescaledb",
        "started_at": started_at,
        "host": "windows-local-docker-desktop",
        "synthetic_data_only": True,
    }
    # Run the Timescale stage first: compose container_name values are fixed, so the
    # two projects must not be up at the same time.
    report["timescale_profile"] = stage_timescale(
        env=env,
        env_file=env_file,
        temp_dir=temp_dir,
        project=args.project,
        port=args.timescale_port,
    )
    report["plain_postgres_profile"] = stage_plain(
        env=env,
        env_file=env_file,
        temp_dir=temp_dir,
        project=args.plain_project,
        port=args.plain_port,
    )
    report["finished_at"] = now_iso()
    report["duration_sec"] = round(time.monotonic() - t0, 1)
    report["result"] = "PASS"

    text = json.dumps(report, indent=2)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except HarnessError as exc:
        print(f"HARNESS FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
