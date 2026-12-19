# AEGIS v3 - Final Database Integrity Report (H-07)

**Date:** 2026-12-18  
**Script:** `scripts/verify_database_integrity_v3.py`  
**Raw evidence:** `docs/v3/evidence/2026-12-18-database-integrity-backup-restore.json` (log: `docs/v3/evidence/logs-2026-12-18/database-integrity-backup-restore.log`)  
**Result:** PASS

## Environment

- Disposable `pgvector/pgvector:pg16` container (`aegis_v3_dbverify`, 1 GB limit, loopback port
  55433), two fresh databases: source `aegis_verify` and restore target `aegis_restore`.
- Migrated to Alembic head with `scripts/migrate_database.py --target head`.
- Synthetic two-tenant dataset only: 2 organizations, 2 users, 6 accounts, 6 transactions,
  2 alerts, 2 cases, 2 investigations, 6 hash-chained audit events (3 per tenant).
- Container and temp dump directory removed after the drill; unrelated containers/volumes
  untouched. No TimescaleDB cutover was performed.

## Integrity checks (source and restored DB)

| Check | Result |
| :--- | :--- |
| Schema objects | 27 primary keys, 21 foreign keys, 12 unique constraints, 236 check constraints, 46 unique indexes |
| Orphan rows across all 21 FKs (source) | 0 (every FK checked with LEFT JOIN orphan query) |
| Orphan rows across all 21 FKs (restored) | 0 |
| Duplicate `(org_id, transaction_id)` insert attempted | Rejected by unique constraint (`IntegrityError`) |
| Transaction with non-existent `org_id` attempted | Rejected by FK constraint (`IntegrityError`) |
| Tenant isolation counts (A vs B) | Symmetric and isolated across transactions/accounts/alerts/cases/investigations/audit_events |
| Audit hash chain, tenant A and B (before backup) | `status=VERIFIED`, 3 events each, head hashes recorded |
| Audit hash chain, tenant A and B (after restore) | `status=VERIFIED`, 3 events each, identical head hashes |
| Row counts source vs restored | Identical (9 tracked tables, including `alembic_version`) |
| Per-table content digests (MD5 of ordered row text) source vs restored | Identical for all 8 data tables |
| Alembic revision source vs restored | Identical (`head`, 0014) |
| Rows lost after restore | 0 |

## Backup and restore evidence

| Metric | Value |
| :--- | :--- |
| Backup method | `pg_dump -U aegis -d aegis_verify -Fc` (PostgreSQL custom archive) |
| Dump bytes / SHA-256 | 90,348 bytes / `b2cd88d8b8505b898db7aaa1a21d82608c36de591cea45a636800d4dadbaca65` |
| Dump duration | 0.342 s |
| Restore method | `pg_restore --no-owner --exit-on-error` into fresh database |
| Restore duration | 4.891 s |
| Local RPO (drill) | 0 rows lost - dump taken synchronously after commit |
| Local RTO proxy (dump + restore) | 5.233 s on loopback disposable container |

**RPO/RTO caveat:** these numbers are a local drill proxy only. Production/staging RTO
depends on backup storage transfer, retention, WAL/point-in-time recovery, orchestration
and operator procedure; managed WORM/S3 Object Lock backup storage is not provisioned or
verified here. `BACKUP_RESTORE_VERIFICATION.md` records the operational procedure and gaps.

## TimescaleDB shadow readiness

Prior live verification (`docs/v3/evidence/2026-12-17-timescale-phase2.json` and
`2026-12-17-timescale-phase2.md`) covered TimescaleDB 2.32.3 shadow schema/backfill/tests
(3 passed). The base Compose stack remains PostgreSQL with pgvector; TimescaleDB remains
**shadow-only** and no cutover/destructive migration was executed in this phase. Cutover
requires a separate approved maintenance plan, backup/restore rehearsal on the target
volume, and application query parity evidence on staging.
