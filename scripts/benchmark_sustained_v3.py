"""Sustained staged-TPS benchmark on the lightweight laptop profile (H-13).

Real in-process AEGIS components on throw-away SQLite databases:
- unified ingestion persists transactions/accounts plus transactional outbox,
- the outbox consumer drains events through the real ``consume_outbox`` path
  (no external Redis/Neo4j/ClickHouse/ML dependencies enabled in this profile).

For each target rate (default 10, 25, 50, 100, 250 TPS) for ``--duration``
seconds, a paced producer calls ``ingest_records`` at the target arrival
schedule. After production stops, the consumer drains the backlog; backlog,
accepted/processed/lost counts, latency percentiles, CPU, RSS and VRAM are
recorded. A target is "sustained" only when achieved >= 95% of target with zero
errors/loss and backlog drained within the stage timeout.

Synthetic records only; single-host laptop numbers, not a 1000 TPS or banking
scale claim. Usage:
    python scripts/benchmark_sustained_v3.py --stages 10 25 50 100 250 --duration 6
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api"), str(ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events.outbox import consume_outbox  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.unified_ingestion import ingest_records  # noqa: E402
from benchmark_v3_event_plane import _synthetic_records  # noqa: E402

OUTPUT = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-sustained-tps-benchmark.json"
PROC = psutil.Process(os.getpid())


def _percentile(samples: list[float], share: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
    return ordered[idx]


def _summary(samples: list[float]) -> dict[str, Any]:
    return {
        "n": len(samples),
        "p50": round(_percentile(samples, 0.50), 3),
        "p95": round(_percentile(samples, 0.95), 3),
        "p99": round(_percentile(samples, 0.99), 3),
        "median": round(statistics.median(samples), 3) if samples else 0.0,
        "max": round(max(samples), 3) if samples else 0.0,
    }


def _gpu_vram_mb() -> float | None:
    try:
        import torch

        if torch.cuda.is_available():
            return round(torch.cuda.memory_allocated() / (1024 * 1024), 2)
    except Exception:
        pass
    return None


async def _new_db(path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path.as_posix()}",
        connect_args={"timeout": 30},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        await conn.exec_driver_sql("PRAGMA synchronous=NORMAL")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


async def _run_stage(workdir: Path, stage_index: int, target_tps: float, duration: float, drain_timeout: float) -> dict[str, Any]:
    db_path = workdir / f"sustained-{stage_index}-{int(target_tps)}tps.db"
    engine, factory = await _new_db(db_path)
    psutil.cpu_percent(interval=None)
    rss_samples: list[float] = []
    vram_samples: list[float | None] = []
    try:
        async with factory() as db:
            org = Organization(name=f"Sustain{stage_index}", slug=f"sustain-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.commit()
            org_id = org.id

        target_events = max(1, int(round(target_tps * duration)))
        records = _synthetic_records(f"SUS-{stage_index}", target_events)
        ingest_ms: list[float] = []
        accepted = duplicates = dead_lettered = failed = 0
        last_error: str | None = None
        produce_started = time.perf_counter()
        produced_actual = 0
        for index, record in enumerate(records):
            due = produce_started + index / max(target_tps, 0.001)
            delay = due - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            t0 = time.perf_counter()
            try:
                async with factory() as db:
                    result = await ingest_records(
                        db,
                        org_id=org_id,
                        records=[record],
                        source="sustained-benchmark",
                        producer="benchmark",
                        actor_id="benchmark",
                    )
                    await db.commit()
                ingest_ms.append((time.perf_counter() - t0) * 1000.0)
                accepted += int(result.get("accepted") or 0)
                duplicates += int(result.get("duplicates") or 0)
                dead_lettered += int(result.get("dead_lettered") or 0)
                produced_actual += 1
            except Exception as exc:  # noqa: BLE001 - count errors honestly
                failed += 1
                last_error = f"{type(exc).__name__}: {exc}"
            if index % 10 == 0:
                rss_samples.append(PROC.memory_info().rss / (1024 * 1024))
                vram_samples.append(_gpu_vram_mb())
        produce_elapsed = time.perf_counter() - produce_started

        async with factory() as db:
            pending_at_start = int(
                (await db.execute(
                    select(func.count()).select_from(EventOutbox).where(EventOutbox.org_id == org_id, EventOutbox.status == "PENDING")
                )).scalar_one() or 0
            )

        # Drain backlog with the real consumer path, tracking backlog per tick.
        drain_tick_ms: list[float] = []
        backlog_trace: list[int] = []
        published = failed_drain = dead_drain = 0
        drain_started = time.perf_counter()
        drained_to_zero = False
        while time.perf_counter() - drain_started < drain_timeout:
            tick_start = time.perf_counter()
            result = await consume_outbox(
                factory,
                limit=50,
                org_id=str(org_id),
                max_attempts=3,
                retry_base_seconds=0.01,
            )
            drain_tick_ms.append((time.perf_counter() - tick_start) * 1000.0)
            published += int(result.published)
            failed_drain += int(result.failed)
            dead_drain += int(result.dead_lettered)
            async with factory() as db:
                pending_now = int(
                    (await db.execute(
                        select(func.count()).select_from(EventOutbox).where(EventOutbox.org_id == org_id, EventOutbox.status == "PENDING")
                    )).scalar_one() or 0
                )
            backlog_trace.append(pending_now)
            rss_samples.append(PROC.memory_info().rss / (1024 * 1024))
            vram_samples.append(_gpu_vram_mb())
            if pending_now == 0:
                drained_to_zero = True
                break
            if result.claimed == 0:
                await asyncio.sleep(0.05)
        drain_elapsed = time.perf_counter() - drain_started

        async with factory() as db:
            tx_count = int((await db.execute(select(func.count()).select_from(Transaction))).scalar_one() or 0)
            outbox_status = {
                str(k): int(v)
                for k, v in (
                    await db.execute(
                        select(EventOutbox.status, func.count()).where(EventOutbox.org_id == org_id).group_by(EventOutbox.status)
                    )
                ).all()
            }
            processed_events = int(
                (await db.execute(select(func.count()).select_from(EventOutbox).where(EventOutbox.org_id == org_id, EventOutbox.status == "PUBLISHED"))).scalar_one() or 0
            )
            final_pending = int(outbox_status.get("PENDING", 0))

        offered = len(records)
        loss = max(0, offered - accepted - failed)
        achieved_produce_tps = accepted / max(produce_elapsed, 1e-9)
        achieved_drain_tps = published / max(drain_elapsed, 1e-9)
        outbox_rows_expected = pending_at_start
        outbox_rows_lost = max(0, outbox_rows_expected - published)
        sustained = bool(
            failed == 0
            and dead_lettered == 0
            and failed_drain == 0
            and dead_drain == 0
            and drained_to_zero
            and accepted == offered
            and published == outbox_rows_expected
            and outbox_rows_lost == 0
            and achieved_produce_tps >= 0.95 * target_tps
        )
        return {
            "stage": stage_index,
            "target_tps": target_tps,
            "requested_duration_seconds": duration,
            "offered": offered,
            "accepted": accepted,
            "duplicates": duplicates,
            "failed": failed,
            "last_error": last_error,
            "dead_lettered_produce": dead_lettered,
            "loss": loss,
            "transactions_persisted": tx_count,
            "outbox_status": outbox_status,
            "pending_at_drain_start": pending_at_start,
            "drain_to_zero": drained_to_zero,
            "published": published,
            "outbox_rows_expected": pending_at_start,
            "outbox_rows_lost": outbox_rows_lost,
            "failed_drain": failed_drain,
            "dead_lettered_drain": dead_drain,
            "final_pending": final_pending,
            "events_processed_total": processed_events,
            "produce_elapsed_seconds": round(produce_elapsed, 3),
            "achieved_produce_tps": round(achieved_produce_tps, 2),
            "drain_elapsed_seconds": round(drain_elapsed, 3),
            "achieved_drain_tps": round(achieved_drain_tps, 2),
            "produce_ingest_latency_ms": _summary(ingest_ms),
            "drain_tick_ms": _summary(drain_tick_ms),
            "backlog_max": max(backlog_trace) if backlog_trace else None,
            "backlog_trace_tail": backlog_trace[-10:],
            "cpu_percent_avg": round(psutil.cpu_percent(interval=None), 1),
            "process_rss_mb_max": round(max(rss_samples), 2) if rss_samples else None,
            "gpu_vram_mb_max": (
                round(max(v for v in vram_samples if v is not None), 2)
                if any(v is not None for v in vram_samples)
                else None
            ),
            "sustained_target_met": sustained,
            "bottleneck_note": (
                "Producer and consumer share one SQLite file; single-event ingest commits dominate latency. "
                "Not a 1000 TPS claim."
            ),
        }
    finally:
        await engine.dispose()
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink(missing_ok=True)
            except OSError:
                pass
        gc.collect()


async def main_async(args: argparse.Namespace) -> int:
    settings.UNIFIED_INGESTION_ENABLED = True
    settings.EVENT_OUTBOX_ENABLED = True
    settings.SIMULATOR_ENABLED = True
    settings.KAFKA_ENABLED = False
    settings.REDIS_FEATURES_ENABLED = False
    settings.REDIS_FEATURES_READS_ENABLED = False
    settings.NEO4J_PROJECTION_ENABLED = False
    settings.CLICKHOUSE_ENABLED = False
    settings.CLICKHOUSE_READS_ENABLED = False
    settings.MULE_MONITORING_ENABLED = False
    settings.CONTINUOUS_ML_ENABLED = False
    started = datetime.now(timezone.utc)
    workdir = Path(tempfile.mkdtemp(prefix="aegis-sustained-"))
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "command": "python scripts/benchmark_sustained_v3.py --stages " + " ".join(str(s) for s in args.stages) + f" --duration {args.duration}",
        "profile": {
            "database": "throw-away SQLite (WAL, synchronous=NORMAL) per stage",
            "external_stores_enabled": False,
            "redis": False,
            "neo4j": False,
            "clickhouse": False,
            "kafka": False,
            "ml_service": False,
            "continuous_ml": False,
        },
        "dataset": {"synthetic": True, "customer_data": False, "licensed_dataset": False},
        "outbox_note": "Each accepted transaction enqueues two outbox rows (transaction.ingested and audit.event.appended); drain metrics cover both rows.",
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count_logical": os.cpu_count(),
            "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
            "ram_available_gb": round(psutil.virtual_memory().available / (1024**3), 2),
            "python": sys.version.split()[0],
        },
        "stages": [],
    }
    try:
        # Process-level warm-up outside the measured stages (imports, SQLite WAL
        # pragmas, and first-call lazy module import happen here, not in stage 0).
        warm_engine, warm_factory = await _new_db(workdir / "warmup.db")
        try:
            async with warm_factory() as db:
                warm_org = Organization(name="Warmup", slug=f"warmup-{uuid.uuid4().hex[:8]}")
                db.add(warm_org)
                await db.commit()
                warm_rec = _synthetic_records("WARM", 1)[0]
                t_warm = time.perf_counter()
                await ingest_records(
                    db, org_id=warm_org.id, records=[warm_rec], source="warmup",
                    producer="benchmark", actor_id="benchmark",
                )
                await db.commit()
                warmup_ms = round((time.perf_counter() - t_warm) * 1000.0, 2)
        finally:
            await warm_engine.dispose()
        report["warmup_first_ingest_ms"] = warmup_ms
        # Warm the optional torch/CUDA import outside measured stages so the
        # first stage does not include ~5s of one-time import overhead.
        report["warmup_gpu_vram_mb"] = _gpu_vram_mb()
        for index, tps in enumerate(args.stages):
            stage = await _run_stage(workdir, index, float(tps), float(args.duration), float(args.drain_timeout))
            report["stages"].append(stage)
            print(json.dumps({"stage": index, "target_tps": tps, "accepted": stage["accepted"], "published": stage["published"], "achieved_produce_tps": stage["achieved_produce_tps"], "achieved_drain_tps": stage["achieved_drain_tps"], "sustained": stage["sustained_target_met"]}), flush=True)  # noqa: T201
        sustained_rates = [s["target_tps"] for s in report["stages"] if s["sustained_target_met"]]
        report["summary"] = {
            "stages_run": len(report["stages"]),
            "sustained_target_rates": sustained_rates,
            "max_sustained_target_tps": max(sustained_rates) if sustained_rates else None,
            "any_loss": any(s["loss"] > 0 for s in report["stages"]),
            "any_failed": any(s["failed"] > 0 or s["failed_drain"] > 0 for s in report["stages"]),
            "all_stages_drained": all(s["drain_to_zero"] for s in report["stages"]),
            "supported_max_note": (
                "Highest staged target meeting the sustained criteria on this host/profile; not a guarantee for other hardware or 1000 TPS."
            ),
            "claim_1000_tps": 1000 in sustained_rates,
        }
        report["status"] = "PASS" if sustained_rates else "PARTIAL"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "summary": report.get("summary"), "evidence": str(OUTPUT)}, indent=2))  # noqa: T201
    return 0 if report["status"] in {"PASS", "PARTIAL"} else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stages", nargs="*", type=float, default=[10, 25, 50, 100, 250])
    parser.add_argument("--duration", type=float, default=6.0)
    parser.add_argument("--drain-timeout", type=float, default=90.0)
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
