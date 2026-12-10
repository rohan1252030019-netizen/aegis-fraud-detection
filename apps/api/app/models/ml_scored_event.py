"""AEGIS - Persisted live ML scoring events for history and alerts."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSONType


class MlScoredEvent(Base):
    """Stores every live ML scoring request outcome scoped to an organization."""

    __tablename__ = "ml_scored_events"
    __table_args__ = (
        Index("ix_ml_scored_events_org_created", "org_id", "created_at"),
        Index("ix_ml_scored_events_org_dataset_band", "org_id", "dataset", "risk_band"),
        Index("ix_ml_scored_events_org_flagged", "org_id", "flagged"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dataset: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="realtime")
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    risk_band: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    top_reasons_json: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    record_summary_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
