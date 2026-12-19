# AEGIS v3 - Database Migration Guide

## Revision chain

`0001_baseline -> 0002_production_hardening -> ... -> 0009_event_outbox ->
0010_timescale_timeseries -> 0011_mule_monitoring -> 0012_service_clients ->
0013_simulator_runs -> 0014_continuous_ml` (head = `0014_continuous_ml`).

- `0010` is guarded/no-op on SQLite and plain PostgreSQL; on TimescaleDB-enabled PostgreSQL
  it creates the shadow hypertable/backfill tables/policies/continuous aggregate.
- `0011` adds `mule_entity_states`/`mule_evidence` (analyst-review state; additive).
- `0012` adds `service_clients` (salted HMAC digests only; no plaintext secrets).
- `0013` adds durable `simulator_runs` checkpoints.
- `0014` adds `continuous_ml_decisions` idempotency ledger.
- Every revision has a tested `downgrade()`; new migrations are additive (no destructive
  changes to existing tables).

## Commands

```bash
python scripts/migrate_database.py --database-url postgresql+asyncpg://... --target head
python scripts/migrate_database.py --database-url ... --downgrade 0010_timescale_timeseries
python scripts/migrate_database.py --database-url ... --downgrade base
```

## Live verification (2026-12-18, disposable PostgreSQL 16.14)

- `tests/test_postgresql_integration.py`: **2 passed** against disposable PostgreSQL on
  loopback (migration head -> downgrade -1 -> head, ORM column parity, concurrent audit/job lifecycle).
- Clean migration round trip (`docs/v3/evidence/logs-2026-12-18/live-postgresql-migrations.log`):
  - fresh DB upgrade head -> version `0014_continuous_ml`, 27 tables (5 new tables present)
  - downgrade `0010_timescale_timeseries` -> version 0010, 22 tables (5 new tables absent,
    existing outbox/transactions/organizations preserved)
  - downgrade `base` -> only `alembic_version` remains
  - upgrade head again -> `0014_continuous_ml`, 27 tables, health CONNECTED
- Disposable `timescale/timescaledb-ha:pg16` (TimescaleDB 2.32.3, PostgreSQL 16.16):
  `tests/test_timescale_timeseries.py` **3 passed** (migration head, hypertable/policies/
  continuous aggregate, resumable/chunked backfill, idempotent rerun, parity, tenant isolation).

TimescaleDB remains a shadow store: no automatic authoritative cutover, and no
`transactions` table alteration. Run backups before any downgrade and never target a
non-disposable database for rollback tests.
