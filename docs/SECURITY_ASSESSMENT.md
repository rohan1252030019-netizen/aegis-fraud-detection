# AEGIS — Security Assessment & Hardening Report

**Last Updated:** December 1, 2026  
**Scope:** Authentication, RBAC, Tenant Scoping, Ingestion Security, Audit Cryptography, Dependency Audits, Frontend Hardening.

---

## 1. Verified Security Controls Implemented

| Control Area | Implementation | Verification |
|---|---|---|
| **Authentication & Token Rotation** | `bcrypt` password hashing, HS256 JWT access/refresh tokens, persistent `revoked_tokens` table, refresh replay detection & auditing. | `tests/test_auth_security.py`, `tests/test_postgresql_integration.py` |
| **Brute-Force Rate Limiting** | Redis-backed counter with thread-safe in-memory fallback on `/auth/login` and `/auth/refresh`. | `tests/test_auth_security.py` |
| **RBAC & Admin Controls** | Role enforcement (`require_roles`, `DossierAuth`, `AdminAuth`), self-lockout/self-demotion prevention, global audited 403 `AUTHZ_DENIED`. | `tests/test_security_b5.py`, `tests/test_security_and_observability.py` |
| **Upload Traversal Protection** | `validate_upload_filename()` blocks `../`, backslashes, null bytes, and >255 char filenames (HTTP 400). | `tests/test_security_and_observability.py`, `tests/test_data_ingestion.py` |
| **Audit Rollback & Key Revocation** | `LocalFileAnchorBackend` rejects checkpoint sequence rollbacks; `AUDIT_REVOKED_KEYS` invalidates Ed25519 signatures on revoked keys. | `tests/test_audit_anchoring_hardening.py` |
| **Threat Memory Tenant Isolation** | `ThreatPatternRecordModel` partitions by `org_id`, validates finite 8-dim vectors, quarantines unverified inputs, and blocks duplicates. | `tests/test_threat_memory_tenant_isolation.py` |
| **Frontend Sanitization & Headers** | `escapeHtml()` on HTML/PDF exports, CSV formula injection neutralization (`apps/web/src/lib/sanitize.ts`), `images: { unoptimized: true }` in `next.config.js` (disables Next Image Optimization API DoS/RCE surface), `nosniff`, `DENY` frame options. | `npx tsc --noEmit`, `npm run build`, `tests/test_security_and_observability.py` |

---

## 2. Static & Dependency Vulnerability Audit Status

- **Ruff Static Analysis (`python -m ruff check .`):** `0` errors (`All checks passed!`).
- **Python CVE Scanners (`pip-audit` / `bandit` / `trivy`):** **BLOCKED / NOT INSTALLED** in offline environment.
- **Frontend `npm audit` Breakdown:**
  - Reduced from **28** initial advisories to **11** via safe updates (`next@^14.2.35`, `zod@^3.25.76`, `electron-builder@^26.18.0`, resolved command injection in `shell-quote` / `concurrently`, SSRF in `follow-redirects`, prototype pollution in `source-map-js`).
  - **Production Runtime (`npm audit --omit=dev`):** **3 advisories remaining** (`next@14.2.35` upstream Next 16 upgrade required, bundled `postcss`, `zod@^3` requiring v4 breaking upgrade; Next Image Optimizer surface disabled via `images: { unoptimized: true }`, and `zod` is not directly imported in `apps/web/src/`).
  - **Development-Only (`electron` / `electron-builder`):** Remaining **8 advisories** apply solely to optional Electron desktop packaging tooling, not web runtime containers.
