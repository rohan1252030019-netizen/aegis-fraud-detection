import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { CreateCaseAction } from "@/components/ml/CreateCaseAction";
import { MlCaseEvidencePanel } from "@/components/cases/MlCaseEvidencePanel";
import { EvidenceFusionPanel } from "@/components/cases/EvidenceFusionPanel";

vi.mock("@/hooks/api", () => ({
  useUpdateCase: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useGenerateCaseBriefing: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

it("renders exclusion reasons from completed investigations and accepts legacy layer names", () => {
  render(<EvidenceFusionPanel data={{
    account_id: "QA_ACCOUNT",
    risk_profile: { missing_layers: ["threat_memory"] },
    intelligence_v2: {
      excluded_layers: [
        { layer: "temporal_transformer", reason: "NOT_PROMOTED" },
        "contextual",
      ],
    },
  }} />);

  expect(screen.getByText("Temporal transformer · NOT_PROMOTED")).toBeTruthy();
  expect(screen.getByText("Contextual signals")).toBeTruthy();
  expect(screen.getByText("Threat memory · signal missing")).toBeTruthy();
});

describe("CreateCaseAction", () => {
  it("disables Create case when event is not flagged", () => {
    const onCreate = vi.fn();
    render(<CreateCaseAction flagged={false} onCreate={onCreate} />);
    const btn = screen.getByRole("button", { name: /create case/i });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
    expect(btn.getAttribute("title")).toMatch(/only flagged/i);
  });

  it("calls onCreate when flagged and not pending, and prevents double-submit when pending", () => {
    const onCreate = vi.fn();
    const { rerender } = render(<CreateCaseAction flagged={true} pending={false} onCreate={onCreate} />);
    const btn = screen.getByRole("button", { name: /create case/i });
    expect((btn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(btn);
    expect(onCreate).toHaveBeenCalledTimes(1);

    rerender(<CreateCaseAction flagged={true} pending={true} onCreate={onCreate} />);
    const creatingBtn = screen.getByRole("button", { name: /creating/i });
    expect((creatingBtn as HTMLButtonElement).disabled).toBe(true);
  });

  it("renders Open case link when caseId is present", () => {
    render(
      <CreateCaseAction
        flagged={true}
        caseId="abc-123"
        caseNumber="CASE-ML-IBM_AML-12345678"
        onCreate={vi.fn()}
      />,
    );
    const link = screen.getByRole("link", { name: /open case-ml-ibm_aml-12345678/i });
    expect(link.getAttribute("href")).toBe("/cases?case_id=abc-123");
  });
});

describe("MlCaseEvidencePanel", () => {
  it("renders ML score evidence, synthetic notice, replay label, and verification claims", () => {
    render(
      <MlCaseEvidencePanel
        caseItem={{
          id: "case-1",
          case_number: "CASE-ML-IBM_AML-001",
          title: "ML CRITICAL Alert (ibm_aml): score 0.9123",
          description: "Promoted from ML scored event",
          status: "OPEN",
          priority: "HIGH",
          final_decision: null,
          source: "ml_score",
          severity: "CRITICAL",
          assigned_to: "analyst@aegis.local",
          evidence_json: {
            kind: "ml_score",
            dataset: "ibm_aml",
            mode: "replay",
            model_version: "ibm_aml/lightgbm:v2.1.0",
            score: 0.9123,
            threshold: 0.08,
            is_replay: true,
            is_synthetic: true,
            synthetic_notice: "Synthetic benchmark notice: IBM AML Small is a synthetic benchmark.",
            top_reasons: [{ feature: "fan_out_count", shap_impact: 0.42 }],
          },
          notes_json: [{ text: "Reviewed ring", author: "investigator@aegis.local", created_at: "2026-12-11T00:00:00Z" }],
          briefing_json: {
            briefing: "Score: 0.9123 vs Threshold: 0.0800",
            provider: "deterministic_fallback",
            generated_at: "2026-12-11T00:00:00Z",
            verification: {
              is_grounded: true,
              overall_status: "VERIFIED",
              verified_count: 2,
              rejected_count: 0,
              claims: [{ claim: "score=0.9123", status: "VERIFIED", reason: "Matches stored ML score." }],
            },
          },
          created_at: "2026-12-11T00:00:00Z",
        }}
        onCaseUpdated={vi.fn()}
      />,
    );

    expect(screen.getAllByText(/ML Score/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Replay \/ Demo Data/i)).toBeTruthy();
    expect(screen.getByText(/Synthetic benchmark notice/i)).toBeTruthy();
    expect(screen.getByText(/fan_out_count/i)).toBeTruthy();
    expect(screen.getByText(/VERIFIED \(2 verified, 0 rejected\)/i)).toBeTruthy();
  });
});
