"""Inspect and clear the Phase 3 Redis online feature store.

Examples:
    python scripts/redis_features.py status
    python scripts/redis_features.py status --org-id <uuid>
    python scripts/redis_features.py read --org-id <uuid> --entity-id ACC_001
    python scripts/redis_features.py clear --org-id <uuid> --yes

Everything goes through the bounded ``SCAN`` helpers in
``app.services.feature_store`` (never ``KEYS *``). ``clear`` deletes only one
tenant's namespace and requires an explicit ``--yes``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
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
    from app.services.feature_store import (
        clear_tenant_features,
        feature_store_status,
        get_entity_features,
    )

    if args.command == "status":
        return await feature_store_status(org_id=args.org_id)
    if args.command == "read":
        if not args.org_id or not args.entity_id:
            raise SystemExit("read requires --org-id and --entity-id")
        return await get_entity_features(args.org_id, args.entity_id)
    if args.command == "clear":
        if not args.org_id:
            raise SystemExit("clear requires --org-id")
        if not args.yes:
            raise SystemExit("clear is destructive; pass --yes to confirm")
        return await clear_tenant_features(args.org_id)
    raise SystemExit(f"unknown command: {args.command}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="health, freshness and lag summary")
    p_status.add_argument("--org-id", default=None)

    p_read = sub.add_parser("read", help="read one entity with freshness metadata")
    p_read.add_argument("--org-id", required=True)
    p_read.add_argument("--entity-id", required=True)

    p_clear = sub.add_parser("clear", help="delete one tenant's feature namespace")
    p_clear.add_argument("--org-id", required=True)
    p_clear.add_argument("--yes", action="store_true")

    args = parser.parse_args()
    try:
        payload = asyncio.run(_run(args))
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        _print({"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    _print(payload)
    if args.command == "read" and payload.get("status") == "UNAVAILABLE":
        return 2
    if args.command == "status" and payload.get("status") == "UNAVAILABLE":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
