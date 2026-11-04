# AEGIS: Biomimetic Multi-Layer Financial Fraud & Mule Account Detection Platform

> **AEGIS**: *A Biomimetic Multi-Layer Framework for Explainable Mule-Account and Coordinated Financial Fraud Detection Using Temporal Anomaly Detection, Graph Correlation, Evidence-Grounded Explainability and Locally Hosted Intelligence.*

---

## 🌟 Overview

AEGIS is a financial fraud detection and AML investigation platform built to surface coordinated money-mule networks, multi-hop structuring rings, and rapid pass-through conduits that evade single-transaction rules.

The detection pipeline combines rule-based temporal analysis, an Isolation Forest behavioral model, graph topology analysis, SHAP feature attribution and rule-based evidence verification. An optional locally hosted LLM produces an advisory narrative. The public claim-to-code status for every capability is tracked in [`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md).

> **Status:** research and evaluation platform. It is not certified for production banking use. Detection models are trained and evaluated on synthetic, detector-aligned data; independent validation has not been performed.

---

## 🏛️ System Architecture

AEGIS runs twelve pipeline stages. The canonical list lives in [`config/pipeline_stages.json`](config/pipeline_stages.json) and is the single source of truth for the README, the API orchestrator trace, the investigation job definitions and the web UI.

| # | Stage | Label |
| :--- | :--- | :--- |
| 1 | `DATA_INGESTION` | Data Ingestion |
| 2 | `PREPROCESSING` | Preprocessing & Data Quality |
| 3 | `TEMPORAL_ANALYSIS` | Temporal Velocity & Structuring Rules |
| 4 | `TRANSFORMER_INFERENCE` | Transformer Sequence Inference |
| 5 | `BEHAVIORAL_ANALYSIS` | Behavioral Outlier Detection (Isolation Forest) |
| 6 | `GRAPH_CORRELATION` | Graph Correlation & Cycle Analysis |
| 7 | `SHAP_EXPLANATION` | SHAP Feature Attribution (TreeExplainer) |
| 8 | `FORMAL_VERIFICATION` | Rule-Based Evidence Verification |
| 9 | `THREAT_MEMORY` | Threat Memory Retrieval & Vector Search |
| 10 | `EVIDENCE_FUSION` | Multi-Layer Evidence Fusion |
| 11 | `OLLAMA_INVESTIGATION` | Local Investigation Intelligence (Ollama) |
| 12 | `FINAL_DOSSIER` | Final Compliance Dossier Compilation |

```
[1] DATA_INGESTION
      │
      ▼
[2] PREPROCESSING ───────────────► schema validation, normalization, de-duplication
      │
      ▼
[3] TEMPORAL_ANALYSIS ───────────► velocity bursts, pass-through, structuring rules
      │
      ▼
[4] TRANSFORMER_INFERENCE ───────► experimental sequence model (not used in the fused score)
      │
      ▼
[5] BEHAVIORAL_ANALYSIS ─────────► Isolation Forest over behavioral features
      │
      ▼
[6] GRAPH_CORRELATION ───────────► fan-in/fan-out, conduit and cycle detection
      │
      ▼
[7] SHAP_EXPLANATION ────────────► TreeExplainer attribution for the behavioral model
      │
      ▼
[8] FORMAL_VERIFICATION ─────────► rule-based ledger checks on evidence and claims
      │
      ▼
[9] THREAT_MEMORY ───────────────► cosine similarity against stored patterns
      │
      ▼
[10] EVIDENCE_FUSION ────────────► weighted risk synthesis and confidence estimate
      │
      ▼
[11] OLLAMA_INVESTIGATION ───────► local narrative, or deterministic fallback
      │
      ▼
[12] FINAL_DOSSIER ──────────────► auditable investigation artifact
```

---

## 🔬 Core Components & Capabilities

### 1. Data Quality & Preprocessing ([`ml/preprocessing/pipeline.py`](ml/preprocessing/pipeline.py))
- Schema normalization and type casting.
- Duplicate transaction filtering on `transaction_id`.
- Missing value profiling, invalid amount isolation (e.g. negative balances), and ISO-8601 normalization.
- Emits a standardized `PreprocessingReport` with a data quality score.

### 2. Temporal Analysis & Sequence Modeling ([`ml/temporal/engine.py`](ml/temporal/engine.py), [`ml/temporal/transformer.py`](ml/temporal/transformer.py))
- **Rule heuristics**: velocity bursts, rapid pass-through conduit behavior, and structured sub-threshold payments.
- **PyTorch Transformer**: sequence encoder used for research. The shipped checkpoint has no training metadata and its output does not currently contribute to the fused risk score (see `docs/CLAIMS_REGISTER.md`).

### 3. Behavioral Anomaly Detection ([`ml/behavioral/detector.py`](ml/behavioral/detector.py))
- Unsupervised `IsolationForest` profiling accounts across behavioral dimensions:
  - Transaction velocity per day, unique counterparty dispersion, send/receive ratios, weekend transaction frequency, amount volatility, and max-to-mean amount ratios.

### 4. Graph Correlation & Topology Engine ([`ml/graph/engine.py`](ml/graph/engine.py))
- Directed graph analysis via `NetworkX` extracting:
  - **Fan-in topology**: collection hubs converging funds from multiple feeders.
  - **Fan-out topology**: dispersal hubs distributing funds across accounts.
  - **Pass-through conduits**: high in-degree and high out-degree bridging nodes.
  - **Circular cycles**: closed transaction loops ($A \rightarrow B \rightarrow C \rightarrow A$).
  - **Shared device clusters**: co-located accounts sharing device identifiers.

### 5. Evidence Fusion Engine ([`ml/fusion/engine.py`](ml/fusion/engine.py))
- Weighted risk formula over the signals that are actually computed:
  $$R = w_T \cdot T + w_A \cdot A + w_G \cdot G + w_H \cdot H$$
  A contextual weight is reserved but currently receives no score.
- Confidence is a heuristic function of signal agreement, evidence volume, verification status and threat-memory relevance. It is not statistically calibrated.

### 6. SHAP-Based Explainability ([`ml/explainability/engine.py`](ml/explainability/engine.py))
- Feature attributions via `shap.TreeExplainer` on the Isolation Forest model.
- Identifies risk drivers with directional impact and natural language descriptions.

### 7. Rule-Based Evidence Verification ([`ml/verification/engine.py`](ml/verification/engine.py))
- Checks evidence items and cited identifiers against the ledger: account existence, transaction existence, participant match and non-null observed values.
- This is an assertion checker, not a theorem prover. LLM narrative claim verification exists in the module but is not yet wired into the pipeline.

### 8. Threat Memory ([`ml/threat_memory/store.py`](ml/threat_memory/store.py))
- Local JSON-backed storage for fraud patterns and analyst feedback.
- In-memory cosine similarity over behavioral signatures. Seed records are synthetic and must be treated as demo data.

### 9. Locally Hosted Intelligence ([`ml/llm/client.py`](ml/llm/client.py))
- Optional local Ollama (`llama3`) narrative generation, on-premise.
- Advisory only. If Ollama is unavailable, a deterministic template is returned. Narrative claims are not yet independently verified before display (tracked as B1 in the correctness sprint).


---

## 📊 Empirical Evaluation & Benchmarks

Full benchmark details are documented in [`docs/EVALUATION.md`](docs/EVALUATION.md).

**These numbers come from a synthetic benchmark generated inside `scripts/evaluate_pipeline.py`.** The mule accounts are constructed to match detector thresholds, so the comparison is circular and is not an independent validation. The latest reproducible run on the current machine produced:

| Metric | Siloed Baseline | AEGIS Multi-Layer |
| :--- | :--- | :--- |
| **Precision** | `100.00%` | `24.05%` |
| **Recall (Sensitivity)** | `52.00%` | `76.00%` |
| **F1-Score** | `0.6842` | `0.3654` |
| **False Positive Rate (FPR)** | `0.00%` | `75.00%` |
| **Accuracy** | `88.57%` | `37.14%` |

Latency and anti-hallucination rates are deliberately **not** reported here: the current harness crashes on stage-name mismatches and the narrative verifier is not yet wired into the pipeline. Both are scheduled for the validation sprint (B1/B7).

---

## 🚀 Running the Platform

### Option 1: Local Development

#### Prerequisites
- Python 3.11+
- Node.js 18+
- (Optional) [Ollama](https://ollama.ai) with `llama3` for local narrative generation

#### 1. Backend API:
```bash
cd apps/api
# Set PYTHONPATH to include project root
set PYTHONPATH=.;../../
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```
- API Docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- Pipeline Health: [http://localhost:8000/api/v1/system/pipeline-health](http://localhost:8000/api/v1/system/pipeline-health)

#### 2. Frontend Web Console:
```bash
cd apps/web
npm install
npm run dev
```
- Web Application: [http://localhost:3000](http://localhost:3000)
- Case Investigation Console: [http://localhost:3000/cases](http://localhost:3000/cases)

### Option 2: Docker Compose

```bash
docker compose up --build
```

---

## 🧪 Testing & Verification

Run the full test suite:

```bash
python -m pytest -q
```

Run the benchmark evaluation harness (currently generated synthetic data; the latency report is known to be broken):

```bash
python scripts/evaluate_pipeline.py
```

Verify the documented pipeline stages match the code and UI:

```bash
python scripts/generate_stage_config.py --check
```

---

## 📑 Documentation

- [Project Structure & Desktop Conversion Guide](docs/PROJECT_STRUCTURE.md)
- [Claims Register (claim-to-code map)](docs/CLAIMS_REGISTER.md)
- [Implementation Gap Matrix](docs/AEGIS_IMPLEMENTATION_GAP.md)
- [Empirical Evaluation & Benchmarking Report](docs/EVALUATION.md)
- [Final Architectural Implementation Report](docs/AEGIS_FINAL_IMPLEMENTATION_REPORT.md)
