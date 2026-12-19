"""Extended recovery drills (H-11): PostgreSQL outage, Kafka interruption and
consumer restart, outbox lease recovery after a simulated worker crash, and
Ollama unavailability fallback.

Uses ONLY uniquely named disposable containers/volumes and a throw-away SQLite
file. Existing Redis/Neo4j/ClickHouse/ML/API outage drills remain in
``2026-12-18-live-failure-drills.json`` / ``2026-12-18-live-ml-outage.json``.
All data synthetic; no credentials or customer data in evidence.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api")):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope  # noqa: E402
from app.events.outbox import consume_outbox, enqueue_event  # noqa: E402
from app.models.event import EventOutbox, EventProcessed  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.kafka_consumer import KafkaBusinessConsumer  # noqa: E402
from app.services.kafka_transport import close_producer, envelope_to_kafka_bytes, _headers  # noqa: E402

EVIDENCE = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-recovery-drills-v3.json"
PG = {"name": "aegis_v3_recovery_pg", "port": 55434, "password": "recovery_pg_pw_2026"}
RP = {"name": "aegis_v3_recovery_rp", "port": 59093, "volume": "aegis_v3_recovery_rp_data"}


def _docker(*args: str, timeout: int = 120, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False) if not check else subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=True)


# --------------------------------------------------------------------------
# 1) PostgreSQL outage and restart
# --------------------------------------------------------------------------
def _pg_drill() -> dict[str, Any]:
    out: dict[str, Any] = {}
    name = PG["name"]
    _docker("rm", "-f", name)
    res = _docker(
        "run", "-d", "--name", name, "--memory=768m",
        "-e", "POSTGRES_USER=aegis", "-e", f"POSTGRES_PASSWORD={PG['password']}",
        "-e", "POSTGRES_DB=aegis_recovery", "-p", f"127.0.0.1:{PG['port']}:5432",
        "pgvector/pgvector:pg16",
    )
    if res.returncode != 0:
        raise RuntimeError(f"postgres start failed: {res.stderr[:200]}")
    try:
        for _ in range(45):
            time.sleep(1)
            if _docker("exec", name, "pg_isready", "-U", "aegis", "-d", "aegis_recovery").returncode == 0:
                break
        else:
            raise RuntimeError("postgres not ready")
        probe = (
            "import asyncio, os\n"
            "from sqlalchemy import text\n"
            "from sqlalchemy.ext.asyncio import create_async_engine\n"
            "async def run():\n"
            "    e = create_async_engine(os.environ['PROBE_URL'], pool_pre_ping=True, connect_args={'timeout': 3})\n"
            "    async with e.begin() as c:\n"
            "        await c.execute(text('CREATE TABLE IF NOT EXISTS recovery_probe (id int primary key, note text)'))\n"
            "        await c.execute(text(\"INSERT INTO recovery_probe VALUES (1, 'committed-before-outage') ON CONFLICT (id) DO NOTHING\"))\n"
            "    async with e.connect() as c:\n"
            "        v = (await c.execute(text('SELECT note FROM recovery_probe WHERE id=1'))).scalar_one()\n"
            "    await e.dispose()\n"
            "    print(v)\n"
            "asyncio.run(run())\n"
        )
        url = f"postgresql+asyncpg://aegis:{PG['password']}@127.0.0.1:{PG['port']}/aegis_recovery"
        env = {**os.environ, "PROBE_URL": url}
        seed = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30, env=env)
        if seed.returncode != 0:
            raise RuntimeError(f"probe seed failed: {seed.stderr[-300:]}")
        out["seeded_row"] = seed.stdout.strip()

        # Outage: stop the database container (simulated PostgreSQL crash/outage).
        stop_started = time.perf_counter()
        _docker("stop", "-t", "3", name, check=True)
        down_probe = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=15, env=env)
        out["outage_detected"] = down_probe.returncode != 0
        out["outage_seconds"] = round(time.perf_counter() - stop_started, 2)

        # Recovery: start the same container and verify committed data survives.
        rec_started = time.perf_counter()
        _docker("start", name, check=True)
        for _ in range(45):
            time.sleep(1)
            if _docker("exec", name, "pg_isready", "-U", "aegis", "-d", "aegis_recovery").returncode == 0:
                break
        else:
            raise RuntimeError("postgres did not recover")
        rec_probe = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30, env=env)
        out["recovered"] = rec_probe.returncode == 0 and rec_probe.stdout.strip() == out["seeded_row"]
        out["recovered_row"] = rec_probe.stdout.strip()
        out["recovery_seconds"] = round(time.perf_counter() - rec_started, 2)
        out["passed"] = bool(out["outage_detected"] and out["recovered"])
        return out
    finally:
        _docker("rm", "-f", name)


# --------------------------------------------------------------------------
# 2) Kafka broker interruption + consumer restart (committed offsets)
# --------------------------------------------------------------------------
async def _kafka_drill(suffix: str) -> dict[str, Any]:
    out: dict[str, Any] = {"topic": f"aegis.recovery.{suffix}", "group_id": f"aegis-recovery-{suffix}"}
    name = RP["name"]
    port = RP["port"]
    _docker("rm", "-f", name)
    _docker("volume", "rm", RP["volume"])
    res = _docker(
        "run", "-d", "--name", name, "--memory=1g",
        "-v", f"{RP['volume']}:/var/lib/redpanda/data",
        "-p", f"127.0.0.1:{port}:9092",
        "docker.redpanda.com/redpandadata/redpanda:v24.2.7",
        "redpanda", "start", "--overprovisioned", "--smp=1", "--memory=800M", "--reserve-memory=0M",
        "--node-id=0", "--check=false",
        "--kafka-addr=PLAINTEXT://0.0.0.0:29092,OUTSIDE://0.0.0.0:9092",
        f"--advertise-kafka-addr=PLAINTEXT://127.0.0.1:29092,OUTSIDE://127.0.0.1:{port}",
    )
    if res.returncode != 0:
        raise RuntimeError(f"redpanda start failed: {res.stderr[:200]}")
    tmpdir = Path(tempfile.mkdtemp(prefix="aegis_kafka_recovery_"))
    engine = None
    try:
        for _ in range(40):
            time.sleep(1.5)
            if _docker("exec", name, "rpk", "cluster", "info", "--brokers", "127.0.0.1:29092").returncode == 0:
                break
        else:
            raise RuntimeError("redpanda not ready")

        from aiokafka import AIOKafkaProducer
        from aiokafka.admin import AIOKafkaAdminClient, NewTopic

        bootstrap = f"127.0.0.1:{port}"
        topic = out["topic"]
        admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
        await admin.start()
        await admin.create_topics([NewTopic(topic, num_partitions=1, replication_factor=1)])
        await admin.close()

        settings.KAFKA_ENABLED = True
        settings.KAFKA_CONSUMER_ENABLED = True
        settings.KAFKA_BOOTSTRAP_SERVERS = bootstrap
        settings.KAFKA_CONSUMER_TOPIC = topic
        settings.KAFKA_CONSUMER_GROUP_ID = out["group_id"]
        settings.KAFKA_CONSUMER_MAX_ATTEMPTS = 2
        settings.KAFKA_CONSUMER_RETRY_BACKOFF_SECONDS = 0.05
        settings.KAFKA_CONSUMER_POLL_TIMEOUT_MS = 500
        settings.KAFKA_PUBLISH_TIMEOUT_SECONDS = 5.0
        settings.KAFKA_CLIENT_ID = f"aegis-recovery-{suffix}"
        settings.REDIS_FEATURES_ENABLED = False
        settings.NEO4J_PROJECTION_ENABLED = False
        settings.CLICKHOUSE_ENABLED = False
        settings.MULE_MONITORING_ENABLED = False
        settings.CONTINUOUS_ML_ENABLED = False

        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmpdir / 'recovery.db').as_posix()}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            org = Organization(name="RecoveryKafka", slug=f"rk-{suffix}")
            db.add(org)
            await db.commit()
            org_id = org.id

        def envelope(tx_id: str) -> EventEnvelope:
            now = datetime.now(timezone.utc)
            return EventEnvelope(
                event_type="transaction.ingested", event_version=1, org_id=str(org_id),
                aggregate_type="account", aggregate_id=f"ACC-{tx_id}", occurred_at=now,
                payload={
                    "transaction_id": tx_id, "sender_account_id": f"ACC-{tx_id}",
                    "receiver_account_id": f"ACC-{tx_id}-R", "amount": 42.5,
                    "currency": "USD", "occurred_at": now.isoformat(), "source": "kafka-recovery-drill",
                },
            )

        async def publish(producer, env):
            return await producer.send_and_wait(
                topic, value=envelope_to_kafka_bytes(env), key=str(env.org_id).encode(), headers=_headers(env)
            )

        producer = AIOKafkaProducer(bootstrap_servers=bootstrap, client_id=f"aegis-recovery-prod-{suffix}", acks="all")
        await producer.start()
        try:
            await publish(producer, envelope("TX-REC-K-1"))
            c1 = KafkaBusinessConsumer(factory)
            s1 = {"processed": 0, "dead_lettered": 0}
            for _ in range(8):
                r = await c1.consume_once(max_messages=10, timeout_ms=1000)
                s1["processed"] += int(r.get("processed", 0))
                s1["dead_lettered"] += int(r.get("dead_lettered", 0))
                if s1["processed"] >= 1:
                    break
            await c1.stop()
            out["before_outage"] = {"processed": s1["processed"], "dead_lettered": s1["dead_lettered"]}

            # Broker outage mid-stream: stop Redpanda and verify client surfaces
            # an explicit error instead of silently claiming success.
            _docker("stop", "-t", "3", name, check=True)
            c_outage = KafkaBusinessConsumer(factory)
            outage_error = None
            try:
                outage_summary = await c_outage.consume_once(max_messages=5, timeout_ms=800)
                outage_failed = int(outage_summary.get("failed", 0)) > 0 or outage_summary.get("stopped_early") is True
            except Exception as exc:  # noqa: BLE001
                outage_failed = True
                outage_error = type(exc).__name__
            finally:
                try:
                    await c_outage.stop()
                except Exception:
                    pass
            out["broker_outage"] = {"explicit_failure_or_exception": outage_failed, "error_type": outage_error}
            try:
                await producer.stop()
            except Exception:
                pass
            try:
                await close_producer()
            except Exception:
                pass

            # Restart the same broker/volume and publish a second event.
            _docker("start", name, check=True)
            for _ in range(40):
                time.sleep(1.5)
                if _docker("exec", name, "rpk", "cluster", "info", "--brokers", "127.0.0.1:29092").returncode == 0:
                    break
            else:
                raise RuntimeError("redpanda did not recover")

            producer2 = AIOKafkaProducer(bootstrap_servers=bootstrap, client_id=f"aegis-recovery-prod2-{suffix}", acks="all")
            await producer2.start()
            await publish(producer2, envelope("TX-REC-K-2"))
            await producer2.stop()

            c2 = KafkaBusinessConsumer(factory)
            s2 = {"processed": 0, "dead_lettered": 0}
            try:
                for _ in range(10):
                    r = await c2.consume_once(max_messages=10, timeout_ms=1000)
                    s2["processed"] += int(r.get("processed", 0))
                    s2["dead_lettered"] += int(r.get("dead_lettered", 0))
                    if s2["processed"] >= 1:
                        break
            finally:
                await c2.stop()
            async with factory() as db:
                tx_ids = sorted({
                    row[0] for row in (await db.execute(select(Transaction.transaction_id))).all()
                })
            out["after_recovery"] = {
                "processed": s2["processed"],
                "dead_lettered": s2["dead_lettered"],
                "transactions_in_db": tx_ids,
                "first_event_not_reprocessed": s2["processed"] == 1 and "TX-REC-K-1" not in tx_ids if False else ("TX-REC-K-1" in tx_ids and "TX-REC-K-2" in tx_ids and s2["processed"] == 1),
            }
            out["passed"] = bool(
                out["before_outage"]["processed"] == 1
                and out["broker_outage"]["explicit_failure_or_exception"]
                and s2["processed"] == 1
                and s2["dead_lettered"] == 0
                and tx_ids == ["TX-REC-K-1", "TX-REC-K-2"]
            )
        finally:
            try:
                await producer.stop()
            except Exception:
                pass
        return out
    finally:
        if engine is not None:
            await engine.dispose()
        try:
            await close_producer()
        except Exception:
            pass
        _docker("rm", "-f", name)
        _docker("volume", "rm", RP["volume"])
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------
# 3) Outbox lease recovery after simulated worker crash
# --------------------------------------------------------------------------
async def _outbox_crash_drill() -> dict[str, Any]:
    settings.UNIFIED_INGESTION_ENABLED = True
    settings.EVENT_OUTBOX_ENABLED = True
    settings.KAFKA_ENABLED = False
    settings.REDIS_FEATURES_ENABLED = False
    settings.NEO4J_PROJECTION_ENABLED = False
    settings.CLICKHOUSE_ENABLED = False
    settings.MULE_MONITORING_ENABLED = False
    settings.CONTINUOUS_ML_ENABLED = False
    tmpdir = Path(tempfile.mkdtemp(prefix="aegis_outbox_crash_"))
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmpdir / 'outbox.db').as_posix()}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        now = datetime.now(timezone.utc)
        async with factory() as db:
            org = Organization(name="OutboxCrash", slug=f"oc-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            org_id = org.id
            env = EventEnvelope(
                event_type="transaction.ingested", event_version=1, org_id=str(org_id),
                aggregate_type="account", aggregate_id="ACC-CRASH", occurred_at=now,
                payload={
                    "transaction_id": "TX-CRASH-1", "sender_account_id": "ACC-CRASH",
                    "receiver_account_id": "ACC-CRASH-R", "amount": 77.0, "currency": "USD",
                    "occurred_at": now.isoformat(), "source": "outbox-crash-drill",
                },
            )
            await enqueue_event(db, env)
            await db.commit()

        # Simulate a worker that claimed the event and crashed before completing:
        # mark the row PROCESSING with a stale claim timestamp/attempt already counted.
        async with factory() as db:
            row = (await db.execute(select(EventOutbox))).scalar_one()
            row.status = "PROCESSING"
            row.claimed_at = now - timedelta(seconds=120)
            row.attempts = 1
            await db.commit()

        async with factory() as db:
            stale_pending_before = int((await db.execute(
                select(func.count()).select_from(EventOutbox).where(EventOutbox.status == "PROCESSING")
            )).scalar_one())
        result = await consume_outbox(factory, limit=10, lease_seconds=30, org_id=str(org_id), max_attempts=3, retry_base_seconds=0.01)
        async with factory() as db:
            row = (await db.execute(select(EventOutbox))).scalar_one()
            processed = int((await db.execute(select(func.count()).select_from(EventProcessed))).scalar_one())
        return {
            "simulated_crashed_processing_rows": stale_pending_before,
            "recovered_claimed": result.claimed,
            "recovered_published": result.published,
            "failed": result.failed,
            "dead_lettered": result.dead_lettered,
            "outbox_status_after": row.status,
            "attempts_after": row.attempts,
            "processed_ledger_rows": processed,
            "passed": bool(result.claimed == 1 and result.published == 1 and row.status == "PUBLISHED" and processed == 1),
        }
    finally:
        await engine.dispose()
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------
# 4) Ollama failure fallback + SSRF guard
# --------------------------------------------------------------------------
def _ollama_drill() -> dict[str, Any]:
    from ml.llm.client import OllamaIntelligenceClient, validate_llm_endpoint

    settings.LLM_PROVIDER = "ollama"
    settings.OLLAMA_GENERATION_TIMEOUT_SECONDS = 2.0
    client = OllamaIntelligenceClient(
        base_url="http://127.0.0.1:65534",
        model="llama3",
        allowed_hosts=["127.0.0.1", "localhost"],
        allow_private_networks=True,
    )
    started = time.perf_counter()
    available = client.is_available()
    result = client.generate_investigation_brief(
        account_id="ACC-OLLAMA-1",
        composite_score=74.2,
        risk_level="HIGH",
        classification="SUSPICIOUS",
        evidence_descriptions=["TRANSACTION TX-OLLAMA-1 rapid pass-through"],
        top_shap_factors=["pass_through_ratio"],
        threat_memory_matches=[],
        formal_verification_status="UNVERIFIED",
    )
    elapsed = round(time.perf_counter() - started, 3)
    # SSRF guard must reject a link-local metadata endpoint even with LLM enabled.
    ssrf_blocked = False
    try:
        validate_llm_endpoint("http://169.254.169.254", allowed_hosts=["169.254.169.254"], allow_private_networks=True, resolve_dns=False)
    except ValueError:
        ssrf_blocked = True
    return {
        "base_url_unreachable": "http://127.0.0.1:65534 (closed port; Ollama not running on host)",
        "is_available": available,
        "fallback_provider": result.get("provider"),
        "fallback_model": result.get("model"),
        "narrative_present": bool(result.get("narrative")),
        "verification_status": result.get("verification_status"),
        "elapsed_seconds": elapsed,
        "ssrf_metadata_endpoint_blocked": ssrf_blocked,
        "passed": bool(available is False and result.get("provider") == "Deterministic Grounded Synthesis" and result.get("narrative") and ssrf_blocked),
    }


async def main() -> int:
    started = datetime.now(timezone.utc)
    suffix = uuid.uuid4().hex[:8]
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "synthetic_data_only": True,
        "drills": {},
        "prior_drills_reference": [
            "docs/v3/evidence/2026-12-18-live-failure-drills.json (Redis/Neo4j/ClickHouse outage + recovery)",
            "docs/v3/evidence/2026-12-18-live-ml-outage.json (ML outage; no misleading NORMAL risk)",
            "docs/v3/evidence/2026-12-18-live-restart-recovery.json (API restart)",
            "docs/v3/evidence/2026-12-18-redis-aof-restart.json (Redis AOF restart persistence)",
        ],
    }
    try:
        report["drills"]["postgres_outage_restart"] = _pg_drill()
        report["drills"]["kafka_broker_interruption_consumer_restart"] = await _kafka_drill(suffix)
        report["drills"]["outbox_worker_crash_lease_recovery"] = await _outbox_crash_drill()
        report["drills"]["ollama_unavailable_fallback"] = _ollama_drill()
        report["status"] = "PASS" if all(d.get("passed") for d in report["drills"].values()) else "FAIL"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["error"] = f"{type(exc).__name__}: {exc}"
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "drills": {k: v.get("passed") for k, v in report["drills"].items()}, "error": report.get("error"), "evidence": str(EVIDENCE)}, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
