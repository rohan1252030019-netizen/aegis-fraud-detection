import { describe, expect, it } from "vitest";
import {
  ALERT_SEVERITIES,
  EVIDENCE_STATES,
  RISK_FILTER_TIERS,
  evidenceState,
  isAbstain,
  layerLabel,
  normalizeRiskTier,
  riskMeta,
  severityMeta,
} from "@/lib/risk";

describe("risk tiers", () => {
  it("keeps the backend risk vocabulary", () => {
    expect(RISK_FILTER_TIERS).toEqual(["CRITICAL", "HIGH", "ELEVATED", "MODERATE", "LOW"]);
  });

  it("maps legacy alert-style MEDIUM to the MODERATE risk tier", () => {
    expect(normalizeRiskTier("MEDIUM")).toBe("MODERATE");
  });

  it("treats a missing risk level as UNKNOWN, never LOW", () => {
    expect(normalizeRiskTier(undefined)).toBe("UNKNOWN");
    expect(normalizeRiskTier(null)).toBe("UNKNOWN");
    expect(normalizeRiskTier("")).toBe("UNKNOWN");
  });

  it("recognises the abstention state", () => {
    expect(isAbstain("ABSTAIN_HUMAN_REVIEW")).toBe(true);
    expect(isAbstain("abstain_human_review")).toBe(true);
    expect(isAbstain("HIGH")).toBe(false);
  });

  it("flags only the abstention state as a mandatory human-review state", () => {
    expect(riskMeta("ABSTAIN_HUMAN_REVIEW").requiresHumanReview).toBe(true);
    expect(riskMeta("CRITICAL").requiresHumanReview).toBe(false);
    expect(riskMeta("LOW").requiresHumanReview).toBe(false);
  });

  it("never resolves an unknown tier to a green/low badge", () => {
    expect(riskMeta("NOT_A_TIER").tier).toBe("UNKNOWN");
  });
});

describe("alert severities", () => {
  it("uses MEDIUM (not MODERATE) for alerts", () => {
    expect(ALERT_SEVERITIES).toEqual(["CRITICAL", "HIGH", "MEDIUM", "LOW"]);
    expect(severityMeta("MEDIUM").severity).toBe("MEDIUM");
  });

  it("treats an absent severity as UNKNOWN", () => {
    expect(severityMeta(undefined).severity).toBe("UNKNOWN");
  });
});

describe("evidence states", () => {
  it("labels a missing signal as MISSING, not zero risk", () => {
    const state = evidenceState(undefined);
    expect(state).toBe(EVIDENCE_STATES.MISSING);
    expect(state.isMissing).toBe(true);
    expect(state.label).toMatch(/signal missing/i);
  });

  it("does not throw on an unrecognised evidence state", () => {
    expect(evidenceState("SOMETHING_NEW").label).toBe("Signal missing");
  });
});

describe("layer labels", () => {
  it("humanises known and unknown layers", () => {
    expect(layerLabel("graph_intelligence_v2")).toBe("Graph Intelligence V2");
    expect(layerLabel("custom_layer")).toBe("custom layer");
  });
});
