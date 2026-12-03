# AEGIS Dataset Cards

## 1. Synthetic Sample (`data/sample/transactions.csv`)

| Field | Value |
|---|---|
| Source | `data/sample/generator.py` |
| Rows | 500 |
| Accounts | ~50 (`ACC_1000` series) |
| Labels | None |
| Purpose | Local smoke tests and demos |
| Reality | **Synthetic**; not bank data |
| Used for | Live pipeline verification in this audit |

## 2. SQLite `apps/api/aegis.db`

| Field | Value |
|---|---|
| Contents | Ingested synthetic sample data |
| Rows at audit | 3,503 transactions, 471 accounts, 18 alerts, 1 case, 9 ingestion jobs |
| Users | 0 (must provision with `scripts/create_user.py`) |
| Reality | Real database file, synthetic contents |

## 3. Synthetic Evaluation Cohorts (V3 / V3.1)

| Field | Value |
|---|---|
| Files | `ml/evaluation/generator_v3.py`, `generator_v3_1.py` |
| Labels | Generated to align with detector thresholds |
| Reality | **Synthetic and circular** |
| Use | Ablation and plumbing checks only; never independent validation |

## 4. IBM AML

| Field | Value |
|---|---|
| Expected files | `HI-Small_Trans.csv`, `HI-Medium_Trans.csv`, `LI-Small_Trans.csv`, `LI-Medium_Trans.csv` |
| Source | <https://github.com/IBM/AML-Data> |
| Licence | CDLA-Sharing-1.0 |
| Loader | `scripts/evaluate_public.py::load_ibm_aml` |
| Status | **NOT RUN** — files absent |
| Caveat | Post-cutoff transactions are all laundering; split must be time-based |

## 5. PaySim

| Field | Value |
|---|---|
| Expected file | `PS_20174392719_1491204439457_log.csv` |
| Source | <https://www.kaggle.com/datasets/ealaxi/paysim1> |
| Licence | CC BY-SA 4.0 |
| Loader | `scripts/evaluate_public.py::load_paysim` |
| Status | **NOT RUN** — file absent |
| Caveat | Balance columns are dropped; they leak the label |

## 6. Elliptic Bitcoin Dataset

| Field | Value |
|---|---|
| Expected files | `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv` |
| Source | <https://www.kaggle.com/datasets/ellipticco/elliptic-data-set> |
| Licence | CC BY-NC-ND 4.0 (non-commercial, no derivatives) |
| Loader | `scripts/evaluate_public.py::load_elliptic` |
| Status | **NOT RUN** — files absent |
| Caveat | Node-level classes; unknown nodes are context only; legal review required |

## 7. IEEE-CIS Fraud Detection

| Field | Value |
|---|---|
| Expected files | `train_transaction.csv`, `train_identity.csv` |
| Source | <https://www.kaggle.com/c/ieee-fraud-detection> |
| Licence | IEEE-CIS Competition Rules / Vesta Corporation |
| Loader | `scripts/evaluate_public.py::load_ieee_cis` |
| Status | **NOT RUN** — files absent |
| Caveat | E-commerce card transactions; `TransactionDT` drives time split; `card1` serves as account proxy |

## 8. ULB Credit Card Fraud Detection

| Field | Value |
|---|---|
| Expected files | `creditcard.csv` |
| Source | <https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud> |
| Licence | Open Database License (ODbL) v1.0 |
| Loader | `scripts/evaluate_public.py::load_creditcard` |
| Status | **NOT RUN** — files absent |
| Caveat | Highly imbalanced European credit card transactions; PCA transformed features V1-V28; `Time` drives split |

## 9. Frontend Demo Fixtures

| Field | Value |
|---|---|
| File | `apps/web/src/lib/mockData.ts` |
| Reality | **Synthetic** |
| Activation | Only when `NEXT_PUBLIC_DEMO_MODE=true` |
| Default | Off |

---

**Rule:** no dataset is ever replaced by synthetic data to make a benchmark run.
A missing file produces an explicit `not run` entry in
`docs/evaluation/PUBLIC_DATASETS.md`.
