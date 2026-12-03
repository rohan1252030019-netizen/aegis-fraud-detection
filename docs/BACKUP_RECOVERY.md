# AEGIS Backup, Restore & Disaster Recovery Guide

## 1. Overview & Recovery Objectives

AEGIS stores high-value investigative dossiers, fraud alerts, financial transaction graphs, and cryptographically signed audit logs. This guide outlines procedures for business continuity, periodic backup schedules, and disaster recovery (DR) verification.

### Recovery Objectives
- **Recovery Point Objective (RPO):** < 15 minutes (using transaction logs / WAL) or < 24 hours (for cold logical dumps).
- **Recovery Time Objective (RTO):** < 30 minutes to restore service, verify database schema, and validate audit chain integrity.

---

## 2. Automated Backup Script (`scripts/backup_restore.py`)

AEGIS provides an automated cross-database backup utility supporting both SQLite and PostgreSQL.

```bash
# Display help
python scripts/backup_restore.py --help

# Create a full snapshot
python scripts/backup_restore.py backup --out-dir ./backups/prod_snapshot

# Verify and restore a snapshot
python scripts/backup_restore.py restore --snapshot ./backups/prod_snapshot/aegis_backup_YYYYMMDD_HHMMSS.json
```

### What the Automated Script Backups:
1. **Schema & Tables:** Dumps rows from all 14 core tables (`organizations`, `users`, `revoked_tokens`, `accounts`, `transactions`, `alerts`, `cases`, `investigations`, `investigation_jobs`, `audit_events`, `ingestion_jobs`, `job_outbox`, `audit_checkpoints`, `model_lifecycle_records`).
2. **Metadata & Cryptography:** Backups checkpoint manifests and hashes.
3. **Integrity Hash:** Generates a SHA-256 manifest of the entire backup archive to prevent restoring tampered files.

---

## 3. PostgreSQL Production Backups (`pg_dump`)

For enterprise PostgreSQL deployments, standard WAL archiving and `pg_dump` should be used.

### Logical Backup Command
```bash
# Consistent logical dump using custom compressed format
pg_dump -h db-primary.internal -U aegis -d aegis -Fc -f /var/backups/aegis_$(date +%Y%m%d_%H%M%S).dump

# Encrypt backup archive with GPG
gpg --symmetric --cipher-algo AES256 /var/backups/aegis_*.dump
```

### PostgreSQL Point-in-Time Recovery (PITR)
1. Enable WAL archiving in `postgresql.conf`:
   ```ini
   wal_level = replica
   archive_mode = on
   archive_command = 'test ! -f /mnt/wal_archive/%f && cp %p /mnt/wal_archive/%f'
   ```
2. Take weekly base backups with `pg_basebackup`.
3. In a disaster scenario, restore the base backup and replay WAL logs up to the recovery target timestamp.

---

## 4. Disaster Recovery Procedure & Verification Drill

When failing over or recovering from a complete loss of primary database:

### Step 1: Provision Clean Database & Run Alembic Migrations
```bash
# Ensure new database instance is ready
python scripts/migrate_database.py
```

### Step 2: Restore Data from Validated Dump
```bash
# Restore custom dump format
pg_restore -h db-replica.internal -U aegis -d aegis --clean --no-owner /var/backups/aegis_target.dump
```

### Step 3: Run Post-Recovery Cryptographic Verification Drill
Never open the system to investigators before running the automated verification suite:

1. **Verify Audit Hash Chain Integrity:**
   ```bash
   # Offline verification of audit manifests
   python scripts/verify_audit_manifest.py --manifest /var/backups/audit_manifest_latest.json
   ```
2. **Run Application Health & Parity Tests:**
   ```bash
   # Run automated integration tests against restored database
   python -m pytest tests/test_signed_audit_trail.py tests/test_postgresql_integration.py -v
   ```
3. **Inspect Startup Recovery:**
   Verify that any orphaned jobs from the crash are transitioned to `INTERRUPTED` without corrupting completed cases:
   ```bash
   curl -s http://127.0.0.1:8000/health/ready
   ```

---

## 5. Audit Trail & Key Recovery

- **Ed25519 Signing Keys:** Asymmetric signing keys (`AUDIT_SIGNING_PRIVATE_KEY`) MUST NOT be stored in the database. They must be backed up via an enterprise secrets vault (e.g., HashiCorp Vault, AWS Secrets Manager, Azure Key Vault).
- **Public Key Rotation:** If a signing key is rotated, the historical public keys (`AUDIT_SIGNING_PUBLIC_KEY_MAP`) must be preserved in configuration so historical checkpoints can be verified offline by independent auditors.
