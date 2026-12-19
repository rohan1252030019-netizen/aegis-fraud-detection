# AEGIS v3 - Final Security Assessment (H-10)

**Date:** 2026-12-18  
**Scope:** static analysis, dependency/SBOM, secret scan, supply chain and configuration review of the current uncommitted working tree (`fix/audit-findings-v1` + hardening changes).  
**Assessment type:** internal engineering verification only - **not** an independent penetration test, SOC 2, or banking regulatory certification.

## Results summary

| Check | Tool / evidence | Result |
| :--- | :--- | :--- |
| Repository secret scan | `scripts/secret_scan_v3.py docs/v3/evidence/2026-12-18-secret-scan-final.json` | PASS - 791 files scanned, 0 findings |
| Python SAST (Medium+ severity) | `bandit 1.9.4 -r apps/api/app ml -ll` -> `2026-12-18-bandit-sast.json` | PASS - 0 findings (exit 0) |
| Python bandit rules (ruff) | `ruff check --select S --ignore S110,S112 apps/api/app ml` -> `2026-12-18-ruff-sast.json` | PASS - 0 findings |
| API dependency audit | `pip-audit 2.10.1 -r apps/api/requirements.txt` -> `2026-12-18-pip-audit-api.json` | PASS - 81 dependencies, 0 known vulnerabilities |
| Optional streaming dependency | `pip-audit -r requirements-optional.txt` -> `2026-12-18-pip-audit-optional.json` | PASS - `aiokafka==0.15.0`, 0 known vulnerabilities |
| Web production dependency audit | `npm audit --omit=dev` -> `2026-12-18-npm-audit-prod.json` | PASS - 0 vulnerabilities (118 prod deps) |
| Web all-dependency audit | `npm audit` -> `2026-12-18-npm-audit.json` | FINDINGS - 3 critical, 3 high, 15 moderate, all in dev tooling (not prod deps) - see residual risks |
| API SBOM | `cyclonedx-py requirements apps/api/requirements.txt` -> `2026-12-18-api-sbom.cdx.json` | CycloneDX 1.6, 30 components |
| Web SBOM | `npm sbom --sbom-format cyclonedx` -> `2026-12-18-web-sbom.cdx.json` | CycloneDX 1.5, 798 components |
| Container image scan | trivy/grype unavailable; `docker scout` requires auth/not run | NOT VERIFIED - residual gap |

### Resolved SAST findings

- Bandit initially reported 17 Medium B608 SQL-construction findings in
  `apps/api/app/services/clickhouse_analytics.py` and `apps/api/app/services/timescale.py`.
  These were reviewed: ClickHouse SQL interpolates only a UUID-normalized `org_id`, an
  integer-clamped `days`/limit, and constant table/column identifiers; Timescale SQL table
  names come from internal constant call sites and all values are bound parameters. Each
  reviewed line now carries `# noqa: S608 # nosec B608` with the justification; Bandit and
  Ruff SAST both pass cleanly.
- Replaced three `assert` invariants in Kafka/XRPL serving code with explicit runtime checks;
  marked non-cryptographic jitter/seed RNG usage (`S311`) and non-secret prefix/placeholder
  constants (`S105`) with justification comments. `S110/S112` (best-effort try/except pass or
  continue in cleanup/fallback paths) are ignored in the security lint rule with the rationale
  recorded here; they are not silent security bypasses.

## Dependency findings and remediation

Production Python and npm dependencies have **0 known advisories** as of 2026-12-18.
The full `npm audit` (including devDependencies) reports 21 advisories:

- `vitest <=4.1.10` (critical, via `tinypool`, `vite`) - dev/test runner only.
- `vite <=6.4.5` (critical) - pulled transitively by the dev test tooling.
- `electron <=42.11.15` (high, direct devDependency) and `extract-zip`, `tar` (high,
  dev tooling for Electron packaging) - desktop build tooling only, not in the web runtime.
- 15 moderate advisories in the same dev-tool dependency graph.

Recommended remediation before any production/desktop release: upgrade to `vitest` 5.x and
`electron` 45.x (major version changes requiring test/desktop smoke revalidation), or remove
the desktop/Electron build path from the production threat model. Because these are not
shipped in the web/server production bundle (`npm audit --omit=dev` is clean), they are
recorded as **accepted dev-tooling risk for staging**, not silently dismissed.

## Verified security controls (prior live evidence + this phase)

- Authentication, JWT/RBAC, tenant isolation, service-client hashed secrets, rate limiting,
  audit hash chain/Ed25519 signatures/anchors, PII mask salt requirement, no open registration:
  covered by existing live and unit suites (`test_postgresql_integration.py`,
  `test_service_ingestion_security.py`, `test_mcp`/RBAC tests, DAST baseline script
  `scripts/run_dast_baseline.py`).
- Live PostgreSQL backup/restore drill verified audit chain integrity, FK/unique constraints and
  tenant isolation on restored data (`FINAL_DATABASE_INTEGRITY_REPORT.md`).
- Optional-service credentials in `docker-compose.yml` now have loopback-only local
  placeholders so the base profile validates without optional secrets; staging/production must
  override `NEO4J_PASSWORD`, `CLICKHOUSE_PASSWORD`, and all core secrets (`DB_PASSWORD`,
  `SECRET_KEY`, `AEGIS_PII_MASK_SALT` remain mandatory `${VAR:?}` interpolations). Optional
  services bind only to `127.0.0.1`.
- Secret scan ignores the known development-only `DEFAULT_SECRET_KEY` placeholder because
  production configuration rejects it; release deployments must provide a unique strong key.

## Residual risks and gaps (not hidden)

1. **No independent security assessment / penetration test** on the current build; DAST baseline
   was not rerun against a fresh full stack in this phase. Prior internal DAST baseline exists
   in repo scripts/evidence; external testing is required before production.
2. **Container image scanning not performed** (no trivy/grype; docker scout requires auth);
   base images are pinned by tag/digest? Tags are pinned in Compose but not all by digest.
   Run an approved scanner (Trivy/Grype/Prisma) and produce signed image SBOMs on staging.
3. **Dev dependency advisories** listed above remain until dev tooling upgrade.
4. **Ollama/LLM integration** is optional and off by default (`LLM_PROVIDER=none`); local
   Ollama was not running during this phase. Failure/fallback behavior is covered by a separate
   recovery drill, not by an external LLM security review.
5. **Secrets management:** local `.env`/Compose env vars are used for this laptop/staging
   candidate; production must use a managed secret store with rotation, and remove any local
   placeholder defaults.
6. **No WAF, managed SIEM, or immutable audit anchor backend** (local-file anchor backend is
   used in dev); WORM/S3 Object Lock backup storage is not provisioned.
7. **Synthetic/public data only** in evidence; real customer PII/banking data handling,
   retention, residency, and fairness require regulatory/privacy review.
8. **Supply chain:** SBOM files are unsigned and generated locally; no SLSA provenance or
   signed release artifact attestation is configured.
9. **Frontend security headers/CSP** are covered by existing middleware/config tests but
   were not independently reviewed by an external web security tester in this phase.

## Verdict

Engineering security gate for **staging candidate** is **PASS_WITH_DOCUMENTED_GAPS**:
no open high/medium SAST findings, 0 production dependency advisories, 0 secret findings,
SBOMs generated, tenant/auth controls verified live. Banking-grade production security
readiness requires independent penetration testing, container scanning, managed secrets/WORM
backup storage, dev-tool upgrade, and regulatory review.
