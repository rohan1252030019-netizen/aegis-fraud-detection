"""Reconcile the authoritative SQL outbox/transactions with derived v3 stores.

Examples:
    python scripts/reconcile_v3.py --org-id <uuid>
    python scripts/reconcile_v3.py --org-id <uuid> --max-ids 1000
    python scripts/reconcile_v3.py --org-id <uuid> --skip-neo4j --skip-feature-store

Output is JSON without payload bodies or credentials. Exit codes:
    0  OK (all enabled stores balanced; disabled stores ignored)
    2  MISMATCH or INCOMPLETE (drift, unavailable enabled store, or truncation)
    1  CLI/runtime error (sanitized exception type only)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)


def _print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.core.config import settings
    from app.db.database import build_async_engine
    from app.services.neo4j_graph import close_graph_driver
    from app.services.reconciliation import reconcile_tenant

    engine = build_async_engine(args.database_url or settings.DATABASE_URL)
    factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    try:
        return await reconcile_tenant(
            factory,
            args.org_id,
            max_ids=args.max_ids,
            check_clickhouse=not args.skip_clickhouse,
            check_neo4j=not args.skip_neo4j,
            check_feature_store=not args.skip_feature_store,
        )
    finally:
        await engine.dispose()
        try:
            await close_graph_driver()
        except Exception:  # noqa: BLE001 - best-effort driver cleanup
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org-id", required=True, type=uuid.UUID)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--max-ids", type=int, default=1000)
    parser.add_argument("--skip-clickhouse", action="store_true")
    parser.add_argument("--skip-neo4j", action="store_true")
    parser.add_argument("--skip-feature-store", action="store_true")
    args = parser.parse_args()
    if args.max_ids < 1 or args.max_ids > 50_000:
        parser.error("--max-ids must be between 1 and 50000")
    try:
        payload = asyncio.run(_run(args))
    except Exception as exc:  # noqa: BLE001 - CLI boundary, never echo raw messages
        _print({"status": "ERROR", "error": type(exc).__name__})
        return 1
    _print(payload)
    return 0 if payload.get("status") == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
