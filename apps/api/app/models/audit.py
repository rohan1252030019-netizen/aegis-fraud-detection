"""AEGIS - Alert, Case, Ingestion and Investigation Models"""
from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.db.types import JSONType
from app.models.enums import AlertSeverity, AlertStatus, CaseStatus, CasePriority, JobStatus


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alerts_org_status_created", "org_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    alert_type: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(50), default=AlertSeverity.MEDIUM, index=True)
    status: Mapped[str] = mapped_column(String(50), default=AlertStatus.NEW, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    entity_type: Mapped[str] = mapped_column(String(50), default="ACCOUNT")
    entity_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_level: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        UniqueConstraint("org_id", "case_number", name="uq_case_org_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    case_number: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default=CaseStatus.OPEN, index=True)
    priority: Mapped[str] = mapped_column(String(50), default=CasePriority.MEDIUM)
    final_decision: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="ingestion")
    severity: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assigned_to: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ml_scored_event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    cluster_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    evidence_json: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    notes_json: Mapped[list | None] = mapped_column(JSONType, nullable=True, default=list)
    briefing_json: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(50), default=JobStatus.QUEUED, index=True)
    total_records: Mapped[int] = mapped_column(Integer, default=0)
    valid_records: Mapped[int] = mapped_column(Integer, default=0)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Investigation(Base):
    """Persisted, real investigation output used by the risk timeline.

    The previous timeline endpoint invented a risk curve from transaction
    amounts. This table stores actual pipeline outputs so the timeline can be
    grounded in measured evidence or report that no history exists.
    """

    __tablename__ = "investigations"
    __table_args__ = (
        Index("ix_investigations_org_account_time", "org_id", "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    investigation_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    account_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    composite_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(50), nullable=False, default="LOW")
    classification: Mapped[str] = mapped_column(String(100), nullable=False, default="NORMAL")
    temporal_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    behavioral_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    graph_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    historical_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    transformer_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    model_versions: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    evidence: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
