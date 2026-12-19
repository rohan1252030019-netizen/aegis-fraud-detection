import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const mocks = vi.hoisted(() => ({
  snapshot: vi.fn(),
  timeline: vi.fn(),
  stream: vi.fn(),
  streamState: { state: "idle", error: null as string | null },
  demoMode: false,
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    isDemoMode: () => mocks.demoMode,
  };
});

vi.mock("@/hooks/api", () => ({
  useLiveMonitoringSnapshot: (...args: unknown[]) => mocks.snapshot(...args),
  useLiveEntityTimeline: (...args: unknown[]) => mocks.timeline(...args),
}));

vi.mock("@/hooks/useLiveMonitoringStream", () => ({
  useLiveMonitoringStream: (...args: unknown[]) => {
    mocks.stream(...args);
    return mocks.streamState;
  },
}));

import LiveMonitoringPage from "@/app/(dashboard)/live-monitoring/page";

function baseSnapshot(overrides: Record<string, unknown> = {}) {
  const now = new Date().toISOString();
  return {
    enabled: true,
    status: "OPERATIONAL",
    org_id: "org-1",
    generated_at: now,
    stale_after_seconds: 15,
    last_event_at: now,
    last_published_at: now,
    consumer_lag_seconds: 1.25,
    outbox: {
      status: "OPERATIONAL",
      pending: 0,
      processing: 0,
      published: 2,
      dead_letter: 0,
      failed: 0,
      consumer_enabled: true,
      delivery_semantics: "at-least-once",
    },
    monitoring: { status: "OPERATIONAL", counts: {}, active_leases: 0 },
    events: [
      {
        event_id: "ev-1",
        event_type: "transaction.ingested",
        event_version: 1,
        aggregate_type: "account",
        aggregate_id: "ACC-1",
        producer: "xrpl",
        status: "PUBLISHED",
        occurred_at: now,
        created_at: now,
        published_at: now,
        attempts: 0,
        summary: {
          transaction_id: "TX-LIVE-1",
          amount: 125.5,
          source: "xrpl",
        },
      },
    ],
    evidence: [
      {
        id: "m-1",
        org_id: "org-1",
        entity_type: "ACCOUNT",
        entity_id: "ACC-1",
        evidence_type: "TRANSFER",
        source: "mule_monitoring",
        summary: "Evidence row for ACC-1",
        occurred_at: now,
        created_at: now,
      },
    ],
    empty: false,
    ...overrides,
  };
}

function queryResult(data: unknown, overrides: Record<string, unknown> = {}) {
  const base: {
    data: unknown;
    isLoading: boolean;
    isError: boolean;
    isFetching: boolean;
    error: unknown;
    refetch: ReturnType<typeof vi.fn>;
  } = {
    data,
    isLoading: false,
    isError: false,
    isFetching: false,
    error: null,
    refetch: vi.fn(),
  };
  return { ...base, ...overrides };
}

describe("Live Monitoring page", () => {
  beforeEach(() => {
    mocks.snapshot.mockReset();
    mocks.timeline.mockReset();
    mocks.stream.mockReset();
    mocks.demoMode = false;
    mocks.streamState = { state: "idle", error: null };
    mocks.snapshot.mockReturnValue(queryResult(baseSnapshot()));
    mocks.timeline.mockReturnValue(queryResult(undefined));
  });

  it("shows an explicit disabled state and never opens the stream", () => {
    mocks.snapshot.mockReturnValue(
      queryResult(
        baseSnapshot({
          enabled: false,
          status: "DISABLED",
          reason: "LIVE_MONITORING_ENABLED=false",
          events: [],
          evidence: [],
          empty: true,
        })
      )
    );

    render(<LiveMonitoringPage />);

    expect(screen.getByText(/Live monitoring is disabled/i)).toBeTruthy();
    expect(screen.getAllByText(/LIVE_MONITORING_ENABLED=false/i).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Recent tenant events/i)).toBeNull();
    expect(mocks.stream.mock.calls[0][0]).toBe(false);
  });

  it("renders tenant snapshot events, evidence, outbox health and stream status", () => {
    mocks.streamState = {
      state: "streaming",
      error: null,
    };

    render(<LiveMonitoringPage />);

    expect(screen.getAllByText("OPERATIONAL").length).toBeGreaterThan(0);
    expect(screen.getByText("transaction.ingested")).toBeTruthy();
    expect(screen.getByText(/TX-LIVE-1/)).toBeTruthy();
    expect(screen.getAllByText(/ACC-1/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Evidence row for ACC-1/)).toBeTruthy();
    expect(screen.getByText(/SSE connected/)).toBeTruthy();
    expect(screen.getByText(/1\.3s/)).toBeTruthy();
    expect(screen.getByText(/Outbox status/i)).toBeTruthy();
    expect(mocks.stream.mock.calls[0][0]).toBe(true);
  });

  it("marks an aged snapshot as stale and surfaces stream errors", async () => {
    const old = new Date(Date.now() - 120_000).toISOString();
    mocks.snapshot.mockReturnValue(
      queryResult(baseSnapshot({ generated_at: old, stale_after_seconds: 15 }))
    );
    mocks.streamState = {
      state: "reconnecting",
      error: "Live stream reported an error (RuntimeError).",
    };

    render(<LiveMonitoringPage />);

    await waitFor(
      () => {
        expect(screen.getByText(/Snapshot is stale/i)).toBeTruthy();
      },
      { timeout: 2500 }
    );
    expect(screen.getByText(/Reconnecting \(polling fallback active\)/i)).toBeTruthy();
    expect(screen.getByText(/RuntimeError/)).toBeTruthy();
  });

  it("renders an empty tenant honestly and an API error detail", () => {
    mocks.snapshot.mockReturnValue(
      queryResult(baseSnapshot({ events: [], evidence: [], empty: true }))
    );
    const { rerender } = render(<LiveMonitoringPage />);
    expect(screen.getByText(/No events recorded for this tenant yet/i)).toBeTruthy();
    expect(screen.getByText(/No monitoring evidence recorded yet/i)).toBeTruthy();

    mocks.snapshot.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      isFetching: false,
      error: { response: { data: { detail: "Live snapshot backend unavailable" } } },
      refetch: vi.fn(),
    });
    rerender(<LiveMonitoringPage />);
    expect(screen.getByText("Live snapshot backend unavailable")).toBeTruthy();
  });

  it("loads an entity timeline after submitting the entity lookup", async () => {
    mocks.timeline.mockImplementation((entityId: string, enabled: boolean) => {
      if (!entityId || !enabled) {
        return queryResult(undefined);
      }
      return queryResult({
        org_id: "org-1",
        entity_id: entityId,
        generated_at: new Date().toISOString(),
        events: [
          {
            ...baseSnapshot().events[0],
            event_id: "ev-timeline",
            summary: { transaction_id: "TX-TIMELINE-9" },
          },
        ],
        evidence: [
          {
            ...baseSnapshot().evidence[0],
            id: "m-timeline",
            evidence_type: "ALERT",
            summary: "Timeline evidence for ACC-1",
          },
        ],
        empty: false,
      });
    });

    render(<LiveMonitoringPage />);
    fireEvent.change(screen.getByLabelText("Entity ID"), {
      target: { value: "ACC-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Load timeline/i }));

    await waitFor(() => {
      expect(screen.getByText(/TX-TIMELINE-9/)).toBeTruthy();
    });
    expect(screen.getByText(/Timeline evidence for ACC-1/)).toBeTruthy();
    const lastCall = mocks.timeline.mock.calls[mocks.timeline.mock.calls.length - 1];
    expect(lastCall[0]).toBe("ACC-1");
    expect(lastCall[1]).toBe(true);
  });

  it("shows an empty entity timeline and timeline API errors explicitly", async () => {
    mocks.timeline.mockImplementation((entityId: string) => {
      if (!entityId) return queryResult(undefined);
      return queryResult({
        org_id: "org-1",
        entity_id: entityId,
        generated_at: new Date().toISOString(),
        events: [],
        evidence: [],
        empty: true,
      });
    });

    const { rerender } = render(<LiveMonitoringPage />);
    fireEvent.change(screen.getByLabelText("Entity ID"), {
      target: { value: "ACC-NOPE" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Load timeline/i }));
    await waitFor(() => {
      expect(screen.getByText(/No events or evidence for this entity/i)).toBeTruthy();
    });

    mocks.timeline.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      isFetching: false,
      error: { response: { data: { detail: "Timeline failed" } } },
    });
    mocks.snapshot.mockReturnValue(queryResult(baseSnapshot()));
    rerender(<LiveMonitoringPage />);
    expect(screen.getByText("Timeline failed")).toBeTruthy();
  });

  it("suppresses live queries and shows a demo-mode notice", () => {
    mocks.demoMode = true;
    mocks.snapshot.mockReturnValue(queryResult(undefined, { isLoading: false }));
    render(<LiveMonitoringPage />);
    expect(screen.getByText(/Demo mode is enabled/i)).toBeTruthy();
    expect(screen.getByText(/no synthetic live telemetry is shown/i)).toBeTruthy();
    expect(mocks.snapshot.mock.calls[0][0]).toBe(false);
    expect(mocks.stream.mock.calls[0][0]).toBe(false);
  });
});
