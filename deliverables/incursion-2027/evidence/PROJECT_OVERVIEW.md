# AEGIS (`v2.0.0`) — Project Overview

**Event Track:** INCURSION 2027 — FIREWALL ZERO (Cybersecurity & FinTech)  
**Repository Version:** `2.0.0` (Git `HEAD`: `2baa00f`, plus verified `v2.0.0` working-tree hardening)  

---

## 1. Problem Statement

Modern financial fraud and money-mule networks defeat conventional threshold rules (`amount > $10,000`) through coordinated structuring, dormant account activation, rapid pass-through conduits, circular layering rings, and distributed counterparty graphs across accounts and shared device/IP signals. Traditional black-box ML scorers often suffer from three deployment blockers in regulated FinTech environments:

1. **Unverified Alert Rationales:** Analysts receive opaque numeric risk scores without deterministic ledger grounding or explainable drivers.
2. **Brittle Fusion Under Partial Evidence:** Static weighted averages fail or silently emit false assurances when upstream services (graph topology, temporal sequence models, behavioral baselines, or threat memory) are missing or uninformative.
3. **Weak Forensic Auditability:** Plain database logs lack tenant-isolated cryptographic tamper-evidence and key-revocation boundaries.

---

## 2. AEGIS Solution

**AEGIS** is a full-stack, defense-in-depth multi-layer anti-mule intelligence and compliance investigation platform built with:

- **12-Stage Multi-Layer Detection & Investigation Pipeline:** Combines ingestion validation, temporal velocity/structuring/pass-through rules, supervised Random Forest V2 Champion inference (`52` causal V2 features + validation-calibrated probabilities), TreeSHAP feature attribution (`additivity_error = 0.0`), unsupervised Isolation Forest behavioral scoring, directed graph topology heuristics + neural GNN research models (`GCN`, `GraphSAGE`, `GAT`), rule-based ledger evidence verification, tenant-isolated Threat Memory similarity matching, missing-evidence-aware `EvidenceFusionV2` (`ABSTAIN_HUMAN_REVIEW` under OOD or missing primary signal), advisory local LLM narrative checks (SSRF-hardened), and dossier export.
- **Distributed Enterprise Execution:** FastAPI async API backed by PostgreSQL 16 (with Alembic schema migrations), Redis 7, Celery workers with lease tokens, heartbeats, crash recovery (`SIGKILL` resilient), and a transactional `job_outbox`.
- **Tamper-Evident Security Architecture:** PyJWT (`HS256` with `iss`/`aud`/`alg` enforcement + `RevokedToken` DB rotation), strict 4-role RBAC (`VIEWER`, `ANALYST`, `INVESTIGATOR`, `ADMIN` / `SUPER_ADMIN`), tenant-scoped SQL queries across all operational endpoints, and Ed25519-signed SHA-256 hash-chained audit trails with offline verification (`scripts/verify_audit_manifest.py`) and local file external checkpoint anchoring.
- **Full-Stack Operator Console (`Next.js 16.5` + `React 19`):** Operational dashboards covering ingestion, transactions, accounts, alerts, cases, interactive D3/SVG graph exploration, model lifecycle approvals (`Approve`/`Activate`/`Rollback`), cryptographic audit verification, and system health telemetry.
