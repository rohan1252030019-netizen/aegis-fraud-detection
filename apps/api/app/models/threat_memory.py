"""AEGIS - Database-backed Tenant-Isolated Threat Memory Records."""
from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSONType


class ThreatPatternRecordModel(Base):
    """Stores validated fraud syndicate patterns, mule signatures, and analyst feedback with tenant isolation."""

    __tablename__ = "threat_pattern_records"
    __table_args__ = (
        UniqueConstraint("org_id", "pattern_id", name="uq_threat_pattern_org_id_pattern_id"),
        Index("ix_threat_pattern_org_status", "org_id", "verification_status"),
        Index("ix_threat_pattern_account", "org_id", "account_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    pattern_id: Mapped[str] = mapped_column(String(100), nullable=False)
    pattern_type: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confirmed_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNDER_REVIEW"
    )
    feature_signature: Mapped[list[float]] = mapped_column(JSONType, nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    topology_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    analyst_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(64), nullable=False, default="INVESTIGATOR_FEEDBACK")
    source_case: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="VERIFIED"
    )
    retention_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "org_id": str(self.org_id) if self.org_id else None,
            "pattern_id": self.pattern_id,
            "pattern_type": self.pattern_type,
            "account_id": self.account_id,
            "risk_score": float(self.risk_score),
            "confirmed_status": self.confirmed_status,
            "feature_signature": [float(x) for x in self.feature_signature],
            "embedding_dim": int(self.embedding_dim),
            "topology_description": self.topology_description,
            "analyst_notes": self.analyst_notes or "",
            "origin": self.origin,
            "source_case": self.source_case or "",
            "verification_status": self.verification_status,
            "retention_expires_at": self.retention_expires_at.isoformat() if self.retention_expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
