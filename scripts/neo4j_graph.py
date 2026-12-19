"""Inspect, backfill and clear the Phase 4 Neo4j graph projection.

Examples:
    python scripts/neo4j_graph.py status --org-id <uuid>
    python scripts/neo4j_graph.py backfill --org-id <uuid> --batch-size 500
    python scripts/neo4j_graph.py findings --org-id <uuid> --account-id ACC_001
    python scripts/neo4j_graph.py rebuild --org-id <uuid> --batch-size 500
    python scripts/neo4j_graph.py correct --org-id <uuid> --transaction-id TX-1
    python scripts/neo4j_graph.py clear --org-id <uuid> --yes

``status`` reports DISABLED/UNAVAILABLE when the flag is off or Neo4j cannot
be reached and exits 2. ``backfill`` snapshots the authoritative SQL
``transactions`` table for one tenant in bounded keyset pages with idempotent
``MERGE`` writes. ``rebuild`` clears one tenant's derived graph and replay-
backfills it from SQL, recording an audit event. ``correct`` replaces one
transaction's projected edges from authoritative SQL and records an audit
event. ``clear`` deletes only the named tenant's projected nodes and requires
an explicit ``--yes``. Nothing here touches another tenant.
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
    from app.services.neo4j_graph import (
        backfill_transactions,
        clear_tenant_graph,
        close_graph_driver,
        correct_transaction_projection,
        graph_status,
        query_findings,
        rebuild_tenant_graph,
    )

    def _factory():
        engine = build_async_engine(args.database_url or settings.DATABASE_URL)
        return engine, async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    try:
        if args.command == "status":
            return await graph_status(org_id=args.org_id)
        if args.command == "findings":
            if not args.org_id or not args.account_id:
                raise SystemExit("findings requires --org-id and --account-id")
            return await query_findings(
                args.org_id,
                args.account_id,
                since=args.since,
                until=args.until,
                max_cycles=args.max_cycles,
            )
        if args.command == "clear":
            if not args.org_id:
                raise SystemExit("clear requires --org-id")
            if not args.yes:
                raise SystemExit("clear is destructive; pass --yes to confirm")
            return await clear_tenant_graph(args.org_id)
        if args.command == "backfill":
            if not args.org_id:
                raise SystemExit("backfill requires --org-id")
            engine = build_async_engine(args.database_url or settings.DATABASE_URL)
            factory = async_sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
                autoflush=False,
            )
            try:
                result = await backfill_transactions(
                    factory,
                    args.org_id,
                    batch_size=args.batch_size,
                    limit=args.limit,
                )
            finally:
                await engine.dispose()
            result["status"] = await graph_status(org_id=args.org_id)
            return result
        if args.command == "rebuild":
            if not args.org_id:
                raise SystemExit("rebuild requires --org-id")
            engine, factory = _factory()
            try:
                result = await rebuild_tenant_graph(
                    factory,
                    args.org_id,
                    batch_size=args.batch_size,
                    limit=args.limit,
                    actor_id=args.actor_id,
                )
            finally:
                await engine.dispose()
            result["graph_status"] = await graph_status(org_id=args.org_id)
            return result
        if args.command == "correct":
            if not args.org_id or not args.transaction_id:
                raise SystemExit("correct requires --org-id and --transaction-id")
            engine, factory = _factory()
            try:
                result = await correct_transaction_projection(
                    factory,
                    args.org_id,
                    args.transaction_id,
                    actor_id=args.actor_id,
                )
            finally:
                await engine.dispose()
            result["graph_status"] = await graph_status(org_id=args.org_id)
            return result
        raise SystemExit(f"unknown command: {args.command}")
    finally:
        await close_graph_driver()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="projection counts and lag")
    p_status.add_argument("--org-id", default=None)

    p_backfill = sub.add_parser("backfill", help="snapshot SQL transactions into Neo4j")
    p_backfill.add_argument("--org-id", required=True)
    p_backfill.add_argument("--batch-size", type=int, default=500)
    p_backfill.add_argument("--limit", type=int, default=None)
    p_backfill.add_argument("--database-url", default=None)

    p_findings = sub.add_parser("findings", help="graph findings for one account")
    p_findings.add_argument("--org-id", required=True)
    p_findings.add_argument("--account-id", required=True)
    p_findings.add_argument("--since", default=None)
    p_findings.add_argument("--until", default=None)
    p_findings.add_argument("--max-cycles", type=int, default=3)

    p_rebuild = sub.add_parser("rebuild", help="clear and rebuild one tenant graph from SQL")
    p_rebuild.add_argument("--org-id", required=True)
    p_rebuild.add_argument("--batch-size", type=int, default=500)
    p_rebuild.add_argument("--limit", type=int, default=None)
    p_rebuild.add_argument("--database-url", default=None)
    p_rebuild.add_argument("--actor-id", default="cli:neo4j")

    p_correct = sub.add_parser("correct", help="replace one transaction projection from SQL")
    p_correct.add_argument("--org-id", required=True)
    p_correct.add_argument("--transaction-id", required=True)
    p_correct.add_argument("--database-url", default=None)
    p_correct.add_argument("--actor-id", default="cli:neo4j")

    p_clear = sub.add_parser("clear", help="delete one tenant's projected graph")
    p_clear.add_argument("--org-id", required=True)
    p_clear.add_argument("--yes", action="store_true")

    args = parser.parse_args()
    if args.org_id:
        try:
            args.org_id = uuid.UUID(args.org_id)
        except ValueError as exc:
            parser.error(f"--org-id is not a valid UUID: {exc}")
    try:
        payload = asyncio.run(_run(args))
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        _print({"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    _print(payload)
    if args.command in {"status", "findings"} and payload.get("status") == "UNAVAILABLE":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
