# AEGIS Owner Actions Required for Blocked / External Validations (`v2.0.0-rc.1`)

This register lists **only** actions that require the repository owner's external credentials, license agreements, cloud provisioning, or breaking major dependency decisions. All software stabilization, container parity, Bandit/pip-audit scans, and SBOM tasks executable locally are completed.

---

## 1. Restricted External Dataset Acquisition (`BLOCKED` on Kaggle Auth / License Clicks)

ULB European Credit Card Fraud (`OpenML 1597`, `data/creditcard.csv`, SHA-256 `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a`) was legally acquired without click-through barriers and evaluated. The remaining four datasets remain `BLOCKED` until downloaded by the owner:

| Dataset | License | Download URL | Required Filename(s) in `aegis/data/` | Approx. Size |
|---|---|---|---|---|
| **IBM AML** (`HI/LI`) | CDLA-Sharing-1.0 (**SA**) | <https://www.kaggle.com/datasets/ealtman/ibm-transactions-for-anti-money-laundering-aml> | `HI-Small_Trans.csv`, `LI-Small_Trans.csv` (optional: `HI-Medium_Trans.csv`, `LI-Medium_Trans.csv`) | ~0.5–8 GB |
| **PaySim** | CC BY-SA 4.0 (**SA**) | <https://www.kaggle.com/datasets/ealaxi/paysim1> | `PS_20174392719_1491204439457_log.csv` | ~470 MB |
| **Elliptic Bitcoin** | CC BY-NC-ND 4.0 (**NC+ND**) | <https://www.kaggle.com/datasets/ellipticco/elliptic-data-set> | `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv` | ~680 MB |
| **IEEE-CIS Fraud** | Competition Rules | <https://www.kaggle.com/c/ieee-fraud-detection> | `train_transaction.csv` | ~680 MB |

**Verification & Evaluation Command (after placing files in `aegis/data/`):**

```powershell
cd "C:\Users\ADMIN\Documents\EDI PROJECT\aegis"
Get-FileHash -Algorithm SHA256 .\data\HI-Small_Trans.csv
python scripts\evaluate_public.py --max-rows 200000 --max-accounts 500 --bootstrap 300 --paired-bootstrap 300
```

---

## 2. Production Immutable WORM Audit Storage (`object_lock_s3` — `BLOCKED`)

Writable filesystem anchoring (`AUDIT_ANCHOR_BACKEND=local_file`) detects database/manifest truncation against a pinned local anchor directory (`verify_audit_manifest.py --anchor-dir`), **but does not provide hardware-enforced WORM immutability against host root/filesystem tampering**. Before regulated financial deployment:

1. Provision an AWS S3 bucket (or S3-compatible store) with **Object Lock (`COMPLIANCE` mode)** and versioning enabled.
2. Add `boto3` to your production deployment image and configure:
   ```env
   AUDIT_ANCHOR_BACKEND=object_lock_s3
   AUDIT_ANCHOR_S3_BUCKET=<your-worm-audit-bucket>
   AUDIT_SIGNING_PRIVATE_KEY_PEM=<kms-or-vault-injected-pkcs8-pem>
   AUDIT_SIGNING_KEY_ID=<active-key-id>
   ```
3. Retain historical public keys in `AUDIT_PUBLIC_KEYS_PATH` and list compromised keys in `AUDIT_REVOKED_KEYS`.

---

## 3. Optional Host / CI Security Scanners (`trivy`, `gitleaks`, `semgrep`)

`bandit`, `pip-audit`, `ruff`, `npm audit`, `cyclonedx-py`, and `npm sbom` were executed directly. `trivy`, `gitleaks`, and `semgrep` are not installed on this Windows workstation; run in CI/CD or security workstation before GA rollout:

```bash
trivy image aegis-api:latest
trivy image aegis-web:latest
trivy fs .
gitleaks detect --source .
semgrep --config auto apps/ ml/
```

---

## 4. Next.js 16 & Zod v4 Major Upgrade Plan (`apps/web`)

`npm audit --omit=dev` flags 3 upstream advisories (`next@14.2.35`, `postcss`, `zod@3.25.76`) whose only upstream fixes are major breaking upgrades (`next@16.5.0`, `zod@4.6.7`). Schedule a dedicated `v2.1` sprint to upgrade Next.js/React/Zod, validate `@tanstack/react-query` / `recharts` / UI tests, and re-run `npm run build` + E2E Playwright checks.
