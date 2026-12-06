# AEGIS Detection Engineering Roadmap (`v2.1` – `v2.3`)

## Overview & Release Milestones

| Milestone | Target Scope | Dependencies | Execution Status |
|---|---|---|---|
| **`v2.1.0` — P0 Core & Enrichment Hardening** | `F5` Windowed Passthrough, Missing-Col & Cold-Start `<3` Safety, `F1` Balance Drain (`PRE_TX`/`POST_TX`), `F2` Normalized Geo Velocity, `F16` Shared IP Farm (NAT/CGNAT Safe), `F3` `O(N log N)` Micro-Probe -> Sweep, `F4` SIM-Swap Night Cashout, Telemetry DB Persistence, CSV Injection Guard | Baseline `v2.0.0` | **Code & Tests Implemented** (`feature/aegis-v2.1-coverage`); Live Postgres + Multi-Seed Retrain queued |
| **`v2.2.0` — P1 Multi-Hop & Evasion Typologies** | `F13` Peel Chain Depth 3+ (6h), `F6` Co-Beneficiary Syndicate, `F7` Sub-2000 Micro-Smurfing, `F8` FX Arbitrage Layering (Config FX Table), `F9` Shell Merchant Collusion, `F10` Vishing Ascending Transfers, `F11` Card BIN Brute Force, Payroll Whitelist & Festival Downgrade, `30d/90d` Slow-Drip | `v2.1.0` | **Code & Tests Implemented** (`ml/features/p1_p2_signals.py`); Champion Promotion queued |
| **`v2.3.0` — P2 Cohort Intelligence, Adversarial Resilience & Drift** | `F12` Synchronized `/24` Batch Drop, `F14` Wash-Trading Turnover Ratio, `F15` Refund/Chargeback Asymmetry, Whale OOD Scale-Invariant Triage, Exponential Decay Velocity (Jitter Defense), Threat-Memory Feedback Weight Cap & Blind Sampling, `ml/drift.py` V2.1 PSI/KS Monitoring, PII Masking & CI Coverage | `v2.2.0` | **Code & Tests Implemented**; Live Deployment & External Real-Bank Validation queued |

## Dependency Graph

```text
[v2.0.0 Champion + GraphV2 + FusionV2]
   │
   ├─► F5 (Windowed Passthrough) + Cold-Start (<3) + DB Metadata Persistence
   │      ├─► F1 (Balance Drain) + F2 (Haversine Geo) + F4 (SIM-Swap Night)
   │      ├─► F16 (Shared IP NAT/CGNAT Safe)
   │      └─► F3 (Vectorized searchsorted Micro-Probe -> Sweep)
   │             │
   │             ▼
   │      [v2.1 P0 Release] ──► F13 (Peel Chain) + F6 (Co-Beneficiary) + F7 (Micro-Smurfing)
   │                           ──► F8 (FX Layering) + F9/F10/F11 + Payroll/Festival Downgrade
   │                                  │
   │                                  ▼
   │                           [v2.2 P1 Release] ──► F12/F14/F15 + Adversarial Decay + Drift + CI
```
