# AEGIS v3 - Backup & Restore Verification

**Date:** 2026-12-18  
**Related evidence:** `docs/v3/evidence/2026-12-18-database-integrity-backup-restore.json`, `2026-12-18-redis-aof-restart.json`  
**Drill result:** PASS (disposable PostgreSQL 16 + Redis 7 AOF)

## Verified procedure

1. **Provision isolated target.** Start ONLY a uniquely named disposable database container on a
   loopback port. Never reuse an existing application volume or touch unrelated containers.
2. **Migrate and seed / freeze.** Migrate the source database to Alembic head, confirm
   application writes are quiesced or take a consistent snapshot.
3. **Backup.**
   - PostgreSQL: `pg_dump -U <user> -d <db> -Fc -f <file>.dump` (custom format supports selective restore).
   - Compute SHA-256 and store the manifest alongside the dump.
   - Artifacts/models/audit anchors/threat memory are covered by `scripts/backup_restore.py`
     (existing Phase 12 utility); run its manifest verification for full-stack bundles.
4. **Restore into a clean database.**
   - `CREATE DATABASE <restore_db> OWNER <user>;`
   - `pg_restore -U <user> -d <restore_db> --no-owner --exit-on-error <file>.dump`.
5. **Verify.**
   - Alembic revision matches source (`alembic_version`).
   - Row counts and deterministic per-table content digests match source.
   - Every declared foreign key has zero orphan rows; unique/FK constraints reject invalid inserts.
   - Tenant isolation counts match per organization.
   - `app.services.audit_log.verify_chain` reports `VERIFIED` with identical head hashes for every tenant.
   - Redis: AOF-enabled disposable container survives restart with entity hash/counters/TTL and
     schema v3 fields intact (`scripts/verify_redis_persistence.py`).
6. **Cleanup.** Remove only the disposable container, temp dump and temp directory; record the
   evidence JSON and never store real credentials in evidence.

## Drill results (2026-12-18)

### PostgreSQL 16

| Item | Result |
| :--- | :--- |
| Dump | `pg_dump -Fc`, 90,348 bytes, SHA-256 `b2cd88d8b8505b898db7aaa1a21d82608c36de591cea45a636800d4dadbaca65` |
| Dump duration | 0.342 s |
| Restore duration | 4.891 s (fresh DB, `--exit-on-error`) |
| Row counts / content digests / Alembic | Identical |
| Audit chains (2 tenants) | `VERIFIED` before and after, identical head hashes |
| FK / unique constraints | 0 orphan rows, invalid duplicate and invalid-FK inserts rejected |
| Rows lost | 0 |

### Redis 7 AOF restart

| Item | Result |
| :--- | :--- |
| Configuration | `redis:7-alpine`, `--appendonly yes --appendfsync always`, disposable named volume |
| Before restart | feature event applied, `status=FRESH`, `tx_count_total=1`, amount 55.25, schema v3, `aof_enabled:1` |
| After `docker restart` | `status=FRESH`, counters/device/currency fields intact |
| Evidence | `docs/v3/evidence/2026-12-18-redis-aof-restart.json` |

## Rehearsal template (staging/production)

```bash
# On an approved isolated/staging host; substitute secrets from the secret manager.
docker run -d --name aegis_dr_pg -e POSTGRES_USER=aegis -e POSTGRES_PASSWORD=<secret> \
  -e POSTGRES_DB=aegis_dr -p 127.0.0.1:55433:5432 pgvector/pgvector:pg16
DATABASE_URL=postgresql+asyncpg://aegis:<secret>@127.0.0.1:55433/aegis_dr \
  python scripts/migrate_database.py --target head
# Seed or restore production-like synthetic data, then:
python scripts/verify_database_integrity_v3.py   # automated local drill (uses its own container)
# For real staging backups, run the equivalent pg_dump/pg_restore + digest/audit checks
# from the approved backup host and attach the signed manifest to the release record.
```

## Gaps / requirements before production

- No managed WORM/immutable backup storage (S3 Object Lock, off-site replication) has been
  provisioned or verified; production backup retention must not rely on local filesystem dumps.
- No automated point-in-time recovery (WAL archiving) drill or scheduled backup job has run on
  a staging host; RPO/RTO above are local loopback proxies only.
- Artifact/model/audit-anchor bundle restore via `scripts/backup_restore.py` was implemented in
  Phase 12 and verified earlier on WSL PostgreSQL; this phase re-verified the database layer on
  a disposable Docker PostgreSQL 16 container, not WSL.
- Backup files must be encrypted at rest and access-controlled; the drill dump was immediately
  deleted after hashing.
