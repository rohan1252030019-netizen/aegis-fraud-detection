# AEGIS Cryptographic Audit Trail Architecture

**Implementation Files:** `apps/api/app/models/audit_log.py`, `apps/api/app/services/audit_log.py`, `apps/api/app/services/audit_crypto.py`, `apps/api/app/services/audit_anchor.py`, `apps/api/app/api/v1/audit.py`, `scripts/verify_audit_manifest.py`.

---

## 1. Integrity Guarantees & Controls

1. **Tenant Isolation:** Each tenant maintains its own chain (`chain_id = str(org_id)`), with pre-authentication events recorded under `"SYSTEM"`.
2. **Schema Versioning & Deterministic Canonicalization:**
   - `schema_version=1`: legacy hash schema preserved for historical row verification.
   - `schema_version=2`: canonical sorted JSON serialization including `schema_version`, `correlation_id`, `prev_hash`, `chain_id`, `seq`, `actor_id`, `actor_email`, `action`, `entity_type`, `entity_id`, `outcome`, redacted `payload`, and normalized UTC timestamp.
3. **Sensitive-Data Redaction:** Keys matching `password`, `secret`, `token`, `private_key`, `api_key`, `authorization`, `cvv`, `card_number`, `ssn`, `aadhaar`, `pan_number` are recursively redacted to `"[REDACTED]"` before hashing or storage.
4. **Concurrency-Safe Sequence Allocation:**
   - **PostgreSQL:** Transaction-scoped `pg_advisory_xact_lock(hashtext(:chain_id))` guarantees strictly serialized gap-free appends across concurrent connections.
   - **SQLite:** Per-chain async mutex combined with savepoint retry backoff.
5. **External Ed25519 Signatures & Key Rotation:**
   - Private keys are loaded strictly outside the database/repository (`AUDIT_SIGNING_PRIVATE_KEY_PEM` or `AUDIT_SIGNING_KEY_PATH`).
   - Trusted historical public keys (`AUDIT_PUBLIC_KEYS_JSON` / `AUDIT_PUBLIC_KEYS_PATH`) verify rotated key versions seamlessly across historical records (`test_signed_audit_trail.py`).
6. **Checkpoints & External Anchoring:**
   - `AuditCheckpoint` records seal verified sequence ranges and anchor externally via `LocalFileAnchorBackend` (local dev proof files + JSONL log) or `ObjectLockAnchorAdapter` (S3 Object Lock WORM interface).
   - Chain truncation (e.g., attacker deletes tail events) is detected whenever stored checkpoints mismatch or disappear (`verify_chain()`).
7. **Access Restrictions:** `VIEWER` role receives HTTP 403 (`AUTHZ_DENIED` audited) on `/audit/events`, `/audit/verify`, `/audit/checkpoints`, and `/audit/export`.
8. **Offline Auditor Verifier:** Exported JSON manifests can be verified independently without database access using `python scripts/verify_audit_manifest.py --manifest <file>`.
