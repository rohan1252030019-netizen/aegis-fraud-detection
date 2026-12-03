# AEGIS Owner Actions Required for Pilot & Banking Production (`v2.0.0`)

**Note:** Local engineering and security blockers from `v2.0.0-rc.1` (`PyJWT` migration, `Next.js 16.5.0` + `React 19.3.1` upgrade, `bandit`/`semgrep`/`gitleaks`/`trivy fs`/HTTP DAST, GNN post-hoc calibration, Playwright browser E2E, Compose endurance load test, and PostgreSQL 16 DR drill) have been resolved for `v2.0.0`. This register lists **only** remaining external actions requiring the repository owner's credentials, legal license acceptance, cloud infrastructure, or larger workstation/CI disk space.

---

## 1. Restricted External Dataset Acquisition (`BLOCKED` on Kaggle Auth / License Clicks)

ULB European Credit Card Fraud (`OpenML 1597`, `data/creditcard.csv`, SHA-256 `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a`) was legally acquired and evaluated (`xgboost_reg`: Test `ROC-AUC=0.9788`, `PR-AUC=0.7699`). The remaining four datasets remain **`BLOCKED`** until downloaded by the owner:

| Dataset | License | Download URL | Required Filename(s) in `aegis/data/` | Approx. Size |
|---|---|---|---|---|
| **IBM AML** (`HI/LI`) | CDLA-Sharing-1.0 (**SA**) | <https://www.kaggle.com/datasets/ealtman/ibm-transactions-for-anti-money-laundering-aml> | `HI-Small_Trans.csv`, `LI-Small_Trans.csv` (optional: `HI-Medium_Trans.csv`, `LI-Medium_Trans.csv`) | ~0.5–8 GB |
| **PaySim** | CC BY-SA 4.0 (**SA**) | <https://www.kaggle.com/datasets/ealaxi/paysim1> | `PS_20174392719_1491204439457_log.csv` | ~470 MB |
| **Elliptic Bitcoin** | CC BY-NC-ND 4.0 (**NC+ND**) | <https://www.kaggle.com/datasets/ellipticco/elliptic-data-set> | `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv` | ~680 MB |
| **IEEE-CIS Fraud** | Competition Rules | <https://www.kaggle.com/c/ieee-fraud-detection> | `train_transaction.csv` | ~680 MB |

```powershell
cd "C:\Users\ADMIN\Documents\EDI PROJECT\aegis"
Get-FileHash -Algorithm SHA256 .\data\HI-Small_Trans.csv
python scripts\evaluate_public.py --max-rows 200000 --max-accounts 500 --bootstrap 300 --paired-bootstrap 300
```

---

## 2. Production Immutable WORM Audit Storage (`object_lock_s3` — `BLOCKED`)

Writable filesystem anchoring (`AUDIT_ANCHOR_BACKEND=local_file`) detects database/manifest truncation against a pinned local anchor directory (`verify_audit_manifest.py --anchor-dir`), **but does not provide hardware-enforced WORM immutability against host root/filesystem tampering**. Before regulated financial deployment:

1. Provision an AWS S3 bucket (or S3-compatible store) with **Object Lock (`COMPLIANCE` mode)** and versioning enabled.
2. Add `boto3` to production requirements and configure:
   ```env
   AUDIT_ANCHOR_BACKEND=object_lock_s3
   AUDIT_ANCHOR_S3_BUCKET=<your-worm-audit-bucket>
   AUDIT_SIGNING_PRIVATE_KEY_PEM=<kms-or-vault-injected-pkcs8-pem>
   AUDIT_SIGNING_KEY_ID=<active-key-id>
   ```
3. Retain historical public keys in `AUDIT_PUBLIC_KEYS_PATH` and revoke compromised or retired keys via `AUDIT_REVOKED_KEYS` (`kid` or `kid@ISO8601`).

---

## 3. Staging / CI Security Hardening (`trivy image` Follow-Up & OWASP ZAP Active Crawl)

Both container images were rebuilt and scanned directly with `trivy image`:
- `aegis-web:latest`: `0` Alpine OS CVEs and `0` `/app/node_modules` CVEs (`30` HIGH/CRIT remain only inside the base image's global `/usr/local/lib/node_modules/npm/` CLI directory; swap final `CMD` to `node` standalone server in CI if zero global-npm image findings are desired).
- `aegis-api:latest`: `0` Critical CVEs; `62` HIGH Debian `13.8` packages have `fixable=0` upstream; `5` HIGH container Python advisories (`msgpack 1.1.2`, `setuptools 70.3.0`, `urllib3 2.7.0`).
Run full OWASP ZAP automated active crawling alongside an independent penetration test against staging before GA.

---

## 4. Institutional Pilot Calibration & Governance Sign-Off

Before **Gate C / Gate D (Pilot / Banking Production)**:
- Calibrate probability outputs and threshold cutoffs on real target institution historical fraud prevalence (synthetic `V3.1`/`V4` and anonymized ULB card data do not represent multi-party bank account base rates).
- Complete model risk governance review, legal/privacy DPIA, and third-party penetration testing.
