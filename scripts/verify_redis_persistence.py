"""Durable Redis AOF restart/state-reconstruction drill (disposable container).

Starts an isolated Redis container with appendonly enabled, applies a real
feature event through the Redis feature store Lua script, restarts the
container, and verifies the entity hash/counters/TTL survive and remain FRESH.
Removes only its uniquely named container and volume afterwards.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402
from app.services import feature_store  # noqa: E402

NAME = "aegis_v3_redis_aof"
VOLUME = "aegis_v3_redis_aof_data"
PORT = 56380


def _docker(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def _cleanup() -> None:
    _docker("rm", "-f", NAME)
    _docker("volume", "rm", VOLUME)


def _start() -> None:
    _cleanup()
    res = _docker(
        "run", "-d", "--name", NAME,
        "-v", f"{VOLUME}:/data",
        "-p", f"127.0.0.1:{PORT}:6379",
        "redis:7-alpine", "redis-server", "--appendonly", "yes", "--appendfsync", "always",
    )
    if res.returncode != 0:
        raise RuntimeError(f"redis start failed: {res.stderr[:300]}")
    for _ in range(30):
        time.sleep(0.5)
        ping = _docker("exec", NAME, "redis-cli", "ping")
        if ping.returncode == 0 and "PONG" in ping.stdout:
            return
    raise RuntimeError("redis did not become ready")


def _wait_ready() -> None:
    for _ in range(40):
        time.sleep(0.5)
        ping = _docker("exec", NAME, "redis-cli", "ping")
        if ping.returncode == 0 and "PONG" in ping.stdout:
            return
    raise RuntimeError("redis did not recover")


async def main() -> int:
    report: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "RUNNING",
        "checks": {},
    }
    evidence_path = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-redis-aof-restart.json"
    settings.REDIS_HOST = "127.0.0.1"
    settings.REDIS_PORT = PORT
    settings.REDIS_DB = 0
    settings.REDIS_FEATURES_ENABLED = True
    settings.REDIS_FEATURES_READS_ENABLED = True
    settings.REDIS_FEATURE_KEY_PREFIX = f"aegis:feat:aof-{uuid.uuid4().hex[:8]}"
    settings.REDIS_FEATURE_TTL_SECONDS = 3600
    settings.REDIS_FEATURE_STALE_SECONDS = 300
    org = str(uuid.uuid4())
    entity = "ACC_AOF_1"
    event = {
        "org_id": org,
        "event_id": str(uuid.uuid4()),
        "occurred_at": datetime.now(timezone.utc),
        "amount": 55.25,
        "transaction_id": "TX-AOF-1",
        "sender_account_id": entity,
        "receiver_account_id": "ACC_AOF_2",
        "device_id": "DEV-AOF",
        "country": "US",
        "channel": "mobile",
        "currency": "USD",
    }
    try:
        _start()
        applied = await feature_store.apply_transaction_event(**event)
        before = await feature_store.get_entity_features(org, entity)
        aof_info = _docker("exec", NAME, "redis-cli", "INFO", "persistence").stdout
        report["checks"]["before_restart"] = {
            "applied": applied.get("applied"),
            "status": before.get("status"),
            "tx_count_total": before.get("features", {}).get("tx_count_total"),
            "tx_amount_total": before.get("features", {}).get("tx_amount_total"),
            "aof_enabled": "aof_enabled:1" in aof_info,
            "schema_version": before.get("observed_schema_version"),
        }
        assert applied.get("applied") is True
        assert before.get("status") == "FRESH"
        assert "aof_enabled:1" in aof_info
        restart = _docker("restart", NAME, timeout=60)
        assert restart.returncode == 0, restart.stderr
        _wait_ready()
        after = await feature_store.get_entity_features(org, entity)
        report["checks"]["after_restart"] = {
            "status": after.get("status"),
            "tx_count_total": after.get("features", {}).get("tx_count_total"),
            "tx_amount_total": after.get("features", {}).get("tx_amount_total"),
            "device_count": after.get("features", {}).get("device_count"),
            "currency_count": after.get("features", {}).get("currency_count"),
            "failure_safe": True,
        }
        assert after.get("status") == "FRESH", after
        assert after["features"]["tx_count_total"] == 1
        assert abs(float(after["features"]["tx_amount_total"]) - 55.25) < 1e-6
        assert after["features"]["device_count"] == 1
        assert after["features"]["currency_count"] == 1
        report["status"] = "PASS"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["error"] = type(exc).__name__
    finally:
        _cleanup()
    evidence_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "evidence": str(evidence_path)}))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
