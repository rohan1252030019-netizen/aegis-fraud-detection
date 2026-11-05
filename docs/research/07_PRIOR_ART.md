# 07 — Prior Art and Freedom-to-Operate Landscape

**Status:** Phase 1 research note. **Not a legal opinion. Not a freedom-to-operate search.**
**Date:** 2026-11-05
**Question:** what already exists in patents and public literature that overlaps with AEGIS's claimed combination, and where is the genuine white space?

> ⚠️ **This is a preliminary landscape scan, not an FTO or patentability opinion.** A real search
> covers INPADOC/family members, Indian, US, EPO, PCT and Chinese filings, plus non-patent
> literature, and is performed by a patent professional. Publication numbers, titles, assignees and
> priority dates below are as displayed by Google Patents on 2026-11-05; titles truncated by the
> search UI are marked with "…". **Every conclusion about patentability or infringement
> `needs attorney review`.**

> **Bottom line.** AEGIS's individual layers are all well-trodden: mule detection via device
> behaviour (Biocatch), graph-database fraud detection (Capital One), drift-based laundering
> detection (Mastercard), and LLM-generated fraud analysis with retrieval (Actimize, priority
> 2024-04-09). The **combination** — structured evidence items, deterministic citation verification,
> a verification gate that caps confidence, and an offline narrative layer — is less clearly
> anticipated, but the closest LLM filings are recent and broad. The most defensible claim is likely
> the **verification gate** (machine-checked grounding that suppresses ungrounded output), not
> "multi-layer detection" or "LLM narration" alone.

---

## 1. Method and limits

**Fact.** Searches were run against Google Patents' public query endpoint on 2026-11-05, for:
`"money mule" account detection` (44 results), `"mule account" machine learning bank` (27),
`"money laundering" graph neural network account detection` (2,006), `"suspicious account" "graph"
detection banking` (145), `"transaction monitoring" "explainable" alert narrative` (2), `"large
language model" fraud alert explanation` (2,544), `"threat intelligence" vector retrieval fraud
detection` (1,459), `"suspicious transaction" narrative generation language model` (39).

**Limits.**

- Google Patents ranking is relevance-based and not exhaustive.
- Chinese-language filings are under-represented in the snippets; a professional search must include
  CNIPA.
- Indian filings (IPO) are poorly covered by this interface.
- Pending applications may not be published yet (18-month delay).
- **Unknown:** the status (granted / pending / abandoned) of most applications cited here.
- Towards the end of the session Google Patents began returning **HTTP 503** to this client. Only
  publication numbers captured **before** that point are cited. Any candidate that appeared only in a
  truncated search snippet and could not be re-opened by publication number was **dropped**, not
  reconstructed from memory. The shortlist below is therefore smaller than the raw result counts
  suggest, and a professional search will find more.

---

## 2. The closest prior art, by theme

### 2.1 Mule-account detection specifically

| Publication | Title | Assignee | Priority | What it claims (from abstract) |
|---|---|---|---|---|
| **US10685355B2** (granted 2020-06-16) | *Method, device, and system of detecting mule accounts and accounts used for money laundering* | **Biocatch Ltd.** | 2016-12-04 | Monitors user interactions with a computing device during online banking access and determines whether the account is used as a mule account. Indicators include remote access channel, virtual machine or proxy use, unique behaviour across multiple accounts, temporal correlation, and pre-defined operation sequences. |
| **US11741476B2** (granted 2023-08-29) | Same family title | **Biocatch Ltd.** | 2010-11-29 | Continuation/divisional family member of the above. |
| **US20230073719A1** | *Target factory* | **Early Warning Services, LLC** | 2021-09-07 | Machine-learning target generation and distribution; surfaced by "money mule" queries, not mule-specific in the abstract. |
| **US20230169618A1** | *Safety notifications* | **Early Warning Services, LLC** | 2021-05-25 | Notification system in the same mule/payment-fraud neighbourhood. |

**Inference.** Biocatch owns the clearest mule-specific claim, but it is **device/interaction-centric**
(session behaviour, remote access, VM/proxy), not transaction-graph-centric. AEGIS does not monitor
device interactions, so the overlap is conceptual (both detect mule accounts) rather than
element-by-element.

**Unknown.** Whether Biocatch's claims read on transaction-only detection. The abstract does not
suggest so.

### 2.2 Graph-based fraud and money-laundering detection

| Publication | Title | Assignee | Priority | What it claims |
|---|---|---|---|---|
| **US11316874B2** (granted 2022-04-26) | *Fraud detection using graph databases* | **Capital One Services, LLC** | 2020-01-10 | Stores data in a graph database with account nodes and attribute nodes; nodes of the same type are not directly linked; versioned nodes; fraud indication stored per node. |
| **US11880890B2** (granted 2024-01-23) | *Detecting money laundering activities using drift in a trained Siamese neural network* | **Mastercard International Incorporated** | 2021-02-08 | Siamese network compares a target party's transactions over time against a baseline of transactions across institutions; drift signals laundering. |
| **JP7522731B2** (granted 2024-07-25) | *System and method for anti-money laundering analysis* | **C3.ai, Inc.** | 2018-11-14 | AML analysis system (abstract not retrieved). |

**Not listed.** Several further graph/AML filings surfaced in the search results but could not be
re-verified by publication number before Google Patents began returning HTTP 503 (see §1). They are
deliberately omitted rather than cited from memory. A professional search will cover them.

**Inference.** Graph-based fraud detection is heavily patented. AEGIS's `ml/graph/engine.py` uses
hand-written topology rules (fan-in, fan-out, cycles) on an in-memory NetworkX graph. That is
**older and narrower** than the graph-database and Siamese-drift claims. The risk here is not that
AEGIS infringes — it is that AEGIS's graph layer is **not novel**, which matters if it is part of a
patent claim.

### 2.3 LLM / generative AI for fraud analysis and narratives

| Publication | Title | Assignee | Priority | What it claims |
|---|---|---|---|---|
| **US20250315835A1** | *Fraud analysis using machine learning and generative artificial intelligence* | **Actimize Ltd.** (NICE) | **2024-04-09** | Receives a natural-language query about a suspicious transaction/entity/event; converts it to a structured query; retrieves relationship data, records, and customer data; **aggregates into a preliminary prompt**; uses generative AI to produce analysis. |
| **US20250390768A1** | *System and method for orchestration of multi-agent operations using language models* | **Standard Chartered Bank, Singapore Branch** | **2024-06-21** | Multi-agent system: data processing agent, standards integration agent, performance alignment agent, information synthesis agent producing narrative information; orchestration framework. |
| **US12641110B2** (granted 2026-05-26) | *…security incidents and generating security incident reports using a large…* | Varonis Systems | 2024-02-14 | LLM-generated incident reports in security operations. |
| **US20260156125A1** | *System for bi-directional message scoring using feature extraction, contextual…* | Leon Westenberger | 2024-08-19 | Message scoring with contextual features. |

**Inference (high confidence).** US20250315835A1 is the most dangerous reference for AEGIS's
narrative layer. It covers: natural-language input → structured query → retrieval across multiple
data sources → prompt aggregation → generative output, in a **fraud** context. AEGIS's narrative
pipeline is: structured evidence (not NL query) → prompt → LLM → verification. The differences are
(1) no user NL query, (2) a verification gate, (3) offline model. Whether those differences are
enough is a legal question.

**Inference.** Standard Chartered's filing shows that a major bank has already claimed multi-agent
LLM orchestration for compliance reporting. AEGIS's single-model, two-sentence narrative is narrower
and probably distinguishable, but "LLM writes a compliance narrative" is no longer a novel idea in
2026.

### 2.4 Explainability

**Unknown / not listed.** Search results for SHAP-related fraud patents were too broad to reduce to a
verifiable shortlist: the two candidates surfaced by the query could not be re-verified by publication
number before Google Patents began returning HTTP 503, so no publication numbers are cited here.

**Inference.** SHAP/TreeSHAP themselves are published research (arXiv:1705.07874, arXiv:1802.03888)
and not patentable by AEGIS. Using SHAP is not a differentiator.

### 2.5 Threat intelligence retrieval

| Publication | Title | Assignee | Priority | Note |
|---|---|---|---|---|
| **US11146578B2** (granted 2021-10-12) | *Method and system for employing graph analysis for detecting malicious activity…* | Patternex, Inc. | 2016-12-16 | Graph analysis for malicious activity in security telemetry. |
| **CN117792794B** (granted 2024-04-26) | *A network threat intelligence analysis method, device and system* | Guizhou Huayiliansheng Technology | 2024-02-23 | Threat-intelligence analysis. |
| **US20250378280A1** | *Layered measurement, grading and evaluation of pretrained artificial…* | Citibank, N.A. | 2024-06-07 | Evaluation of pretrained models (model-risk adjacent). |

**Inference.** "Threat memory" as a vector store of prior confirmed mule patterns is close to
standard case-based reasoning / retrieval-augmented generation. I found no patent that claims
*threat-memory retrieval for mule accounts specifically*, but the general technique is not novel.
**Unknown:** a deeper search may find RAG-for-fraud filings from 2023–2025.

---

## 3. Mapping AEGIS's likely claim elements

AEGIS's source headers reference "VIT FF No. 180" and "Patent Cl. 1–8", implying an internal claim
set. I do not have the claims text. The table below maps the **architectural elements** to the
closest art, so counsel can do the real comparison.

| # | AEGIS element | Where in code | Closest art | Novelty assessment (preliminary) |
|---|---|---|---|---|
| 1 | Account-level multi-layer risk score from transaction data | `ml/fusion/engine.py` | Mastercard US11880890B2; Capital One US11316874B2 | **Low.** Weighted multi-signal scoring is standard. |
| 2 | Structured evidence items with source-record citations | `ml/fusion/evidence.py`, engine `EvidenceItem` | Generic case-management art; not clearly claimed | **Medium.** The specific typed evidence schema may be novel in combination. |
| 3 | Deterministic verification that cited transactions exist and match | `ml/verification/engine.py` | Not found in the mule/AML patents reviewed | **Medium–high.** Machine-checking of evidence citations is less common than generating them. |
| 4 | **Verification gate that caps confidence/label when output is ungrounded** | `ml/verification/gate.py` | Not found | **Highest.** A control that *downgrades* the model output based on a grounding check is a specific technical mechanism. |
| 5 | LLM narrative grounded in verified evidence, offline | `ml/llm/client.py` | Actimize US20250315835A1; Standard Chartered US20250390768A1 | **Low–medium.** Crowded and recent. |
| 6 | Threat-memory retrieval of prior mule patterns | `ml/threat_memory/store.py` | Patternex US11146578B2 (graph security); generic RAG | **Low.** Retrieval is standard; domain application may be novel. |
| 7 | Graph topology rules (fan-in/out, cycles, conduits) | `ml/graph/engine.py` | Capital One US11316874B2; long-standing AML art | **Very low.** |
| 8 | Air-gapped / offline deployment of the whole pipeline | `docker-compose.yml`, Dockerfiles | Generic | **Not patentable** as such; may be a technical-effect argument. |
| 9 | Composite score + confidence + typology classification | `ml/fusion/engine.py` | Standard weighted-scoring art | **Low.** |

**Inference.** If AEGIS files, the claim should be drafted around **element 4 plus its interaction
with elements 2 and 3** — i.e. "a system that generates machine-readable evidence, verifies each
citation against the source record, and **constrains the output label/confidence** when verification
fails" — rather than around "multi-layer detection with an LLM narrative". The latter is anticipated
by Actimize and Standard Chartered.

---

## 4. Public-disclosure risk to AEGIS's own filing

**Fact.** The AEGIS repository is a git repository with commits `7194a1f` … `59329c9` (B1–B7) and a
Step 0 commit `e182764`, plus documentation in `docs/`.

**Inference.** If the repository has been pushed to a public remote, or shared without an NDA, the
disclosure may count as prior art against AEGIS's own later filings, depending on jurisdiction and
the filing date. India has no general grace period comparable to the US one-year grace period for
all disclosures. **This must be checked with counsel before any further public disclosure.**

**Unknown.** Whether the repo is public, and the exact filing date of "VIT FF No. 180". Both are
facts only the user has.

**Recommendation.** Freeze public disclosure of the verification-gate design until counsel confirms
the filing position.

---

## 5. Patentability subject matter in India

**Unknown / needs attorney review.** Indian patent law is commonly described as excluding
"computer programmes per se" and business methods from patentable subject matter, while allowing
claims that demonstrate a technical effect and a hardware or technical-process nexus. I could not
retrieve the India Code text during this research (the site returned HTTP 403), so I am **not**
quoting the statute here. Counsel must confirm:

1. Whether AEGIS's claims fall within excluded subject matter.
2. Whether the verification gate can be framed as a technical effect (e.g. reducing false alerts by
   suppressing ungrounded outputs).
3. Whether a software product patent or a process patent is the right route.

**Inference.** A claim framed purely as "detect fraud better using multiple models" will struggle.
A claim framed as "a verification mechanism that prevents an ungrounded generated statement from
altering a risk classification" has a better technical-effect story.

---

## 6. Non-patent prior art

| Source | Date | Relevance |
|---|---|---|
| arXiv:2610.21314, *Money-Mule Detection as a Relational Learning Problem* | 15 Oct 2026 | Account-level, graph-based mule detection on RBIH data; pre-flag cutoff. Destroys novelty of "graph-based mule detection". |
| arXiv:2607.17586, *Detection, Attribution, Narration* | 20 Jul 2026 | LightGBM + TreeSHAP + LLM narrative in production. Destroys novelty of "SHAP + LLM narration for mule alerts". |
| arXiv:2411.05815, *GNNs for Financial Fraud Detection: A Review* | 1 Nov 2024 | Establishes the field's baseline. |
| arXiv:2005.00625, GraphConsis | 2020 | Graph inconsistency handling. |
| arXiv:1705.07874 / 1802.03888, SHAP / TreeSHAP | 2017 / 2018 | The attribution method itself. |
| arXiv:2305.14251, FActScore | 2023 | Atomic claim verification. AEGIS's verifier is an engineering application of this idea to structured records. |
| arXiv:2309.11495, Chain-of-Verification | 2023 | Self-verification of LLM output. |
| AEGIS public repo (if public) | 2026 | Self-disclosure risk. |

**Inference.** The academic literature already covers graph-based mule detection and LLM-narrated
explanations. Any patent claim must be narrower than "do mule detection with a graph and an LLM".

---

## 7. White space (preliminary)

Based on this scan, the following are the least crowded areas:

1. **Verification-gated output control.** A mechanism where a generated narrative's claims are
   machine-checked and, on failure, the system *reduces* the risk label/confidence rather than
   merely flagging the text. The current `ml/verification/gate.py` does something close to this
   (caps confidence at 49% and risk label at ELEVATED when ungrounded).
2. **Evidence-schema + reconstruction.** A typed evidence record that contains the model version,
   threshold, and code version, sufficient to reconstruct an alert years later. This is
   compliance-driven and less covered by fraud-detection patents.
3. **Per-account temporal cutoff in a deployed pipeline.** The RBIH paper describes it; a product
   mechanism that enforces it at scoring time (and stores the cutoff) may be novel in combination.
4. **Offline verification of LLM output against a local transaction store.** The combination of
   air-gapped deployment + deterministic grounding + LLM is narrower than any single element.

**Unknown.** Whether any of these are already claimed in unpublished applications. Only a
professional search can say.

---

## 8. Recommended next steps (attorney-facing)

1. Obtain the actual claims of "VIT FF No. 180" and map them against US20250315835A1,
   US20250390768A1, US10685355B2, US11316874B2 and US11880890B2.
2. Commission a professional FTO search covering IN, US, EP, PCT, CN.
3. Confirm the public-disclosure status of the repository and the filing date.
4. Confirm Indian subject-matter eligibility and the technical-effect framing.
5. Decide whether to file on the verification gate before any demo, paper or public repo push.

---

## 9. Open questions (Topic 7)

1. What are the exact claims in "VIT FF No. 180"?
2. What is the filing date and jurisdiction?
3. Has the repository been made public, and when?
4. Is there an NDA with any bank that has seen the design?
5. Is the intent to patent, to publish defensively, or to keep as trade secret?
6. Who is the patent attorney, and have they seen the B7 findings (which weaken the "multi-layer
   beats single model" story)?

---

## 10. Sources

All patent data accessed via Google Patents on 2026-11-05; titles as displayed, truncated titles
marked "…".

1. US10685355B2, *Method, device, and system of detecting mule accounts and accounts used for money
   laundering*, Biocatch Ltd., priority 2016-12-04, granted 2020-06-16.
   <https://patents.google.com/patent/US10685355B2/en>
2. US11741476B2, same family, Biocatch Ltd., priority 2010-11-29, granted 2023-08-29.
   <https://patents.google.com/patent/US11741476B2/en>
3. US11316874B2, *Fraud detection using graph databases*, Capital One Services, LLC, priority
   2020-01-10, granted 2022-04-26. <https://patents.google.com/patent/US11316874B2/en>
4. US11880890B2, *Detecting money laundering activities using drift in a trained Siamese neural
   network*, Mastercard International Incorporated, priority 2021-02-08, granted 2024-01-23.
   <https://patents.google.com/patent/US11880890B2/en>
5. US20250315835A1, *Fraud analysis using machine learning and generative artificial intelligence*,
   Actimize Ltd., priority 2024-04-09.
   <https://patents.google.com/patent/US20250315835A1/en>
6. US20250390768A1, *System and method for orchestration of multi-agent operations using language
   models*, Standard Chartered Bank, Singapore Branch, priority 2024-06-21.
   <https://patents.google.com/patent/US20250390768A1/en>
7. US20230073719A1, *Target factory*, Early Warning Services, LLC, priority 2021-09-07.
   <https://patents.google.com/patent/US20230073719A1/en>
8. US11146578B2, *Method and system for employing graph analysis for detecting malicious activity…*,
   Patternex, Inc., priority 2016-12-16, granted 2021-10-12.
   <https://patents.google.com/patent/US11146578B2/en>
9. JP7522731B2, *System and method for anti-money laundering analysis*, C3.ai, Inc., priority
   2018-11-14, granted 2024-07-25.
10. arXiv:2610.21314 (15 Oct 2026), arXiv:2607.17586 (20 Jul 2026), arXiv:2411.05815 (1 Nov 2024),
    arXiv:2005.00625 (1 May 2020), arXiv:1705.07874 (2017), arXiv:1802.03888 (2018),
    arXiv:2305.14251 (2023), arXiv:2309.11495 (2023) — see Topics 1, 4 and 5 for full links.
