import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const mocks = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock("@/hooks/api", () => ({
  useAccountRiskHistory: (...args: unknown[]) => mocks.query(...args),
}));

import { AccountRiskHistoryPanel } from "@/components/accounts/AccountRiskHistoryPanel";

function query(data: unknown, overrides: Record<string, unknown> = {}) {
  return {
    data,
    isLoading: false,
    isError: false,
    isFetching: false,
    error: null as unknown,
    refetch: vi.fn(),
    ...overrides,
  };
}

const history = {
  org_id: "org-1",
  account_id: "ACC-1",
  account: {
    id: "id-1",
    account_id: "ACC-1",
    classification: "MULE_SUSPECT",
    risk_level: "HIGH",
    composite_risk_score: 82.5,
    individual_risk_score: 70,
    network_risk_score: 90,
    total_transactions: 12,
    total_sent: 1000,
    total_received: 500,
    is_watchlisted: false,
    first_seen: null as string | null,
    last_seen: null as string | null,
  },
  risk_timeline: [
    {
      timestamp: "2026-12-18T00:00:00Z",
      investigation_id: "inv-1",
      case_id: null as string | null,
      account_id: "ACC-1",
      composite_score: 82.5,
      risk_level: "HIGH",
      classification: "MULE_SUSPECT",
      risk_delta: 12.5,
    },
  ],
  alerts: [
    {
      id: "al-1",
      alert_type: "CONTINUOUS_ML_TRANSACTION_RISK",
      severity: "HIGH",
      status: "NEW",
      title: "Review alert for ACC-1",
      risk_score: 0.93,
      risk_level: "HIGH",
      created_at: "2026-12-18T00:00:00Z",
    },
  ],
  recent_transactions: [
    {
      transaction_id: "TX-1",
      sender_account_id: "ACC-1",
      receiver_account_id: "ACC-2",
      amount: 100,
      currency: "USD",
      direction: "OUT",
      is_flagged: true,
      risk_score: 0.93,
      risk_level: "HIGH",
      timestamp: "2026-12-18T00:00:00Z",
    },
  ],
  monitoring: {
    status: "OPERATIONAL",
    enabled: true,
    state: {
      entity_id: "ACC-1",
      monitoring_state: "SUSPICIOUS",
      composite_score: 75,
      risk_level: "HIGH",
      evidence_count: 1,
    },
    evidence: [
      {
        id: "ev-1",
        entity_type: "ACCOUNT",
        entity_id: "ACC-1",
        evidence_type: "TRANSFER",
        source: "mule_monitoring",
        summary: "Evidence row for ACC-1",
        occurred_at: "2026-12-18T00:00:00Z",
      },
    ],
  },
  continuous_ml: { status: "DISABLED", enabled: false, items: [] as Record<string, unknown>[] },
  insufficient_data: false,
  generated_at: "2026-12-18T00:00:00Z",
};

describe("AccountRiskHistoryPanel", () => {
  beforeEach(() => {
    mocks.query.mockReset();
    mocks.query.mockReturnValue(query(history));
  });

  it("renders persisted timeline, monitoring evidence, alerts and transactions", () => {
    render(<AccountRiskHistoryPanel accountId="ACC-1" onClose={() => undefined} />);
    expect(screen.getByText(/Account risk history · ACC-1/i)).toBeTruthy();
    expect(screen.getByText("SUSPICIOUS · score 75 · evidence 1")).toBeTruthy();
    expect(screen.getByText(/Evidence row for ACC-1/)).toBeTruthy();
    expect(screen.getByText(/Review alert for ACC-1/)).toBeTruthy();
    expect(screen.getByText("TX-1")).toBeTruthy();
    expect(screen.getByText(/delta \+12.5/)).toBeTruthy();
  });

  it("renders explicit empty and error states", () => {
    mocks.query.mockReturnValue(
      query({
        ...history,
        risk_timeline: [],
        alerts: [],
        recent_transactions: [],
        monitoring: { status: "DISABLED", enabled: false },
        insufficient_data: true,
      })
    );
    const { rerender } = render(
      <AccountRiskHistoryPanel accountId="ACC-1" onClose={() => undefined} />
    );
    expect(screen.getByText(/No persisted investigation history/i)).toBeTruthy();
    expect(screen.getByText(/Mule monitoring is disabled/i)).toBeTruthy();

    mocks.query.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      isFetching: false,
      error: { response: { data: { detail: "Risk history failed" } } },
      refetch: vi.fn(),
    });
    rerender(<AccountRiskHistoryPanel accountId="ACC-1" onClose={() => undefined} />);
    expect(screen.getByText("Risk history failed")).toBeTruthy();
  });
});
