"""AEGIS v3 - Durable streaming simulator (Phase 7).

Replays synthetic or fixture records into the secure unified ingestion service.
Progress is a durable cursor on ``simulator_runs`` so pausing, worker restart,
or an API restart resumes from the last committed batch. Every transaction is
explicitly labelled ``simulator/<mode>`` and synthetic/benchmark data is never
presented as live customer data.

Modes:
- ``historical``: replay fixture (or deterministic synthetic fixture) preserving
  stored event timestamps.
- ``accelerated``: replay fixture with derived event timestamps compressed by
  ``speed``; arrival time remains the outbox ``created_at``.
- ``synthetic``: bounded/infinite deterministic synthetic transactions.
- ``continuous``: continuous synthetic stream until stopped or bounded.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.simulator import SimulatorRun
from app.services.audit_log import append_event
from app.services.unified_ingestion import ingest_records

MODES = ("historical", "accelerated", "synthetic", "continuous")
RUNNING = "RUNNING"
PAUSED = "PAUSED"
STOPPED = "STOPPED"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
MAX_ERROR_LENGTH = 300


class SimulatorDisabled(RuntimeError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _org_uuid(org_id: Any) -> uuid.UUID:
    return org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))


def _clean_name(name: str) -> str:
    text = str(name or "").strip()
    if not text or len(text) > 128:
        raise ValueError("name must be 1..128 characters")
    return text


def _validate_mode(mode: str) -> str:
    value = str(mode or "").strip().lower()
    if value not in MODES:
        raise ValueError(f"Unsupported simulator mode '{mode}'")
    return value


def run_to_dict(run: SimulatorRun) -> dict[str, Any]:
    total = int(run.total_events) if run.total_events is not None else None
    remaining = max(0, total - int(run.emitted_events or 0)) if total is not None else None
    progress = (
        round(min(1.0, (int(run.emitted_events or 0) / total)) * 100.0, 2)
        if total
        else None
    )
    return {
        "id": str(run.id),
        "org_id": str(run.org_id),
        "name": run.name,
        "mode": run.mode,
        "status": run.status,
        "source": run.source,
        "synthetic": True,
        "data_notice": "Synthetic/replay simulator data; not live customer evidence.",
        "tps": float(run.tps),
        "speed": float(run.speed),
        "batch_size": int(run.batch_size),
        "total_events": total,
        "emitted_events": int(run.emitted_events or 0),
        "cursor": int(run.cursor or 0),
        "remaining_events": remaining,
        "progress_pct": progress,
        "checkpoint": {"cursor": int(run.cursor or 0), "emitted_events": int(run.emitted_events or 0)},
        "config": {k: v for k, v in (run.config or {}).items() if k != "fixture_records"},
        "last_error": run.last_error,
        "created_by": run.created_by,
        "started_at": _as_utc(run.started_at).isoformat() if run.started_at else None,
        "paused_at": _as_utc(run.paused_at).isoformat() if run.paused_at else None,
        "stopped_at": _as_utc(run.stopped_at).isoformat() if run.stopped_at else None,
        "completed_at": _as_utc(run.completed_at).isoformat() if run.completed_at else None,
        "last_tick_at": _as_utc(run.last_tick_at).isoformat() if run.last_tick_at else None,
    }


def _fixture_seed(seed: str, cursor: int) -> bytes:
    return hashlib.sha256(f"{seed}:{cursor}".encode("utf-8")).digest()


def _synthetic_transaction(seed: str, index: int, occurred_at: datetime) -> dict[str, Any]:
    digest = _fixture_seed(seed, index)
    sender = f"SIM-ACC-{digest[0]:03d}"
    receiver = f"SIM-ACC-{digest[1]:03d}"
    if receiver == sender:
        receiver = f"SIM-ACC-{(digest[1] + 1) % 256:03d}"
    amount = round(5.0 + (int.from_bytes(digest[2:6], "big") % 250_000) / 100.0, 2)
    countries = ("US", "GB", "DE", "SG", "AE", "NG", "BR", "IN")
    channels = ("mobile", "web", "api", "branch", "card")
    return {
        "transaction_id": f"SIM-{seed[:8]}-{index:08d}",
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": amount,
        "currency": ("USD", "EUR", "GBP", "SGD")[digest[6] % 4],
        "occurred_at": occurred_at.isoformat(),
        "source": "simulator",
        "transaction_type": ("TRANSFER", "PAYMENT", "CASH_OUT", "CASH_IN")[digest[7] % 4],
        "channel": channels[digest[8] % len(channels)],
        "country": countries[digest[9] % len(countries)],
        "device_id": f"SIM-DEV-{digest[10]:03d}",
        "ip_address": f"10.{(digest[11] % 200) + 1}.{(digest[12] % 200) + 1}.{(digest[13] % 200) + 1}",
        "synthetic": True,
    }


def _fixture_records(run: SimulatorRun) -> list[dict[str, Any]]:
    raw = (run.config or {}).get("fixture_records")
    if isinstance(raw, list) and raw:
        return [dict(item) for item in raw if isinstance(item, dict)]
    # Deterministic synthetic fixture fallback for a bounded historical replay.
    count = int((run.config or {}).get("fixture_size") or 100)
    base = _as_utc(run.started_at) or utcnow()
    return [
        _synthetic_transaction(str(run.id), i, base - timedelta(minutes=max(0, count - i)))
        for i in range(max(1, min(count, 10_000)))
    ]


def _parse_iso(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _records_for_tick(run: SimulatorRun, count: int) -> list[dict[str, Any]]:
    cursor = int(run.cursor or 0)
    seed = str(run.id)
    now = utcnow()
    base = _as_utc(run.started_at) or now
    if run.mode in {"historical", "accelerated"}:
        fixture = _fixture_records(run)
        parsed_times = [_parse_iso(item.get("occurred_at")) for item in fixture]
        known = [value for value in parsed_times if value is not None]
        fixture_min = min(known) if known else base
        fixture_span = (
            (max(known) - fixture_min).total_seconds() if len(known) > 1 else 0.0
        )
        # Accelerated replay compresses the original fixture time span by
        # ``speed`` and anchors the compressed window so it ends at the run's
        # durable start time. Event time and arrival time (outbox created_at)
        # therefore remain distinct; replay never pretends to be live now.
        origin = base - timedelta(
            seconds=fixture_span / max(0.01, float(run.speed))
        )
        records: list[dict[str, Any]] = []
        for offset in range(count):
            fixture_index = (cursor + offset) % len(fixture)
            source = dict(fixture[fixture_index])
            source["simulator_mode"] = run.mode
            source["synthetic"] = True
            source["source"] = run.source
            original = parsed_times[fixture_index] if parsed_times else None
            if run.mode == "accelerated":
                if original is not None:
                    delta = max(0.0, (original - fixture_min).total_seconds())
                    event_at = origin + timedelta(
                        seconds=delta / max(0.01, float(run.speed))
                    )
                else:
                    event_at = origin + timedelta(
                        seconds=(cursor + offset)
                        / max(0.01, float(run.tps))
                        / max(0.01, float(run.speed))
                    )
                source["occurred_at"] = event_at.isoformat()
            elif original is None:
                source["occurred_at"] = (
                    base + timedelta(seconds=cursor + offset)
                ).isoformat()
            records.append(source)
        return records

    return [
        _synthetic_transaction(
            seed,
            cursor + offset,
            base
            + timedelta(seconds=(cursor + offset) / max(0.01, float(run.tps))),
        )
        | {"simulator_mode": run.mode, "source": run.source}
        for offset in range(count)
    ]


async def create_run(
    db: AsyncSession,
    *,
    org_id: Any,
    actor_id: str,
    actor_email: str | None = None,
    name: str,
    mode: str,
    tps: float | None = None,
    speed: float | None = None,
    batch_size: int | None = None,
    total_events: int | None = None,
    fixture_records: list[dict[str, Any]] | None = None,
) -> SimulatorRun:
    if not settings.SIMULATOR_ENABLED:
        raise SimulatorDisabled("Simulator is disabled (SIMULATOR_ENABLED=false).")
    if not settings.UNIFIED_INGESTION_ENABLED:
        raise SimulatorDisabled("Unified ingestion is disabled (UNIFIED_INGESTION_ENABLED=false).")
    org = _org_uuid(org_id)
    clean_mode = _validate_mode(mode)
    clean_tps = float(tps if tps is not None else settings.SIMULATOR_DEFAULT_TPS)
    if clean_tps <= 0 or clean_tps > 100_000:
        raise ValueError("tps must be > 0 and <= 100000")
    clean_speed = float(speed if speed is not None else 1.0)
    if clean_speed <= 0 or clean_speed > 10_000:
        raise ValueError("speed must be > 0 and <= 10000")
    clean_batch = int(batch_size) if batch_size is not None else max(
        1,
        int(round(clean_tps * max(0.01, float(settings.SIMULATOR_TICK_INTERVAL_SECONDS)))),
    )
    if clean_batch < 1:
        raise ValueError("batch_size must be >= 1")
    clean_batch = min(clean_batch, max(1, int(settings.SIMULATOR_MAX_BATCH_PER_TICK)))

    fixture = [dict(r) for r in (fixture_records or []) if isinstance(r, dict)]
    if total_events is not None and int(total_events) < 0:
        raise ValueError("total_events must be >= 0")
    if total_events is None and clean_mode in {"historical", "accelerated"}:
        effective_total = len(fixture) if fixture else 100
    else:
        effective_total = int(total_events) if total_events is not None else None
    if effective_total is not None and effective_total > int(settings.SIMULATOR_MAX_TOTAL_EVENTS):
        raise ValueError(
            f"total_events exceeds SIMULATOR_MAX_TOTAL_EVENTS ({settings.SIMULATOR_MAX_TOTAL_EVENTS})"
        )

    now = utcnow()
    config: dict[str, Any] = {"fixture_records": fixture} if fixture else {}
    run = SimulatorRun(
        org_id=org,
        name=_clean_name(name),
        mode=clean_mode,
        status=COMPLETED if effective_total == 0 else RUNNING,
        source=f"simulator/{clean_mode}",
        tps=clean_tps,
        speed=clean_speed,
        batch_size=clean_batch,
        total_events=effective_total,
        config=config,
        created_by=str(actor_id),
        started_at=now,
        completed_at=now if effective_total == 0 else None,
    )
    db.add(run)
    await db.flush()
    await append_event(
        db,
        org_id=org,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="SIMULATOR_RUN_STARTED",
        entity_type="SIMULATOR_RUN",
        entity_id=str(run.id),
        payload={
            "run_id": str(run.id),
            "mode": clean_mode,
            "tps": clean_tps,
            "speed": clean_speed,
            "batch_size": clean_batch,
            "total_events": effective_total,
            "synthetic": True,
        },
        description=f"Started {clean_mode} simulator run '{run.name}' (synthetic data).",
    )
    return run


async def get_run(db: AsyncSession, org_id: Any, run_id: Any) -> SimulatorRun | None:
    try:
        rid = run_id if isinstance(run_id, uuid.UUID) else uuid.UUID(str(run_id))
    except (TypeError, ValueError):
        return None
    return (
        await db.execute(
            select(SimulatorRun).where(
                SimulatorRun.id == rid, SimulatorRun.org_id == _org_uuid(org_id)
            )
        )
    ).scalar_one_or_none()


async def list_runs(
    db: AsyncSession, org_id: Any, *, limit: int = 100
) -> list[SimulatorRun]:
    return list(
        (
            await db.execute(
                select(SimulatorRun)
                .where(SimulatorRun.org_id == _org_uuid(org_id))
                .order_by(SimulatorRun.created_at.desc(), SimulatorRun.id.asc())
                .limit(max(1, min(int(limit), 500)))
            )
        )
        .scalars()
        .all()
    )


async def simulator_status(db: AsyncSession, org_id: Any) -> dict[str, Any]:
    org = _org_uuid(org_id)
    rows = (
        await db.execute(
            select(SimulatorRun.status, func.count(SimulatorRun.id))
            .where(SimulatorRun.org_id == org)
            .group_by(SimulatorRun.status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    running_rows = list(
        (
            await db.execute(
                select(SimulatorRun).where(
                    SimulatorRun.org_id == org, SimulatorRun.status == RUNNING
                )
            )
        )
        .scalars()
        .all()
    )
    max_batch = max(1, int(settings.SIMULATOR_MAX_BATCH_PER_TICK))
    backpressured = sum(
        1 for row in running_rows if int(row.batch_size or 0) >= max_batch
    )
    return {
        "org_id": str(org),
        "status": (
            "OPERATIONAL"
            if settings.SIMULATOR_ENABLED and settings.UNIFIED_INGESTION_ENABLED
            else "DISABLED"
        ),
        "enabled": bool(settings.SIMULATOR_ENABLED),
        "unified_ingestion_enabled": bool(settings.UNIFIED_INGESTION_ENABLED),
        "scheduler_enabled": bool(
            settings.SIMULATOR_ENABLED
            and settings.UNIFIED_INGESTION_ENABLED
            and settings.EVENT_OUTBOX_ENABLED
            and settings.EVENT_OUTBOX_CONSUMER_ENABLED
        ),
        "tick_interval_seconds": float(settings.SIMULATOR_TICK_INTERVAL_SECONDS),
        "max_batch_per_tick": max_batch,
        "backpressure_limit_reached": backpressured,
        "counts": counts,
        "modes": list(MODES),
        "data_notice": "Simulator data is synthetic/replay only and never live customer evidence.",
    }


async def _audit_transition(
    db: AsyncSession,
    run: SimulatorRun,
    *,
    action: str,
    actor_id: str,
    actor_email: str | None = None,
    description: str,
) -> None:
    await append_event(
        db,
        org_id=run.org_id,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action=action,
        entity_type="SIMULATOR_RUN",
        entity_id=str(run.id),
        payload={
            "run_id": str(run.id),
            "mode": run.mode,
            "status": run.status,
            "emitted_events": int(run.emitted_events or 0),
            "cursor": int(run.cursor or 0),
        },
        description=description,
    )


async def pause_run(
    db: AsyncSession, run: SimulatorRun, *, actor_id: str, actor_email: str | None = None
) -> SimulatorRun:
    if run.status != RUNNING:
        raise ValueError(f"Cannot pause a {run.status} run")
    run.status = PAUSED
    run.paused_at = utcnow()
    await db.flush()
    await _audit_transition(
        db, run, action="SIMULATOR_RUN_PAUSED", actor_id=actor_id,
        actor_email=actor_email, description=f"Paused simulator run '{run.name}'.",
    )
    return run


async def resume_run(
    db: AsyncSession, run: SimulatorRun, *, actor_id: str, actor_email: str | None = None
) -> SimulatorRun:
    if run.status not in {PAUSED, FAILED}:
        raise ValueError(f"Cannot resume a {run.status} run")
    run.status = RUNNING
    run.paused_at = None
    run.last_error = None
    await db.flush()
    await _audit_transition(
        db, run, action="SIMULATOR_RUN_RESUMED", actor_id=actor_id,
        actor_email=actor_email,
        description=f"Resumed simulator run '{run.name}' from checkpoint {run.cursor}.",
    )
    return run


async def update_run_controls(
    db: AsyncSession,
    run: SimulatorRun,
    *,
    actor_id: str,
    actor_email: str | None = None,
    tps: float | None = None,
    speed: float | None = None,
    batch_size: int | None = None,
) -> SimulatorRun:
    if run.status in {STOPPED, COMPLETED}:
        raise ValueError(f"Cannot update controls for a {run.status} run")
    changed: dict[str, Any] = {}
    if tps is not None:
        value = float(tps)
        if value <= 0 or value > 100_000:
            raise ValueError("tps must be > 0 and <= 100000")
        run.tps = value
        changed["tps"] = value
    if speed is not None:
        value = float(speed)
        if value <= 0 or value > 10_000:
            raise ValueError("speed must be > 0 and <= 10000")
        run.speed = value
        changed["speed"] = value
    if batch_size is not None:
        value = int(batch_size)
        if value < 1:
            raise ValueError("batch_size must be >= 1")
        run.batch_size = min(value, max(1, int(settings.SIMULATOR_MAX_BATCH_PER_TICK)))
        changed["batch_size"] = run.batch_size
    if not changed:
        raise ValueError("At least one of tps, speed or batch_size is required")
    await db.flush()
    await append_event(
        db,
        org_id=run.org_id,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="SIMULATOR_CONTROLS_UPDATED",
        entity_type="SIMULATOR_RUN",
        entity_id=str(run.id),
        payload={
            "run_id": str(run.id),
            "mode": run.mode,
            "changed": changed,
            "tps": float(run.tps),
            "speed": float(run.speed),
            "batch_size": int(run.batch_size),
        },
        description=f"Updated simulator controls for run '{run.name}'.",
    )
    return run


async def stop_run(
    db: AsyncSession, run: SimulatorRun, *, actor_id: str, actor_email: str | None = None
) -> SimulatorRun:
    if run.status in {STOPPED, COMPLETED}:
        return run
    run.status = STOPPED
    run.stopped_at = utcnow()
    await db.flush()
    await _audit_transition(
        db, run, action="SIMULATOR_RUN_STOPPED", actor_id=actor_id,
        actor_email=actor_email, description=f"Stopped simulator run '{run.name}'.",
    )
    return run


async def tick_run(
    db: AsyncSession,
    run: SimulatorRun,
    *,
    actor_id: str,
    max_records: int | None = None,
) -> dict[str, Any]:
    """Emit one bounded batch from the durable checkpoint and advance it."""
    if run.status != RUNNING:
        return {
            "run_id": str(run.id),
            "status": run.status,
            "ticked": False,
            "reason": f"run is {run.status}",
            "emitted_events": int(run.emitted_events or 0),
        }
    if not settings.SIMULATOR_ENABLED or not settings.UNIFIED_INGESTION_ENABLED:
        raise SimulatorDisabled("Simulator or unified ingestion is disabled.")

    batch = int(run.batch_size or 1)
    if max_records is not None:
        batch = min(batch, max(0, int(max_records)))
    batch = min(batch, max(1, int(settings.SIMULATOR_MAX_BATCH_PER_TICK)))
    if run.total_events is not None:
        remaining = max(0, int(run.total_events) - int(run.emitted_events or 0))
        batch = min(batch, remaining)
    if batch <= 0:
        run.status = COMPLETED
        run.completed_at = utcnow()
        await db.flush()
        return {
            "run_id": str(run.id),
            "status": run.status,
            "ticked": False,
            "reason": "no remaining events",
            "emitted_events": int(run.emitted_events or 0),
        }

    records = _records_for_tick(run, batch)
    before_emitted = int(run.emitted_events or 0)
    try:
        async with db.begin_nested():
            result = await ingest_records(
                db,
                org_id=run.org_id,
                records=records,
                source=run.source,
                producer=f"simulator:{run.id}",
                actor_id=str(actor_id),
                correlation_id=f"sim-run:{run.id}:{run.cursor}",
            )
    except Exception as exc:  # noqa: BLE001 - record failure state, never lose checkpoint
        # Store only the exception class: payload values or secrets from a
        # validation error must never leak into run state or audit records.
        run.status = FAILED
        run.last_error = type(exc).__name__[:MAX_ERROR_LENGTH]
        await db.flush()
        await append_event(
            db,
            org_id=run.org_id,
            actor_id=str(actor_id),
            action="SIMULATOR_RUN_FAILED",
            entity_type="SIMULATOR_RUN",
            entity_id=str(run.id),
            outcome="FAILED",
            payload={
                "run_id": str(run.id),
                "mode": run.mode,
                "status": FAILED,
                "error_type": type(exc).__name__,
                "cursor": int(run.cursor or 0),
                "emitted_events": before_emitted,
            },
            description=f"Simulator run '{run.name}' failed; checkpoint preserved for resume.",
        )
        return {
            "run_id": str(run.id),
            "status": FAILED,
            "ticked": False,
            "error": type(exc).__name__,
            "emitted_events": before_emitted,
            "run": run_to_dict(run),
        }

    run.cursor = int(run.cursor or 0) + len(records)
    run.emitted_events = before_emitted + len(records)
    run.last_tick_at = utcnow()
    run.last_error = None
    completed = (
        run.total_events is not None and run.emitted_events >= int(run.total_events)
    )
    if completed:
        run.status = COMPLETED
        run.completed_at = utcnow()
    await db.flush()
    await append_event(
        db,
        org_id=run.org_id,
        actor_id=str(actor_id),
        action=(
            "SIMULATOR_RUN_COMPLETED" if completed else "SIMULATOR_TICK"
        ),
        entity_type="SIMULATOR_RUN",
        entity_id=str(run.id),
        payload={
            "run_id": str(run.id),
            "mode": run.mode,
            "batch": len(records),
            "accepted": int(result.get("accepted", 0)),
            "duplicates": int(result.get("duplicates", 0)),
            "dead_lettered": int(result.get("dead_lettered", 0)),
            "emitted_events": run.emitted_events,
            "cursor": run.cursor,
            "status": run.status,
        },
        description=(
            f"Simulator run '{run.name}' tick: {result.get('accepted', 0)} accepted, "
            f"{result.get('dead_lettered', 0)} dead-lettered, status {run.status}."
        ),
    )
    return {
        "run_id": str(run.id),
        "status": run.status,
        "ticked": True,
        "batch": len(records),
        **result,
        "run": run_to_dict(run),
    }


async def tick_active_runs(limit: int = 20) -> dict[str, Any]:
    """Scheduler entry point: tick up to ``limit`` RUNNING runs (all tenants)."""
    from app.db.database import AsyncSessionLocal

    if not (settings.SIMULATOR_ENABLED and settings.UNIFIED_INGESTION_ENABLED):
        return {"status": "DISABLED", "ticked": 0, "results": []}
    async with AsyncSessionLocal() as db:
        run_ids = list(
            (
                await db.execute(
                    select(SimulatorRun.id)
                    .where(SimulatorRun.status == RUNNING)
                    .order_by(SimulatorRun.updated_at.asc(), SimulatorRun.id.asc())
                    .limit(max(1, min(int(limit), 100)))
                )
            )
            .scalars()
            .all()
        )
    results: list[dict[str, Any]] = []
    for run_id in run_ids:
        async with AsyncSessionLocal() as db:
            run = await db.get(SimulatorRun, run_id)
            if run is None or run.status != RUNNING:
                continue
            try:
                out = await tick_run(db, run, actor_id="system:simulator")
                await db.commit()
                results.append(
                    {"run_id": str(run_id), "status": out.get("status"), "ticked": out.get("ticked")}
                )
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                results.append(
                    {"run_id": str(run_id), "status": "ERROR", "error": type(exc).__name__}
                )
    return {"status": "OK", "ticked": len(results), "results": results}
