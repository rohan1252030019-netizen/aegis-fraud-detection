"""Reproducible Phase 9 benchmark for the v3 event plane (laptop/SQLite profile).

Measures real in-process paths on throw-away SQLite databases with deterministic
synthetic transactions (never customer or licensed data):

1. Unified ingestion batch latency (cold first batch on a fresh DB vs warm second
   batch on the same DB), repeated to derive median/p50/p95.
2. IBM-AML-style streaming simulator ticks (`create_run` + `tick_run`) and
   outbox consumer drain (single-event latency samples plus bounded batch drain).

No Kafka/Neo4j/ClickHouse/Redis/ML-service flags are enabled; this measures the
SQLite/outbox laptop profile only. Raw JSON and Markdown are written under
docs/v3/evidence by default.

Usage:
    python scripts/benchmark_v3_event_plane.py --repeat 7 --events 200 --batch-size 25
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import psutil  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events.outbox import consume_outbox  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.simulator import SimulatorRun  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.simulator import create_run, tick_run  # noqa: E402
from app.services.unified_ingestion import ingest_records  # noqa: E402


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
    return ordered[index]


def summarize(values: list[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "min": round(min(values), 3) if values else 0.0,
        "median": round(statistics.median(values), 3) if values else 0.0,
        "p50": round(percentile(values, 0.50), 3),
        "p95": round(percentile(values, 0.95), 3),
        "max": round(max(values), 3) if values else 0.0,
        "samples": [round(value, 3) for value in values],
    }


def _git_commit() -> str:
    try:
        import subprocess

        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:  # pragma: no cover - git optional
        return "unknown"


def _hardware() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count_logical": os.cpu_count(),
        "cpu_count_physical": psutil.cpu_count(logical=False),
        "ram_total_bytes": int(vm.total),
        "ram_available_bytes": int(vm.available),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "psutil": psutil.__version__,
    }


def _synthetic_records(prefix: str, count: int) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    records: list[dict[str, Any]] = []
    for index in range(count):
        records.append(
            {
                "transaction_id": f"{prefix}-{index:06d}",
                "sender_account_id": f"BENCH-ACC-{index % 64:03d}",
                "receiver_account_id": f"BENCH-ACC-{(index + 17) % 64:03d}",
                "amount": round(25.0 + (index % 997) * 1.37, 2),
                "currency": "USD",
                "occurred_at": (now - timedelta(seconds=count - index)).isoformat(),
                "source": "benchmark",
                "transaction_type": ("TRANSFER", "PAYMENT", "CASH_OUT", "CASH_IN")[index % 4],
                "channel": ("mobile", "web", "api", "branch")[index % 4],
                "country": ("US", "GB", "DE", "SG")[index % 4],
                "device_id": f"BENCH-DEV-{index % 32:03d}",
                "synthetic": True,
            }
        )
    return records


async def _new_db(path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


async def _new_org(factory, label: str) -> uuid.UUID:
    async with factory() as db:
        org = Organization(
            name=label,
            slug=f"{label.lower()}-{uuid.uuid4().hex[:8]}",
        )
        db.add(org)
        await db.commit()
        return org.id


async def _measure_unified(
    workdir: Path, *, batch_size: int, repeat: int
) -> dict[str, Any]:
    cold: list[float] = []
    warm: list[float] = []
    cold_records: dict[str, Any] = {}
    warm_records: dict[str, Any] = {}
    for run_index in range(repeat):
        db_path = workdir / f"unified-{run_index}.db"
        engine, factory = await _new_db(db_path)
        try:
            org = await _new_org(factory, f"BenchUni{run_index}")
            records_a = _synthetic_records(f"UNI-{run_index}-A", batch_size)
            records_b = _synthetic_records(f"UNI-{run_index}-B", batch_size)

            async with factory() as db:
                started = time.perf_counter()
                result_a = await ingest_records(
                    db,
                    org_id=org,
                    records=records_a,
                    source="benchmark",
                    producer="benchmark",
                    actor_id="benchmark",
                )
                await db.commit()
                cold.append((time.perf_counter() - started) * 1000.0)
                cold_records = {
                    k: result_a.get(k)
                    for k in ("accepted", "duplicates", "dead_lettered", "outcome")
                }

            async with factory() as db:
                started = time.perf_counter()
                result_b = await ingest_records(
                    db,
                    org_id=org,
                    records=records_b,
                    source="benchmark",
                    producer="benchmark",
                    actor_id="benchmark",
                )
                await db.commit()
                warm.append((time.perf_counter() - started) * 1000.0)
                warm_records = {
                    k: result_b.get(k)
                    for k in ("accepted", "duplicates", "dead_lettered", "outcome")
                }
        finally:
            await engine.dispose()
    return {
        "events_per_batch": batch_size,
        "repeat": repeat,
        "cold_first_batch_ms": summarize(cold),
        "warm_second_batch_ms": summarize(warm),
        "cold_result_schema": cold_records,
        "warm_result_schema": warm_records,
        "note": (
            "cold = first ingest_records batch on a newly created SQLite database; "
            "warm = second batch of the same size on the same database; both include commit."
        ),
    }


async def _measure_simulator_and_consumer(
    workdir: Path, *, total_events: int, batch_size: int, single_samples: int
) -> dict[str, Any]:
    db_path = workdir / "simulator.db"
    engine, factory = await _new_db(db_path)
    try:
        org = await _new_org(factory, "BenchSim")
        async with factory() as db:
            run = await create_run(
                db,
                org_id=org,
                actor_id="benchmark",
                name="benchmark-continuous",
                mode="continuous",
                tps=50.0,
                speed=1.0,
                batch_size=batch_size,
                total_events=total_events,
            )
            await db.commit()
            run_id = run.id

        tick_ms: list[float] = []
        emitted_total = 0
        tick_count = 0
        while True:
            async with factory() as db:
                run = await db.get(SimulatorRun, run_id)
                assert run is not None
                if run.status != "RUNNING":
                    break
                started = time.perf_counter()
                result = await tick_run(db, run, actor_id="benchmark")
                await db.commit()
                tick_ms.append((time.perf_counter() - started) * 1000.0)
                tick_count += 1
                emitted_total += int(result.get("batch") or 0)
                if not result.get("ticked") and run.status != "COMPLETED":
                    break
                if tick_count > (total_events // max(1, batch_size)) + 5:
                    break

        async with factory() as db:
            outbox_rows = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(EventOutbox)
                        .where(EventOutbox.org_id == org)
                    )
                ).scalar_one()
                or 0
            )

        single_ms: list[float] = []
        single_published = 0
        single_duplicates = 0
        single_failed = 0
        single_dead_lettered = 0
        single_apply_total = 0.0
        single_apply_max = 0.0
        for _ in range(min(single_samples, outbox_rows)):
            started = time.perf_counter()
            single_result = await consume_outbox(
                factory,
                limit=1,
                org_id=str(org),
                max_attempts=3,
                retry_base_seconds=0.01,
            )
            single_ms.append((time.perf_counter() - started) * 1000.0)
            single_published += int(single_result.published)
            single_duplicates += int(single_result.duplicates)
            single_failed += int(single_result.failed)
            single_dead_lettered += int(single_result.dead_lettered)
            single_apply_total += float(single_result.processing_ms_total)
            single_apply_max = max(single_apply_max, float(single_result.processing_ms_max))

        batch_ms: list[float] = []
        published = 0
        duplicates = 0
        failed = 0
        dead_lettered = 0
        apply_ms_total = 0.0
        apply_ms_max = 0.0
        for _ in range(1000):
            started = time.perf_counter()
            result = await consume_outbox(
                factory,
                limit=batch_size,
                org_id=str(org),
                max_attempts=3,
                retry_base_seconds=0.01,
            )
            elapsed = (time.perf_counter() - started) * 1000.0
            if result.claimed == 0:
                break
            batch_ms.append(elapsed)
            published += int(result.published)
            duplicates += int(result.duplicates)
            failed += int(result.failed)
            dead_lettered += int(result.dead_lettered)
            apply_ms_total += float(result.processing_ms_total)
            apply_ms_max = max(apply_ms_max, float(result.processing_ms_max))

        async with factory() as db:
            status_counts = dict(
                (
                    await db.execute(
                        select(EventOutbox.status, func.count())
                        .where(EventOutbox.org_id == org)
                        .group_by(EventOutbox.status)
                    )
                ).all()
            )
        total_single = single_published + single_duplicates
        total_batch = published + duplicates
        total_processed = total_single + total_batch
        return {
            "run": {
                "mode": "continuous",
                "total_events_requested": total_events,
                "events_emitted": emitted_total,
                "ticks": tick_count,
                "tick_ms": summarize(tick_ms),
                "first_tick_ms": round(tick_ms[0], 3) if tick_ms else 0.0,
                "warm_ticks_ms": summarize(tick_ms[1:]) if len(tick_ms) > 1 else summarize([]),
            },
            "outbox_rows": outbox_rows,
            "consumer": {
                "single_event_limit1_ms": summarize(single_ms),
                "batch_drain_ms": summarize(batch_ms),
                "batch_size": batch_size,
                "single_event_phase": {
                    "published": single_published,
                    "duplicates": single_duplicates,
                    "failed": single_failed,
                    "dead_lettered": single_dead_lettered,
                    "apply_ms_avg": round(single_apply_total / max(1, total_single), 3),
                    "apply_ms_max": round(single_apply_max, 3),
                },
                "batch_phase": {
                    "published": published,
                    "duplicates": duplicates,
                    "failed": failed,
                    "dead_lettered": dead_lettered,
                    "apply_ms_avg": round(apply_ms_total / max(1, total_batch), 3),
                    "apply_ms_max": round(apply_ms_max, 3),
                },
                "published": single_published + published,
                "duplicates": single_duplicates + duplicates,
                "failed": single_failed + failed,
                "dead_lettered": single_dead_lettered + dead_lettered,
                "apply_ms_avg": round(
                    (single_apply_total + apply_ms_total) / max(1, total_processed), 3
                ),
                "apply_ms_max": round(max(single_apply_max, apply_ms_max), 3),
                "final_status_counts": {str(k): int(v) for k, v in status_counts.items()},
                "batch_throughput_events_per_second": (
                    round(total_batch / max(0.001, sum(batch_ms) / 1000.0), 2)
                    if batch_ms
                    else 0.0
                ),
            },
        }
    finally:
        await engine.dispose()


async def _measure(args: argparse.Namespace) -> dict[str, Any]:
    workdir = Path(tempfile.mkdtemp(prefix="aegis-v3-bench-"))
    started_wall = time.perf_counter()
    try:
        unified = await _measure_unified(
            workdir, batch_size=args.batch_size, repeat=args.repeat
        )
        simulator = await _measure_simulator_and_consumer(
            workdir,
            total_events=args.events,
            batch_size=args.batch_size,
            single_samples=args.single_samples,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        try:
            from app.services.neo4j_graph import close_graph_driver

            await close_graph_driver()
        except Exception:  # noqa: BLE001
            pass
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": _git_commit(),
        "command": " ".join(
            [
                "python",
                "scripts/benchmark_v3_event_plane.py",
                "--repeat",
                str(args.repeat),
                "--events",
                str(args.events),
                "--batch-size",
                str(args.batch_size),
                "--single-samples",
                str(args.single_samples),
            ]
        ),
        "hardware": _hardware(),
        "dataset": {
            "synthetic": True,
            "generator": "deterministic synthetic transaction dictionaries in this script",
            "customer_data": False,
            "licensed_dataset": False,
            "events_per_batch": args.batch_size,
            "simulator_total_events": args.events,
            "note": "Laptop SQLite profile benchmark; not customer evidence or production capacity.",
        },
        "profile": {
            "database": "throw-away SQLite file per phase",
            "optional_external_stores_enabled": False,
            "kafka": False,
            "neo4j": False,
            "clickhouse": False,
            "redis": False,
            "continuous_ml": False,
        },
        "percentile_method": (
            "nearest-rank index over the collected samples (small sample; p95 is a "
            "host-specific smoke indicator, not a statistically robust tail claim)"
        ),
        "warm_cold_definition": {
            "unified_ingestion_cold": "first batch on a newly created SQLite database",
            "unified_ingestion_warm": "second batch of equal size on the same database",
            "simulator_first_tick": "first tick after create_run",
            "simulator_warm_ticks": "all subsequent ticks of the same run",
        },
        "total_wall_seconds": round(time.perf_counter() - started_wall, 3),
        "results": {"unified_ingestion": unified, "simulator_and_consumer": simulator},
    }


def _markdown(report: dict[str, Any]) -> str:
    hw = report["hardware"]
    res = report["results"]
    uni = res["unified_ingestion"]
    sim = res["simulator_and_consumer"]
    tick = sim["run"]["tick_ms"]
    cons = sim["consumer"]
    single = cons["single_event_limit1_ms"]
    batch = cons["batch_drain_ms"]
    cold = uni["cold_first_batch_ms"]
    warm = uni["warm_second_batch_ms"]
    lines = [
        "# Phase 9 v3 event-plane benchmark (SQLite laptop profile)",
        "",
        f"Generated: {report['generated_at']}  ",
        f"Commit: `{report['commit']}`  ",
        f"Command: `{report['command']}`",
        "",
        "## Environment and dataset",
        "",
        f"- Platform: {hw['platform']} ({hw['machine']}), processor: {hw['processor']}",
        f"- CPU logical/physical: {hw['cpu_count_logical']} / {hw['cpu_count_physical']}",
        f"- RAM total/available at start: {hw['ram_total_bytes'] / (1024**3):.2f} / "
        f"{hw['ram_available_bytes'] / (1024**3):.2f} GiB",
        f"- Python {hw['python']}, SQLite {hw['sqlite']}",
        "- Dataset: deterministic synthetic transaction dictionaries generated in-script "
        "(**synthetic, not customer or licensed data**).",
        "- Profile: throw-away SQLite database; Kafka/Neo4j/ClickHouse/Redis/continuous ML flags off.",
        f"- Percentile method: {report['percentile_method']}",
        "",
        "## Unified ingestion (`ingest_records`, includes audit + commit)",
        "",
        f"Batch size: **{uni['events_per_batch']}** events; repeats: **{uni['repeat']}**.",
        "",
        "| Phase | median | p50 | p95 | max |",
        "| :--- | ---: | ---: | ---: | ---: |",
        f"| Cold first batch (ms) | {cold['median']:.1f} | {cold['p50']:.1f} | {cold['p95']:.1f} | {cold['max']:.1f} |",
        f"| Warm second batch (ms) | {warm['median']:.1f} | {warm['p50']:.1f} | {warm['p95']:.1f} | {warm['max']:.1f} |",
        "",
        f"Cold outcome schema: `{json.dumps(uni['cold_result_schema'], sort_keys=True)}`  ",
        f"Warm outcome schema: `{json.dumps(uni['warm_result_schema'], sort_keys=True)}`",
        "",
        "## Simulator ticks and outbox consumer drain",
        "",
        f"Simulator run: mode `continuous`, requested **{sim['run']['total_events_requested']}** events, "
        f"emitted **{sim['run']['events_emitted']}** in **{sim['run']['ticks']}** ticks; "
        f"outbox rows created (including audit events): **{sim['outbox_rows']}**.",
        "",
        "| Operation | n | median | p50 | p95 | max |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| Simulator tick (ms) | {tick['n']} | {tick['median']:.2f} | {tick['p50']:.2f} | {tick['p95']:.2f} | {tick['max']:.2f} |",
        f"| Consumer single-event (`limit=1`, ms) | {single['n']} | {single['median']:.2f} | {single['p50']:.2f} | {single['p95']:.2f} | {single['max']:.2f} |",
        f"| Consumer batch drain (`limit={cons['batch_size']}`, ms) | {batch['n']} | {batch['median']:.2f} | {batch['p50']:.2f} | {batch['p95']:.2f} | {batch['max']:.2f} |",
        "",
        f"Consumer totals across single-event + batch phases: published **{cons['published']}**, "
        f"duplicates **{cons['duplicates']}**, failed **{cons['failed']}**, "
        f"dead-lettered **{cons['dead_lettered']}**; combined apply latency avg/max "
        f"**{cons['apply_ms_avg']:.3f} / {cons['apply_ms_max']:.3f} ms**; "
        f"batch-phase throughput **{cons['batch_throughput_events_per_second']:.1f} events/s**; "
        f"final statuses `{json.dumps(cons['final_status_counts'], sort_keys=True)}`.",
        "",
        f"Single-event phase: `{json.dumps(cons['single_event_phase'], sort_keys=True)}`  ",
        f"Batch phase: `{json.dumps(cons['batch_phase'], sort_keys=True)}`",
        "",
        "> These are single-host Windows/SQLite laptop-profile measurements on synthetic data.",
        "> They are not PostgreSQL/Timescale/Kafka/Neo4j/ClickHouse capacity claims and not customer evidence.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--events", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--single-samples", type=int, default=40)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT
        / "docs"
        / "v3"
        / "evidence"
        / "2026-12-18-v3-event-plane-benchmark.json",
    )
    args = parser.parse_args()
    if args.repeat < 1 or args.events < 1 or args.batch_size < 1:
        parser.error("--repeat, --events and --batch-size must be >= 1")

    # Isolate settings: unified ingestion + simulator on; every external store off.
    settings.UNIFIED_INGESTION_ENABLED = True
    settings.SIMULATOR_ENABLED = True
    settings.EVENT_OUTBOX_ENABLED = True
    settings.KAFKA_ENABLED = False
    settings.NEO4J_PROJECTION_ENABLED = False
    settings.NEO4J_GRAPH_READS_ENABLED = False
    settings.CLICKHOUSE_ENABLED = False
    settings.CLICKHOUSE_READS_ENABLED = False
    settings.REDIS_FEATURES_ENABLED = False
    settings.REDIS_FEATURES_READS_ENABLED = False
    settings.MULE_MONITORING_ENABLED = False
    settings.CONTINUOUS_ML_ENABLED = False
    # Keep audit anchors inside the throw-away benchmark work directory.
    anchor_dir = Path(tempfile.mkdtemp(prefix="aegis-v3-bench-anchors-"))
    settings.AUDIT_ANCHOR_PATH = str(anchor_dir)
    try:
        report = asyncio.run(_measure(args))
    finally:
        shutil.rmtree(anchor_dir, ignore_errors=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path = args.out.with_suffix(".md")
    md_path.write_text(_markdown(report), encoding="utf-8")
    print(f"wrote {args.out}")
    print(f"wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
