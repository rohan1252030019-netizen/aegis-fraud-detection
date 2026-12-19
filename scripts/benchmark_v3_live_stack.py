"""Live-stack benchmark on the available 16 GB laptop host.

Uses a fresh tenant + service client against the real running API/PostgreSQL/
Redis/Neo4j/ML inference stack (no fakes) to measure:
1. HTTP unified ingestion batch latency (client-side p50/p95 + events/sec).
2. Real outbox consumer drain latency with Redis features, Neo4j projection and
   real ML inference enabled (batch p50/p95 + apply ms + throughput).
3. Final row counts / dead letters / feature/graph/decision counts.

Synthetic labeled transactions only; no customer data and no secrets in output.
"""
from __future__ import annotations

import asyncio
import json
import os
import platform
import statistics
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import psutil
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.db.database import AsyncSessionLocal  # noqa: E402
from app.events.outbox import consume_outbox  # noqa: E402
from app.models.continuous_ml import ContinuousMlDecision  # noqa: E402
from app.models.event import EventDeadLetter, EventOutbox  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import feature_store, neo4j_graph  # noqa: E402
from app.services.service_auth import create_service_client  # noqa: E402


def summarize(values: list[float]) -> dict[str, Any]:
    ordered = sorted(values)
    if not ordered:
        return {"n": 0, "median": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    def pct(share: float) -> float:
        idx = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
        return ordered[idx]
    return {
        "n": len(ordered),
        "median": round(statistics.median(ordered), 3),
        "p50": round(pct(0.50), 3),
        "p95": round(pct(0.95), 3),
        "max": round(ordered[-1], 3),
        "samples": [round(v, 3) for v in ordered],
    }


def _records(prefix: str, count: int) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    out = []
    for index in range(count):
        sender = f"ACC_BENCH_{prefix}_{index:04d}"
        receiver = f"ACC_BENCH_R_{prefix}_{index:04d}"
        occurred = now - timedelta(seconds=count - index)
        out.append(
            {
                "transaction_id": f"TX_BENCH_{prefix}_{index:04d}",
                "sender_account_id": sender,
                "receiver_account_id": receiver,
                "amount": 50.0 + index,
                "currency": "USD",
                "occurred_at": occurred.isoformat(),
                "source": "live-benchmark",
                "transaction_type": "TRANSFER",
                "type": "TRANSFER",
                "step": 320,
                "nameOrig": sender,
                "nameDest": receiver,
                "oldbalanceOrg": 100000.0,
                "newbalanceOrig": 100000.0 - (50.0 + index),
                "oldbalanceDest": 1000.0,
                "newbalanceDest": 1000.0 + (50.0 + index),
                "channel": "mobile",
                "country": "US",
                "location": "New York",
                "device_id": f"DEV_BENCH_{index % 20:02d}",
                "ip_address": "10.66.0.1",
            }
        )
    return out


async def main() -> int:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    total_events = int(os.environ.get("AEGIS_BENCH_EVENTS", "80"))
    batch_size = int(os.environ.get("AEGIS_BENCH_BATCH_SIZE", "20"))
    repeat = max(1, int(os.environ.get("AEGIS_BENCH_REPEAT", "4")))
    suffix = uuid.uuid4().hex[:8]

    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Live Bench {suffix}", slug=f"live-bench-{suffix}")
        db.add(org)
        await db.flush()
        client, secret = await create_service_client(
            db,
            org_id=org.id,
            name=f"bench-{suffix}",
            scopes=["ingest:write"],
            actor_id="benchmark",
            ttl_days=1,
        )
        await db.commit()
        org_id = str(org.id)
        client_id = str(client.id)
    headers = {
        "X-AEGIS-Service-Id": client_id,
        "X-AEGIS-Service-Secret": secret,
    }

    ingest_samples: list[float] = []
    accepted_total = 0
    duplicate_total = 0
    dead_lettered_total = 0
    async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as http:
        # Warm-up (separate transaction, not included in timings).
        warm = await http.post(
            "/api/v1/stream/transactions",
            headers=headers,
            json={"transactions": _records(f"{suffix}-warm", batch_size), "source": "live-benchmark"},
        )
        warm.raise_for_status()
        assert warm.json()["accepted"] == batch_size

        for r in range(repeat):
            records = _records(f"{suffix}-{r}", batch_size)
            started = time.perf_counter()
            resp = await http.post(
                "/api/v1/stream/transactions",
                headers=headers,
                json={"transactions": records, "source": "live-benchmark"},
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            resp.raise_for_status()
            body = resp.json()
            ingest_samples.append(elapsed_ms)
            accepted_total += int(body.get("accepted", 0))
            duplicate_total += int(body.get("duplicates", 0))
            dead_lettered_total += int(body.get("dead_lettered", 0))

    # Drain all pending events in bounded batches (real projections + ML).
    drain_samples: list[float] = []
    drain_rounds: list[dict[str, Any]] = []
    published = duplicates = failed = dead_lettered = claimed = 0
    apply_ms_total = 0.0
    apply_ms_max = 0.0
    for _ in range(200):
        started = time.perf_counter()
        result = await consume_outbox(
            AsyncSessionLocal,
            limit=batch_size,
            org_id=org_id,
            max_attempts=3,
            retry_base_seconds=0.2,
            retry_max_seconds=2.0,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if result.claimed == 0:
            break
        drain_samples.append(elapsed_ms)
        claimed += result.claimed
        published += result.published
        duplicates += result.duplicates
        failed += result.failed
        dead_lettered += result.dead_lettered
        apply_ms_total += result.processing_ms_total
        apply_ms_max = max(apply_ms_max, result.processing_ms_max)
        drain_rounds.append(
            {
                "claimed": result.claimed,
                "published": result.published,
                "duplicates": result.duplicates,
                "failed": result.failed,
                "dead_lettered": result.dead_lettered,
                "wall_ms": round(elapsed_ms, 3),
                "apply_ms_total": round(result.processing_ms_total, 3),
                "apply_ms_max": round(result.processing_ms_max, 3),
            }
        )

    async with AsyncSessionLocal() as db:
        tx_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Transaction)
                    .where(Transaction.org_id == org_id)
                )
            ).scalar_one()
        )
        account_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Account)
                    .where(Account.org_id == org_id)
                )
            ).scalar_one()
        )
        outbox_counts = dict(
            (
                await db.execute(
                    select(EventOutbox.status, func.count())
                    .where(EventOutbox.org_id == org_id)
                    .group_by(EventOutbox.status)
                )
            ).all()
        )
        decision_counts = dict(
            (
                await db.execute(
                    select(ContinuousMlDecision.status, func.count())
                    .where(ContinuousMlDecision.org_id == org_id)
                    .group_by(ContinuousMlDecision.status)
                )
            ).all()
        )
        dead_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(EventDeadLetter)
                    .where(EventDeadLetter.org_id == org_id)
                )
            ).scalar_one()
        )
    feature_status = await feature_store.feature_store_status(org_id=org_id)
    graph_status = await neo4j_graph.graph_status(org_id=org_id)

    ingest_throughput = (
        accepted_total / (sum(ingest_samples) / 1000.0) if ingest_samples and sum(ingest_samples) > 0 else 0.0
    )
    drain_throughput = (
        published / (sum(drain_samples) / 1000.0) if drain_samples and sum(drain_samples) > 0 else 0.0
    )
    vm = psutil.virtual_memory()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "command": (
            f"python scripts/benchmark_v3_live_stack.py "
            f"(events={total_events}, actual measured batches={repeat}x{batch_size}, repeat env)"
        ),
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count_logical": os.cpu_count(),
            "ram_total_bytes": int(vm.total),
            "ram_available_bytes": int(vm.available),
            "python": platform.python_version(),
        },
        "dataset": {
            "synthetic": True,
            "customer_data": False,
            "records_measured": accepted_total,
            "records_warmup": batch_size,
            "batch_size": batch_size,
            "repeat": repeat,
        },
        "stack": {
            "api": base_url,
            "postgresql": "16.x (disposable Docker)",
            "redis": "7.4.9 (disposable Docker)",
            "neo4j": "5-community (disposable Docker, heap 512m)",
            "ml_service": "real uvicorn src.api.app:app on :8080",
            "outbox_projection": "Redis + Neo4j + real ML + mule monitoring",
        },
        "ingest_http": {
            "latency_ms": summarize(ingest_samples),
            "accepted": accepted_total,
            "duplicates": duplicate_total,
            "dead_lettered": dead_lettered_total,
            "throughput_events_per_second": round(ingest_throughput, 2),
        },
        "outbox_drain": {
            "batch_size": batch_size,
            "rounds": len(drain_samples),
            "latency_ms": summarize(drain_samples),
            "claimed": claimed,
            "published": published,
            "duplicates": duplicates,
            "failed": failed,
            "dead_lettered": dead_lettered,
            "apply_ms_avg": round(apply_ms_total / max(1, published), 3),
            "apply_ms_max": round(apply_ms_max, 3),
            "throughput_events_per_second": round(drain_throughput, 2),
            "round_details": drain_rounds[:30],
        },
        "final_state": {
            "transactions": tx_count,
            "accounts": account_count,
            "outbox_counts": {str(k): int(v) for k, v in outbox_counts.items()},
            "decision_counts": {str(k): int(v) for k, v in decision_counts.items()},
            "dead_letters": dead_count,
            "feature_store_status": feature_status.get("status"),
            "feature_entities": feature_status.get("sampled_entity_keys"),
            "neo4j_status": graph_status.get("status"),
            "neo4j_transactions": (graph_status.get("nodes") or {}).get("transactions"),
        },
        "caveats": (
            "Single-host disposable Docker services + real ML service on a Windows 16 GB laptop; "
            "synthetic transactions only. Not a production capacity claim. Percentiles are nearest-rank "
            "over a small batch sample."
        ),
    }
    out_path = Path(
        os.environ.get(
            "AEGIS_BENCH_OUT",
            str(ROOT / "docs" / "v3" / "evidence" / "2026-12-18-live-stack-benchmark.json"),
        )
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ingest_http", "outbox_drain", "final_state")}, indent=2)[:6000])
    return 0 if dead_lettered_total == 0 and dead_count == 0 and failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
