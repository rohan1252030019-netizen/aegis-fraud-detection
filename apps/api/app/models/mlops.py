"""AEGIS - Database-backed Model Lifecycle Governance Records."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, String, Text, UniqueConstraint, func
from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSONType


class ModelLifecycleRecord(Base):
    """Tracks model versions, dataset lineage, evaluation approval, and active/rollback state."""

    __tablename__ = "model_lifecycle_records"
    __table_args__ = (
        UniqueConstraint("model_key", "version", name="uq_model_lifecycle_key_ver"),
        Index("ix_model_lifecycle_key_stage", "model_key", "stage"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    model_key: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="CANDIDATE", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset_lineage_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    calibration_status: Mapped[str] = mapped_column(String(32), nullable=False, default="UNAVAILABLE")
    metrics_json: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    approval_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
