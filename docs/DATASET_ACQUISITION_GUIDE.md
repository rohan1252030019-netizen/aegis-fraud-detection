# AEGIS — External Dataset Acquisition, Licensing & Provenance Guide

**Last Updated:** December 1, 2026  
**Compliance Policy:** AEGIS does not bypass authentication walls, click through license agreements, or bundle third-party copyrighted corpora inside the repository. Any dataset placed locally in `aegis/data/` is verified via local SHA-256 checksums at evaluation runtime.

---

## 1. Dataset Taxonomy (Strict Task Separation)

AEGIS classifies every corpus explicitly so incompatible tasks, simulation artifacts, and genuine financial data are never silently conflated:

| Taxonomy Class | Description | Included Datasets | Prediction Unit | Can Claim Real Banking Accuracy? |
|---|---|---|---|---|
| `GENUINE_TRANSACTIONS` | Recorded payment card / e-commerce transactions from real payment processors. | **IEEE-CIS Fraud**, **ULB Credit Card** | Individual Transaction (`transaction`) | **NO** for AML graph/account claims; valid ONLY for card transaction fraud when downloaded. |
| `SIMULATED_FINANCIAL` | Agent-based financial & AML transaction simulators with synthetic entity graphs. | **IBM AML**, **PaySim** | Account (`account`) | **NO** — simulated rule-generated populations; valid only for cross-simulator algorithm testing. |
| `BLOCKCHAIN_GRAPH` | Bitcoin UTXO/transaction DAG with heuristic-labelled illicit entities. | **Elliptic Bitcoin** | Transaction Node (`transaction_node`) | **NO** — crypto node classification, non-commercial license only. |
| `SYNTHETIC_INTERNAL` | In-repo deterministic parameterized benchmark generators (`generator_v3`, `generator_v3_1`, `generator_v4`). | **AEGIS V3 / V3.1 / V4** | Account (`account`) | **NO** — controlled ablation & engineering testing only. |

---

## 2. Dataset Sources, Access Requirements & Manual Acquisition

Place retrieved CSV files directly inside:
```text
C:\Users\ADMIN\Documents\EDI PROJECT\aegis\data\
```

### A. IBM AML Transaction Datasets (`SIMULATED_FINANCIAL`)
- **Dataset IDs:** `ibm_aml_hi_small`, `ibm_aml_hi_medium`, `ibm_aml_li_small`, `ibm_aml_li_medium`
- **Primary Repository:** <https://github.com/IBM/AML-Data>
- **Kaggle Download Page:** <https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml>
- **License:** Community Data License Agreement - Sharing - Version 1.0 (**CDLA-Sharing-1.0**) — <https://cdla.dev/sharing-1-0/>
- **Auth / Legal Gate:** Kaggle account login & CDLA-Sharing-1.0 acceptance; GitHub README instructs users to retrieve large CSVs via Kaggle.
- **Required Filenames in `aegis/data/`:**
  - `HI-Small_Trans.csv` (~475 MB; recommended for 16 GB RAM laptop)
  - `HI-Medium_Trans.csv` (~2.8 GB; **use `--max-rows 200000` chunked mode**)
  - `LI-Small_Trans.csv`
  - `LI-Medium_Trans.csv`
- **Task Notes:** Uses chronological `Timestamp` split (post-cutoff transactions are overwhelmingly laundering if shuffled randomly).

### B. PaySim Mobile Money Simulator (`SIMULATED_FINANCIAL`)
- **Dataset ID:** `paysim`
- **Source URL:** <https://www.kaggle.com/datasets/ealaxi/paysim1>
- **License:** **CC BY-SA 4.0** (<https://creativecommons.org/licenses/by-sa/4.0/>)
- **Auth / Legal Gate:** Kaggle login & CC BY-SA 4.0 share-alike compliance.
- **Required Filename in `aegis/data/`:** `PS_20174392719_1491204439457_log.csv` (~493 MB)
- **Leakage Guardrail:** `load_paysim()` strictly **drops** `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest` because PaySim cancels/zeros fraudulent transfers in post-tx balance columns, creating label leakage.

### C. Elliptic Bitcoin Transaction Dataset (`BLOCKCHAIN_GRAPH`)
- **Dataset ID:** `elliptic`
- **Source URL:** <https://www.kaggle.com/datasets/ellipticco/elliptic-data-set>
- **License:** **CC BY-NC-ND 4.0** (Attribution-NonCommercial-NoDerivatives — <https://creativecommons.org/licenses/by-nc-nd/4.0/>)
- **Auth / Legal Gate:** Kaggle login; **NonCommercial + NoDerivatives restriction prevents production commercial model training.**
- **Required Filenames in `aegis/data/`:**
  - `elliptic_txs_features.csv` (~645 MB)
  - `elliptic_txs_classes.csv`
  - `elliptic_txs_edgelist.csv`

### D. IEEE-CIS Fraud Detection (`GENUINE_TRANSACTIONS`)
- **Dataset ID:** `ieee_cis`
- **Source URL:** <https://www.kaggle.com/c/ieee-fraud-detection/data>
- **License:** **IEEE-CIS Competition Rules / Vesta Corporation** (<https://www.kaggle.com/c/ieee-fraud-detection/rules>)
- **Auth / Legal Gate:** Requires logging into Kaggle and explicitly clicking "I Understand and Accept" on the Competition Rules.
- **Required Filenames in `aegis/data/`:** `train_transaction.csv` (~683 MB; optionally `train_identity.csv`)
- **Adapter Behavior:** Evaluates per transaction (`TX_<TransactionID>`) rather than merging unrelated users sharing a `card1` BIN prefix.

### E. ULB Credit Card Fraud Detection (`GENUINE_TRANSACTIONS`)
- **Dataset ID:** `creditcard_fraud`
- **Source URL:** <https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud>
- **License:** **Open Database License (ODbL) v1.0** (<https://opendatacommons.org/licenses/odbl/1-0/>)
- **Auth / Legal Gate:** Kaggle account authentication required for direct ZIP download.
- **Required Filename in `aegis/data/`:** `creditcard.csv` (~150 MB)
- **Adapter Behavior:** Preserves anonymized PCA features `V1..V28` and evaluates strictly at transaction level (`ULB_<row_idx>`), never synthesizing artificial modulo account buckets.

---

## 3. Manual Download & Chunked Execution Workflow

1. Log in to Kaggle or the official host via browser or local user-authenticated Kaggle CLI (`~/.kaggle/kaggle.json`, never committed to git).
2. Download the desired archive and extract the CSV files listed above into:
   ```text
   C:\Users\ADMIN\Documents\EDI PROJECT\aegis\data\
   ```
3. Verify file integrity locally (PowerShell):
   ```powershell
   Get-FileHash -Algorithm SHA256 .\aegis\data\*.csv
   ```
4. Execute memory-bounded evaluation (streaming via `chunksize=50_000` to fit safely within 16 GB RAM):
   ```powershell
   cd aegis
   python scripts/evaluate_public.py --max-rows 200000 --max-accounts 2000
   ```
   `scripts/evaluate_public.py` records local SHA-256 digests in `docs/evaluation/public_datasets.json` and cleanly reports any missing dataset as `not run` without substituting synthetic rows.
