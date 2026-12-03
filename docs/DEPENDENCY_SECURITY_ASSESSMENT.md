# AEGIS Dependency, Supply-Chain & Application Security Assessment (`v2.0.0-rc.1`)

**Assessment Date:** December 3, 2026  
**Scope:** Backend Python dependencies (`apps/api/requirements.txt`), container image runtime (`docker/api/Dockerfile`), Python SAST (`apps/api/app`, `ml`), Frontend/Desktop JS stack (`apps/web/package.json`), SBOM generation, and runtime RBAC/auth/audit/tenant tests.

---

## 1. Security Scanner & Audit Execution Matrix

| Tool / Check | Target | Pre-Stabilization | Post-Patch (`v2.0.0-rc.1`) | Notes |
|---|---|---|---|---|
| `bandit -r apps/api/app ml -ll` | Python AST SAST (`18,273 LOC`) | `2` Medium (`B310`), `0` High | **`PASS` (`0` High, `0` Medium, `22` Low, `0` nosec)** | Fixed `ml/llm/client.py` to enforce `http://`/`https://` URL scheme validation + `httpx.Client` instead of `urllib.request.urlopen`. |
| `pip-audit -r apps/api/requirements.txt` | Python wheels CVE scan | `36` vulns across `7` packages | **`PARTIAL` (`3` unpatched CVEs across `2` packages)** | Resolved **33** CVEs across 5 packages (`python-multipart==0.0.32`, `starlette==1.3.1`, `cryptography==50.0.1`, `pydantic-settings==2.14.2`, `python-dotenv==1.2.2`). Remaining `2` packages have no upstream fix (`[]`). |
| `ruff check .` | Static lint & security rules | `PASS` (`0` errors) | **`PASS` (`0` errors)** | Verified clean across repository. |
| `npm audit --omit=dev` | Production JS deps (`apps/web`) | `3` vulns (`1` crit, `2` high) | **`FAIL` / Mitigated (`3` breaking-major)** | `next@14.2.35`, `postcss` (transitive), `zod@3.25.76` require breaking Next 16 / Zod v4 upgrades (`npm audit fix --force` avoided intentionally). |
| `npm audit` | Full JS + Electron devDependencies | `12` vulns (`6` mod, `5` high, `1` crit) | **`FAIL` / Non-prod (`12` total)** | Non-breaking `npm audit fix` updated `electron-builder` to `26.18.1`; remaining 9 non-prod advisories affect Electron/tar packaging (`devDependencies` only). |
| `cyclonedx-py` & `npm sbom` | Supply-chain SBOMs | Not generated | **`PASS`** | Generated `docs/evaluation/sbom_python.cdx.json` and `docs/evaluation/sbom_web.cdx.json`. |
| `semgrep`, `gitleaks`, `trivy` | Multi-lang SAST / Secrets / Container FS scan | `NOT INSTALLED` | **`BLOCKED / NOT INSTALLED`** | CLI binaries absent on Windows workstation; exact audit commands provided in `docs/OWNER_ACTIONS.md`. |

---

## 2. Python Vulnerability Disposition (`pip-audit`)

### 2A. Remediated in `v2.0.0-rc.1` (`apps/api/requirements.txt` & `docker/api/Dockerfile`)
- **`python-multipart` `0.0.22 -> 0.0.32`:** Fixed `CVE-2026-40347`, `CVE-2026-42561`, `CVE-2026-53538`, `CVE-2026-53539`, `CVE-2026-53540`.
- **`starlette` `0.52.1 -> 1.3.1`:** Fixed `CVE-2026-48710`, `CVE-2026-48817`, `CVE-2026-48818`, `CVE-2026-54282`, `CVE-2026-54283`.
- **`cryptography` `44.0.1 -> 50.0.1`:** Fixed `CVE-2026-26007`, `CVE-2026-34073`, `CVE-2026-69247`, `CVE-2026-69248`, `CVE-2026-69249`, `GHSA-537c-gmf6-5ccf`.
- **`pydantic-settings` `2.12.0 -> 2.14.2`:** Fixed `CVE-2026-58203`.
- **`python-dotenv` `1.1.0 -> 1.2.2`:** Fixed `CVE-2026-28684`.

### 2B. Remaining Unresolved Advisories (No Upstream Fix Available)
1. **`python-jose==3.5.0` — `PYSEC-2026-4298` / `CVE-2026-85394` (`GHSA-3qf3-8w2g-rqmx`), `fix_versions: []`:**
   - *Cause:* Improper rejection of unarmored DER public keys when initializing HMAC verification **when algorithms are not explicitly restricted**.
   - *Mitigation in AEGIS:* `apps/api/app/core/security.py` strictly uses symmetric `ALGORITHM="HS256"` (`SECRET_KEY` min 32 chars in production) and passes `algorithms=[settings.ALGORITHM]` to `jwt.decode(...)`. No asymmetric RSA/EC public key is used or exposed for JWT verification.
   - *Long-term Roadmap:* Consider migrating from `python-jose` to `PyJWT[crypto]` in `v2.1` (deferred to preserve release freeze stability).
2. **`ecdsa==0.19.2` (transitive dep of `python-jose`) — `PYSEC-2026-1325` / `CVE-2024-23342` (`GHSA-wj6h-64fc-37mp`), `fix_versions: []`:**
   - *Cause:* Minerva timing side-channel on `ecdsa.SigningKey.sign_digest()` (upstream maintainer considers side channels out of scope).
   - *Mitigation in AEGIS:* AEGIS uses `cryptography` (`Ed25519`) for audit signatures and symmetric `HS256` for JWTs; `python-ecdsa` signing primitives are never invoked anywhere in `apps/api` or `ml`.

---

## 3. JavaScript / Node Advisory Disposition (`apps/web`)

1. **`next` (`^14.2.35`) — `1` Critical / High (`GHSA-h25m-26qc-wcjf`, `GHSA-9g9p-9gw9-jx7f`, `GHSA-2xp9-vwfh-vxw4`, `GHSA-2464-fhr4-w9xw`, `GHSA-ggv3-7p47-pfv8`, `GHSA-p9j2-gv94-2wf4`, `GHSA-p293-qw3h-jr36`, `GHSA-p3m5-59mp-jv5r`, `GHSA-pc58-hwjq-p385`):**
   - *Constraint:* Upstream remediation requires jumping to `next@16.5.0` (`isSemVerMajor: True`), breaking Next 14 / React 18 compatibility. `npm audit fix --force` was deliberately NOT run.
   - *Mitigations:* `apps/web/next.config.js` configures `images: { unoptimized: true }` (eliminating Next Image Optimizer AVIF/SVG RCE & remotePatterns surface); frontend deploys no public React Server Actions or unauthenticated fetch-forwarding proxies. Operators exposing Next.js to untrusted public traffic should enforce a WAF/reverse proxy and schedule the Next 16 + React 19 upgrade (`docs/OWNER_ACTIONS.md`).
2. **`postcss` (`<=8.5.22`, transitive under `next`) — High:** Build-time CSS compilation only (`next build`), never exposed as a runtime parser for untrusted user CSS.
3. **`zod` (`<4.6.6`, pinned `^3.25.76`) — High (`GHSA-mrhx-c7xc-m3w5`):** Memory exhaustion on adversarial constrained collections (`fixAvailable: zod@4.6.7`, major breaking). Mitigated server-side by FastAPI/Pydantic v2 schema enforcement and `MAX_UPLOAD_SIZE_MB=250`.
4. **Dev-Only Toolchain (`electron`, `electron-builder`, `tar`, `minimatch`, etc.):** Present strictly in `devDependencies` for optional Windows desktop packaging (`npm run desktop:build`). Excluded completely from container production builds (`docker/web/Dockerfile`) and never installed in `npm audit --omit=dev`.

---

## 4. Machine-Readable SBOM Artifacts

- **Python SBOM (`apps/api/requirements.txt`):** [`docs/evaluation/sbom_python.cdx.json`](evaluation/sbom_python.cdx.json) (`cyclonedx-py requirements`)
- **Web JS SBOM (`apps/web` lockfile):** [`docs/evaluation/sbom_web.cdx.json`](evaluation/sbom_web.cdx.json) (`npm sbom --sbom-format cyclonedx`)
