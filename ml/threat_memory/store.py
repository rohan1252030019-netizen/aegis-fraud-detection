"""
AEGIS - Persistent Threat Memory Subsystem
Stores validated historical mule accounts, confirmed fraud syndicates, graph
patterns and analyst feedback.

Durability rules (B6):
- Every write is atomic (temp file + fsync + replace), so a crash cannot leave
  a half-written store.
- A process-wide re-entrant lock serialises reads and writes.
- A corrupt store is quarantined instead of silently overwritten, and the
  store reports a degraded state.
- Seeded historical records are labelled ``SYNTHETIC_SEED`` so they can never
  be mistaken for real bank cases.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
import json
import os
import tempfile
import threading
from typing import Any, Optional

import numpy as np

from ml.model_store import MODEL_DIR

SEED_PATTERN_IDS = {
    "TP_MULE_FANOUT_001",
    "TP_MULE_PASSTHROUGH_002",
    "TP_LEGIT_PAYROLL_FP_003",
}
SYNTHETIC_SEED = "SYNTHETIC_SEED"


@dataclass
class ThreatPatternRecord:
    pattern_id: str
    pattern_type: str        # e.g., "FAN_OUT_DISPERSAL", "RAPID_PASSTHROUGH", "CYCLIC_LAUNDERING"
    account_id: str
    risk_score: float
    confirmed_status: str    # "TRUE_POSITIVE", "FALSE_POSITIVE", "UNDER_REVIEW"
    feature_signature: list[float]  # Numerical vector embedding of behavioral/topology features
    topology_description: str
    analyst_notes: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    origin: str = "INVESTIGATOR_FEEDBACK"
    source_case: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ThreatMemoryStore:
    def __init__(self, storage_dir: str = ""):
        if storage_dir:
            self.storage_dir = str(storage_dir)
        else:
            self.storage_dir = str(MODEL_DIR / "threat_memory")
        os.makedirs(self.storage_dir, exist_ok=True)
        self.data_file = os.path.join(self.storage_dir, "threat_patterns.json")
        self.records: list[ThreatPatternRecord] = []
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
            ),
        ]
        self.records.extend(seeds)
        self._save()

    # ------------------------------------------------------------------
    # Query / mutate
    # ------------------------------------------------------------------
    def search_similar_patterns(
        self,
        query_signature: list[float],
        top_k: int = 3,
        threshold: float = 0.70,
    ) -> list[dict[str, Any]]:
        """Cosine similarity matching between an incoming signature and stored patterns."""
        with self._lock:
            records = list(self.records)
        if not records or not query_signature:
            return []

        q_vec = np.array(query_signature, dtype=float)
        norm_q = np.linalg.norm(q_vec)
        if norm_q == 0:
            return []

        matches = []
        for record in records:
            target_vec = np.array(record.feature_signature, dtype=float)
            norm_t = np.linalg.norm(target_vec)
            if norm_t == 0:
                continue

            min_len = min(len(q_vec), len(target_vec))
            cos_sim = float(np.dot(q_vec[:min_len], target_vec[:min_len]) / (norm_q * norm_t))

            if cos_sim >= threshold:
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
                })

        matches.sort(key=lambda match: match["similarity_score"], reverse=True)
        return matches[:top_k]

    def add_threat_pattern(self, pattern: ThreatPatternRecord) -> ThreatPatternRecord:
        with self._lock:
            self.records.append(pattern)
            self._save()
        return pattern

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "records": len(self.records),
                "synthetic_seed_records": sum(
                    1 for record in self.records if record.origin == SYNTHETIC_SEED
                ),
                "degraded": self.degraded,
                "degraded_reason": self.degraded_reason,
                "quarantine_path": self.quarantine_path,
            }
