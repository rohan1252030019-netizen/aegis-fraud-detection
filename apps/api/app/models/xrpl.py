"""AEGIS - XRPL Per-Account Ingestion Cursor Model."""
from __future__ import annotations

from datetime import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class XrplAccountCursor(Base):
    """Persists the last processed validated XRPL ledger index & pagination marker per org/network/account."""

    __tablename__ = "xrpl_account_cursors"
    __table_args__ = (
        UniqueConstraint("org_id", "network", "xrpl_account", name="uq_xrpl_cursor_org_net_acc"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    network: Mapped[str] = mapped_column(String(32), nullable=False, default="testnet")
    xrpl_account: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    last_ledger_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    marker_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
