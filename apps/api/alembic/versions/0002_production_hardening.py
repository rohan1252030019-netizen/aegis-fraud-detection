"""Production hardening: constraints, PG indexes, distributed jobs/outbox, signed audit checkpoints, MLOps registry.

Revision ID: 0002_production_hardening
Revises: 0001_baseline
Create Date: 2026-11-30
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_production_hardening"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _existing_columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {col["name"] for col in inspector.get_columns(table_name)}


def _existing_indexes(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {idx["name"] for idx in inspector.get_indexes(table_name) if idx.get("name")}


def _dedupe_case_numbers() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, org_id, case_number FROM cases ORDER BY created_at ASC, id ASC")
    ).fetchall()
    seen: set[tuple[str, str]] = set()
    for idx, (row_id, org_id, case_number) in enumerate(rows):
        key = (str(org_id), str(case_number))
        if key in seen:
            new_number = f"{str(case_number)[:42]}-{idx}"
            bind.execute(
                sa.text("UPDATE cases SET case_number = :num WHERE id = :id"),
                {"num": new_number, "id": row_id},
            )
            seen.add((str(org_id), new_number))
        else:
            seen.add(key)


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    # 1. Deduplicate any colliding case numbers cleanly and enforce (org_id, case_number) uniqueness.
    _dedupe_case_numbers()
    existing_case_uqs = {
        c.get("name") for c in sa.inspect(bind).get_unique_constraints("cases")
    }
    if "uq_case_org_number" not in existing_case_uqs:
        with op.batch_alter_table("cases") as batch:
            batch.create_unique_constraint("uq_case_org_number", ["org_id", "case_number"])

    # 2. Ensure investigations JSON columns use JSONB on PostgreSQL.
    if is_pg:
        op.execute(
            "ALTER TABLE investigations ALTER COLUMN model_versions TYPE JSONB USING model_versions::jsonb"
        )
        op.execute(
            "ALTER TABLE investigations ALTER COLUMN evidence TYPE JSONB USING evidence::jsonb"
        )

    # 3. Query-pattern indexes for high-frequency tenant scans.
    for tbl, idx_name, cols in [
        ("accounts", "ix_accounts_org_risk_score", ["org_id", "composite_risk_score"]),
        ("transactions", "ix_transactions_org_sender_ts", ["org_id", "sender_account_id", "timestamp"]),
        ("transactions", "ix_transactions_org_receiver_ts", ["org_id", "receiver_account_id", "timestamp"]),
        ("alerts", "ix_alerts_org_status_created", ["org_id", "status", "created_at"]),
    ]:
        if idx_name not in _existing_indexes(tbl):
            op.create_index(idx_name, tbl, cols)

    # 4. Audit trail schema versioning, Ed25519 signatures, correlation ID.
    audit_cols = _existing_columns("audit_events")
    with op.batch_alter_table("audit_events") as batch:
        if "schema_version" not in audit_cols:
            # Existing historical rows used schema v1 canonicalization; keep them labeled 1.
            batch.add_column(sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"))
        if "key_id" not in audit_cols:
            batch.add_column(sa.Column("key_id", sa.String(64), nullable=True))
        if "signature" not in audit_cols:
            batch.add_column(sa.Column("signature", sa.Text(), nullable=True))
        if "correlation_id" not in audit_cols:
            batch.add_column(sa.Column("correlation_id", sa.String(64), nullable=True))
    if "ix_audit_events_correlation_id" not in _existing_indexes("audit_events"):
        op.create_index("ix_audit_events_correlation_id", "audit_events", ["correlation_id"])

    # 5. Distributed investigation job fields (leases, heartbeats, retries, idempotency).
    job_cols = _existing_columns("investigation_jobs")
    with op.batch_alter_table("investigation_jobs") as batch:
        if "progress_pct" not in job_cols:
            batch.add_column(sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0.0"))
        if "failure_type" not in job_cols:
            batch.add_column(sa.Column("failure_type", sa.String(32), nullable=True))
        if "idempotency_key" not in job_cols:
            batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
        if "celery_task_id" not in job_cols:
            batch.add_column(sa.Column("celery_task_id", sa.String(128), nullable=True))
        if "execution_backend" not in job_cols:
            batch.add_column(sa.Column("execution_backend", sa.String(32), nullable=True))
        if "worker_id" not in job_cols:
            batch.add_column(sa.Column("worker_id", sa.String(128), nullable=True))
        if "lease_token" not in job_cols:
            batch.add_column(sa.Column("lease_token", sa.String(64), nullable=True))
        if "lease_expires_at" not in job_cols:
            batch.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
        if "heartbeat_at" not in job_cols:
            batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        if "attempt_count" not in job_cols:
            batch.add_column(sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"))
        if "max_retries" not in job_cols:
            batch.add_column(sa.Column("max_retries", sa.Integer(), nullable=False, server_default="3"))
        if "next_retry_at" not in job_cols:
            batch.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
        if "dead_lettered" not in job_cols:
            batch.add_column(sa.Column("dead_lettered", sa.Boolean(), nullable=False, server_default=sa.false()))
        if "dead_letter_reason" not in job_cols:
            batch.add_column(sa.Column("dead_letter_reason", sa.Text(), nullable=True))
        if "correlation_id" not in job_cols:
            batch.add_column(sa.Column("correlation_id", sa.String(64), nullable=True))

    existing_job_uqs = {
        c.get("name") for c in sa.inspect(bind).get_unique_constraints("investigation_jobs")
    }
    if "uq_investigation_job_org_idem" not in existing_job_uqs:
        with op.batch_alter_table("investigation_jobs") as batch:
            batch.create_unique_constraint(
                "uq_investigation_job_org_idem", ["org_id", "idempotency_key"]
            )

    for idx_name, cols in [
        ("ix_investigation_jobs_status_lease", ["status", "lease_expires_at"]),
        ("ix_investigation_jobs_idempotency_key", ["idempotency_key"]),
        ("ix_investigation_jobs_celery_task_id", ["celery_task_id"]),
        ("ix_investigation_jobs_worker_id", ["worker_id"]),
        ("ix_investigation_jobs_lease_expires_at", ["lease_expires_at"]),
        ("ix_investigation_jobs_correlation_id", ["correlation_id"]),
    ]:
        if idx_name not in _existing_indexes("investigation_jobs"):
            op.create_index(idx_name, "investigation_jobs", cols)

    # 6. New tables: job_outbox, audit_checkpoints, model_lifecycle_records.
    tables = set(sa.inspect(bind).get_table_names())
    if "job_outbox" not in tables:
        op.create_table(
            "job_outbox",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column(
                "org_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("job_id", sa.String(64), nullable=False),
            sa.Column("task_name", sa.String(128), nullable=False),
            sa.Column("payload", _json_type(), nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_job_outbox_org_id", "job_outbox", ["org_id"])
        op.create_index("ix_job_outbox_job_id", "job_outbox", ["job_id"], unique=True)
        op.create_index("ix_job_outbox_status", "job_outbox", ["status"])
        op.create_index("ix_job_outbox_status_avail", "job_outbox", ["status", "available_at"])

    if "audit_checkpoints" not in tables:
        op.create_table(
            "audit_checkpoints",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column(
                "org_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("chain_id", sa.String(64), nullable=False),
            sa.Column("from_seq", sa.Integer(), nullable=False),
            sa.Column("to_seq", sa.Integer(), nullable=False),
            sa.Column("entry_count", sa.Integer(), nullable=False),
            sa.Column("head_hash", sa.String(64), nullable=False),
            sa.Column("checkpoint_hash", sa.String(64), nullable=False),
            sa.Column("key_id", sa.String(64), nullable=True),
            sa.Column("signature", sa.Text(), nullable=True),
            sa.Column("anchor_backend", sa.String(32), nullable=False, server_default="local_file"),
            sa.Column("anchor_reference", sa.String(500), nullable=True),
            sa.Column("anchored_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_audit_checkpoints_org_id", "audit_checkpoints", ["org_id"])
        op.create_index("ix_audit_checkpoints_chain_id", "audit_checkpoints", ["chain_id"])
        op.create_index("ix_audit_checkpoints_chain_seq", "audit_checkpoints", ["chain_id", "to_seq"], unique=True)

    if "model_lifecycle_records" not in tables:
        op.create_table(
            "model_lifecycle_records",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column("model_key", sa.String(100), nullable=False),
            sa.Column("version", sa.String(64), nullable=False),
            sa.Column("stage", sa.String(32), nullable=False, server_default="CANDIDATE"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("artifact_path", sa.String(500), nullable=True),
            sa.Column("artifact_sha256", sa.String(64), nullable=True),
            sa.Column("dataset_lineage_sha256", sa.String(64), nullable=True),
            sa.Column("calibration_status", sa.String(32), nullable=False, server_default="UNAVAILABLE"),
            sa.Column("metrics_json", _json_type(), nullable=True),
            sa.Column("approval_notes", sa.Text(), nullable=True),
            sa.Column("approved_by", sa.String(255), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("model_key", "version", name="uq_model_lifecycle_key_ver"),
        )
        op.create_index("ix_model_lifecycle_records_model_key", "model_lifecycle_records", ["model_key"])
        op.create_index("ix_model_lifecycle_records_stage", "model_lifecycle_records", ["stage"])
        op.create_index("ix_model_lifecycle_key_stage", "model_lifecycle_records", ["model_key", "stage"])


def downgrade() -> None:
    op.drop_table("model_lifecycle_records")
    op.drop_table("audit_checkpoints")
    op.drop_table("job_outbox")

    for idx_name in [
        "ix_investigation_jobs_correlation_id",
        "ix_investigation_jobs_lease_expires_at",
        "ix_investigation_jobs_worker_id",
        "ix_investigation_jobs_celery_task_id",
        "ix_investigation_jobs_idempotency_key",
        "ix_investigation_jobs_status_lease",
    ]:
        op.drop_index(idx_name, table_name="investigation_jobs")

    with op.batch_alter_table("investigation_jobs") as batch:
        batch.drop_constraint("uq_investigation_job_org_idem", type_="unique")
        for col in [
            "correlation_id",
            "dead_letter_reason",
            "dead_lettered",
            "next_retry_at",
            "max_retries",
            "attempt_count",
            "heartbeat_at",
            "lease_expires_at",
            "lease_token",
            "worker_id",
            "execution_backend",
            "celery_task_id",
            "idempotency_key",
            "failure_type",
            "progress_pct",
        ]:
            batch.drop_column(col)

    op.drop_index("ix_audit_events_correlation_id", table_name="audit_events")
    with op.batch_alter_table("audit_events") as batch:
        for col in ["correlation_id", "signature", "key_id", "schema_version"]:
            batch.drop_column(col)

    op.drop_index("ix_alerts_org_status_created", table_name="alerts")
    op.drop_index("ix_transactions_org_receiver_ts", table_name="transactions")
    op.drop_index("ix_transactions_org_sender_ts", table_name="transactions")
    op.drop_index("ix_accounts_org_risk_score", table_name="accounts")

    with op.batch_alter_table("cases") as batch:
        batch.drop_constraint("uq_case_org_number", type_="unique")
