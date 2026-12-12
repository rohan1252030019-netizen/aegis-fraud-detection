"""AEGIS - Bounded transaction subgraph loader.

Prevents unbounded full-tenant table scans into Pandas DataFrames during
single-account investigations and counterfactual what-if analyses. Loads the
target account's direct transactions plus 1-hop neighborhood activity up to an
explicit configurable ceiling, reporting truncation honestly.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

import pandas as pd
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.transaction import Transaction
from ml.features.p0_signals import OPTIONAL_TELEMETRY_COLUMNS

LOADER_OPTIONAL_COLUMNS: tuple[str, ...] = (
    *OPTIONAL_TELEMETRY_COLUMNS,
    "source_country",
    "destination_country",
    "ja3_hash",
)


async def load_direct_transactions(
    db: AsyncSession, org_id: UUID, account_id: str, limit: int
) -> list[Transaction]:
    """Merge two bounded index reads, deduplicating transfers to the same account."""
    candidates = []
    for participant in (Transaction.sender_account_id, Transaction.receiver_account_id):
        matches = (
            select(Transaction.id, Transaction.timestamp)
            .where(Transaction.org_id == org_id, participant == account_id)
            .order_by(Transaction.timestamp.desc())
            .limit(limit)
            .subquery()
        )
        candidates.append(select(matches.c.id, matches.c.timestamp))
    combined = candidates[0].union(candidates[1]).subquery()
    query = (
        select(Transaction)
        .join(combined, Transaction.id == combined.c.id)
        .order_by(combined.c.timestamp.desc())
        .limit(limit)
    )
    return list((await db.scalars(query)).all())


def _rows_to_frame(rows: list[Transaction]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(
            columns=[
                "transaction_id",
                "sender_account_id",
                "receiver_account_id",
                "amount",
                "currency",
                "transaction_type",
                "timestamp",
                *LOADER_OPTIONAL_COLUMNS,
            ]
        )
    records = []
    for t in rows:
        meta = t.metadata_json if isinstance(t.metadata_json, dict) else {}
        rec: dict[str, Any] = {
            "transaction_id": t.transaction_id,
            "sender_account_id": t.sender_account_id,
            "receiver_account_id": t.receiver_account_id,
            "amount": float(t.amount),
            "currency": t.currency,
            "transaction_type": t.transaction_type,
            "timestamp": t.timestamp.isoformat() if t.timestamp else "",
        }
        for col in LOADER_OPTIONAL_COLUMNS:
            if col in meta:
                rec[col] = meta[col]
        if getattr(t, "ja3_hash", None) and not rec.get("ja3_hash"):
            rec["ja3_hash"] = t.ja3_hash
        records.append(rec)
    return pd.DataFrame(records)


async def load_account_subgraph_transactions(
    db: AsyncSession,
    org_id: UUID | str,
    account_id: str,
    *,
    max_rows: int | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load bounded 1-hop/2-hop neighborhood transactions around ``account_id``.

    Ensures the target account's own transactions are always prioritized first,
    then expands across counterparties up to ``max_rows``.
    """
    limit = max_rows if (max_rows is not None and max_rows > 0) else max(
        1, int(settings.INVESTIGATION_MAX_TX_ROWS)
    )
    org_uuid = UUID(str(org_id))

    total_org_count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Transaction)
                .where(Transaction.org_id == org_uuid)
            )
        ).scalar_one()
    )

    # 1. Direct transactions touching the investigated account (newest first)
    direct_rows = await load_direct_transactions(db, org_uuid, account_id, limit)
    by_id: dict[str, Transaction] = {str(r.id): r for r in direct_rows}

    # 2. 1-hop counterparty neighborhood transactions for graph topology (cycles, bridges)
    remaining = max(0, limit - len(by_id))
    neighbors: set[str] = set()
    for tx in direct_rows:
        if tx.sender_account_id != account_id:
            neighbors.add(tx.sender_account_id)
        if tx.receiver_account_id != account_id:
            neighbors.add(tx.receiver_account_id)

    if remaining > 0 and neighbors:
        neighbor_list = sorted(neighbors)[:500]
        hop_stmt = (
            select(Transaction)
            .where(
                Transaction.org_id == org_uuid,
                or_(
                    Transaction.sender_account_id.in_(neighbor_list),
                    Transaction.receiver_account_id.in_(neighbor_list),
                ),
            )
            .order_by(Transaction.timestamp.desc())
            .limit(remaining)
        )
        for tx in (await db.execute(hop_stmt)).scalars().all():
            by_id.setdefault(str(tx.id), tx)

    rows = list(by_id.values())
    rows.sort(key=lambda r: r.timestamp or "", reverse=False)

    meta = {
        "total_org_transactions": total_org_count,
        "loaded_transactions": len(rows),
        "direct_transactions": len(direct_rows),
        "neighbor_accounts": len(neighbors),
        "max_rows": limit,
        "truncated": total_org_count > len(rows),
    }
    return _rows_to_frame(rows), meta
