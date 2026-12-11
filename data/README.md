# Local public datasets (Phase 2.2)

AEGIS runs air-gapped. This directory is the **only** place the public-dataset
evaluator reads from. `scripts/evaluate_public.py` never downloads anything: if a
listed file is absent it reports the dataset as **not run** and names the missing
file. No result is inferred or fabricated.

Place files here with the exact names below. The evaluator records a SHA-256 for
each file it reads. Hashes are intentionally left as `not present` in this repo
until an operator places the file; do not copy a hash from a website, compute it
locally.

### Licence-caution legend

| Flag | Meaning for this repository |
| :--- | :--- |
| **SA** | ShareAlike / data-sharing terms. Adapted material or redistribution may carry obligations. |
| **NC** | NonCommercial. Commercial use, including product training, is restricted. |
| **ND** | NoDerivatives. Distribution of adapted material is restricted. |

Every row below **needs legal review before any commercial or bank-facing use**.
A permissive-sounding source page is not a legal opinion.

PowerShell:

```powershell
Get-FileHash -Algorithm SHA256 .\data\HI-Small_Trans.csv
```

Python:

```python
from hashlib import sha256
from pathlib import Path
print(sha256(Path("data/HI-Small_Trans.csv").read_bytes()).hexdigest())
```

---

## 1. IBM AML (HI/LI, small/medium)

**Expected file names** (place any subset; each is evaluated independently):

| Dataset id | Exact file name | Source | Licence stated on the source page | Caution | SHA-256 (record at run time) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ibm_aml_hi_small` | `HI-Small_Trans.csv` | <https://github.com/IBM/AML-Data> | Community Data License Agreement - Sharing - Version 1.0 (CDLA-Sharing-1.0), <https://cdla.dev/sharing-1-0/> | **SA** — data-sharing terms; legal review before commercial or bank-facing use | `not present` |
| `ibm_aml_hi_medium` | `HI-Medium_Trans.csv` | <https://github.com/IBM/AML-Data> | same as above | **SA** — same | `not present` |
| `ibm_aml_li_small` | `LI-Small_Trans.csv` | <https://github.com/IBM/AML-Data> | same as above | **SA** — same | `not present` |
| `ibm_aml_li_medium` | `LI-Medium_Trans.csv` | <https://github.com/IBM/AML-Data> | same as above | **SA** — same | `not present` |

**SHA-256:** `not present` for every file above until an operator places it.

**Documented format used by the loader:** columns `Timestamp`, `From Bank`,
`Account`, `To Bank`, `Account.1`, `Amount Received`, `Receiving Currency`,
`Amount Paid`, `Payment Currency`, `Payment Format`, `Is Laundering`. Column
lookup is case-insensitive. The loader uses `Amount Paid` when present and
combines bank + account into one account id.

**Leak warning:** transactions after the dataset cutoff are all laundering. The
evaluator splits by `Timestamp`; it does not use a random split. Account-level
truth is "participated in at least one laundering row in the same window".

**Licence decision:** CDLA-Sharing-1.0 is a data-sharing licence, not a
production licence. Any use beyond local research **needs compliance/legal
review**.

---

## 2. PaySim

**Expected file name:**

| Dataset id | Exact file name | Source | Licence stated on the source page | Caution | SHA-256 (record at run time) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `paysim` | `PS_20174392719_1491204439457_log.csv` | <https://www.kaggle.com/datasets/ealaxi/paysim1> | CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0/> | **SA** — share-alike; attribution required; legal review before commercial or bank-facing use | `not present` |

**SHA-256:** `not present` until the file is placed.

**Documented format used by the loader:** `step`, `type`, `amount`, `nameOrig`,
`nameDest`, `isFraud` (and the balance columns, which are **dropped**).
`step` is converted to an hourly timestamp. Fraud is attributed to `nameOrig`;
the receiving `nameDest` is not labelled a mule because it is often a merchant.

**Leak warning:** balance columns (`oldbalanceOrg`, `newbalanceOrig`,
`oldbalanceDest`, `newbalanceDest`) encode post-transaction values and must not
be used as features. The loader drops them.

**Licence decision:** CC BY-SA 4.0 requires attribution and share-alike for
adapted material. Any redistribution **needs compliance/legal review**.

---

## 3. Elliptic Data Set

**Expected file names:**

| Dataset id | Exact file name | Source | Licence stated on the source page | Caution | SHA-256 (record at run time) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `elliptic` | `elliptic_txs_features.csv` | <https://www.kaggle.com/datasets/ellipticco/elliptic-data-set> | Attribution-NonCommercial-NoDerivatives 4.0 International (CC BY-NC-ND 4.0), <https://creativecommons.org/licenses/by-nc-nd/4.0/> | **NC + ND** — no commercial use, no derivatives; legal review before any bank-facing use | `not present` |
| `elliptic` | `elliptic_txs_classes.csv` | same | same | **NC + ND** — same | `not present` |
| `elliptic` | `elliptic_txs_edgelist.csv` | same | same | **NC + ND** — same | `not present` |

**SHA-256:** `not present` for all three files until placed.

**Documented format used by the loader:** features has `txId` and `Time step`;
classes has `txId` and `class` (`1` illicit, `2` licit, `0` unknown); edges has
`txId1` and `txId2`. Each node becomes an account, each edge a transaction with
amount `1.0`. Unknown-class nodes stay in the graph but are not scored.

**Leak warning:** this is a node-classification graph, not a bank transaction
table. The adaptation to account-level AEGIS features is approximate and is
printed with the result. Time steps are used for a chronological split.

**Licence decision:** CC BY-NC-ND 4.0 forbids commercial use and distribution of
derivatives. This makes the dataset unsuitable for product training or a
commercial claim without explicit permission. **Needs compliance/legal review.**

---

## Status rules

* `present: false` in `docs/evaluation/public_datasets.json` means the file was
  absent at run time and the dataset is **not run**.
* `status: "run"` is set only after the loader, split, baselines, AEGIS scoring
  and evaluation all complete.
* Public splits are chronological transaction splits. Account ids persist across
  time, so they are **not** account-disjoint. The report says so.
* No public-dataset number in this repository may be quoted as a production or
  regulatory result. All interpretation **needs compliance/legal review**.

## Hash and repository rules

* Every SHA-256 in this table is `not present` until an operator places the file
  and computes the hash locally. Never copy a hash from a website, a forum or a
  package listing; a copied hash is not provenance.
* Record the computed hash in this table and in
  `docs/evaluation/public_datasets.json` in the same change.
* `.gitignore` excludes `data/*` except `data/README.md` and `data/sample/`.
  Dataset files must never be committed. If a file was already tracked before
  this rule, remove it from the index in a separate, reviewed change.
* Do not place a public dataset next to a synthetic cohort and report one merged
  number. Synthetic and public results are labelled separately.

---

## Synthetic cohort V5 (`data/synthetic/`)

Generated locally, never downloaded. **Synthetic: not evidence of real banking performance.**

```bash
python scripts/generate_synthetic_v5.py --evaluate
```

| File | Content |
| :--- | :--- |
| `aegis_synth_v5_transactions.csv` | Ingestion-schema transactions (`transaction_id, sender_account_id, receiver_account_id, amount, timestamp, device_id, currency`). Can be uploaded on the Data Ingestion page. |
| `aegis_synth_v5_labels.csv` | `account_id, is_mule, typology` ground truth. |
| `aegis_synth_v5_manifest.json` | Seed, counts per typology, SHA-256 of both files. |

V5 extends the V4 cohort with five laundering typologies (`layering_chain`, `scatter_gather`,
`recruited_mule`, `round_tripping`, `device_farm`) and three legitimate look-alikes
(`legit_new_customer`, `legit_treasury_sweep`, `legit_household_device`). The benchmark results
are written to `docs/evaluation/SYNTHETIC_V5.md`.
