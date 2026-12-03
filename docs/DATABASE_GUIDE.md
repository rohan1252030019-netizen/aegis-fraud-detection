# AEGIS Database Engineering Guide

**Primary Production Target:** PostgreSQL 16 (`postgresql+asyncpg://`)  
**Optional Development Target:** SQLite (`sqlite+aiosqlite:///./aegis.db`)  
**Migration Tooling:** Alembic (`apps/api/alembic.ini`, `apps/api/alembic/env.py`, `scripts/migrate_database.py`)

---

## 1. Schema Inventory (14 Application Tables + `alembic_version`)

| Table | Purpose | Key Constraints & Indexes |
|---|---|---|
| `organizations` | Multi-tenant isolation root | Unique `slug` |
| `users` | RBAC accounts & credentials | Unique `email`, FK `org_id -> organizations.id` |
| `revoked_tokens` | Rotated refresh/logout JWT blocklist | PK `jti`, `ix_revoked_tokens_expires_at` |
| `accounts` | Account risk profiles & aggregates | `uq_account_org_id`, `ix_accounts_org_risk_score` |
| `transactions` | Tenant-scoped transaction ledger | `uq_transaction_org_id`, `ix_transactions_org_sender_ts`, `ix_transactions_org_receiver_ts` |
| `alerts` | Multi-layer mule & anomaly alerts | `ix_alerts_org_status_created` |
| `cases` | Investigation case records | `uq_case_org_number(org_id, case_number)` |
| `ingestion_jobs` | Upload validation & persistence audits | `org_id`, `status` |
| `investigations` | Persisted pipeline evaluation history (`JSONB` on PG) | Unique `investigation_id`, `ix_investigations_org_account_time` |
| `investigation_jobs` | Durable distributed job state & worker leases | Unique `job_id`, `uq_investigation_job_org_idem`, `ix_investigation_jobs_status_lease` |
| `job_outbox` | Transactional outbox for reliable dispatch | Unique `job_id`, `ix_job_outbox_status_avail` |
| `audit_events` | Canonical SHA-256 hash chain + Ed25519 signatures | Unique `(chain_id, seq)`, `ix_audit_events_org_time`, `ix_audit_events_correlation_id` |
| `audit_checkpoints` | Signed chain tail anchors | Unique `(chain_id, to_seq)` |
| `model_lifecycle_records` | Approved/active/rollback MLOps governance | `uq_model_lifecycle_key_ver`, `ix_model_lifecycle_key_stage` |

---

## 2. Pooling, Timeouts & Transaction Safety (`apps/api/app/db/database.py`)

- **PostgreSQL Pool Config:** `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20`, `DB_POOL_RECYCLE_SECONDS=1800`, `DB_POOL_TIMEOUT_SECONDS=30`, `pool_pre_ping=True`.
- **PostgreSQL Driver Timeouts:** `DB_CONNECT_TIMEOUT_SECONDS=10` and `DB_COMMAND_TIMEOUT_SECONDS=60` applied cleanly via asyncpg `connect_args`.
- **Transaction Boundaries:** `transaction_scope()` & `get_db()` enforce `commit()` on success and guaranteed `rollback()` on exception.
- **Health Checks:** `check_database()` runs `SELECT 1` + `server_version` round-trips and returns pool telemetry without leaking DB credentials (`describe_database_url()`).

---

## 3. Versioned Reversible Migrations

```bash
# Apply migrations (auto-stamps legacy pre-Alembic 11-table DBs cleanly at 0001_baseline)
python scripts/migrate_database.py --target head

# Verify clean rollback
python scripts/migrate_database.py --downgrade -1
```

Tested live against **PostgreSQL 16.15** (`aegis_test`, Ubuntu WSL2) and an isolated copy of `apps/api/aegis.db` (`tests/test_postgresql_integration.py`).
