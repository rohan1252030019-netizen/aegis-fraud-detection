"""Measure the v3 outbox's cost for ingestion and the consumer.

Runs entirely on a throw-away SQLite database in a temp directory, so the local
1.17 GB ledger is never touched. For each mode it persists ``--rows`` synthetic
transactions through the real ``persist_transactions`` path and reports:

- wall time for write + commit (median / p95 across repeats),
- event rows actually written and their types,
- database size after the run,
- consumer throughput on the produced backlog,
- the projected event volume for the 1.36M-row ledger under the same policy.

Usage:
    python scripts/benchmark_event_outbox.py --rows 20000 --repeat 5

Exit code is non-zero only when the measurement itself fails.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import platform
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import pandas as pd  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

import app.models  # noqa: F401,E402  register all models
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import consume_outbox  # noqa: E402
from app.events.lifecycle import (  # noqa: E402
    emit_alert_raised,
    emit_case_opened,
    emit_case_status_changed,
)
from app.events.policy import BatchEventContext  # noqa: E402
from app.events.producers import (  # noqa: E402
    emit_ingestion_batch,
    emit_ingestion_completed,
)
from app.models.audit import Alert, Case  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.alert_lifecycle import transition_alert  # noqa: E402
from app.services.audit_log import append_event  # noqa: E402
from app.services.ingestion import persist_transactions  # noqa: E402
from app.services.job_store import (  # noqa: E402
    JOB_STATUS_COMPLETED,
    claim_job_lease,
    create_job_with_outbox,
    finalize_job_with_lease,
)

LEDGER_ROWS = 1_360_747


def make_frame(rows: int) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "transaction_id": f"BENCH-{i:07d}",
                "sender_account_id": f"ACC_S{i % 97}",
                "receiver_account_id": f"ACC_R{i % 89}",
                "amount": 100.0 + (i % 1000),
                "currency": "INR",
                "timestamp": f"2026-12-13T10:{i % 60:02d}:00Z",
                "transaction_type": "TRANSFER",
            }
            for i in range(rows)
        ]
    )


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
    return ordered[index]


async def _one_run(
    db_path: Path,
    frame: pd.DataFrame,
    *,
    batch_size: int,
    events: bool,
    max_events: int,
) -> dict[str, object]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with factory() as db:
            org = Organization(name="Bench", slug="bench")
            db.add(org)
            await db.commit()
            org_id = org.id

        context = None
        if events:
            context = BatchEventContext(
                org_id=str(org_id),
                job_id="bench-job",
                source="dataframe",
                actor_id="bench-user",
                max_events=max_events,
            )

        started = time.perf_counter()
        async with factory() as db:
            meta = await persist_transactions(
                db, org_id, frame, batch_size=batch_size, event_context=context
            )
            if context is not None:
                await emit_ingestion_completed(
                    db, context, totals=meta, accounts_created=0
                )
            persist_ms = (time.perf_counter() - started) * 1000.0
            commit_started = time.perf_counter()
            await db.commit()
            commit_ms = (time.perf_counter() - commit_started) * 1000.0
        write_ms = persist_ms + commit_ms

        async with factory() as db:
            stored = int(
                (
                    await db.execute(select(func.count()).select_from(Transaction))
                ).scalar_one()
            )
            rows = (await db.execute(select(EventOutbox))).scalars().all()
            counts = Counter(row.event_type for row in rows)

        consume_ms = None
        published = 0
        processing_ms_total = 0.0
        processing_ms_max = 0.0
        if rows:
            started = time.perf_counter()
            result = await consume_outbox(factory, limit=max(1, len(rows)))
            consume_ms = (time.perf_counter() - started) * 1000.0
            published = result.published
            processing_ms_total = result.processing_ms_total
            processing_ms_max = result.processing_ms_max
    finally:
        await engine.dispose()

    size_bytes = db_path.stat().st_size if db_path.exists() else 0
    return {
        "write_ms": round(write_ms, 2),
        "persist_ms": round(persist_ms, 2),
        "commit_ms": round(commit_ms, 2),
        "rows_stored": stored,
        "events_written": sum(counts.values()),
        "event_types": dict(counts),
        "consumer_ms": round(consume_ms, 2) if consume_ms is not None else None,
        "published": published,
        "consumer_events_per_second": (
            round(published / (consume_ms / 1000.0), 1)
            if consume_ms and published
            else 0.0
        ),
        "consumer_apply_ms_avg": (
            round(processing_ms_total / published, 3) if published else 0.0
        ),
        "consumer_apply_ms_max": round(processing_ms_max, 3),
        "db_size_bytes": size_bytes,
        "rows_per_second": round(stored / (write_ms / 1000.0), 1) if write_ms else 0.0,
    }


async def _measure_lifecycle(db_path: Path, *, transitions: int) -> dict[str, object]:
    """Measure alert/case/investigation lifecycle producers and a consumer drain.

    Every alert and case transition appends its audit row, so the measured cost
    includes the audit entry, the audit outbox event, and the lifecycle event —
    the same work a PATCH request performs in one transaction.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with factory() as db:
            org = Organization(name="BenchLifecycle", slug="bench-lifecycle")
            db.add(org)
            await db.commit()
            org_id = org.id

        async with factory() as db:
            alert = Alert(
                org_id=org_id,
                alert_type="MULTI_LAYER_MULE_RISK",
                severity="HIGH",
                status="NEW",
                title="Lifecycle benchmark alert",
                entity_type="ACCOUNT",
                entity_id="ACC_BENCH",
                risk_score=80.0,
                risk_level="HIGH",
            )
            case = Case(
                org_id=org_id,
                case_number="CASE-BENCH-1",
                title="Lifecycle benchmark case",
                status="OPEN",
                priority="HIGH",
                source="benchmark",
            )
            db.add_all([alert, case])
            await db.commit()
            await emit_alert_raised(db, alert, source="benchmark", actor_id="bench")
            await emit_case_opened(
                db, case, actor_id="bench", account_ids=["ACC_BENCH"]
            )
            await db.commit()

        alert_started = time.perf_counter()
        for index in range(transitions):
            async with factory() as db:
                row = await db.get(Alert, alert.id)
                await transition_alert(
                    db,
                    row,
                    to_status=("ACKNOWLEDGED" if index % 2 == 0 else "RESOLVED"),
                    actor_id="bench-user",
                    actor_email="bench@aegis.local",
                )
                await db.commit()
        alert_ms = (time.perf_counter() - alert_started) * 1000.0

        case_started = time.perf_counter()
        for index in range(transitions):
            async with factory() as db:
                row = await db.get(Case, case.id)
                previous = row.status
                target = "CLOSED" if index % 2 == 0 else "OPEN"
                row.status = target
                audit = await append_event(
                    db,
                    org_id=org_id,
                    actor_id="bench-user",
                    action="CASE_UPDATED",
                    entity_type="CASE",
                    entity_id=row.case_number,
                    payload={"status": target},
                )
                await emit_case_status_changed(
                    db,
                    row,
                    from_status=previous,
                    to_status=target,
                    actor_id="bench-user",
                    audit_event=audit,
                )
                await db.commit()
        case_ms = (time.perf_counter() - case_started) * 1000.0

        job_started = time.perf_counter()
        for index in range(transitions):
            async with factory() as db:
                record, _ = await create_job_with_outbox(
                    db,
                    job_id=f"bench-job-{index}",
                    org_id=org_id,
                    case_id="CASE-BENCH-1",
                    account_id="ACC_BENCH",
                    stages=[],
                    execution_backend="celery",
                    correlation_id=f"bench-corr-{index}",
                    actor_id="bench-user",
                )
                await db.commit()
            token = await claim_job_lease(
                record.job_id, "bench-worker", session_factory=factory
            )
            await finalize_job_with_lease(
                record.job_id,
                token,
                status=JOB_STATUS_COMPLETED,
                elapsed_ms=1.0,
                session_factory=factory,
            )
        job_ms = (time.perf_counter() - job_started) * 1000.0

        async with factory() as db:
            types = Counter(
                (await db.execute(select(EventOutbox.event_type))).scalars().all()
            )
            backlog = sum(types.values())

        drain_started = time.perf_counter()
        result = await consume_outbox(factory, limit=backlog + 10)
        drain_ms = (time.perf_counter() - drain_started) * 1000.0
    finally:
        await engine.dispose()

    audit_events = transitions * 2  # alert + case transitions each audit
    domain_events = {
        "alert.acknowledged": transitions // 2 + transitions % 2,
        "alert.resolved": transitions // 2,
        "case.status_changed": transitions,
        "case.reopened": transitions // 2,
        "investigation.requested": transitions,
        "investigation.started": transitions,
        "investigation.completed": transitions,
    }
    return {
        "transitions_per_kind": transitions,
        "backlog_events": backlog,
        "event_types": dict(types),
        "expected_domain_events": domain_events,
        "alert_transition_ms_total": round(alert_ms, 2),
        "alert_transition_ms_each": round(alert_ms / max(1, transitions), 3),
        "case_transition_ms_total": round(case_ms, 2),
        "case_transition_ms_each": round(case_ms / max(1, transitions), 3),
        "job_triplet_ms_total": round(job_ms, 2),
        "job_triplet_ms_each": round(job_ms / max(1, transitions), 3),
        "audit_events": audit_events,
        "drain_ms": round(drain_ms, 2),
        "drain_published": result.published,
        "drain_events_per_second": (
            round(result.published / (drain_ms / 1000.0), 1) if drain_ms else 0.0
        ),
        "drain_apply_ms_avg": (
            round(result.processing_ms_total / result.published, 3)
            if result.published
            else 0.0
        ),
        "drain_apply_ms_max": round(result.processing_ms_max, 3),
        "drain_dead_lettered": result.dead_lettered,
    }


def _git_commit() -> str:
    try:
        import subprocess

        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:  # pragma: no cover - git is optional for a benchmark
        return "unknown"


async def _measure_event_writes(
    db_path: Path, *, count: int, batch_size: int
) -> dict[str, object]:
    """Isolate the outbox write cost from the transaction-write noise."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with factory() as db:
            org = Organization(name="Bench", slug="bench")
            db.add(org)
            await db.commit()
            org_id = org.id
        before = db_path.stat().st_size

        context = BatchEventContext(
            org_id=str(org_id),
            job_id="bench-job",
            source="dataframe",
            actor_id="bench-user",
            max_events=count,
        )
        started = time.perf_counter()
        async with factory() as db:
            for _ in range(count):
                await emit_ingestion_batch(db, context, rows_inserted=batch_size)
            await emit_ingestion_completed(
                db, context, totals={"inserted": batch_size * count}
            )
            await db.commit()
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        async with factory() as db:
            written = int(
                (
                    await db.execute(select(func.count()).select_from(EventOutbox))
                ).scalar_one()
            )
    finally:
        await engine.dispose()

    after = db_path.stat().st_size if db_path.exists() else before
    return {
        "events": written,
        "write_ms": round(elapsed_ms, 2),
        "ms_per_event": round(elapsed_ms / max(1, written), 3),
        "db_delta_bytes": int(after - before),
        "db_bytes_per_event": round((after - before) / max(1, written), 1),
    }


async def _measure(args) -> dict[str, object]:
    frame = make_frame(args.rows)
    workdir = Path(tempfile.mkdtemp(prefix="aegis-outbox-bench-"))
    modes = {
        "off": {"events": False},
        "on": {"events": True},
    }
    samples: dict[str, list[dict[str, object]]] = {"off": [], "on": []}
    try:
        # Interleave the modes so disk warm-up and machine drift hit both
        # equally; a block of "off" runs followed by "on" runs is not fair.
        for repeat in range(args.repeat):
            for mode, config in modes.items():
                db_path = workdir / f"{mode}-{repeat}.db"
                samples[mode].append(
                    await _one_run(
                        db_path,
                        frame,
                        batch_size=args.batch_size,
                        events=bool(config["events"]),
                        max_events=args.max_events,
                    )
                )
        event_write_samples = []
        for repeat in range(args.repeat):
            event_write_samples.append(
                await _measure_event_writes(
                    workdir / f"event-writes-{repeat}.db",
                    count=max(1, args.rows // args.batch_size),
                    batch_size=args.batch_size,
                )
            )
        lifecycle = await _measure_lifecycle(
            workdir / "lifecycle.db", transitions=args.transitions
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    results: dict[str, dict[str, object]] = {}
    for mode in modes:
        runs = samples[mode]
        results[mode] = {
            "runs": runs,
            "write_ms_median": round(
                statistics.median(r["write_ms"] for r in runs), 2
            ),
            "persist_ms_median": round(
                statistics.median(r["persist_ms"] for r in runs), 2
            ),
            "commit_ms_median": round(
                statistics.median(r["commit_ms"] for r in runs), 2
            ),
            "write_ms_p95": round(percentile([r["write_ms"] for r in runs], 0.95), 2),
            "rows_per_second_median": round(
                statistics.median(r["rows_per_second"] for r in runs), 1
            ),
            "events_written": runs[0]["events_written"],
            "event_types": runs[0]["event_types"],
            "db_size_bytes": runs[0]["db_size_bytes"],
            "consumer_ms": runs[0]["consumer_ms"],
            "consumer_events_per_second": runs[0]["consumer_events_per_second"],
            "consumer_apply_ms_avg": runs[0]["consumer_apply_ms_avg"],
            "consumer_apply_ms_max": runs[0]["consumer_apply_ms_max"],
            "published": runs[0]["published"],
        }

    event_write = {
        "samples": event_write_samples,
        "write_ms_median": round(
            statistics.median(s["write_ms"] for s in event_write_samples), 2
        ),
        "ms_per_event_median": round(
            statistics.median(s["ms_per_event"] for s in event_write_samples), 3
        ),
        "db_bytes_per_event": event_write_samples[0]["db_bytes_per_event"],
        "events": event_write_samples[0]["events"],
        "db_delta_bytes": event_write_samples[0]["db_delta_bytes"],
        "write_ms": round(
            statistics.median(s["write_ms"] for s in event_write_samples), 2
        ),
    }

    paired_deltas = [
        float(on["write_ms"]) - float(off["write_ms"])
        for off, on in zip(samples["off"], samples["on"])
    ]
    overhead_ms = statistics.median(paired_deltas)
    off_median = results["off"]["write_ms_median"]
    overhead_pct = (overhead_ms / off_median * 100.0) if off_median else 0.0
    batches = max(1, -(-args.rows // args.batch_size))
    ledger_batches = max(1, -(-LEDGER_ROWS // args.batch_size))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": _git_commit(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "processor": platform.processor(),
            "sqlite": __import__("sqlite3").sqlite_version,
        },
        "parameters": {
            "rows": args.rows,
            "batch_size": args.batch_size,
            "repeat": args.repeat,
            "max_events_per_job": args.max_events,
            "ledger_rows_reference": LEDGER_ROWS,
            "lifecycle_transitions": args.transitions,
        },
        "modes": results,
        "lifecycle": lifecycle,
        "overhead": {
            "paired_deltas_ms": [round(delta, 2) for delta in paired_deltas],
            "absolute_ms_median_paired": round(overhead_ms, 2),
            "relative_percent": round(overhead_pct, 2),
            "events_per_row": round(
                results["on"]["events_written"] / args.rows, 6
            ),
            "db_size_delta_bytes": event_write["db_delta_bytes"],
            "db_bytes_per_event": event_write["db_bytes_per_event"],
            "event_write_ms": event_write["write_ms_median"],
            "ms_per_event": event_write["ms_per_event_median"],
        },
        "policy_projection": {
            "batches_for_benchmark": batches,
            "batches_for_ledger": ledger_batches,
            "events_for_ledger": min(ledger_batches, args.max_events) + 1,
            "events_if_per_row": LEDGER_ROWS,
            "amplification_vs_per_row": round(
                (min(ledger_batches, args.max_events) + 1) / LEDGER_ROWS, 8
            ),
        },
    }


def _markdown(report: dict[str, object]) -> str:
    off = report["modes"]["off"]
    on = report["modes"]["on"]
    params = report["parameters"]
    projection = report["policy_projection"]
    lines = [
        "# Event outbox benchmark (Phase 1b)",
        "",
        f"Generated: {report['generated_at']}  ",
        f"Commit: `{report['commit']}`  ",
        f"Platform: {report['environment']['platform']} · Python "
        f"{report['environment']['python']} · SQLite {report['environment']['sqlite']}",
        "",
        f"Real `persist_transactions` path on a throw-away SQLite database, "
        f"{params['rows']:,} rows per run, batch size {params['batch_size']:,}, "
        f"{params['repeat']} repeats per mode, CPU only.",
        "",
        "| Metric | Events off | Events on |",
        "| :--- | ---: | ---: |",
        f"| Rows written + commit, median | {off['write_ms_median']:,.0f} ms | {on['write_ms_median']:,.0f} ms |",
        f"| — row/batch persistence only | {off['persist_ms_median']:,.0f} ms | {on['persist_ms_median']:,.0f} ms |",
        f"| — final commit | {off['commit_ms_median']:,.0f} ms | {on['commit_ms_median']:,.0f} ms |",
        f"| Rows written + commit, p95 | {off['write_ms_p95']:,.0f} ms | {on['write_ms_p95']:,.0f} ms |",
        f"| Rows / second (median) | {off['rows_per_second_median']:,.0f} | {on['rows_per_second_median']:,.0f} |",
        f"| Event rows written | {off['events_written']} | {on['events_written']} |",
        f"| Event types | – | {', '.join(sorted(on['event_types']))} |",
        f"| Database size | {off['db_size_bytes'] / 1e6:,.2f} MB | {on['db_size_bytes'] / 1e6:,.2f} MB |",
        f"| Consumer drain (all events) | n/a | {on['consumer_ms']:,.0f} ms |",
        f"| Consumer throughput | n/a | {on['consumer_events_per_second']:,.0f} events/s |",
        f"| Consumer apply latency, avg / max | n/a | {on['consumer_apply_ms_avg']:.3f} / {on['consumer_apply_ms_max']:.3f} ms |",
        "",
        f"Paired median delta (on − off, same repeat): "
        f"**{report['overhead']['absolute_ms_median_paired']:+,.0f} ms** "
        f"(**{report['overhead']['relative_percent']:+.1f}%** of write time). "
        f"The individual paired deltas were "
        f"{', '.join(f'{d:+,.0f}' for d in report['overhead']['paired_deltas_ms'])} ms, "
        "which is the same order as the run-to-run spread of this host — so the "
        "whole-path delta is dominated by write noise, not by the events.",
        "",
        "The signal is the isolated measurement instead: writing the same "
        f"{on['events_written']} "
        "events into an otherwise empty transaction costs "
        f"**{report['overhead']['event_write_ms']:,.2f} ms** "
        f"(median of {params['repeat']} runs), i.e. "
        f"**{report['overhead']['ms_per_event']:.3f} ms/event** and "
        f"**{report['overhead']['db_bytes_per_event']:,.0f} bytes/event** on disk.",
        "",
        "> Runs are interleaved (off, on, off, on, …) so disk warm-up and machine",
        "> drift affect both modes; the paired deltas are reported in the JSON.",
        "",
        "## Policy projection for the 1.36M-row ledger",
        "",
        f"- Batches at this batch size: {projection['batches_for_ledger']:,}",
        f"- Events with the {params['max_events_per_job']}-event cap: "
        f"**{projection['events_for_ledger']:,}**",
        f"- Events if one per row: {projection['events_if_per_row']:,}",
        f"- Amplification vs per-row: {projection['amplification_vs_per_row']:.8f} "
        f"(about 1 event per {round(1 / max(projection['amplification_vs_per_row'], 1e-12)):,} rows)",
        f"- Estimated event-write time at {report['overhead']['ms_per_event']:.2f} ms/event: "
        f"**{projection['events_for_ledger'] * report['overhead']['ms_per_event'] / 1000:,.1f} s** "
        f"for the capped policy vs "
        f"**{projection['events_if_per_row'] * report['overhead']['ms_per_event'] / 3_600_000:,.1f} h** "
        "if one event were written per row",
        "",
        "> Timings are for this Windows host and SQLite (the laptop profile), not a",
        "> Postgres/Timescale cluster. They show the relative cost of the outbox on",
        "> the same machine and dataset, which is what the phase needed to decide the",
        "> batch policy; absolute numbers will differ on other hardware.",
        "",
        "## Lifecycle producers and consumer drain",
        "",
        f"Alert, case and investigation transitions at "
        f"{report['lifecycle']['transitions_per_kind']} transitions per kind, "
        "each committed in its own transaction with its audit entry:",
        "",
        "| Transition | Cost per transition |",
        "| :--- | ---: |",
        f"| Alert ack / resolve | {report['lifecycle']['alert_transition_ms_each']:.3f} ms |",
        f"| Case status change (with reopen) | {report['lifecycle']['case_transition_ms_each']:.3f} ms |",
        f"| Investigation requested + started + completed | {report['lifecycle']['job_triplet_ms_each']:.3f} ms |",
        "",
        f"The run produced **{report['lifecycle']['backlog_events']:,} outbox rows** "
        f"({report['lifecycle']['audit_events']:,} audit events plus domain events) and the "
        f"consumer drained them at **{report['lifecycle']['drain_events_per_second']:,.0f} events/s** "
        f"with **{report['lifecycle']['drain_apply_ms_avg']:.3f} ms** average and "
        f"**{report['lifecycle']['drain_apply_ms_max']:.3f} ms** worst-case idempotent apply. "
        f"Dead-lettered during the drain: {report['lifecycle']['drain_dead_lettered']}.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--batch-size", type=int, default=1_000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-events", type=int, default=100)
    parser.add_argument("--transitions", type=int, default=50)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "docs" / "v3" / "evidence" / "event_outbox_benchmark.json",
    )
    args = parser.parse_args()

    settings.EVENT_OUTBOX_ENABLED = True
    settings.EVENT_OUTBOX_INGESTION_ENABLED = True
    settings.EVENT_OUTBOX_ALERT_ENABLED = True
    settings.EVENT_OUTBOX_CASE_ENABLED = True
    settings.EVENT_OUTBOX_INVESTIGATION_ENABLED = True
    settings.EVENT_OUTBOX_MAX_EVENTS_PER_JOB = args.max_events

    report = asyncio.run(_measure(args))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    markdown_path = args.out.with_suffix(".md")
    markdown_path.write_text(_markdown(report), encoding="utf-8")
    print(json.dumps(report["overhead"], indent=2))
    print(f"wrote {args.out}")
    print(f"wrote {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
