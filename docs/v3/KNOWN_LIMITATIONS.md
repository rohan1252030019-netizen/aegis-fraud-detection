# AEGIS v3 - Known Limitations (Final Hardening Update)

**Updated:** 2026-12-18  
**Scope:** limits that remain after Phases 0-14 hardening. Verified items are not repeated here; see `FINAL_RELEASE_READINESS.md` and the phase reports.

1. **Environment is a single 16 GB Windows laptop, not staging/production infrastructure.**
   Live checks used disposable loopback Docker containers and host processes. No managed
   Kubernetes/HA deployment, multi-node failover, real TLS/reverse proxy or production load
   was exercised. Free RAM during hardening was ~1.9 GB because unrelated containers were
   running; heavy services were run one at a time and optional Compose profile lifecycles
   were config-validated rather than all started together.
2. **No real/authorized banking data or independent model validation.** ML validation
   recomputed 13 tabular artifacts on public/simulated replay data and found 0 hard
   label/ID leakage and serving parity <= 4.9e-7. It did not use licensed bank data, and
   the IBM AML composite `stacked_ensemble` (and GNN checkpoint) were not independently
   recomputed. BAF PR-AUC ~0.20, IEEE-CIS ~0.52, IBM AML ~0.38 - these are not banking-grade
   efficacy claims.
3. **PaySim model artifacts have documented findings.** All three PaySim bundles still use
   `oldbalanceOrg`/`oldbalanceDest` despite prose saying balance columns are dropped, their
   metrics are near-perfect due to synthetic mechanics, and embedded `test_metrics`/threshold
   metadata are stale relative to the post-hoc 0.05-threshold re-evaluation. They should not
   be promoted to staging/production without retraining and metadata refresh.
4. **AI/ML governance remains analyst-review only.** Continuous ML outputs are review
   indicators; no autonomous account freeze, payment block, case closure or customer
   decision exists. Online Redis scoring is still shadow/diagnostic (`REDIS_FEATURES_READS_ENABLED=false`
   default). Ollama is optional/off by default (`LLM_PROVIDER=none`); the local Ollama image
   (`ai` Compose profile) was not pulled/run, only the unavailable-endpoint fallback and
   SSRF-blocking behavior were verified.
5. **Performance is modest on the lightweight profile.** Sustained staged benchmark on
   throw-away SQLite/WAL showed 25 TPS single-event ingestion sustained with ~100 TPS outbox
   drain; 50/100/250 TPS stages could not be sustained (producer plateau ~31-34 TPS,
   backlog grew) and all stages drained with zero event loss. **1000 TPS is not supported or
   claimed.** PostgreSQL/live-stack throughput depends on staging hardware and external
   stores.
6. **XRPL verification is read-only Testnet.** Live polling/account_tx cursor clamping,
   duplicate-safe unified ingestion/outbox, WebSocket ledger stream, account subscribe
   handshake, real adapter payment stream and reconnect drill passed against XRPL Testnet
   (`2026-12-18-xrpl-live-testnet.json`). Mainnet, signing/submission, production endpoint
   rate limits and custody/key management were not exercised.
7. **TimescaleDB remains shadow-only.** No authoritative cutover or dual-write is enabled;
   the base profile stays PostgreSQL + pgvector. Cutover requires explicit approval and a
   separate rehearsal plan.
8. **Kafka is optional and Compose image not runtime-tested here.** Consumer group
   business processing, idempotent replay, DLQ, offsets/restart, lag and rebalance were
   verified vs a live disposable Redpanda using `aiokafka` from the venv. The new
   `Dockerfile.kafka`/`kafka-consumer` Compose service was config-validated only (not built
   due to disk/RAM/time constraints). Outbox + Celery remains the default transport.
9. **Optional containers/backup hardening gaps.** `docker-compose.yml` validates for base
   and all named profiles (`graph`, `analytics`, `streaming`/`full-streaming`,
   `observability`, `ai`) with healthchecks/resource limits/local-only placeholder
   credentials for loopback optional services. The `graph` profile was lifecycle-verified
   (Neo4j healthy/query/restart/down) after fixing a strict-config env clash and 1g memory
   limit; other optional profile lifecycles and the Ollama image were not runtime-tested here. Staging must override all passwords.
   No managed WORM/S3 Object Lock backup storage, PITR/WAL archive drill, or scheduled
   backup job exists; the verified RPO/RTO (0 rows lost; 0.34 s dump + 4.89 s restore) is a
   local disposable-container proxy only.
10. **Security gaps.** No independent penetration test; no container image scan
    (trivy/grype unavailable, docker scout requires auth); SBOMs are unsigned; no managed
    secret store/WAF/SIEM; `S110/S112` best-effort exception suppressions are excluded in
    security lint with rationale. Full `npm audit` has 21 dev-tool advisories
    (vitest/vite/electron/tar/extract-zip; 3 critical, 3 high) while production dependencies
    (`--omit=dev`) have 0. Hosted GitHub Actions CI was not executed; only local equivalents
    and workflow config validation were run.
11. **Frontend audit scope.** The live dashboard audit covers all 14 dashboard routes and
    core interactions against the built Next.js standalone server + real FastAPI API on a
    disposable SQLite DB; optional ML service was not started, so ML-dependent pages were
    checked for explicit non-crash/degraded states rather than full ML-backed workflow.
    Visual/accessibility/mobile matrix and cross-browser coverage are not exhaustive.
    ESLint retains 15 pre-existing warnings, 0 errors.
12. **Uncommitted working tree.** All changes remain uncommitted on
    `fix/audit-findings-v1` (baseline `296ef8d`) for owner review; no commit, push, merge,
    release tag or deployment occurred. `apps/web/next-env.d.ts` generated changes were
    restored to HEAD after builds; build artifacts under `.next/` are untracked/ignored.
13. **Compliance.** No SOC 2, PCI DSS, ISO 27001, model-risk or banking regulatory approval
    is claimed. Production readiness requires independent security/ops assessment,
    licensed-data validation, regulatory review and staging-host verification.
