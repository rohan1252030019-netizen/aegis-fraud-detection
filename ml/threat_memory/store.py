"""
AEGIS - Persistent & Tenant-Isolated Threat Memory Subsystem
Stores validated historical mule accounts, confirmed fraud syndicates, graph
patterns, and analyst feedback with multi-tenant isolation, dimension validation,
and database persistence.

Durability and Security rules (B6 & Enterprise Upgrade):
- Every file write is atomic (temp file + fsync + replace), so a crash cannot leave
  a half-written store.
- Re-entrant lock serialises in-memory and file reads/writes.
- Strict vector validation: signatures must be finite float vectors of exact dimension (default 8).
- Multi-tenant isolation: queries only search the tenant's partition plus approved global seeds.
- Unverified quarantine: newly submitted patterns with unverified status are quarantined
  and excluded from live similarity matching.
- Seeded historical records are labelled ``SYNTHETIC_SEED`` so they can never
  be mistaken for real bank cases.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
import json
import math
import os
import tempfile
import threading
from typing import Any, Optional, Sequence

import numpy as np

from ml.features.config_loader import load_detection_thresholds
from ml.model_store import MODEL_DIR

SEED_PATTERN_IDS = {
    "TP_MULE_FANOUT_001",
    "TP_MULE_PASSTHROUGH_002",
    "TP_LEGIT_PAYROLL_FP_003",
}
SYNTHETIC_SEED = "SYNTHETIC_SEED"
DEFAULT_EMBEDDING_DIM = 8


def validate_signature(signature: Sequence[float], expected_dim: int = DEFAULT_EMBEDDING_DIM) -> list[float]:
    """Validate numerical vector embedding dimension and numerical sanity."""
    if not isinstance(signature, (list, tuple, np.ndarray)):
        raise TypeError(f"Signature must be a sequence of floats, got {type(signature).__name__}")
    if len(signature) != expected_dim:
        raise ValueError(
            f"Signature dimension mismatch: expected exactly {expected_dim} dimensions, got {len(signature)}"
        )
    cleaned: list[float] = []
    for idx, val in enumerate(signature):
        try:
            f_val = float(val)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Signature element at index {idx} is not numeric: {val!r}") from exc
        if math.isnan(f_val) or math.isinf(f_val):
            raise ValueError(f"Signature element at index {idx} is not finite: {f_val}")
        cleaned.append(f_val)
    return cleaned


@dataclass
class ThreatPatternRecord:
    pattern_id: str
    pattern_type: str        # e.g., "FAN_OUT_DISPERSAL", "RAPID_PASSTHROUGH", "CYCLIC_LAUNDERING"
    account_id: str
    risk_score: float
    confirmed_status: str    # "TRUE_POSITIVE", "FALSE_POSITIVE", "UNDER_REVIEW"
    feature_signature: list[float]  # Numerical vector embedding (validated dim=8)
    topology_description: str
    analyst_notes: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    origin: str = "INVESTIGATOR_FEEDBACK"
    source_case: str = ""
    org_id: Optional[str] = None
    embedding_dim: int = DEFAULT_EMBEDDING_DIM
    verification_status: str = "VERIFIED"  # "VERIFIED", "UNVERIFIED_QUARANTINE", "FLAGGED"
    retention_expires_at: Optional[str] = None

    def __post_init__(self) -> None:
        self.feature_signature = validate_signature(self.feature_signature, self.embedding_dim)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ThreatMemoryStore:
    def __init__(self, storage_dir: str = "", default_org_id: Optional[str] = None):
        if storage_dir:
            self.storage_dir = str(storage_dir)
        else:
            self.storage_dir = str(MODEL_DIR / "threat_memory")
        os.makedirs(self.storage_dir, exist_ok=True)
        self.data_file = os.path.join(self.storage_dir, "threat_patterns.json")
        self.records: list[ThreatPatternRecord] = []
        self.default_org_id = default_org_id
        self.degraded: bool = False
        self.degraded_reason: str = ""
        self.quarantine_path: Optional[str] = None
        self._lock = threading.RLock()
        self._load()
        if not self.records and not self.degraded and not os.path.exists(self.data_file):
            self._seed_initial_patterns()

    # ------------------------------------------------------------------
    # Load / save
    # ------------------------------------------------------------------
    def _load(self) -> None:
        with self._lock:
            if not os.path.exists(self.data_file):
                return
            try:
                with open(self.data_file, "r", encoding="utf-8") as handle:
                    raw = json.load(handle)
                if not isinstance(raw, list):
                    raise ValueError("threat store must contain a JSON list")
                allowed = {f.name for f in fields(ThreatPatternRecord)}
                records: list[ThreatPatternRecord] = []
                for row in raw:
                    if not isinstance(row, dict):
                        raise ValueError("threat record must be an object")
                    record = ThreatPatternRecord(
                        **{key: value for key, value in row.items() if key in allowed}
                    )
                    if record.pattern_id in SEED_PATTERN_IDS:
                        record.origin = SYNTHETIC_SEED
                        record.org_id = None  # Global seed
                        if not record.topology_description.startswith("SYNTHETIC SEED:"):
                            record.topology_description = (
                                "SYNTHETIC SEED: " + record.topology_description
                            )
                        if not record.analyst_notes.startswith("SYNTHETIC SEED:"):
                            record.analyst_notes = (
                                "SYNTHETIC SEED: " + record.analyst_notes
                            )
                    records.append(record)
                self.records = records
            except Exception as exc:
                self._quarantine(exc)

    def _quarantine(self, exc: Exception) -> None:
        """Move a corrupt store aside and start empty in a degraded state."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = f"{self.data_file}.corrupt-{stamp}"
        try:
            os.replace(self.data_file, target)
            self.quarantine_path = target
        except OSError:
            self.quarantine_path = None
        self.records = []
        self.degraded = True
        self.degraded_reason = (
            f"Threat memory was corrupt ({type(exc).__name__}) and has been "
            f"quarantined at {self.quarantine_path or 'an unrecoverable path'}."
        )

    def _save(self) -> None:
        with self._lock:
            payload = [record.to_dict() for record in self.records]
            fd, tmp_path = tempfile.mkstemp(
                dir=self.storage_dir, prefix="threat_patterns.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, self.data_file)
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)

    # ------------------------------------------------------------------
    # Seeds
    # ------------------------------------------------------------------
    def _seed_initial_patterns(self) -> None:
        """Seed synthetic reference patterns. Clearly labelled, never real cases."""
        seeds = [
            ThreatPatternRecord(
                pattern_id="TP_MULE_FANOUT_001",
                pattern_type="FAN_OUT_DISPERSAL",
                account_id="ACC_HIST_901",
                risk_score=94.0,
                confirmed_status="TRUE_POSITIVE",
                feature_signature=[25.0, 5500.0, 1200.0, 0.98, 8.0, 14.5, 3.2, 0.45],
                topology_description=(
                    "SYNTHETIC SEED: One master accumulator dispersing across 8 mule "
                    "accounts in under 2 hours."
                ),
                analyst_notes="SYNTHETIC SEED: Confirmed money mule recruitment syndicate.",
                origin=SYNTHETIC_SEED,
                org_id=None,
                verification_status="VERIFIED",
            ),
            ThreatPatternRecord(
                pattern_id="TP_MULE_PASSTHROUGH_002",
                pattern_type="RAPID_PASSTHROUGH",
                account_id="ACC_HIST_902",
                risk_score=89.5,
                confirmed_status="TRUE_POSITIVE",
                feature_signature=[18.0, 4800.0, 600.0, 0.99, 4.0, 9.2, 2.1, 0.20],
                topology_description=(
                    "SYNTHETIC SEED: Immediate passthrough of wire transfers to "
                    "peer-to-peer payout wallets."
                ),
                analyst_notes="SYNTHETIC SEED: Classic funnel account.",
                origin=SYNTHETIC_SEED,
                org_id=None,
                verification_status="VERIFIED",
            ),
            ThreatPatternRecord(
                pattern_id="TP_LEGIT_PAYROLL_FP_003",
                pattern_type="PAYROLL_BATCH",
                account_id="ACC_HIST_903",
                risk_score=35.0,
                confirmed_status="FALSE_POSITIVE",
                feature_signature=[120.0, 2200.0, 800.0, 4.5, 45.0, 30.0, 1.8, 0.05],
                topology_description=(
                    "SYNTHETIC SEED: Corporate payroll disbursement on 1st of month."
                ),
                analyst_notes=(
                    "SYNTHETIC SEED: Legitimate business salary disbursements. "
                    "Verified payroll company."
                ),
                origin=SYNTHETIC_SEED,
                org_id=None,
                verification_status="VERIFIED",
            ),
        ]
        self.records.extend(seeds)
        self._save()

    # ------------------------------------------------------------------
    # Query / mutate with Tenant Isolation
    # ------------------------------------------------------------------
    def search_similar_patterns(
        self,
        query_signature: Sequence[float],
        top_k: int = 3,
        threshold: float = 0.70,
        org_id: Optional[str] = None,
        include_unverified: bool = False,
    ) -> list[dict[str, Any]]:
        """Cosine similarity matching between an incoming signature and stored patterns.

        Strictly enforces tenant isolation: records matching either org_id or global seeds (org_id is None).
        Quarantined / unverified records are excluded unless include_unverified=True.
        """
        effective_org = org_id or self.default_org_id
        valid_query = validate_signature(query_signature, DEFAULT_EMBEDDING_DIM)

        with self._lock:
            candidates: list[ThreatPatternRecord] = []
            for rec in self.records:
                # Tenant isolation check:
                # Allowed if rec is global seed (org_id is None) or belongs to effective_org
                if rec.org_id is not None and effective_org is not None and str(rec.org_id) != str(effective_org):
                    continue
                # Quarantine check:
                if rec.verification_status != "VERIFIED" and not include_unverified:
                    continue
                candidates.append(rec)

        if not candidates:
            return []

        q_vec = np.array(valid_query, dtype=float)
        norm_q = np.linalg.norm(q_vec)
        if norm_q == 0:
            return []

        matches = []
        for record in candidates:
            target_vec = np.array(record.feature_signature, dtype=float)
            norm_t = np.linalg.norm(target_vec)
            if norm_t == 0:
                continue

            cos_sim = float(np.dot(q_vec, target_vec) / (norm_q * norm_t))

            if cos_sim >= threshold:
                fb_cap = float(load_detection_thresholds().get("threat_memory_feedback_weight_cap", 0.35))
                if record.origin == "INVESTIGATOR_FEEDBACK" and record.confirmed_status == "FALSE_POSITIVE":
                    eff_weight = round(min(1.0, max(0.05, fb_cap)), 4)
                else:
                    eff_weight = 1.0
                matches.append({
                    "pattern_id": record.pattern_id,
                    "pattern_type": record.pattern_type,
                    "matched_account": record.account_id,
                    "historical_risk": record.risk_score,
                    "confirmed_status": record.confirmed_status,
                    "similarity_score": round(cos_sim, 3),
                    "topology_description": record.topology_description,
                    "analyst_notes": record.analyst_notes,
                    "origin": record.origin,
                    "synthetic_seed": record.origin == SYNTHETIC_SEED,
                    "org_id": record.org_id,
                    "verification_status": record.verification_status,
                    "feedback_weight": eff_weight,
                })

        matches.sort(key=lambda match: match["similarity_score"], reverse=True)
        return matches[:top_k]

    def add_threat_pattern(
        self,
        pattern: ThreatPatternRecord,
        quarantine_unverified: bool = True,
    ) -> ThreatPatternRecord:
        """Add a new threat pattern with duplicate check and unverified quarantine rules."""
        with self._lock:
            # Duplicate check within tenant
            target_org = str(pattern.org_id) if pattern.org_id else None
            for existing in self.records:
                existing_org = str(existing.org_id) if existing.org_id else None
                if existing_org == target_org and existing.pattern_id == pattern.pattern_id:
                    raise ValueError(
                        f"Threat pattern '{pattern.pattern_id}' already exists for organization '{target_org}'"
                    )

            # Auto-quarantine if unverified or origin is unconfirmed
            if quarantine_unverified and pattern.origin not in (SYNTHETIC_SEED, "INVESTIGATOR_CONFIRMED"):
                pattern.verification_status = "UNVERIFIED_QUARANTINE"

            self.records.append(pattern)
            self._save()
        return pattern

    def verify_pattern(self, pattern_id: str, org_id: Optional[str] = None) -> bool:
        """Promote an unverified quarantined pattern to VERIFIED status."""
        effective_org = str(org_id or self.default_org_id) if (org_id or self.default_org_id) else None
        with self._lock:
            for rec in self.records:
                rec_org = str(rec.org_id) if rec.org_id else None
                if rec.pattern_id == pattern_id and (effective_org is None or rec_org == effective_org):
                    rec.verification_status = "VERIFIED"
                    self._save()
                    return True
        return False

    def status(self, org_id: Optional[str] = None) -> dict[str, Any]:
        effective_org = str(org_id or self.default_org_id) if (org_id or self.default_org_id) else None
        with self._lock:
            visible_records = [
                r for r in self.records
                if r.org_id is None or effective_org is None or str(r.org_id) == effective_org
            ]
            return {
                "total_records": len(self.records),
                "tenant_visible_records": len(visible_records),
                "synthetic_seed_records": sum(
                    1 for record in visible_records if record.origin == SYNTHETIC_SEED
                ),
                "quarantined_records": sum(
                    1 for record in visible_records if record.verification_status == "UNVERIFIED_QUARANTINE"
                ),
                "degraded": self.degraded,
                "degraded_reason": self.degraded_reason,
                "quarantine_path": self.quarantine_path,
            }

    def sample_for_blind_reverification(
        self,
        *,
        sample_size: int = 5,
        seed: int = 42,
        org_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Draw deterministic blind audit sample across verified feedback entries to detect poisoning."""
        effective_org = str(org_id or self.default_org_id) if (org_id or self.default_org_id) else None
        with self._lock:
            pool = [
                r for r in self.records
                if r.verification_status == "VERIFIED"
                and r.origin != SYNTHETIC_SEED
                and (effective_org is None or r.org_id is None or str(r.org_id) == effective_org)
            ]
        if not pool or sample_size <= 0:
            return []
        rng = np.random.default_rng(seed)
        k = min(int(sample_size), len(pool))
        idx = rng.choice(len(pool), size=k, replace=False)
        return [
            {
                "pattern_id": pool[int(i)].pattern_id,
                "pattern_type": pool[int(i)].pattern_type,
                "confirmed_status": pool[int(i)].confirmed_status,
                "origin": pool[int(i)].origin,
                "risk_score": pool[int(i)].risk_score,
            }
            for i in idx
        ]
