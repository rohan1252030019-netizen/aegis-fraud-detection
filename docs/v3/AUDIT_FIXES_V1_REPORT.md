# Audit Findings v1 — Fix and Verification Report

Date: 2026-12-13
Branch: `fix/audit-findings-v1` (local only; nothing pushed or merged)
Base at the original audit: `main` = `cc7ccee`, `origin/main` = `7b60691` (unchanged by the audit fixes)
Current repository note (2026-12-16): `main` and `origin/main` later advanced to
`fa92fa8` (Phase 1b PostgreSQL migration remediation), and `fix/audit-findings-v1`
continues with the v3 Phase 1/1b work. The original base hashes below are
historical provenance, not current branch tips.
Status: **all nine findings addressed; verification evidence below**

Legend for each finding: **CONFIRMED** = the defect was reproduced in the code or
in a running system before the fix; **NOT REPRODUCED** = the reported symptom did
not occur, with the reason recorded.

---

## 1. Summary

| # | Finding | Verdict | Commit(s) | Primary proof |
| :-- | :--- | :--- | :--- | :--- |
| 1 | ML scoring dropped the calling user's `created_by` | CONFIRMED | `b2e7008` | `test_ml_gateway_persists_created_by_for_all_scoring_modes` |
| 2 | Raw FastAPI 422 array `detail` crashed React | CONFIRMED | `ddccfe1`, `d02730f` | 7 vitest cases + 2 Playwright specs |
| 3 | Checkpoints reported “signed” when no key was configured | CONFIRMED | `cc7ccee`, `89118f5` | `test_unsigned_checkpoint_is_reported_unsigned` + UI banner |
| 4 | Test suite depended on ambient `.env` (rate limit) | CONFIRMED | `b8e823a` | `test_auth_security.py` pinned to 3 attempts / 60 s |
| 5 | Drift endpoint took ~22 s and had no cache state | CONFIRMED | `a0c4f74` | live 22,271 ms → 7 ms; cache tests |
| 6 | `run_local.ps1` omitted the ML service; offline reads retried | CONFIRMED | `716b0ef`, `0e505a7`, `7801028` | one attempt, 2.0–2.5 s, HTTP 503 |
| 7 | README installed API requirements into the ML `.venv` | CONFIRMED | `33b1fdb` | two-environment Quickstart |
| 8 | Duplicated web API base URL / host assumptions | CONFIRMED | `d3d53db` (pre-existing sync commit) | one `BASE_URL`; no other `:8000` literal |
| 9 | `apps/web/.env.local` undocumented; example overrode localhost | CONFIRMED | `33b1fdb` | README + corrected `.env.example` |

The full commit list on the branch is in §7. Commits `b2e7008` and `ddccfe1` are
ancestors of `main` (they landed before this branch's later work); everything from
`89118f5` onward is local to `fix/audit-findings-v1`.

---

## 2. Findings in detail

### Finding 1 — ML scoring lost `created_by` — CONFIRMED

**Reproduction.** Reading the live-scoring route showed the caller identity was
used for authorization and then dropped when the `MlScoredEvent` row was built, so
every persisted score had `created_by = NULL` regardless of who called it.

**Fix.** `b2e7008` threads the authenticated user into the persisted event for
realtime, batch and replay modes, and adds the field to the web type.

**Proof.** `tests/test_ml_gateway_integration.py::test_ml_gateway_persists_created_by_for_all_scoring_modes`
asserts the persisted rows carry the caller id (`{item["created_by"]} == {caller_id}`
before and after the response round-trip).

**Before / after.** Before: `created_by` null for all modes. After: the caller's
user id on every persisted score.

### Finding 2 — FastAPI 422 `detail` array crashed the React page — CONFIRMED

**Reproduction.** FastAPI returns `detail` as an array of objects for request
validation errors. Rendering that array as a React child throws “Objects are not
valid as a React child” and unmounts the page. The ML batch endpoint can also
return an object-shaped detail.

**Fix.** `ddccfe1` adds one shared `formatApiDetail`/`getErrorMessage` in
`apps/web/src/lib/api.ts` and routes all three scoring/import call sites through
it. `d02730f` adds a browser regression spec that fulfills a real 422 from the same
route the console calls.

**Proof.** `apps/web/tests/unit/apiErrors.test.ts` (7 cases: string, array,
object, unstructured, null, axios message, plain `Error`) and
`apps/web/tests/e2e/validation-errors.spec.ts` (array and object detail; asserts
the message is visible and `pageerror` is empty).

**Before / after.** Before: uncaught render error and a blank/unmounted route.
After: readable text, no `pageerror`, route still interactive.

### Finding 3 — Unsigned checkpoints were presented as signed — CONFIRMED

**Reproduction.** With no Ed25519 key configured, the checkpoint endpoint and the
audit UI still described the checkpoint as signed. That is a false integrity
claim: the hash chain is valid, but no signature exists.

**Fix.** `cc7ccee` adds an explicit `signed` flag and signing status, changes the
dialog and banner copy, documents key generation, and adds a regression test.
`89118f5` completes the response/type plumbing so the UI can distinguish signed,
unsigned and “signing not configured”.

**Proof.** `tests/test_signed_audit_trail.py::test_unsigned_checkpoint_is_reported_unsigned`
creates a checkpoint with no key and asserts the API reports it unsigned. The audit
page renders an unsigned warning and an “unsigned” checkpoint label.

**Before / after.** Before: `signed: true` implied by copy with no key. After:
`signed: false` plus a visible warning; existing unsigned checkpoints remain
verifiable as chain entries but carry no signature.

### Finding 4 — Tests depended on the ambient `.env` — CONFIRMED

**Reproduction.** The login-limiter test asserted against
`LOGIN_RATE_LIMIT_ATTEMPTS` from the developer's `.env`, which was `500` in this
workspace. It passed or failed depending on an unrelated local file.

**Fix.** `b8e823a` pins the test's expectations to 3 attempts / 60 s (the tested
configuration) instead of the ambient value. No production behaviour is changed.

**Proof.** `tests/test_auth_security.py` — 5 passed in isolation; the limiter test
no longer reads a mutable local setting.

### Finding 5 — Drift endpoint ~22 s, no cache state — CONFIRMED

**Reproduction.** A live call to the tenant drift endpoint on the 1.36M-row SQLite
ledger took 22,271 ms and recomputed on every request.

**Fix.** `a0c4f74` adds a 600-second tenant-scoped cache, invalidates it on
ingestion, returns `cached` / `cache_age_seconds`, and makes the UI show computing
and error states rather than a blank panel.

**Proof.** Live: first call 22,271 ms → cached 7 ms. Tests:
`test_drift_cache_returns_cached_payload_until_invalidated` and
`test_drift_reports_insufficient_data_below_threshold`.

### Finding 6 — Launcher missed ML; offline reads retried — CONFIRMED

**Reproduction.** `scripts/run_local.ps1` started the gateway and web but not the
ML inference service, so scoring failed until the developer started it by hand.
The gateway ML client also retried repeatedly when the service was down, turning a
fast failure into a multi-second wait.

**Fix.** `716b0ef` makes health/schema/clusters/replay single-attempt and realtime
one retry while batch keeps its budget (10 s default). `0e505a7` adds the
regression tests. `7801028` starts ML (:8080), gateway (:8000) and web (:3000) from
one script.

**Proof.** With ML stopped: reads return HTTP 503 after one attempt in ~2.0–2.5 s,
and the log shows `attempt=1/1`. Tests in `tests/test_ml_client_and_drift.py`.

**Before / after.** Before: three services started manually, multi-retry stalls.
After: one launcher; one attempt and a fast, explicit 503.

### Finding 7 — README installed the wrong requirements into `.venv` — CONFIRMED

**Reproduction.** The Quickstart told readers to install
`apps/api/requirements.txt` into `.venv`, which pins older FastAPI/SQLAlchemy and
would downgrade the ML environment (and vice versa under 3.13).

**Fix.** `33b1fdb` documents the two environments explicitly: gateway on system
Python 3.13, ML on `.venv` 3.12, with `uv` for the ML side and no `pip` in the
frozen venv.

**Proof.** README Quickstart; the two environments boot independently (gateway
`/health` 200; ML `/health` healthy).

### Finding 8 — Duplicated API base URL — CONFIRMED

**Reproduction.** The web client built API URLs in more than one place, so a
changed host or port only half-applied.

**Fix.** Addressed by the pre-existing sync commit `d3d53db` on this branch:
`apps/web/src/lib/api.ts` defines one `BASE_URL`, derived from the window host or
`127.0.0.1`.

**Proof.** `export const BASE_URL` appears once; the only `:8000` literals in the
web source are inside that single expression. `next build` and Playwright pass.

### Finding 9 — `apps/web/.env.local` undocumented, example overrode localhost — CONFIRMED

**Reproduction.** Nothing explained `apps/web/.env.local`, and the example file
set a value that overrode the intended localhost default.

**Fix.** `33b1fdb` documents the file and corrects `apps/web/.env.example` so the
default development host is not overridden.

**Proof.** README section “Web console” and the corrected example; demo mode still
works end-to-end in Playwright.

---

## 3. Verification evidence

### 3.1 Backend (system Python 3.13, CPU-only)

Command shape (one fresh process per test file, see §5.1):

```powershell
$env:PYTHONPATH="<root>;<root>\apps\api"
$env:CUDA_VISIBLE_DEVICES=""
python -u -m pytest <file> -q --tb=short --timeout=180 -p no:cacheprovider
```

Result: **56 files, 355 passed, 0 failed** (2026-12-13 08:34–09:10).

Two files failed in the first pass. Both were stale checks, not product defects, and
both are now fixed and re-run green:

| File | First pass | Root cause | Fix |
| :--- | :--- | :--- | :--- |
| `tests/test_frontend_demo_mode.py` | 1 failed, 3 passed | pinned one exact source expression (`if (DEMO_MODE && isNetworkError)`) that a later sync commit rewrote while keeping the behaviour | assert the invariant: a `DEMO_MODE`-guarded branch that calls `getMockResponse` |
| `tests/test_no_z3_claims.py` | 1 failed, 1 passed | the scan walked the local `.cache/` directory, where a `uv` archive of an elliptic-curve package declares variables named `Z3` — not AEGIS code | `.cache` added to the scan's skip list; the guard now reports no offender |

Re-run of both after the fix: `6 passed in 13.03s`. Commit `a1f6bd1`.

Ruff gate: `ruff check --select E4,E7,E9,F apps/api ml scripts tests` → **All checks passed.**

ML environment (`.venv`, Python 3.12, CPU-only): the ML subset ran **21 passed**
(outbox/replay-independent suites: gateway, drift, evaluation utility).

Migration evidence: `alembic upgrade head` → `0009_event_outbox` applied on a
throw-away SQLite database, then `alembic downgrade -1` removed all four tables and
`upgrade head` restored them (covered by `tests/test_event_outbox.py`).

### 3.2 Web checks (Node 24, `apps/web`)

| Check | Command | Result |
| :--- | :--- | :--- |
| Types | `npx tsc --noEmit` | pass, no output |
| Lint | `npm run lint` | 0 errors, 15 warnings (pre-existing React hook advisories) |
| Unit | `npx vitest run` | 9 files, **50 passed** |
| Build | `npm run build` | **Compiled successfully**, 17 static routes + proxy |

### 3.3 Playwright (production build, demo mode)

The browser suite was run against a production `next start` build with
`NEXT_PUBLIC_DEMO_MODE=true`, on both hostnames:

| Host | Port | Result |
| :--- | :--- | :--- |
| `http://localhost` | 3100 | **18 passed** (12.6 s) |
| `http://127.0.0.1` | 3101 | **18 passed** (11.0 s) |

The suite includes the two wrong-schema CSV specs (`validation-errors.spec.ts`):
an array-shaped FastAPI 422 and an object-shaped ML batch 422, each asserting the
message is visible and that `pageerror` stays empty — i.e. the page does not crash
and stays interactive.

Both runs are clean; the earlier dev-server attempts on `127.0.0.1` produced
intermittent hydration stalls (the app served `Verifying session` past the 15 s
expect timeout, and one navigation failed with `ERR_CONNECTION_TIMED_OUT` while the
server logged HTTP 200 for the same request). That is the Windows loopback/dev-server
flake described in §5.1, not a product regression: the same specs pass on a
production build on both hostnames, and the dev-server runs pass on `localhost`.

---

## 4. Before / after summary

| Symptom | Before | After |
| :--- | :--- | :--- |
| Persisted score attribution | `created_by` NULL | calling user id |
| 422 rendering | uncaught React error | readable text, no page error |
| Unsigned checkpoint | presented as signed | `signed: false` + warning |
| Login-limiter test | depended on `.env` | pinned 3/60 s |
| Drift endpoint | 22,271 ms each call | 7 ms cached (600 s TTL) |
| Offline ML read | multi-retry stall | one attempt, ~2.0–2.5 s, 503 |
| Local launcher | 2 services | ML + gateway + web |
| README setup | wrong deps in `.venv` | two-environment Quickstart |
| API base URL | multiple constructions | one `BASE_URL` |
| Web env docs | missing / overriding | documented + corrected example |

---

## 5. Remaining issues and honest limits

1. **Windows loopback flake (environmental).** Two symptoms were observed on this
   host and neither is an assertion failure:
   - Python 3.13's asyncio self-pipe occasionally blocks in `socket.socketpair()` →
     `_fallback_socketpair` → `accept` when a single pytest process creates many
     event loops. The same file passes in isolation (e.g. `test_audit_and_jobs.py`
     10/10), so the backend suite was executed one file per fresh process (§5.1).
   - The Next dev server occasionally stalled a browser navigation on `127.0.0.1`
     (hydration stuck on `Verifying session`, or `ERR_CONNECTION_TIMED_OUT` while
     the server logged 200). Every spec passes on a production build on the same
     host and port, so the browser evidence in §3.3 uses `next start`.
   Both are recorded rather than hidden; a CI host without this behaviour should
   run the single-process suite.
2. **Docker is not running here.** v3 components that need Timescale, Kafka,
   Neo4j or ClickHouse cannot be verified on this machine. They are designed as
   flag-gated profiles and are not claimed as working.
3. **GPU is shared.** The 6 GB RTX 4050 fails `cudaErrorUnknown` under memory
   contention; all test evidence was collected CPU-only
   (`CUDA_VISIBLE_DEVICES=""`).
4. **Phase 1b producers.** Ingestion/scoring/lifecycle producers, the Celery
   consumer and the HTTP outbox health block are implemented behind flags. Phase
   1b was verified live with Redis 7.0.15 in WSL2 and Celery 5.6.3 on an isolated
   SQLite database (14/14 scenarios, 6/6 HTTP checks; see
   `evidence/2026-12-15-live-broker.md`). PostgreSQL 16.16 in WSL2 was verified
   separately on an isolated database: migrations/rollback, `FOR UPDATE SKIP
   LOCKED` multi-worker claiming, semantics, connection interruption recovery,
   live PostgreSQL + Redis/Celery scenarios and 500–10,000-event decompositions
   (`evidence/2026-12-15-postgresql-verification.md`,
   `evidence/2026-12-15-live-pg-redis-celery.md`). The Docker Compose topology
   (postgres, migrate, redis, api, ml-service, web, worker, beat, prometheus)
   was verified on 2026-12-16 in an isolated project on Docker Desktop: real
   beat + Celery outbox round trip (2 events drained in 1.867 s), health checks
   and restart/`down`/`up` volume persistence all passed
   (`evidence/2026-12-16-phase1b-compose-closure.md`). Phase 1b is `VERIFIED`
   on this single-host profile; this is not a production-readiness claim.
5. **No compliance claim.** The audit chain and RBAC are controls, not SOC 2 /
   PCI certification.

---

## 6. Review and merge

```powershell
cd "C:\Users\ADMIN\Documents\EDI PROJECT\aegis"

# Inspect the work without switching branches
git log --oneline main..fix/audit-findings-v1
git diff --stat main..fix/audit-findings-v1

# Review the behavioural diffs
git show b2e7008
git show ddccfe1
git show cc7ccee
git show a0c4f74
git show 716b0ef
git show 7801028

# Merge locally (no push) after review
git switch main
git merge --no-ff fix/audit-findings-v1
```

Note: at the time of the original audit `main` and `origin/main` were not at the
same commit in this workspace (`main` = `cc7ccee`, `origin/main` = `7b60691`).
As of 2026-12-16 both point to `fa92fa8`; re-check the intended base before
merging because the branch has since accumulated Phase 1/1b and later v3 work.
Nothing in this work was pushed.

---

## 7. Provenance

```
574205b test(web): assert the demo disclosure and the real sign-in heading
a1f6bd1 test: fix two stale/environment-coupled checks
af5eccd feat(events): transactional outbox with idempotent replay  (v3 phase 1)
6a166f8 chore(lint): annotate deferred imports and honest checkpoint wording
0aefaac test(eval): accept the offline narration flag in the fake orchestrator
b3f7c64 fix(eval): keep offline evaluation off the LLM network
d02730f test(web): render 422 array and object details without crashing
b8e823a test(auth): isolate the login limiter test from ambient .env
33b1fdb docs: correct the environment split and web .env.local setup
7801028 fix(dev): start the ML inference service in run_local.ps1
0e505a7 test(ml): cover offline fail-fast and the drift cache
716b0ef fix(ml): fail fast when the inference service is offline
a0c4f74 perf(drift): cache tenant drift and expose cache state
89118f5 fix(web): complete audit signing and drift response types
cc7ccee fix(audit): report unsigned checkpoints honestly
7b60691 Merge remote-tracking branch 'origin/main'
d3d53db chore: sync audit fixes, ingestion/UI improvements, and cleanup ...
```

`b2e7008` and `ddccfe1` are ancestors of `main`; the report lists them because
findings 1 and 2 are fixed by them. The branch contains the remaining commits.
No commit in this work adds a secret, `.env`, database, dataset or model artifact.
