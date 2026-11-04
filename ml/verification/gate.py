"""
AEGIS - Verification Gate

Turns verification results into a dossier decision. A dossier is only
``VERIFIED`` when both the evidence assertions and the LLM narrative pass.
Anything else is capped so an unverified narrative can never carry a
high-confidence or high-risk label into an export.
"""
from __future__ import annotations

from typing import Any

from ml.fusion.evidence import UnifiedRiskProfile

NARRATIVE_WITHHELD_TEXT = (
    "[WITHHELD: investigative narrative failed evidence verification and must be "
    "regenerated from verified ledger citations.]"
)
MAX_UNVERIFIED_CONFIDENCE = 0.49
CAPPED_RISK_LEVEL = "ELEVATED"
CAPPED_CLASSIFICATION = "UNUSUAL"


def apply_verification_gate(
    profile: UnifiedRiskProfile,
    narrative_check: dict[str, Any],
    evidence_status: str,
    brief: dict[str, Any],
) -> dict[str, Any]:
    """Mutate the risk profile and brief in place, returning the gate decision."""
    evidence_verified = evidence_status == "VERIFIED"
    narrative_verified = bool(narrative_check.get("is_grounded"))

    if evidence_verified and narrative_verified:
        dossier_status = "VERIFIED"
    elif not narrative_verified or evidence_status == "REJECTED":
        dossier_status = "WITHHELD"
    else:
        dossier_status = "NEEDS_REVIEW"

    if not narrative_verified:
        brief["narrative"] = NARRATIVE_WITHHELD_TEXT
        brief["withheld"] = True
        brief["withheld_reason"] = "; ".join(narrative_check.get("failure_reasons", [])) or (
            "narrative did not pass evidence verification"
        )

    if dossier_status != "VERIFIED":
        profile.confidence = min(profile.confidence, MAX_UNVERIFIED_CONFIDENCE)
        profile.confidence_factors["verification_gate"] = 0.0
        if profile.risk_level in ("CRITICAL", "HIGH"):
            profile.risk_level = CAPPED_RISK_LEVEL
        if profile.classification in ("HIGH_RISK_CANDIDATE", "POTENTIAL_MULE"):
            profile.classification = CAPPED_CLASSIFICATION
        profile.confidence_explanation += (
            f" Verification gate: {dossier_status}. Confidence capped at "
            f"{int(MAX_UNVERIFIED_CONFIDENCE * 100)}% and risk label capped at "
            f"{CAPPED_RISK_LEVEL} until the dossier is verified."
        )
    else:
        profile.confidence_factors["verification_gate"] = 1.0

    return {
        "dossier_status": dossier_status,
        "evidence_status": evidence_status,
        "narrative_verified": narrative_verified,
        "narrative_status": narrative_check.get("verification_status"),
        "confidence": profile.confidence,
        "risk_level": profile.risk_level,
        "classification": profile.classification,
    }
