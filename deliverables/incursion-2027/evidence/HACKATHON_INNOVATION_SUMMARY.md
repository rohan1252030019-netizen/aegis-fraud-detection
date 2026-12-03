# AEGIS (`v2.0.0`) — Hackathon Innovation Summary (INCURSION 2027)

**Track:** FIREWALL ZERO — Cybersecurity & FinTech  

---

## 1. Core Technical Differentiators

1. **Honest Missing-Evidence-Aware & OOD Abstention Fusion (`ml/fusion/engine_v2.py`):**
   - Unlike naive ensemble averaging that silently drags scores down when a graph or sequence service fails or encounters unseen regimes, `EvidenceFusionV2` explicitly tracks `(available, informative, ood_detected)` per intelligence channel, redistributes weights transparently, quantifies inter-engine disagreement (`contradictory_evidence`), and **fails safe to `ABSTAIN_HUMAN_REVIEW`** when primary evidence is missing, uninformative, OOD, or uncertain (`>= 0.45`).
2. **Shortcut-Resistant Feature Audit (`V4 <-> V3.1`):**
   - Instead of trusting high in-domain synthetic AUC (`0.9964` Champion), AEGIS empirically audited all 52 causal features under cross-generator shift, isolated 14 magnitude/shortcut features (`+0.0534` cross-domain `ROC-AUC` gain via 38 scale-invariant features), and embedded training `feature_envelope` Z-score bounds directly into the verified Champion model bundle (`ml/supervised/champion.py`).
3. **Crypto-Verified Investigation Audit Trail with Bounded Key Revocation:**
   - Combines PostgreSQL advisory-locked (`pg_advisory_xact_lock`) per-tenant hash chains with Ed25519 asymmetric signatures, periodic checkpoint anchoring, offline cryptographic verification (`scripts/verify_audit_manifest.py`), and timestamp-bounded key revocation (`kid@ISO8601`) vs compromise blanket revocation (`kid`) (`apps/api/app/services/audit_crypto.py`).
4. **Self-Gating MLOps Provenance & Zero-Warning Cross-Environment Parity:**
   - Every persisted `.joblib` / `.pt` model carries a SHA-256 checksum + Python/NumPy/scikit-learn/XGBoost/SHAP dependency manifest (`ml/model_store.py`). Corrupted, unpromoted (`temporal_transformer.pt` blocked at `pr_auc=0.4295 < 0.50`), or runtime-mismatched models are automatically rejected from serving and audited. Verified `0.0` prediction difference between host (`Windows Python 3.13.14`) and container (`Linux Python 3.13.18`).
5. **Resilient Distributed Execution with Crash Recovery:**
   - Transactional `job_outbox` + worker lease tokens + stale-worker fencing guarantee zero lost investigations and zero duplicate DB writes across mid-load `SIGKILL` worker crashes (`8/8` jobs completed post-SIGKILL) and Redis broker restarts.
6. **Zero-Hallucination Security & UI Honesty:**
   - SSRF-pinned LLM client (`ml/llm/client.py`) separates advisory prose from deterministic risk decisions; `verify_artifact()` & `EvidenceFusionV2` fail safe cleanly; UI strictly avoids fake charts or fake risk scores when endpoints or layers are absent.
