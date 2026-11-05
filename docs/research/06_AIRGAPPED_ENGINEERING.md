# 06 — Air-Gapped Engineering

**Status:** Phase 1 research note. No product code changed.
**Date:** 2026-11-05
**Question:** what does it take to ship AEGIS into a bank network with no internet access, and what in the current build would break on day one?

**Reading convention:** **Fact** = verified from a linked source or from the repository; **Inference** = my reasoning; **Unknown** = `NOT FOUND`.

> **Bottom line.** The current build **cannot be reproduced offline**. There is no `poetry.lock`, the
> API Dockerfile installs unpinned packages from PyPI and `download.pytorch.org`, the web Dockerfile
> runs `npm install` instead of `npm ci`, and base images are tag-pinned rather than digest-pinned.
> None of that is a security incident — it is normal prototype hygiene — but it is a hard blocker for
> a bank deployment, and it is fixable in days, not months. The bigger design work is the **artefact
> transfer pipeline**: a signed, checksummed bundle containing container images, a wheelhouse, model
> weights with metadata, migrations, and an SBOM.

---

## 1. What "air-gapped" means in practice

There are three deployment modes, and they need different engineering:

| Mode | Network | Transfer mechanism | Typical bank context |
|---|---|---|---|
| **A. Physically isolated** | No route in or out | Removable media with approval workflow, or a data diode | High-security / on-prem core |
| **B. Controlled egress** | Outbound only via an authenticated proxy to an allow-listed registry | Private registry mirror, pull-through cache | Most common |
| **C. Isolated runtime, connected build** | Build in a connected CI, deploy into an isolated network | Signed image bundle | Pragmatic compromise |

**Inference.** AEGIS should target **A** as the design constraint and treat **B/C** as relaxations. If
the architecture works with zero network, it works everywhere.

**Fact.** CERT-In requires ICT logs to be maintained for a rolling 180 days **within the Indian
jurisdiction**, and requires NTP synchronisation to NIC/NPL or traceable sources (CERT-In Directions,
28 April 2022). `needs compliance/legal review`

**Inference.** "Air-gapped" does not mean "no time source": the appliance still needs an internal NTP
server traceable to NIC/NPL, or evidence that the bank's core network provides one.

---

## 2. Current deployment surface (verified from the repo)

**Fact.** `docker-compose.yml` defines four services:

| Service | Image | Port | Persistence |
|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg16` | `127.0.0.1:5432` | named volume `postgres_data` |
| `redis` | `redis:7-alpine` | `127.0.0.1:6379` | named volume `redis_data` |
| `api` | built from `docker/api/Dockerfile` | `8000` | none |
| `web` | built from `docker/web/Dockerfile` | `3000` | none |

**Fact.** `apps/api/pyproject.toml` uses Poetry with caret ranges (`fastapi = "^0.115.0"`,
`pandas = "^2.2.0"`, etc.). **No `poetry.lock` exists** in `apps/api/`.

**Fact.** `docker/api/Dockerfile` starts from `python:3.11-slim` and runs:

```
pip install --no-cache-dir fastapi "uvicorn[standard]" "sqlalchemy[asyncio]" asyncpg aiosqlite ...
pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
```

with **no version pins** on any package, and a second index URL.

**Fact.** `docker/web/Dockerfile` starts from `node:20-alpine`, copies `package.json` and
`package-lock.json*`, and runs **`npm install`** (not `npm ci`), then `npm run build`.

**Fact.** `apps/api/alembic/` exists, so schema migrations are managed.

**Fact.** The API depends on PostgreSQL (with `pgvector`), Redis, Celery, scikit-learn, NetworkX,
SHAP, joblib and torch.

### 2.1 Blocking findings

| # | Severity | Finding | Why it blocks | Fix |
|---|---|---|---|---|
| 1 | **Blocker** | No `poetry.lock` | Two builds at different times install different versions; an incident cannot be reproduced | Commit a lockfile; build with `poetry install --only main --no-root` from it |
| 2 | **Blocker** | Unpinned `pip install` in the API image | Same as above, plus no hash verification | Export a fully pinned `requirements.txt` with `--hash`, install with `--require-hashes --only-binary :all:` |
| 3 | **Blocker** | Build requires PyPI + `download.pytorch.org` | Cannot build inside the air gap | Build outside, transfer a wheelhouse and/or the built image |
| 4 | **Blocker** | `npm install` instead of `npm ci` | Can mutate the lockfile and resolve differently | Use `npm ci` |
| 5 | **High** | Base images tag-pinned, not digest-pinned (`python:3.11-slim`, `node:20-alpine`, `pgvector/pgvector:pg16`, `redis:7-alpine`) | A tag can move; the same compose file can produce a different image | Pin `@sha256:...` |
| 6 | **High** | No SBOM | Bank supply-chain review will ask for one | Generate CycloneDX per image |
| 7 | **High** | No image/artefact signing | Cannot prove the bundle was not tampered with in transit | Sign with cosign; verify on import |
| 8 | **Medium** | Redis holds queue state | Redis persistence is not the same guarantee as Postgres; a crash can lose in-flight work | Either accept and document, or use Postgres `SKIP LOCKED` as the queue |
| 9 | **Medium** | `torch` CPU wheel is large (~200 MB+) | Transfer size and image size | Consider shipping the transformer separately, or dropping it (see Topic 1) |
| 10 | **Medium** | No retention/rotation policy for logs and volumes | CERT-In 180 days, PMLA 5 years | Document and implement |

**Inference.** Findings 1–4 are one day of work each. Finding 3 is the one that changes the delivery
model: **AEGIS must ship a bundle, not a Dockerfile.**

---

## 3. Reproducible dependency resolution

### 3.1 Python

**Fact.** pip's hash-checking mode (`--require-hashes`) uses local hashes embedded in a requirements
file "to protect against remote tampering and network issues"; it is "an all-or-nothing proposition",
and pip recommends also passing `--only-binary :all:` to disallow source distributions
(<https://pip.pypa.io/en/stable/topics/secure-installs/>).

**Recommended pipeline (connected side):**

1. Resolve with Poetry into `poetry.lock`.
2. Export a pinned `requirements.txt` including transitive dependencies.
3. Add `--hash=sha256:...` for every artefact (`pip hash`, or `pip-compile --generate-hashes`).
4. `pip download --only-binary :all: -r requirements.txt -d wheelhouse/`.
5. Transfer `wheelhouse/` + `requirements.txt`.
6. Offline install: `pip install --no-index --find-links wheelhouse --require-hashes -r requirements.txt`.

**Inference.** This gives byte-identical wheels and fails loudly if anything is missing. It also
removes the need for `gcc`/`libpq-dev` in the runtime image if all wheels are manylinux — which
shrinks the attack surface.

### 3.2 Node

**Fact.** npm documents `npm ci` as "Clean install a project", the CI-oriented install command
(<https://docs.npmjs.com/cli/v10/commands/npm-ci>).

**Recommended pipeline:**

1. `npm ci` on the connected side (uses `package-lock.json` exactly).
2. `npm pack` / `npm ci --omit=dev` for the runtime tree, or ship the built `.next` output.
3. Transfer `node_modules` or the built artefacts, not the registry credentials.

**Inference.** For an air-gapped runtime, the safest option is to ship the **built** Next.js output
and its production `node_modules` inside the image. Rebuilding inside the bank is unnecessary risk.

### 3.3 Base images

**Fact.** `docker image save` "Produces a tarred repository to the standard output stream. Contains all
parent layers, and all tags + versions …" and the output can be used with `docker load`
(<https://docs.docker.com/reference/cli/docker/image/save/>).

**Recommended pipeline:**

1. Pin every base image by digest in the Dockerfiles and compose file.
2. Build and test on the connected side.
3. `docker save` the four images (or `docker buildx build --output type=oci` for a multi-arch OCI
   layout).
4. Transfer the tar/OCI bundle.
5. `docker load` on the isolated side.
6. Verify image digests against the manifest before `docker compose up`.

---

## 4. The artefact bundle

A single signed bundle is easier to approve than five ad-hoc transfers.

```
aegis-bundle-<version>/
  manifest.json          # versions, digests, build timestamp, git commit
  images/
    aegis-api.tar
    aegis-web.tar
    postgres-pgvector.tar
    redis.tar
  wheels/
    *.whl
    requirements.txt     # with --hash
  models/
    isolation_forest.joblib
    isolation_forest.meta.json
    temporal_transformer.pt          (optional)
    temporal_transformer.meta.json   (required if shipped)
    llm/
      <gguf-file>
      LICENSE
      MODEL_CARD.md
  migrations/
    alembic/             # revision files
  sbom/
    api.cdx.json
    web.cdx.json
  signatures/
    manifest.sig
    manifest.pem
  docs/
    INSTALL.md
    ROLLBACK.md
    MODEL_CARD.md
```

### 4.1 Manifest contents

| Field | Why |
|---|---|
| `bundle_version` | Human reference |
| `git_commit` | Exact source |
| `build_timestamp` | Audit |
| `python_version`, `node_version` | Runtime compatibility |
| `image_digests` | Tamper detection |
| `model_sha256` per model | Reproducibility |
| `sbom_digest` | Supply-chain review |
| `signature` | Provenance |

### 4.2 SBOM and signing

**Fact.** CycloneDX is an OWASP bill-of-materials standard, standardised as **ECMA-424**, with
varieties including SBOM, SaaSBOM, HBOM and ML-BOM; OWASP recognises `https://cyclonedx.org/bom` as
the official predicate type for CycloneDX BOMs (<https://cyclonedx.org/specification/overview/>).

**Fact.** Sigstore's cosign is documented for signing containers and blobs, with a quickstart and a
verification guide (<https://docs.sigstore.dev/quickstart/quickstart-cosign/>).

**Inference.** CycloneDX + cosign is a reasonable, widely understood combination. In a fully
air-gapped environment, keyless (OIDC-based) signing is unavailable, so use a **key-based** cosign
keypair held by release engineering, with the public key shipped in the bank's trust store.

---

## 5. Model artefacts: the B7 lesson

**Fact.** At `e182764`, `ml/models/temporal_transformer.pt` existed with **no**
`temporal_transformer_meta.json`. Its output was a near-constant ≈50.1 and it contributed a +2.5
point offset to every account (`00_B7_ANALYSIS.md` §1).

**Inference.** This is exactly the failure mode an air-gapped model registry must prevent: an opaque
binary with no provenance, loaded by filename, silently influencing scores. The fix is a mandatory
metadata sidecar, enforced at load time.

### 5.1 Required metadata sidecar

```json
{
  "model_id": "behavioural-if",
  "version": "2026.10.1",
  "artifact_sha256": "...",
  "training": {
    "dataset": "...",
    "window_start": "2026-01-01",
    "window_end": "2026-06-30",
    "rows": 123456,
    "label_rule": "...",
    "prevalence": 0.026
  },
  "features": ["..."],
  "hyperparameters": {"contamination": 0.15, "n_estimators": 200},
  "evaluation": {
    "pr_auc": 0.0,
    "precision": 0.0,
    "recall": 0.0,
    "threshold": 0.0,
    "report": "docs/EVALUATION.md#..."
  },
  "owner": "...",
  "approved_by": "...",
  "approved_on": "2026-10-01",
  "intended_use": "account-level triage, human review required",
  "out_of_scope": "auto-freeze, credit decisions"
}
```

**Inference.** `ml/model_store.py` and `ml/registry.py` already exist; the change is to make the
sidecar **required** rather than optional, and to refuse to load an artefact whose hash does not
match. That single rule would have caught the B7 transformer before it reached a benchmark.

---

## 6. Data layer

### 6.1 PostgreSQL

**Fact.** AEGIS uses `pgvector/pgvector:pg16`, i.e. PostgreSQL 16 with the pgvector extension.

**Fact.** PostgreSQL's `SELECT` supports `FOR UPDATE ... SKIP LOCKED`; the documentation states that
`SKIP LOCKED` prevents waiting for other transactions by skipping rows that cannot be immediately
locked (<https://www.postgresql.org/docs/current/sql-select.html>).

**Inference.** `SKIP LOCKED` is the simplest durable work-queue primitive and removes the need for
Redis in a minimal deployment:

```sql
WITH next_job AS (
  SELECT id FROM investigation_queue
  WHERE status = 'pending'
  ORDER BY created_at
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
UPDATE investigation_queue q
SET status = 'running', started_at = now()
FROM next_job
WHERE q.id = next_job.id
RETURNING q.*;
```

**Inference.** Fewer moving parts is a virtue in an air-gapped bank. If Celery/Redis is kept, the
bank must accept a second stateful service with weaker durability guarantees.

### 6.2 Migrations

**Fact.** Alembic's tutorial documents `alembic upgrade head` as the command that runs upgrade
operations from the current revision to the latest
(<https://alembic.sqlalchemy.org/en/latest/tutorial.html>).

**Inference.** For an air-gapped release, migrations must be:

1. **Forward-only in production** (downgrades are rarely tested and often unsafe).
2. **Idempotent where possible**.
3. **Bundled with a pre-migration backup step**.
4. **Rehearsed on a restored copy** of the bank's database, not just an empty one.

### 6.3 Graph store

**Fact.** AEGIS currently uses NetworkX in-process (`ml/graph/engine.py`), rebuilding the graph per
account.

**Fact.** Neo4j documents offline dump/load and online backup/restore operations in its operations
manual (<https://neo4j.com/docs/operations-manual/current/backup-restore/>). Memgraph documents
backup and restore (<https://memgraph.com/docs/database-management/backup-and-restore>). Both are
**vendor documentation**, not independent benchmarks.

**Inference.** Do **not** add a graph database for the B7 latency problem. The measured 98.98 ms is
caused by rebuilding a 762-edge graph 105 times, which a shared in-memory graph fixes. A graph
database becomes justified only when the graph exceeds memory or needs concurrent multi-process
access. At that point, evaluate Neo4j vs Memgraph on the bank's actual data, not on vendor claims.

---

## 7. Updates and patching under air gap

| Concern | Approach |
|---|---|
| **Cadence** | Quarterly planned releases + emergency security releases |
| **Delivery** | Signed bundle via approved media; two-person integrity check |
| **Verification** | SHA-256 manifest + cosign signature + SBOM diff |
| **Rollback** | Keep the previous image set and DB backup; documented rollback runbook |
| **Schema change** | Backup → migrate → smoke test → cut over; never in-place without backup |
| **Model change** | New sidecar, new evaluation report, bank sign-off before load |
| **Emergency CVE** | Pre-approved fast path with post-hoc review |

**Inference.** The bank will ask "how fast can you patch a critical CVE?" before it asks "how accurate
is the model?". A documented 72-hour emergency path is a sales asset.

---

## 8. Observability without internet

| Need | Offline option |
|---|---|
| Metrics | Prometheus + Grafana, both self-hosted |
| Logs | Loki or OpenSearch, self-hosted; or files + log rotation |
| Traces | OpenTelemetry collector → local Jaeger/Tempo |
| Alerting | Alertmanager → bank SMTP/SMS gateway |
| Dashboards | Grafana provisioned as code in the bundle |
| Uptime | Local healthcheck + bank's existing monitoring |

**Inference.** Do not assume the bank will give AEGIS its own monitoring stack. Ship a minimal
Grafana dashboard JSON and a documented set of metrics; let the bank integrate.

**Fact.** CERT-In requires 180-day log retention in Indian jurisdiction; PMLA/KYC require five-year
retention of transaction and identification records (Topic 3).

**Inference.** Two retention tiers are needed: hot operational logs (≥180 days) and cold case
archives (≥5 years), with different storage and access controls.

---

## 9. Security baseline for the appliance

1. Non-root containers (the API Dockerfile already creates uid 10001 and switches user; the web
   image does the same).
2. Read-only root filesystem where possible; writable tmpfs for caches.
3. No shell in production images (distroless or slim + no package manager at runtime).
4. Secrets from the bank's vault or mounted files, never baked into images.
5. Postgres not exposed beyond localhost (compose already binds `127.0.0.1`).
6. Redis not exposed beyond localhost (compose already binds `127.0.0.1`).
7. TLS termination at the bank's ingress, or nginx sidecar.
8. Egress deny-all at the network policy level; verify with a test that fails if egress succeeds.
9. SBOM + vulnerability scan before every release.
10. Signed images, verified on load.

**Fact.** The compose file binds Postgres and Redis to `127.0.0.1`, which is good hygiene for a
single-host deployment.

**Inference.** Item 8 — an explicit egress-deny test — is the one teams forget. Without it, "air-gapped"
is an assumption, not a verified property.

---

## 10. Reference topology

```
┌──────────────────────────── bank network ────────────────────────────┐
│                                                                      │
│  ┌────────────┐     ┌──────────────────────────────┐                 │
│  │  Analyst   │────▶│  nginx / bank ingress (TLS)  │                 │
│  │  browser   │     └──────────────┬───────────────┘                 │
│  └────────────┘                    │                                 │
│                        ┌───────────▼───────────┐                     │
│                        │  web (Next.js, :3000) │                     │
│                        └───────────┬───────────┘                     │
│                        ┌───────────▼───────────┐                     │
│                        │  api (FastAPI, :8000) │                     │
│                        └───┬───────────┬───────┘                     │
│                            │           │                             │
│                 ┌──────────▼──┐   ┌────▼─────────┐                   │
│                 │ postgres 16 │   │ redis (opt.) │                   │
│                 │ + pgvector  │   └──────────────┘                   │
│                 └─────────────┘                                      │
│                                                                      │
│  ┌──────────────────────┐   ┌──────────────────────┐                 │
│  │ ollama / llama.cpp   │   │ local NTP (NIC/NPL)  │                 │
│  │ (LLM, optional)      │   │                      │                 │
│  └──────────────────────┘   └──────────────────────┘                 │
│                                                                      │
│  no egress · signed bundle ingress only · 180d hot logs · 5y archive │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 11. Effort estimate

| Work item | Effort | Dependency |
|---|---|---|
| Commit lockfiles (`poetry.lock`, keep `package-lock.json`) | 0.5 day | none |
| Pin all Python deps with hashes, build wheelhouse | 2 days | lockfile |
| Switch web build to `npm ci` | 0.5 day | none |
| Pin base images by digest | 0.5 day | none |
| Make model metadata sidecar mandatory at load | 1 day | `ml/model_store.py` |
| Bundle manifest + checksums | 1 day | none |
| SBOM generation (CycloneDX) in CI | 1–2 days | CI access |
| cosign signing + verification runbook | 1–2 days | key management |
| Offline install runbook + rehearsal | 2–3 days | a test VM |
| Egress-deny verification test | 0.5 day | network config |
| Optional: replace Redis queue with `SKIP LOCKED` | 2–3 days | schema change |
| **Total to a credible first bundle** | **~10–14 engineer-days** | |

**Inference.** This is a two-to-three-week workstream for one engineer, not a quarter. It is also
mostly mechanical, which makes it a good parallel task while the model work continues.

---

## 12. Open questions (Topic 6)

1. Which air-gap mode does the bank actually operate (A, B, or C)?
2. What is the approved media-transfer process, and how long does approval take?
3. Does the bank provide an internal container registry, or must AEGIS load tarballs?
4. Is there an internal NTP source traceable to NIC/NPL?
5. What is the bank's emergency-patch SLA for a critical CVE?
6. Does the bank require a specific SBOM format (CycloneDX vs SPDX)?
7. Will the bank accept Redis, or does it mandate a single stateful service?
8. What observability stack already exists, and can AEGIS ship into it?
9. What is the bank's retention schedule for model outputs vs transaction records?
10. Does the bank require source-code escrow?

---

## 13. Sources

All accessed 2026-11-05.

1. pip documentation, *Secure installs* (hash-checking mode, `--require-hashes`, `--only-binary`):
   <https://pip.pypa.io/en/stable/topics/secure-installs/>
2. npm documentation, *npm ci* ("Clean install a project"):
   <https://docs.npmjs.com/cli/v10/commands/npm-ci>
3. Docker documentation, *docker image save* (tar archive; used with `docker load`):
   <https://docs.docker.com/reference/cli/docker/image/save/>
4. CycloneDX, *Specification Overview* (ECMA-424; SBOM/SaaSBOM/HBOM/ML-BOM):
   <https://cyclonedx.org/specification/overview/>
5. Sigstore, *Sigstore Quickstart with Cosign*:
   <https://docs.sigstore.dev/quickstart/quickstart-cosign/>
6. PostgreSQL 18 documentation, *SELECT* (`SKIP LOCKED`):
   <https://www.postgresql.org/docs/current/sql-select.html>
7. Alembic documentation, *Tutorial* (`alembic upgrade head`):
   <https://alembic.sqlalchemy.org/en/latest/tutorial.html>
8. Neo4j Operations Manual, *Backup and restore* (vendor documentation):
   <https://neo4j.com/docs/operations-manual/current/backup-restore/>
9. Memgraph documentation, *Backup and restore* (vendor documentation):
   <https://memgraph.com/docs/database-management/backup-and-restore>
10. CERT-In Directions, 28 April 2022 (180-day logs, NTP):
    <https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf>
11. Repository files examined: `docker-compose.yml`, `docker/api/Dockerfile`,
    `docker/web/Dockerfile`, `apps/api/pyproject.toml`, `ml/model_store.py`, `ml/registry.py`.
