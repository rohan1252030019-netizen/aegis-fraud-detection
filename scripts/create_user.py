"""Provision an AEGIS organization owner without open registration.

Self-service ``/register`` was removed in B5. Use this script on the air-gapped
host to create the first ADMIN and any later accounts:

    python scripts/create_user.py --email analyst@bank.example \
        --full-name "A. Analyst" --org "Bank Fraud Ops" --role ADMIN

The password is read from a prompt (or AEGIS_NEW_USER_PASSWORD) so it never
lands in shell history.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from sqlalchemy import select  # noqa: E402

from app.core.security import get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import AsyncSessionLocal, engine  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "default-org"


async def create_user(
    email: str,
    full_name: str,
    org_name: str,
    role: str,
    password: str,
) -> str:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if existing:
            raise SystemExit(f"User {email} already exists")

        org = (await db.execute(
            select(Organization).where(Organization.name == org_name)
        )).scalar_one_or_none()
        if org is None:
            org = Organization(name=org_name, slug=_slug(org_name), is_active=True)
            db.add(org)
            await db.flush()

        user = User(
            org_id=org.id,
            email=email,
            hashed_password=get_password_hash(password),
            full_name=full_name,
            role=role,
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.commit()
        return str(user.id)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an AEGIS user (no open registration).")
    parser.add_argument("--email", required=True)
    parser.add_argument("--full-name", required=True)
    parser.add_argument("--org", required=True)
    parser.add_argument(
        "--role",
        default=UserRole.ANALYST.value,
        choices=[r.value for r in UserRole],
    )
    args = parser.parse_args()

    password = os.environ.get("AEGIS_NEW_USER_PASSWORD")
    if not password:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            raise SystemExit("Passwords do not match")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters")
    if len(password.encode("utf-8")) > 72:
        raise SystemExit("Password must be at most 72 bytes when UTF-8 encoded")

    user_id = asyncio.run(
        create_user(args.email, args.full_name, args.org, args.role, password)
    )
    print(f"Created {args.role} user {args.email} in organization '{args.org}' ({user_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
