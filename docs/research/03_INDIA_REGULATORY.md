# 03 — India Regulatory and Standards Context

**Status:** Phase 1 research note. **Not legal advice.**
**Date:** 2026-11-05
**Scope:** the Indian rules that a mule-detection product must *enable a bank to comply with*, and what they imply for AEGIS's design.

> ⚠️ **Every statement in this document that describes a legal or regulatory obligation is marked
> `needs compliance/legal review`.** I am summarising public documents, not interpreting them. A
> qualified Indian banking/AML counsel must confirm applicability, current version, and internal
> policy mapping before any of this appears in a contract, a pitch, or a compliance file.

> **Bottom line.** Indian regulation does not mandate a specific model, but it does mandate
> **early warning systems, real-time or minimum-lag monitoring, explicit attention to money-mule
> accounts, a data-analytics unit, suspicious-transaction reporting within seven working days,
> five-year record retention, 180-day ICT logs inside India, and reasonable security safeguards for
> personal data**. AEGIS's architecture (evidence, verification, audit trail, offline deployment) maps
> well onto these. Its current gaps are: no per-account temporal cutoff, no retention/erasure design,
> no formal model-risk documentation, and no proof that an alert can be reconstructed months later.

---

## 1. Who is actually regulated

**Fact.** The obligations below sit on **regulated entities** (banks, financial institutions,
intermediaries), not on a software vendor. RBI's Fraud Risk Management Directions apply to
"Commercial Banks" as defined in the instrument; the KYC Directions apply to "Regulated Entities
(REs)" listed therein.

**Inference.** AEGIS is a **tool the bank uses to discharge its own obligations**. Contracts should
say so explicitly. The product must produce artefacts the bank can hand to an auditor or to RBI: an
alert, its evidence, the model version, the threshold, the analyst action, and the timestamp.

**Fact.** RBI's KYC Directions define a "Regulated Entity" to include scheduled commercial banks and
other listed entities (RBI (Commercial Banks – KYC) Directions, 2025, Chapter I).

---

## 2. RBI Fraud Risk Management Directions, 2026

**Instrument:** Reserve Bank of India (Commercial Banks – Fraud Risk Management) Directions, 2026.
**Reference:** RBI/DoS/2026-27/412, DoS.CO.FMG.6/23.04.001/2026-27, **31 July 2026**.
**Link:** <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13641>
`needs compliance/legal review`

### 2.1 What the Directions require (verbatim where quoted)

**Fact — Data Analytics and Market Intelligence Unit (para 20).** "The bank shall set up a dedicated
Data Analytics and MI Unit keeping in view its size, complexity, business mix and risk profile. Such
Unit shall facilitate collection and processing of relevant information to enable an early detection
and prevention of potentially fraudulent activities."

**Fact — EWS alerts must trigger examination (para 21).** "Generation of EWS alert(s) / trigger(s)
shall necessitate examination whether the account needs to be red flagged and consequently,
investigation from potential fraud angle."

**Fact — Red Flagged Account reporting (para 22).** Accounts with aggregate exposure of ₹3 crore and
above, once red flagged, must be reported in the 'Red Flagged Account Return' on RBI's CRILC platform
within seven days.

**Fact — EWS for non-credit transactions (para 23).** "The bank shall develop / strengthen its EWS
system by identifying suitable indicators and parameterising them in its EWS system for monitoring
other banking / non-credit related transactions." The effectiveness of the EWS system must be
"tested periodically".

**Fact — Real-time or minimum-lag monitoring, and mule accounts (para 24).** The design must ensure
"transaction monitoring for prevention / detection of potential fraud is on real-time basis or with a
minimum time lag"; and the bank "shall remain vigilant in monitoring transactions / unusual
activities, specifically in the **non-KYC compliant and money mule accounts**".

**Fact — Analytics unit must monitor digital channels (para 25).** The Data Analytics and MI Unit
"shall extensively monitor and analyse other banking / non-credit related transactions, more
specifically the transactions through digital platforms and applications, in order to identify
unusual patterns and activities".

### 2.2 What this means for AEGIS

| Requirement | AEGIS implication | Current state |
|---|---|---|
| EWS with parameterised indicators | Configurable rules, versioned | Rules exist; versioning/parameter registry not evidenced |
| Real-time or minimum lag | Per-transaction or near-real-time scoring | Current design is batch/account-level, 370 ms/account mean; streaming not implemented |
| Periodic effectiveness testing | Backtesting harness with dated reports | `scripts/evaluate_pipeline.py` exists but cohort is circular |
| Money-mule-specific monitoring | Dedicated mule typologies | Present, but graph layer inverted on B7 |
| Analyst examination of every alert | Case management + disposition capture | Dossier generation exists; disposition workflow not verified |
| Audit-ready evidence | Immutable evidence + verification record | `ml/verification/engine.py` produces checks; retention not designed |

**Inference (high confidence).** The phrase "real-time basis or with a minimum time lag" is the
single most product-shaping sentence in the 2026 Directions. A 370 ms per-account batch pipeline can
satisfy "minimum time lag" for end-of-day monitoring, but a bank that reads it as streaming will ask
for sub-second per-event scoring. **AEGIS should clarify which mode it is selling** before the next
bank conversation.

---

## 3. RBI KYC Directions, 2025 (updated 1 October 2026)

**Instrument:** Reserve Bank of India (Commercial Banks – Know Your Customer) Directions, 2025.
**Reference:** Master Direction, updated as on **1 October 2026**.
**Link:** <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13141>
`needs compliance/legal review`

### 3.1 Money mules are named explicitly

**Fact — para 68, "Operation of Bank Accounts and Money Mules".** "The bank shall strictly adhere to
the instructions on opening of accounts and monitoring of transactions, to minimise the operations of
'Money Mules' that are used to launder the proceeds of fraud schemes (e.g., phishing and identity
theft) by criminals who gain illegal access to deposit accounts by recruiting third parties that act
as 'money mules'. The bank shall undertake diligence measures and meticulous monitoring to identify
accounts which are operated as Money Mules and take appropriate action, including reporting of
suspicious transactions to FIU-IND."

**Fact — same paragraph, deemed non-compliance.** "if it is established that an account opened and
operated is that of a Money Mule, but STR was not filed by the concerned bank, it shall then be deemed
that the bank has not complied with these directions."

**Inference.** This is the strongest regulatory hook for AEGIS: a missed mule account with no STR is
not merely a model error, it is deemed non-compliance. That raises the cost of false negatives and
makes recall the metric a bank's compliance team will care about, not precision alone.

### 3.2 Other KYC obligations that constrain the product

**Fact — risk categorisation.** Banks must categorise customers into low, medium and high risk based
on parameters including identity, social/financial status, nature of business, geography, products
and delivery channels.

**Fact — on-going due diligence (para 39).** "The bank shall undertake ongoing due diligence of
customers to ensure that their transactions are consistent with their knowledge about the customers,
customers' business and risk profile, the source of funds / wealth."

**Fact — record management (para 50).** Banks must maintain transaction records "for at least five
years from the date of transaction" and preserve identification records "for at least five years
after the business relationship has ended".

**Inference.** AEGIS's output is *part of* the bank's CDD/EDD record. It must therefore be retained
for the same period and be reconstructable. A model that cannot reproduce a six-month-old alert is a
compliance liability, not just an engineering inconvenience.

---

## 4. PMLA and the PML (Maintenance of Records) Rules, 2005

**Instruments:** Prevention of Money-Laundering Act, 2002; Prevention of Money-Laundering
(Maintenance of Records) Rules, 2005 (as amended, including the Third Amendment, 2023).
**Link:** <https://fiuindia.gov.in/files/AML_Legislation/notification.html>
`needs compliance/legal review`

### 4.1 Record-keeping thresholds (Rule 3)

**Fact.** Reporting entities must maintain records of:

- all cash transactions of value **more than ₹10 lakh** or foreign-currency equivalent;
- series of integrally connected cash transactions individually below ₹10 lakh where the monthly
  aggregate exceeds ₹10 lakh;
- all cross-border wire transfers of value **more than ₹5 lakh** where either origin or destination
  is in India;
- purchase/sale of immovable property valued at **₹50 lakh or more** registered by the reporting
  entity.

**Inference.** These thresholds are the natural anchor for a "structuring" feature: transfers
deliberately kept just below ₹10 lakh (cash) or ₹5 lakh (cross-border). AEGIS's temporal engine does
not currently model proximity to these thresholds. See Topic 1 §6.

### 4.2 Reconstructability (Rule 4)

**Fact.** Records "shall contain all necessary information specified by the Regulator to permit
reconstruction of individual transaction", including: nature of the transaction; amount and currency;
date; and parties to the transaction.

**Inference.** AEGIS's evidence items already carry `source_record`, `entity_id`, `feature`,
`observed_value`, `expected_value`, `severity` and `score_contribution`. That is close to what
reconstruction needs, but the **model version, threshold, and code version are not in the evidence
item**. They must be, for an alert to be defensible.

### 4.3 Reporting cadence (Rule 8)

**Fact.** The Principal Officer must furnish Rule 3(A)/(B)/(BA)/(C)/(E) information **every month by
the 15th day of the succeeding month**; suspicious-transaction information **promptly**; and
immovable-property information **quarterly by the 15th day of the month succeeding the quarter**.

**Fact.** Rule 8(4): "delay of each day in not reporting a transaction or delay of each day in
rectifying a mis-reported transaction beyond the time limit ... shall constitute a separate
violation."

**Inference.** An alert that sits in a queue for three weeks is a regulatory exposure, not a UX
problem. Alert ageing should be a first-class metric.

---

## 5. FIU-IND operational requirements

**Link:** FIU-IND FAQ, <https://fiuindia.gov.in/files/FAQs/faqs.html>
`needs compliance/legal review`

**Fact.** STRs must be furnished to the Director "promptly ... not later than **seven working days**
on being satisfied that the transaction is suspicious" (FIU-IND FAQ, describing Rule 8).

**Fact.** Records of prescribed transactions and information must be maintained "for a minimum period
of **five years**" (FIU-IND FAQ).

**Fact.** Reporting entities must furnish information online "in a standard format prescribed for the
purpose" and register on the FIU-IND portal `https://finnet.gov.in` (FIU-IND FAQ). FIU-IND's site
lists "FINnet 2.0 Resources for RE" and a "FINnet 2.0 LMS".

**Note.** `https://finnet.gov.in` refused connection from this research environment on 2026-11-05
(`ECONNREFUSED`). The URL and the registration requirement are quoted from the FIU-IND FAQ; the portal
itself was **not** independently verified here. Confirm access before relying on it.

**Inference.** AEGIS should export an STR-ready package (account, transactions, evidence, narrative,
analyst decision) in a structured format. Whether it must match FINnet's schema exactly is
`needs compliance/legal review`; the safe design is a documented export mapping.

---

## 6. CERT-In Directions, 28 April 2022

**Instrument:** Directions under sub-section (6) of section 70B of the IT Act, 2000, No.
20(3)/2022-CERT-In, **28 April 2022**.
**Link:** <https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf>
`needs compliance/legal review`

**Fact — incident reporting.** Cyber incidents must be reported to CERT-In "within **6 hours** of
noticing such incidents or being brought to notice".

**Fact — log retention.** All service providers, intermediaries, data centres, body corporates and
Government organisations "shall mandatorily enable logs of all their ICT systems and maintain them
securely for a rolling period of **180 days** and the same shall be maintained **within the Indian
jurisdiction**."

**Fact — time synchronisation.** Entities must connect to NIC or NPL NTP servers, or to NTP servers
traceable to them, for clock synchronisation; multi-geography entities may use another accurate
source provided it does not deviate from NPL/NIC.

**Inference.** For AEGIS:

- 180-day logs is a **floor**, not a ceiling. KYC/PMLA require five years for transaction records, so
  AEGIS needs two retention classes: hot operational logs (≥180 days, in India) and archived
  case/evidence records (≥5 years).
- Clock sync matters for evidence ordering. If the pipeline timestamps with an unsynchronised clock,
  the "transaction predates the alert" claim can be challenged.
- An air-gapped deployment still needs an incident-reporting path to CERT-In within 6 hours. That is
  a process obligation on the bank, but the product should make incident evidence exportable fast.

---

## 7. Digital Personal Data Protection Act, 2023

**Instrument:** Digital Personal Data Protection Act, 2023 (Act No. 22 of 2023).
**Text verified from:** <https://prsindia.org/files/bills_acts/acts_parliament/2023/Digital_Personal_Data_Protection_Act,_2023.pdf>
(official MeitY page: <https://www.meity.gov.in/div/digital-personal-data-protection-act-2023>)
`needs compliance/legal review`

### 7.1 Provisions that touch a detection product

**Fact — accuracy (s.8(3)).** Where personal data is likely to be used to make a decision affecting
the Data Principal, or disclosed to another Data Fiduciary, the Data Fiduciary must ensure its
"completeness, accuracy and consistency".

**Fact — security safeguards (s.8(5)).** The Data Fiduciary must protect personal data "by taking
reasonable security safeguards to prevent personal data breach".

**Fact — breach intimation (s.8(6)).** On a personal data breach, the Data Fiduciary must intimate
the Board and each affected Data Principal in the prescribed form and manner.

**Fact — erasure (s.8(7)).** The Data Fiduciary must erase personal data "unless retention is
necessary for compliance with any law for the time being in force".

**Fact — Significant Data Fiduciary (s.10).** Additional obligations apply to a Significant Data
Fiduciary, including appointment of a Data Protection Officer and independent data auditor, and
periodic impact assessments, as may be prescribed.

**Fact — enforcement.** The Data Protection Board of India is established under s.18; penalties are
set out in the Act (including, for certain breaches, amounts up to ₹250 crore — verify the schedule
before quoting).

### 7.2 Tension with AML retention

**Inference.** s.8(7) erasure and the five-year PMLA retention coexist because retention "necessary
for compliance with any law" is carved out. But the product must implement **purpose-limited,
retention-bounded** storage, not indefinite accumulation. AEGIS currently has no retention policy in
code that I could find.

**Unknown.** The status of the DPDP Rules (the subordinate legislation that operationalises consent
managers, breach format, SDF obligations) as of 2026-11-05 is **not verified** in this research. Do
not state that the regime is fully operational without checking the latest MeitY notification.

### 7.3 What AEGIS should implement

| Obligation | Product feature |
|---|---|
| Purpose limitation | Store only fields needed for mule detection; document each field's purpose |
| Minimisation | Hash or drop customer PII not used by a feature |
| Accuracy | Analyst correction workflow; data-quality checks on ingest |
| Security | Encryption at rest/in transit; role-based access; audit log |
| Breach detection | Alert on anomalous access; exportable incident timeline |
| Erasure | Retention scheduler with legal-hold override |
| SDF readiness | Model documentation, DPIA template, audit export |

---

## 8. RBI's own AI posture: MuleHunter.AI and FREE-AI

**Fact — MuleHunter.AI.** RBI's Statement on Developmental and Regulatory Policies, Press Release
**2024-2025/1648, 6 December 2024**, states: "Another initiative in this direction is the AI / ML
based model called **MuleHunter.AI™**, being piloted by Reserve Bank Innovation Hub (RBIH), a
subsidiary of Reserve Bank. This model enables detection of mule bank accounts in an efficient
manner. A pilot with two large public sector banks has yielded encouraging results. Banks are
encouraged to collaborate with RBIH to further develop the MuleHunter.AI™ initiative."
Link: <https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=59245>
`needs compliance/legal review`

**Fact — FREE-AI.** The same press release announces a committee to develop a "Framework for
Responsible and Ethical Enablement of AI (FREE-AI) in the Financial Sector", citing risks including
"algorithmic bias, explainability of decisions, data privacy".

**Unknown.** Whether the FREE-AI framework has been published and, if so, its final contents as of
2026-11-05. **Do not cite FREE-AI requirements until the final document is located.**

**Inference (high confidence).** MuleHunter.AI changes AEGIS's competitive framing. For a public
sector bank, AEGIS is likely a **challenger or a complement** to an RBI-backed model, not a
replacement. The pitch should be: better evidence, better explainability, offline deployment,
bank-specific tuning — not "we detect mules better than RBI".

---

## 9. Standards and frameworks worth aligning to (non-binding)

| Framework | Why | Status |
|---|---|---|
| **NIST AI RMF 1.0** (26 Jan 2023) <https://www.nist.gov/itl/ai-risk-management-framework> | Vocabulary for govern/map/measure/manage; useful in model-risk documentation | Fact: published |
| **ISO/IEC 42001** (AI management systems) | Certifiable AI governance | **Not verified** in this research |
| **RBI FREE-AI** | Sector-specific expectations | **Unknown / pending** |
| **FATF Recommendations** (esp. 20, 21, 24) | International AML expectations India follows | **Not verified** here; cite only after checking the current FATF text |

**Inference.** For an Indian bank, RBI directions outrank NIST. Use NIST as a documentation
scaffold, not as a compliance claim.

---

## 10. Compliance-oriented requirements for AEGIS (proposed)

These are product requirements derived from the documents above, not legal conclusions.

1. **Immutable alert record.** Alert ID, account, score, threshold, model version, code commit,
   feature values, evidence items, verification result, timestamp, analyst disposition.
2. **Per-account temporal cutoff.** Score at time `t` using only rows before `t`. Store `t`.
3. **Two retention classes.** Operational logs ≥180 days in India (CERT-In); case/evidence ≥5 years
   (PMLA/KYC).
4. **STR export.** Structured package with account, transactions, evidence, narrative, analyst
   decision, timestamps.
5. **Human decision mandatory.** No auto-debit, no auto-freeze, no customer-facing action without
   analyst confirmation. (`ml/fusion/engine.py` already avoids auto-confirming a mule.)
6. **Explainability artefact.** SHAP/attribution + rule citations stored with the alert.
7. **Model documentation.** Intended use, training data, known limitations, performance by segment,
   threshold rationale, change log.
8. **Periodic effectiveness test.** Dated backtest report retained.
9. **Access control + audit log.** Who viewed/changed what, when.
10. **Incident export.** One-click timeline for CERT-In reporting.

---

## 11. Open questions (Topic 3)

1. Which entity is the Data Fiduciary in the bank's deployment — the bank, or AEGIS if hosted?
   *(Attorney.)*
2. Does the bank's DPDP notice cover fraud-monitoring processing, or is a separate notice needed?
   *(Attorney.)*
3. Are the DPDP Rules in force, and do they change breach-reporting or SDF obligations? *(Attorney;
   verify current MeitY notification.)*
4. Has RBI published the FREE-AI framework, and does it impose model-validation expectations?
   *(Compliance.)*
5. Does the bank already use MuleHunter.AI, and if so, what does it expect AEGIS to add? *(Bank.)*
6. What is the bank's STR workflow, and can AEGIS output plug into it? *(Bank compliance team.)*
7. Is "minimum time lag" in para 24 satisfied by intraday batch, or does the bank require streaming?
   *(Bank + compliance.)*
8. What is the bank's retention schedule for model outputs, and does it differ from transaction
   retention? *(Bank.)*

---

## 12. Sources

All accessed 2026-11-05. Legal/regulatory items are `needs compliance/legal review`.

1. Reserve Bank of India (Commercial Banks – Fraud Risk Management) Directions, 2026,
   RBI/DoS/2026-27/412, 31 July 2026.
   <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13641>
2. Reserve Bank of India (Commercial Banks – Know Your Customer) Directions, 2025 (updated 1 October
   2026). <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13141>
3. Reserve Bank of India (Commercial Banks – Cybersecurity, Technology: Risk, Resilience and
   Assurance Framework) Directions, 2026, RBI/DoS/2026-27/410, 31 July 2026.
   <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13643>
4. Reserve Bank of India (Commercial Banks – Digital Payment Security Controls) Directions, 2026,
   RBI/DoS/2026-27/411, 31 July 2026.
   <https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13642>
5. RBI, Statement on Developmental and Regulatory Policies, Press Release 2024-2025/1648,
   6 December 2024 (MuleHunter.AI; FREE-AI committee).
   <https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=59245>
6. Prevention of Money-Laundering (Maintenance of Records) Rules, 2005 (consolidated text, FIU-IND).
   <https://fiuindia.gov.in/files/AML_Legislation/notification.html>
7. FIU-IND, Frequently Asked Questions.
   <https://fiuindia.gov.in/files/FAQs/faqs.html>
8. CERT-In, Directions under sub-section (6) of section 70B of the IT Act, 2000,
   No. 20(3)/2022-CERT-In, 28 April 2022.
   <https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf>
9. Digital Personal Data Protection Act, 2023 (Act No. 22 of 2023). Text read via
   <https://prsindia.org/files/bills_acts/acts_parliament/2023/Digital_Personal_Data_Protection_Act,_2023.pdf>;
   official page <https://www.meity.gov.in/div/digital-personal-data-protection-act-2023>
10. NIST AI Risk Management Framework 1.0, 26 January 2023.
    <https://www.nist.gov/itl/ai-risk-management-framework>
