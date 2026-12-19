"""AEGIS - Persistent mule-monitoring entity state and append-only evidence.

Monitoring states are analyst-review indicators only. They never freeze an
account, close a case automatically, or move money. ``MuleEntityState`` holds the
current state, optional case linkage and lease ownership; ``MuleEvidence`` is an
append-only timeline that references source event ids.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSONType


class MuleEntityState(Base):
    __tablename__ = "mule_entity_states"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "entity_type", "entity_id", name="uq_mule_entity_identity"
        ),
        Index("ix_mule_entity_org_state", "org_id", "monitoring_state"),
        Index("ix_mule_entity_org_updated", "org_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, default="ACCOUNT")
    entity_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    monitoring_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNASSESSED", index=True
    )
    previous_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    composite_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, default="LOW")
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    state_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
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


class MuleEvidence(Base):
    """Append-only evidence rows. Services never update or delete these rows."""

    __tablename__ = "mule_evidence"
    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "entity_type",
            "entity_id",
            "event_id",
            "evidence_type",
            name="uq_mule_evidence_event",
        ),
        Index(
            "ix_mule_evidence_org_entity_time",
            "org_id",
            "entity_type",
            "entity_id",
            "occurred_at",
        ),
        Index("ix_mule_evidence_org_event", "org_id", "event_id"),
        Index("ix_mule_evidence_org_case", "org_id", "case_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, default="ACCOUNT")
    entity_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("cases.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    evidence_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    summary: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    payload: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
