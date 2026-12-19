"""AEGIS - Ingestion and analysis helpers.

These helpers exist so the upload route cannot silently truncate data. Every
limit is explicit, configurable and reported in the response.

Account aggregates are accumulated only from rows that were actually inserted,
so re-uploading the same file does not double-count totals.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable, Iterator

import pandas as pd
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.transaction import Account, Transaction
from ml.features.p0_signals import OPTIONAL_TELEMETRY_COLUMNS

PERSISTED_OPTIONAL_COLUMNS: tuple[str, ...] = (
    *OPTIONAL_TELEMETRY_COLUMNS,
    "source_country",
    "destination_country",
    "ja3_hash",
)

SQLITE_IN_CHUNK = 500


def chunked(sequence: list[Any], size: int) -> Iterator[list[Any]]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    for start in range(0, len(sequence), size):
        yield sequence[start : start + size]


def chunk_frame(frame: pd.DataFrame, size: int) -> Iterator[pd.DataFrame]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    for start in range(0, len(frame), size):
        yield frame.iloc[start : start + size]


def validate_upload_filename(filename: str | None) -> tuple[bool, str, str]:
    """Return (ok, extension, error). Rejects traversal and null bytes."""
    name = (filename or "").strip()
    if not name:
        return False, "", "Uploaded file has no filename."
    if "\x00" in name:
        return False, "", "Filename contains a null byte."
    if len(name) > 255:
        return False, "", "Filename exceeds 255 characters."
    if any(sep in name for sep in ("/", "\\")) or ".." in name:
        return False, "", "Filename contains a path separator or traversal sequence."
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in {"csv", "json"}:
        return False, ext, f"Unsupported file format '.{ext}'. AEGIS accepts .csv or .json only."
    return True, ext, ""


def _empty_activity() -> dict[str, Any]:
    return {
        "total_sent": Decimal(0),
        "total_received": Decimal(0),
        "total_transactions": 0,
        "first_seen": None,
        "last_seen": None,
    }


def _touch_bounds(entry: dict[str, Any], timestamp: datetime | None) -> None:
    if timestamp is None:
        return
    if entry["first_seen"] is None or timestamp < entry["first_seen"]:
        entry["first_seen"] = timestamp
    if entry["last_seen"] is None or timestamp > entry["last_seen"]:
        entry["last_seen"] = timestamp


def _accumulate(
    activity: dict[str, dict[str, Any]],
    account_id: str,
    amount: Decimal,
    timestamp: datetime | None,
    direction: str,
) -> None:
    entry = activity.setdefault(str(account_id), _empty_activity())
    if direction == "sent":
        entry["total_sent"] += amount
    else:
        entry["total_received"] += amount
    entry["total_transactions"] += 1
    _touch_bounds(entry, timestamp)


async def persist_transactions(
    db: AsyncSession,
    org_id,
    frame: pd.DataFrame,
    *,
    batch_size: int = 1000,
    max_rows: int = 0,
    progress_callback: Callable[[int, int], None] | None = None,
    event_context=None,
    emit_transaction_events: bool | None = None,
    event_source: str | None = None,
) -> dict[str, Any]:
    """Persist every eligible row in bounded chunks.

    ``max_rows > 0`` is an explicit operator limit. The returned metadata says
    exactly how many rows were requested, written, skipped as duplicates and
    truncated, so a caller can never mistake a partial write for a full one.

    ``event_context`` (a ``BatchEventContext``) enables one outbox row per
    committed batch. It is ``None`` by default, so callers that do not opt in
    (for example the XRPL ingestor) keep the pre-v3 behaviour.

    The returned ``activity`` map contains aggregates for inserted rows only.

    Rows are written with SQLAlchemy Core ``insert()`` executemany batches
    instead of one ORM object per row. On a 100 MB / 663k-row CSV the ORM path
    held the whole batch in the identity map and spent most of its time in
    per-row ``pandas.to_datetime`` calls; parsing timestamps once per batch
    removes that quadratic constant factor.
    """
    requested = int(len(frame))
    if max_rows and max_rows > 0:
        frame = frame.head(max_rows)
    truncated = requested - int(len(frame))
    eligible = int(len(frame))

    inserted = 0
    skipped_existing = 0
    skipped_duplicate_in_file = 0
    emitted_transaction_events = 0
    seen: set[str] = set()
    activity: dict[str, dict[str, Any]] = {}

    for batch in chunk_frame(frame, batch_size):
        batch_inserted = 0
        batch_skipped_existing = 0
        batch_skipped_in_file = 0
        ids = [str(value) for value in batch["transaction_id"].tolist()]
        existing: set[str] = set()
        for id_chunk in chunked(ids, SQLITE_IN_CHUNK):
            existing.update(
                (
                    await db.execute(
                        select(Transaction.transaction_id).where(
                            Transaction.org_id == org_id,
                            Transaction.transaction_id.in_(id_chunk),
                        )
                    )
                )
                .scalars()
                .all()
            )

        records = batch.to_dict("records")
        # Vectorised once per batch instead of once per row.
        if "timestamp" in batch.columns:
            parsed_timestamps = pd.to_datetime(
                batch["timestamp"], errors="coerce", utc=True
            ).tolist()
        else:
            parsed_timestamps = [None] * len(records)

        payload: list[dict[str, Any]] = []
        for index, record in enumerate(records):
            tx_id = str(record["transaction_id"])
            if tx_id in seen:
                skipped_duplicate_in_file += 1
                batch_skipped_in_file += 1
                continue
            seen.add(tx_id)
            if tx_id in existing:
                skipped_existing += 1
                batch_skipped_existing += 1
                continue

            parsed = parsed_timestamps[index]
            timestamp = (
                parsed.to_pydatetime()
                if parsed is not None and not pd.isna(parsed)
                else datetime.now(timezone.utc)
            )
            amount = Decimal(str(record["amount"]))
            sender = str(record["sender_account_id"])
            receiver = str(record["receiver_account_id"])
            meta_json: dict[str, Any] = {}
            for opt_col in PERSISTED_OPTIONAL_COLUMNS:
                val = record.get(opt_col)
                if val is None:
                    continue
                try:
                    if pd.isna(val):
                        continue
                except Exception:
                    pass
                if opt_col == "account_balance":
                    try:
                        meta_json[opt_col] = float(val)
                    except (TypeError, ValueError):
                        continue
                else:
                    s_val = str(val).strip()
                    if s_val and s_val.lower() not in {"nan", "none", "null"}:
                        if opt_col == "ja3_hash":
                            from ml.features.p0_signals import normalize_valid_ja3

                            s_val = normalize_valid_ja3(s_val)
                            if not s_val:
                                continue
                        meta_json[opt_col] = s_val
            ja3_val = meta_json.get("ja3_hash")
            payload.append(
                {
                    "org_id": org_id,
                    "transaction_id": tx_id,
                    "sender_account_id": sender,
                    "receiver_account_id": receiver,
                    "amount": amount,
                    "currency": str(record.get("currency", "INR")),
                    "transaction_type": str(record.get("transaction_type", "TRANSFER")),
                    "timestamp": timestamp,
                    "ja3_hash": str(ja3_val) if ja3_val else None,
                    "metadata_json": meta_json or None,
                }
            )
            _accumulate(activity, sender, amount, timestamp, "sent")
            _accumulate(activity, receiver, amount, timestamp, "received")
            inserted += 1
            batch_inserted += 1

        for insert_chunk in chunked(payload, SQLITE_IN_CHUNK):
            await db.execute(insert(Transaction), insert_chunk)
        await db.flush()
        from app.events.producers import (
            emit_ingestion_batch,
            emit_transaction_ingested,
            transaction_events_enabled,
        )

        # Explicit per-connector override: ``True`` opts this source (e.g. XRPL
        # with XRPL_CONTINUOUS_EVENTS_ENABLED) into per-transaction emission even
        # when the global EVENT_OUTBOX_TRANSACTION_ENABLED flag is off; ``False``
        # opts out even when the global flag is on. EVENT_OUTBOX_ENABLED is still
        # required. Deterministic ids guarantee no double event.
        if emit_transaction_events is None:
            should_emit_transaction_events = transaction_events_enabled()
        else:
            should_emit_transaction_events = bool(emit_transaction_events)
        if should_emit_transaction_events:
            # Phase 3 opt-in streaming emission: one deterministic event per
            # inserted transaction, in the same transaction as the row. Off by
            # default so batch CSV ingestion keeps the bounded batch-event policy.
            event_source_value = (
                event_source
                or getattr(event_context, "source", None)
                or "ingestion"
            )
            for rec in payload:
                meta = rec.get("metadata_json") or {}
                if await emit_transaction_ingested(
                    db,
                    org_id=org_id,
                    transaction_id=rec["transaction_id"],
                    sender_account_id=rec["sender_account_id"],
                    receiver_account_id=rec["receiver_account_id"],
                    amount=rec["amount"],
                    currency=rec["currency"],
                    occurred_at=rec["timestamp"],
                    source=event_source_value,
                    transaction_type=rec.get("transaction_type"),
                    device_id=meta.get("device_id"),
                    ip_address=meta.get("ip_address"),
                    location=meta.get("location"),
                    country=meta.get("country") or meta.get("source_country"),
                    channel=meta.get("channel"),
                    account_balance=meta.get("account_balance"),
                    ja3_hash=rec.get("ja3_hash"),
                    emit_enabled=should_emit_transaction_events,
                ):
                    emitted_transaction_events += 1
        if event_context is not None:
            # Same transaction as the rows above: a rollback removes both.
            await emit_ingestion_batch(
                db,
                event_context,
                rows_inserted=batch_inserted,
                rows_skipped_existing=batch_skipped_existing,
                rows_skipped_duplicate_in_file=batch_skipped_in_file,
                batch_size=batch_size,
            )
        # Yield so upload progress polling and health checks stay responsive
        # while a multi-hundred-thousand-row batch is being written.
        await asyncio.sleep(0)
        if progress_callback is not None:
            progress_callback(inserted + skipped_existing + skipped_duplicate_in_file, eligible)

    result = {
        "requested": requested,
        "eligible": eligible,
        "inserted": inserted,
        "skipped_existing": skipped_existing,
        "skipped_duplicate_in_file": skipped_duplicate_in_file,
        "truncated": truncated,
        "max_rows": max_rows,
        "batch_size": batch_size,
        "activity": activity,
    }
    # Preserve the historical metadata contract for plain batch callers; only
    # expose the streaming counter when per-transaction emission was requested.
    if emit_transaction_events is not None or transaction_events_enabled():
        result["events_emitted"] = emitted_transaction_events
    return result


def aggregate_account_activity(frame: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Compute per-account totals and activity bounds in one pass."""
    if frame.empty:
        return {}
    parsed = frame.copy()
    parsed["timestamp"] = pd.to_datetime(parsed["timestamp"], errors="coerce", utc=True)

    sent = parsed.groupby("sender_account_id").agg(
        total_sent=("amount", "sum"),
        sent_count=("amount", "count"),
        sent_first=("timestamp", "min"),
        sent_last=("timestamp", "max"),
    )
    received = parsed.groupby("receiver_account_id").agg(
        total_received=("amount", "sum"),
        received_count=("amount", "count"),
        received_first=("timestamp", "min"),
        received_last=("timestamp", "max"),
    )

    accounts = set(sent.index).union(received.index)
    activity: dict[str, dict[str, Any]] = {}
    for account_id in accounts:
        s = sent.loc[account_id] if account_id in sent.index else None
        r = received.loc[account_id] if account_id in received.index else None
        first_candidates = [
            value
            for value in (
                s["sent_first"] if s is not None else None,
                r["received_first"] if r is not None else None,
            )
            if value is not None and not pd.isna(value)
        ]
        last_candidates = [
            value
            for value in (
                s["sent_last"] if s is not None else None,
                r["received_last"] if r is not None else None,
            )
            if value is not None and not pd.isna(value)
        ]
        activity[str(account_id)] = {
            "total_sent": Decimal(str(s["total_sent"])) if s is not None else Decimal(0),
            "total_received": Decimal(str(r["total_received"])) if r is not None else Decimal(0),
            "total_transactions": int(
                (int(s["sent_count"]) if s is not None else 0)
                + (int(r["received_count"]) if r is not None else 0)
            ),
            "first_seen": min(first_candidates) if first_candidates else None,
            "last_seen": max(last_candidates) if last_candidates else None,
        }
    return activity


async def upsert_accounts(
    db: AsyncSession,
    org_id,
    activity: dict[str, dict[str, Any]],
    *,
    batch_size: int = 1000,
) -> dict[str, int]:
    """Create or update every account in the activity map, in chunks."""
    account_ids = sorted(activity)
    created = 0
    updated = 0
    for id_chunk in chunked(account_ids, min(batch_size, SQLITE_IN_CHUNK)):
        existing = {
            account.account_id: account
            for account in (
                await db.execute(
                    select(Account).where(
                        Account.org_id == org_id,
                        Account.account_id.in_(id_chunk),
                    )
                )
            )
            .scalars()
            .all()
        }
        for account_id in id_chunk:
            values = activity[account_id]
            account = existing.get(account_id)
            if account is None:
                account = Account(
                    org_id=org_id,
                    account_id=account_id,
                    total_transactions=values["total_transactions"],
                    total_sent=values["total_sent"],
                    total_received=values["total_received"],
                    first_seen=_to_datetime(values["first_seen"]),
                    last_seen=_to_datetime(values["last_seen"]),
                )
                db.add(account)
                created += 1
            else:
                account.total_transactions += values["total_transactions"]
                account.total_sent += values["total_sent"]
                account.total_received += values["total_received"]
                incoming_first = _to_datetime(values["first_seen"])
                if incoming_first is not None:
                    existing_first = _to_datetime(account.first_seen)
                    if existing_first is None or incoming_first < existing_first:
                        account.first_seen = incoming_first
                incoming_last = _to_datetime(values["last_seen"])
                if incoming_last is not None:
                    existing_last = _to_datetime(account.last_seen)
                    if existing_last is None or incoming_last > existing_last:
                        account.last_seen = incoming_last
                updated += 1
        await db.flush()
    return {"created": created, "updated": updated}


async def apply_investigation_risk_to_account(
    db: AsyncSession,
    org_id: Any,
    account_id: str,
    investigation_payload: dict[str, Any],
) -> None:
    """Propagate computed pipeline risk scores/classification onto the Account row."""
    profile = investigation_payload.get("risk_profile") or {}
    composite = float(profile.get("composite_score") or 0.0)
    risk_level = str(profile.get("risk_level") or "LOW")
    temporal_score = float(profile.get("temporal_score") or 0.0)
    behavioral_score = float(profile.get("behavioral_score") or 0.0)
    graph_score = float(profile.get("graph_score") or 0.0)
    individual_score = round(max(temporal_score, behavioral_score), 2)

    classification = "NORMAL"
    if risk_level in {"CRITICAL", "HIGH"}:
        classification = "CONFIRMED_MULE" if risk_level == "CRITICAL" else "POTENTIAL_MULE"
    elif graph_score >= 50.0:
        classification = "HIGH_RISK_CLUSTER"
    elif composite >= 35.0:
        classification = "UNUSUAL"

    account = (
        await db.execute(
            select(Account).where(
                Account.org_id == org_id,
                Account.account_id == str(account_id),
            )
        )
    ).scalar_one_or_none()
    if account is None:
        return
    account.individual_risk_score = individual_score
    account.network_risk_score = round(graph_score, 2)
    account.composite_risk_score = round(composite, 2)
    account.risk_level = risk_level
    account.classification = classification
    await db.flush()


def _to_datetime(value: Any):
    if value is None:
        return None
    parsed = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(parsed):
        return None
    return parsed.to_pydatetime()


def select_analysis_accounts(
    accounts: Iterable[str],
    max_accounts: int = 0,
) -> tuple[list[str], bool]:
    """Return (selected, truncated). 0 means all accounts."""
    ordered = sorted({str(account) for account in accounts})
    if max_accounts and max_accounts > 0 and len(ordered) > max_accounts:
        return ordered[:max_accounts], True
    return ordered, False
