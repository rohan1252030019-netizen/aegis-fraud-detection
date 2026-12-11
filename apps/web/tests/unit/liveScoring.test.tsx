import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

const mutateMock = vi.fn();

vi.mock("@/hooks/api", () => ({
  useMlModels: () => ({
    isLoading: false,
    isError: false,
    data: {
      ml_service_status: "ok",
      loaded_datasets: ["baf", "ieee_cis", "paysim", "ibm_aml"],
      models: [
        {
          dataset: "baf",
          model: "lightgbm",
          pr_auc: 0.145,
          roc_auc: 0.881,
          recall_at_1pct_fpr: 0.34,
          precision_at_1000: 0.25,
          f1: 0.28,
          ece: 0.012,
          prevalence: 0.011,
          status: "champion",
        },
      ],
      fairness_disparity: {
        dataset: "baf",
        group_gte_50_fpr: 0.0516,
        group_lt_50_fpr: 0.0146,
        summary: "BAF age >= 50 false positive rate is 5.16% vs 1.46% for age < 50.",
      },
      limitations:
        "PaySim and IBM AML are synthetic benchmarks; PaySim scores are inflated by a simulator artifact (full_drain_flag).",
    },
  }),
  useMlAlerts: () => ({
    isLoading: false,
    isError: false,
    data: {
      total: 1,
      limit: 10,
      offset: 0,
      items: [
        {
          id: "evt-1",
          dataset: "paysim",
          mode: "realtime",
          model_name: "xgboost",
          model_version: "paysim:xgboost:v1",
          score: 0.91,
          threshold: 0.5,
          flagged: true,
          risk_band: "CRITICAL",
          latency_ms: 14.2,
          top_reasons: [{ feature: "full_drain_flag", value: 1, shap_impact: 0.52 }],
          record_summary: { amount: 185000 },
          created_at: "2026-12-10T12:00:00Z",
        },
      ],
    },
  }),
  useMlReplaySamples: (dataset: string) => ({
    isLoading: false,
    data: {
      dataset,
      samples: [
        { transaction_id: "3000001", dataset, ground_truth_label: 1, amount: 489.5 },
        { transaction_id: "3000002", dataset, ground_truth_label: 0, amount: 25.0 },
      ],
    },
  }),
  useCreateCaseFromMlAlert: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useScoreMlEvent: () => ({
    mutate: mutateMock,
    isPending: false,
    isError: false,
    error: null as Error | null,
  }),
}));

import LiveScoringPage from "@/app/(dashboard)/live-scoring/page";
import { CrossDatasetBenchmarksPanel } from "@/components/ml/CrossDatasetBenchmarksPanel";
import { LiveMlAlertsPanel } from "@/components/ml/LiveMlAlertsPanel";

describe("Live ML Scoring & Dashboards", () => {
  it("switches scenario presets, submits a scoring request, and normalizes SHAP bars", () => {
    mutateMock.mockImplementation((_payload, opts) => {
      opts?.onSuccess?.({
        event_id: "evt-ui-1",
        score: 0.95,
        risk_band: "CRITICAL",
        threshold: 0.05,
        flagged: true,
        feature_completeness: 0.0,
        warning: "Single-record mode defaulted 10/10 history/graph features to 0 or training medians.",
        model_name: "lightgbm",
        model_version: "paysim/lightgbm:v2.1.0",
        dataset: "paysim",
        mode: "realtime",
        latency_ms: 12.0,
        created_at: "2026-12-11T00:00:00Z",
        top_reasons: [
          { feature: "full_drain_flag", value: 1, shap_impact: 3.0 },
          { feature: "oldbalanceDest", value: 0, shap_impact: -1.0 },
        ],
      });
    });

    render(<LiveScoringPage />);
    expect(screen.getByText(/Live ML Scoring/i)).toBeTruthy();

    fireEvent.click(screen.getByText(/Mobile Wallet \(PaySim\)/i));
    fireEvent.click(screen.getByRole("button", { name: /Score Event/i }));

    expect(mutateMock).toHaveBeenCalledTimes(1);
    expect(mutateMock.mock.calls[0][0].dataset).toBe("paysim");
    // Relative percentages: 3.0 / 4.0 = +75.0%, -1.0 / 4.0 = -25.0%
    expect(screen.getByText("+75.0%")).toBeTruthy();
    expect(screen.getByText("-25.0%")).toBeTruthy();
    // Raw SHAP value kept in tooltip
    expect(screen.getAllByTitle(/Raw SHAP: \+3\.00000/).length).toBeGreaterThanOrEqual(1);
    // Synthetic benchmark warning shown next to PaySim result
    expect(screen.getByText(/Synthetic Benchmark Warning:/i)).toBeTruthy();
    // Completeness warning shown when feature_completeness < 1.0
    expect(screen.getByText(/Partial Feature Completeness \(0%\)/i)).toBeTruthy();

    // Selecting IEEE-CIS defaults to Replay mode
    fireEvent.click(screen.getByText(/Card Payment \(IEEE-CIS\)/i));
    expect(screen.getByLabelText(/Select Test-Split Transaction/i)).toBeTruthy();
  });

  it("renders cross-dataset benchmark table, BAF disparity, and limitation banner", () => {
    render(<CrossDatasetBenchmarksPanel />);
    expect(screen.getByText(/5\.16%/)).toBeTruthy();
    expect(screen.getByText(/1\.46%/)).toBeTruthy();
    expect(screen.getByText(/full_drain_flag/i)).toBeTruthy();
    expect(screen.getByText(/0\.1450/)).toBeTruthy();
  });

  it("renders persisted ML alerts and opens SHAP detail modal", () => {
    render(<LiveMlAlertsPanel />);
    expect(screen.getByText("paysim")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Inspect/i }));
    expect(screen.getByText(/SHAP Feature Attributions/i)).toBeTruthy();
  });
});
