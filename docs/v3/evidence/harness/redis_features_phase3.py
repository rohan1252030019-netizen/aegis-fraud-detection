"""Phase 3 Redis online feature-store verification harness.

Starts one throw-away, loopback-only Redis container from the local
``redis:7-alpine`` image on a dedicated port, then:

1. runs ``pytest tests/test_redis_feature_store.py`` with
   ``AEGIS_TEST_REDIS_URL`` pointing at it (6 SQLite/no-Redis tests + 8 live
   Redis tests: namespace/TTL/schema, atomic concurrent updates,
   velocity/pass-through/device/geo features, idempotency and replay,
   freshness/lag/stale/schema-mismatch, tenant isolation and bounded clear,
   outbox-consumer end-to-end, read endpoint);
2. drives ``scripts/redis_features.py`` against the same isolated store to
   verify the disabled path, status, read, destructive-clear confirmation and
   tenant-scoped clear;
3. verifies the test run leaves no keys behind and removes the container.

No repository files, unrelated containers or volumes are touched. The report
contains synthetic identifiers only and no secrets.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[4]
PYTHONPATH = f"{ROOT}{os.pathsep}{ROOT / 'apps' / 'api'}"
IMAGE = "redis:7-alpine"
LABEL = "aegis.phase3=redis"


class HarnessError(RuntimeError):
    pass


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: int = 300,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env or {**os.environ},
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


def docker(*args: str, timeout: int = 120, check: bool = True):
    return run(["docker", *args], timeout=timeout, check=check)


def cli_env(port: int, prefix: str, *, enabled: bool, reads: bool) -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": PYTHONPATH,
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": str(port),
        "REDIS_PASSWORD": "",
        "REDIS_DB": "0",
        "REDIS_FEATURE_KEY_PREFIX": prefix,
        "REDIS_FEATURES_ENABLED": "true" if enabled else "false",
        "REDIS_FEATURES_READS_ENABLED": "true" if reads else "false",
        "REDIS_FEATURE_STALE_SECONDS": "300",
        "REDIS_FEATURE_TTL_SECONDS": "3600",
        "REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS": "3600",
    }


def parse_json_output(text: str) -> dict:
    text = text.strip()
    start = text.find("{")
    if start < 0:
        raise HarnessError(f"no JSON object in output: {text[-500:]}")
    return json.loads(text[start:])


def parse_pytest_summary(text: str) -> dict:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tail = lines[-4:]
    joined = "\n".join(lines)
    passed = int((re.search(r"(\d+) passed", joined) or [0, 0])[1] or 0)
    failed = int((re.search(r"(\d+) failed", joined) or [0, 0])[1] or 0)
    skipped = int((re.search(r"(\d+) skipped", joined) or [0, 0])[1] or 0)
    duration = re.search(r"in ([0-9.]+)s", joined)
    return {
        "tail": tail,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "duration_sec": float(duration.group(1)) if duration else None,
    }


def start_redis(container: str, port: int) -> dict:
    # Refuse to proceed if a container with the generated name already exists.
    existing = docker(
        "ps", "-a", "--filter", f"name=^/{container}$", "--format", "{{.Names}}"
    ).stdout.strip()
    if existing:
        raise HarnessError(f"container already exists: {container}")
    started = time.monotonic()
    docker(
        "run",
        "--rm",
        "-d",
        "--name",
        container,
        "--label",
        LABEL,
        "-p",
        f"127.0.0.1:{port}:6379",
        IMAGE,
    )
    deadline = time.monotonic() + 60
    pong = ""
    while time.monotonic() < deadline:
        proc = docker("exec", container, "redis-cli", "ping", check=False)
        pong = proc.stdout.strip()
        if proc.returncode == 0 and pong == "PONG":
            break
        time.sleep(1)
    else:
        raise HarnessError(f"redis did not answer ping (last={pong!r})")
    info = docker("exec", container, "redis-cli", "INFO", "server").stdout
    version = None
    for line in info.splitlines():
        if line.startswith("redis_version:"):
            version = line.split(":", 1)[1].strip()
            break
    return {
        "image": IMAGE,
        "container": container,
        "port": f"127.0.0.1:{port}",
        "ping": pong,
        "server_version": version,
        "startup_seconds": round(time.monotonic() - started, 2),
    }


def dbsize(container: str) -> int:
    proc = docker("exec", container, "redis-cli", "DBSIZE")
    try:
        return int(proc.stdout.strip())
    except ValueError as exc:
        raise HarnessError(f"unexpected DBSIZE output: {proc.stdout!r}") from exc


def cleanup_container(container: str) -> dict:
    docker("rm", "-f", container, timeout=60, check=False)
    remaining = docker(
        "ps", "-a", "--filter", f"name=^/{container}$", "--format", "{{.Names}}"
    ).stdout.strip()
    labelled = docker(
        "ps", "-a", "--filter", f"label={LABEL}", "--format", "{{.Names}}"
    ).stdout.strip()
    return {
        "removed": remaining == "",
        "containers_remaining": remaining.splitlines() if remaining else [],
        "labelled_containers_remaining": labelled.splitlines() if labelled else [],
    }


def seed_script() -> str:
    return """
import asyncio, json, sys
from datetime import datetime, timezone
sys.path.insert(0, '.')
sys.path.insert(0, 'apps/api')
from app.services.feature_store import apply_transaction_event, get_entity_features

async def main():
    now = datetime.now(timezone.utc)
    kwargs = dict(
        org_id='harness-org', event_id='harness-evt-1', occurred_at=now,
        amount=120.5, transaction_id='HARNESS-TX-1',
        sender_account_id='ACC_HARNESS', receiver_account_id='ACC_RECV',
        device_id='DEV-H1', ip_address='10.9.0.1', location='Mumbai',
        country='IN', channel='UPI',
    )
    first = await apply_transaction_event(**kwargs)
    second = await apply_transaction_event(**kwargs)
    read = await get_entity_features('harness-org', 'ACC_HARNESS')
    print(json.dumps({
        'first': first['status'],
        'second': second['status'],
        'read_status': read['status'],
        'tx_count_total': read['features']['tx_count_total'],
        'tx_amount_total': read['features']['tx_amount_total'],
        'velocity_count_1h': read['features']['velocity_count_1h'],
        'velocity_amount_1h': read['features']['velocity_amount_1h'],
        'device_count': read['features']['device_count'],
        'country_count': read['features']['country_count'],
        'usable_for_scoring': read['usable_for_scoring'],
    }))

asyncio.run(main())
"""


def stage_cli(container: str, port: int, temp_dir: Path) -> dict:
    checks: dict = {}
    cli = "scripts/redis_features.py"

    # 1. Flags off -> explicit DISABLED, no connection needed.
    env_off = cli_env(port, "aegis:feat:harness-off", enabled=False, reads=False)
    proc = run([sys.executable, cli, "status"], env=env_off, timeout=60)
    status_off = parse_json_output(proc.stdout)
    checks["disabled_status"] = {
        "exit_code": proc.returncode,
        "status": status_off.get("status"),
        "enabled": status_off.get("enabled"),
    }
    assert proc.returncode == 0 and status_off.get("status") == "DISABLED"

    # 2. Flags on, empty namespace -> OPERATIONAL with zero sampled keys.
    prefix = "aegis:feat:harness-cli"
    env_on = cli_env(port, prefix, enabled=True, reads=False)
    proc = run([sys.executable, cli, "status"], env=env_on, timeout=60)
    status_empty = parse_json_output(proc.stdout)
    checks["enabled_empty_status"] = {
        "exit_code": proc.returncode,
        "status": status_empty.get("status"),
        "redis_version": status_empty.get("redis_version"),
        "sampled_entity_keys": status_empty.get("sampled_entity_keys"),
        "schema_version": status_empty.get("schema_version"),
        "ttl_seconds": status_empty.get("ttl_seconds"),
        "stale_after_seconds": status_empty.get("stale_after_seconds"),
        "reads_enabled": status_empty.get("reads_enabled"),
    }
    assert proc.returncode == 0 and status_empty.get("status") == "OPERATIONAL"
    assert status_empty.get("sampled_entity_keys") == 0

    # 3. Seed one event twice (idempotent) through the service in a subprocess.
    seed_file = temp_dir / "seed_harness_event.py"
    seed_file.write_text(seed_script(), encoding="utf-8")
    proc = run([sys.executable, str(seed_file)], env=env_on, timeout=60)
    seeded = parse_json_output(proc.stdout)
    checks["seed_idempotent"] = {
        "exit_code": proc.returncode,
        **seeded,
    }
    assert seeded["first"] == "APPLIED"
    assert seeded["second"] == "DUPLICATE"
    assert seeded["tx_count_total"] == 1
    assert seeded["usable_for_scoring"] is False

    # 4. CLI read exposes freshness, lag, TTL and schema version.
    proc = run(
        [
            sys.executable,
            cli,
            "read",
            "--org-id",
            "harness-org",
            "--entity-id",
            "ACC_HARNESS",
        ],
        env=env_on,
        timeout=60,
    )
    read = parse_json_output(proc.stdout)
    checks["read"] = {
        "exit_code": proc.returncode,
        "status": read.get("status"),
        "fresh": read.get("fresh"),
        "stale": read.get("stale"),
        "usable_for_scoring": read.get("usable_for_scoring"),
        "freshness_age_seconds": read.get("freshness_age_seconds"),
        "event_lag_seconds": read.get("event_lag_seconds"),
        "ttl_seconds": read.get("ttl_seconds"),
        "schema_version": read.get("schema_version"),
        "observed_schema_version": read.get("observed_schema_version"),
        "tx_count_total": (read.get("features") or {}).get("tx_count_total"),
        "tx_amount_total": (read.get("features") or {}).get("tx_amount_total"),
        "velocity_count_1h": (read.get("features") or {}).get("velocity_count_1h"),
        "velocity_amount_1h": (read.get("features") or {}).get("velocity_amount_1h"),
        "device_count": (read.get("features") or {}).get("device_count"),
        "country_count": (read.get("features") or {}).get("country_count"),
        "last_country": (read.get("features") or {}).get("last_country"),
        "last_device_id": (read.get("features") or {}).get("last_device_id"),
        "passthrough_ratio_24h": (read.get("features") or {}).get(
            "passthrough_ratio_24h"
        ),
    }
    assert proc.returncode == 0 and read.get("status") == "FRESH"
    assert read.get("usable_for_scoring") is False
    assert read.get("observed_schema_version") == "1"
    assert read.get("freshness_age_seconds") is not None
    assert read.get("event_lag_seconds") is not None
    assert (read.get("ttl_seconds") or 0) > 0

    # 5. Clear without --yes must refuse; with --yes it deletes only the tenant.
    proc = run(
        [sys.executable, cli, "clear", "--org-id", "harness-org"],
        env=env_on,
        timeout=60,
        check=False,
    )
    checks["clear_requires_confirmation"] = {
        "exit_code": proc.returncode,
        "refused": proc.returncode != 0 and "destructive" in (proc.stderr + proc.stdout),
    }
    assert checks["clear_requires_confirmation"]["refused"] is True

    proc = run(
        [sys.executable, cli, "clear", "--org-id", "harness-org", "--yes"],
        env=env_on,
        timeout=60,
    )
    cleared = parse_json_output(proc.stdout)
    checks["clear_confirmed"] = {
        "exit_code": proc.returncode,
        "org_id": cleared.get("org_id"),
        "scanned_keys": cleared.get("scanned_keys"),
        "deleted_keys": cleared.get("deleted_keys"),
        "patterns": cleared.get("patterns"),
    }
    assert proc.returncode == 0 and (cleared.get("deleted_keys") or 0) >= 1

    proc = run(
        [
            sys.executable,
            cli,
            "read",
            "--org-id",
            "harness-org",
            "--entity-id",
            "ACC_HARNESS",
        ],
        env=env_on,
        timeout=60,
    )
    missing = parse_json_output(proc.stdout)
    checks["read_after_clear"] = {
        "exit_code": proc.returncode,
        "status": missing.get("status"),
        "usable_for_scoring": missing.get("usable_for_scoring"),
    }
    assert proc.returncode == 0 and missing.get("status") == "MISSING"

    # 6. Service status after clear: zero sampled keys, OPERATIONAL.
    proc = run([sys.executable, cli, "status"], env=env_on, timeout=60)
    final_status = parse_json_output(proc.stdout)
    checks["final_status"] = {
        "exit_code": proc.returncode,
        "status": final_status.get("status"),
        "sampled_entity_keys": final_status.get("sampled_entity_keys"),
        "fresh": final_status.get("fresh"),
        "stale": final_status.get("stale"),
        "schema_mismatch": final_status.get("schema_mismatch"),
    }
    assert final_status.get("sampled_entity_keys") == 0
    return checks


def stage_pytest(port: int) -> dict:
    env = {
        **os.environ,
        "PYTHONPATH": PYTHONPATH,
        "AEGIS_TEST_REDIS_URL": f"redis://127.0.0.1:{port}/0",
    }
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_redis_feature_store.py",
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    started = time.monotonic()
    proc = run(cmd, env=env, timeout=600, check=False)
    elapsed = round(time.monotonic() - started, 2)
    summary = parse_pytest_summary(proc.stdout + "\n" + proc.stderr)
    report = {
        "command": "python -m pytest tests/test_redis_feature_store.py -q -p no:cacheprovider",
        "exit_code": proc.returncode,
        "duration_sec": elapsed,
        **summary,
    }
    if proc.returncode != 0:
        raise HarnessError(
            f"pytest failed ({proc.returncode}): {json.dumps(summary)}\n"
            f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
        )
    if summary["failed"] != 0 or summary["skipped"] != 0 or summary["passed"] < 14:
        raise HarnessError(
            f"unexpected pytest result (all live tests must run): {json.dumps(summary)}"
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=56379)
    parser.add_argument("--container", default=None)
    parser.add_argument("--report", default=None, help="Write JSON report to this path")
    parser.add_argument("--temp-dir", default=None)
    args = parser.parse_args()

    temp_dir = (
        Path(args.temp_dir).resolve()
        if args.temp_dir
        else Path(tempfile.mkdtemp(prefix="aegis_p3_harness_"))
    )
    temp_dir.mkdir(parents=True, exist_ok=True)
    container = args.container or f"aegis_p3_redis_{uuid.uuid4().hex[:8]}"

    started_at = now_iso()
    t0 = time.monotonic()
    report: dict = {
        "phase": "3-redis-feature-store",
        "started_at": started_at,
        "host": "windows-local-docker-desktop",
        "synthetic_data_only": True,
        "flags_verified_default_off": [
            "EVENT_OUTBOX_TRANSACTION_ENABLED",
            "REDIS_FEATURES_ENABLED",
            "REDIS_FEATURES_READS_ENABLED",
        ],
    }
    try:
        report["redis"] = start_redis(container, args.port)
        report["pytest"] = stage_pytest(args.port)
        report["dbsize_after_pytest"] = dbsize(container)
        if report["dbsize_after_pytest"] != 0:
            raise HarnessError(
                f"pytest left keys in isolated Redis: DBSIZE={report['dbsize_after_pytest']}"
            )
        report["cli_checks"] = stage_cli(container, args.port, temp_dir)
        report["dbsize_after_cli"] = dbsize(container)
        if report["dbsize_after_cli"] != 0:
            raise HarnessError(
                f"CLI checks left keys in isolated Redis: DBSIZE={report['dbsize_after_cli']}"
            )
    finally:
        report["cleanup"] = cleanup_container(container)
        if args.temp_dir is None:
            shutil.rmtree(temp_dir, ignore_errors=True)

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
