"""Backfill and verify the Phase 2 TimescaleDB shadow time-series store.

Runs against a PostgreSQL database with TimescaleDB enabled and Alembic head
applied (the optional ``docker-compose.timescale.yml`` override).

Examples:
    python scripts/timescale_backfill.py --org-id <uuid>
    python scripts/timescale_backfill.py --chunk-size 1000 --max-chunks 5
    python scripts/timescale_backfill.py --verify-parity --org-id <uuid>
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.services.timescale import (  # noqa: E402
    TimescaleUnavailable,
    backfill_transactions,
    continuous_aggregate_snapshot,
    parity_snapshot,
    refresh_daily_entity_features,
    timescale_status,
)


async def _run(args: argparse.Namespace) -> dict:
    database_url = args.database_url or settings.DATABASE_URL
    engine = build_async_engine(database_url)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    report: dict = {}
    try:
        async with session_factory() as db:
            report["status"] = await timescale_status(db)
        if args.status_only:
            return report

        if args.verify_parity:
            if not args.org_id:
                raise SystemExit("--verify-parity requires --org-id")
            async with session_factory() as db:
                await refresh_daily_entity_features(db)
                report["parity"] = await parity_snapshot(db, args.org_id)
                report["continuous_aggregate"] = await continuous_aggregate_snapshot(
                    db, args.org_id
                )
            return report

        async with session_factory() as db:
            report["backfill"] = await backfill_transactions(
                db,
                org_id=args.org_id,
                chunk_size=args.chunk_size,
                max_chunks=args.max_chunks,
                restart=args.restart,
            )
        if args.org_id:
            async with session_factory() as db:
                await refresh_daily_entity_features(db)
                report["parity"] = await parity_snapshot(db, args.org_id)
                report["continuous_aggregate"] = await continuous_aggregate_snapshot(
                    db, args.org_id
                )
        return report
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS TimescaleDB shadow backfill/verify")
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL")
    parser.add_argument("--org-id", default=None, help="Tenant UUID; omit for all tenants")
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=settings.TIMESCALE_BACKFILL_CHUNK_SIZE,
        help="Rows copied per resumable chunk",
    )
    parser.add_argument(
        "--max-chunks",
        type=int,
        default=None,
        help="Stop after N chunks (resume on the next run)",
    )
    parser.add_argument("--restart", action="store_true", help="Reset the cursor first")
    parser.add_argument("--status-only", action="store_true")
    parser.add_argument("--verify-parity", action="store_true")
    args = parser.parse_args()
    if args.org_id:
        try:
            args.org_id = uuid.UUID(args.org_id)
        except ValueError as exc:
            parser.error(f"--org-id is not a valid UUID: {exc}")

    try:
        report = asyncio.run(_run(args))
    except TimescaleUnavailable as exc:
        print(json.dumps({"status": "UNAVAILABLE", "reason": str(exc)}, indent=2))
        return 2
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
