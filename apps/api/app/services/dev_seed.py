"""Dev-only user seeding (strictly gated behind ENV=dev)."""
from __future__ import annotations

import logging
import os

from app.core.security import get_password_hash
from app.core.config import settings
from app.models.enums import UserRole
from app.models.user import Organization, User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("aegis.dev_seed")

DEV_SEED_EMAIL = "investigator@aegis.local"
DEV_SEED_PASSWORD = os.getenv("AEGIS_DEV_SEED_PASSWORD", "AegisLocal#2026")


async def seed_dev_user_if_enabled(session: AsyncSession) -> bool:
    """Create the dev-only investigator@aegis.local user ONLY when ENV=dev."""
    if settings.is_production or os.getenv("ENV", "").strip().lower() != "dev":
        return False

    existing_user = (
        await session.execute(select(User).where(User.email == DEV_SEED_EMAIL))
    ).scalar_one_or_none()
    if existing_user is not None:
        return False

    org = (
        await session.execute(select(Organization).where(Organization.slug == "aegis-dev"))
    ).scalar_one_or_none()
    if org is None:
        org = Organization(name="AEGIS Dev Organization", slug="aegis-dev")
        session.add(org)
        await session.flush()

    user = User(
        org_id=org.id,
        email=DEV_SEED_EMAIL,
        hashed_password=get_password_hash(DEV_SEED_PASSWORD),
        full_name="AEGIS Dev Investigator",
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    logger.info("Seeded dev-only user %s (ENV=dev).", DEV_SEED_EMAIL)
    return True
