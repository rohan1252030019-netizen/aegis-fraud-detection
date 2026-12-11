import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

const mutateBatchMock = vi.fn();

vi.mock("@/hooks/api", () => ({
  useMlSchema: (dataset: string) => ({
    isLoading: false,
    data: {
      dataset,
      required_columns: ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "nameDest", "oldbalanceDest"],
      numeric_required: ["step", "amount", "oldbalanceOrg", "oldbalanceDest"],
      label_columns: ["isFraud"],
      time_column: "step",
      entity_column: "nameOrig",
      max_file_bytes: 52428800,
      max_rows: 500000,
      sample_row: {},
    },
  }),
  useScoreBatchCsv: () => ({
    mutate: mutateBatchMock,
    isPending: false,
    isError: false,
    error: null as Error | null,
  }),
}));

import BatchScoringPage from "@/app/(dashboard)/batch-scoring/page";

describe("BatchScoringPage", () => {
  it("renders standing synthetic warning and submits batch scoring", () => {
    mutateBatchMock.mockImplementation((_payload, opts) => {
      opts?.onSuccess?.({
        summary: {
          dataset: "paysim",
          model_name: "lightgbm",
          model_version: "paysim/lightgbm:v2.1.0",
          row_count: 100,
          flagged_count: 12,
          threshold: 0.05,
          mean_completeness: 0.85,
          null_rates: {},
          score_histogram: [{ bin: "0.0-0.1", count: 88 }, { bin: "0.9-1.0", count: 12 }],
          drift: { status: "HIGH", max_psi: 0.42, top_drifted: [] },
          metrics: {
            label_column: "isFraud",
            prevalence: 0.12,
            pr_auc: 0.99,
            roc_auc: 0.999,
            recall_at_1pct_fpr: 1.0,
            precision_at_threshold: 1.0,
            recall_at_threshold: 1.0,
          },
          warnings: ["High feature drift detected (max PSI=0.42 >= 0.25); results may be unreliable for this data."],
        },
        top_flagged_rows: [
          {
            row_index: 3,
            score: 0.998,
            risk_band: "CRITICAL",
            flagged: true,
            feature_completeness: 1.0,
            top_reasons: [{ feature: "full_drain_flag", value: 1, shap_impact: 12.4 }],
          },
        ],
        scored_csv: "step,score,risk_band,flagged\n1,0.998,CRITICAL,True\n",
      });
    });

    render(<BatchScoringPage />);
    expect(screen.getByText(/Generalization & Synthetic Data Warning:/i)).toBeTruthy();

    const fileInput = screen.getByLabelText(/Upload CSV file/i);
    const csvFile = new File(["step,type,amount\n1,TRANSFER,100\n"], "sample.csv", { type: "text/csv" });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });

    fireEvent.click(screen.getByRole("button", { name: /Run Batch Scoring/i }));
    expect(mutateBatchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Download Scored CSV/i)).toBeTruthy();
    expect(screen.getByText(/HIGH \(PSI 0\.42\)/i)).toBeTruthy();
    expect(screen.getByText(/#3/)).toBeTruthy();
  });
});
