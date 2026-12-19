"""AEGIS - command line status/backfill helper for the Phase 5 ClickHouse store.

Examples:
    python scripts/clickhouse_analytics.py --status
    python scripts/clickhouse_analytics.py --backfill --org-id <uuid>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: E402,F401
from app.db.database import AsyncSessionLocal  # noqa: E402
from app.services.clickhouse_analytics import (  # noqa: E402
    ClickHouseUnavailable,
    backfill_outbox_events,
    clickhouse_status,
    ensure_schema,
)


def _print(payload: dict) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


async def _run(args: argparse.Namespace) -> int:
    if args.status:
        _print(await clickhouse_status())
        return 0
    if args.schema:
        try:
            _print(await ensure_schema())
        except ClickHouseUnavailable as exc:
            _print({"status": "UNAVAILABLE", "reason": str(exc)})
            return 2
        return 0
    if args.backfill:
        try:
            result = await backfill_outbox_events(
                AsyncSessionLocal,
                org_id=args.org_id,
                batch_size=args.batch_size,
                limit=args.limit,
            )
        except ClickHouseUnavailable as exc:
            _print({"status": "UNAVAILABLE", "reason": str(exc)})
            return 2
        _print(result)
        return 0
    _print({"status": "NO_ACTION", "reason": "choose --status, --schema or --backfill"})
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--schema", action="store_true")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--org-id", type=uuid.UUID, default=None)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
