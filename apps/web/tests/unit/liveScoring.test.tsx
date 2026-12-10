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
  it("switches scenario presets and submits a scoring request", () => {
    render(<LiveScoringPage />);
    expect(screen.getByText(/Live ML Scoring/i)).toBeTruthy();

    fireEvent.click(screen.getByText(/Mobile Wallet \(PaySim\)/i));
    fireEvent.click(screen.getByRole("button", { name: /Score Event/i }));

    expect(mutateMock).toHaveBeenCalledTimes(1);
    expect(mutateMock.mock.calls[0][0].dataset).toBe("paysim");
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
