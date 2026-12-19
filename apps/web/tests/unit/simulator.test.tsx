import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  runs: vi.fn(),
  startMutate: vi.fn(),
  actionMutate: vi.fn(),
  demoMode: false,
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, isDemoMode: () => mocks.demoMode };
});

vi.mock("@/hooks/api", () => ({
  useSimulatorStatus: (...args: unknown[]) => mocks.status(...args),
  useSimulatorRuns: (...args: unknown[]) => mocks.runs(...args),
  useStartSimulatorRun: () => ({ mutate: mocks.startMutate, isPending: false }),
  useSimulatorAction: () => ({ mutate: mocks.actionMutate, isPending: false }),
}));

import SimulatorPage from "@/app/(dashboard)/simulator/page";

const statusData = {
  org_id: "org-1",
  status: "OPERATIONAL",
  enabled: true,
  unified_ingestion_enabled: true,
  scheduler_enabled: false,
  tick_interval_seconds: 5,
  max_batch_per_tick: 100,
  backpressure_limit_reached: 0,
  counts: { RUNNING: 1 },
  modes: ["historical", "accelerated", "synthetic", "continuous"],
  data_notice: "Simulator data is synthetic/replay only and never live customer evidence.",
};

const run = {
  id: "run-1",
  org_id: "org-1",
  name: "demo-sim",
  mode: "continuous",
  status: "RUNNING",
  source: "simulator/continuous",
  tps: 5,
  speed: 1,
  batch_size: 10,
  total_events: 50,
  emitted_events: 10,
  cursor: 10,
  created_at: "2026-12-18T00:00:00Z",
};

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

describe("Simulator page", () => {
  beforeEach(() => {
    mocks.status.mockReset();
    mocks.runs.mockReset();
    mocks.startMutate.mockReset();
    mocks.actionMutate.mockReset();
    mocks.demoMode = false;
    mocks.status.mockReturnValue(query(statusData));
    mocks.runs.mockReturnValue(query({ items: [run] }));
  });

  it("renders status, synthetic notice and active run controls", () => {
    render(<SimulatorPage />);
    expect(screen.getAllByText(/Simulator data is synthetic/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Run counts/i)).toBeTruthy();
    expect(screen.getByText("demo-sim")).toBeTruthy();
    expect(screen.getByText("RUNNING")).toBeTruthy();
    expect(screen.getByText(/emitted/i)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Tick now/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Pause/i })).toBeTruthy();
  });

  it("submits a new simulator run using parsed numeric controls", () => {
    mocks.startMutate.mockImplementation((_payload, opts) => opts?.onSuccess?.());
    render(<SimulatorPage />);
    fireEvent.click(screen.getByRole("button", { name: /Start run/i }));
    expect(mocks.startMutate).toHaveBeenCalledTimes(1);
    const payload = mocks.startMutate.mock.calls[0][0];
    expect(payload).toMatchObject({
      name: "dashboard-sim",
      mode: "continuous",
      tps: 5,
      speed: 1,
      batch_size: 10,
      total_events: 50,
    });
  });

  it("ticks and updates controls through the action mutation", () => {
    mocks.actionMutate.mockImplementation((_payload, opts) =>
      opts?.onSuccess?.({ ticked: true, status: "RUNNING" })
    );
    render(<SimulatorPage />);
    fireEvent.click(screen.getByRole("button", { name: /Tick now/i }));
    expect(mocks.actionMutate.mock.calls[0][0]).toEqual({
      runId: "run-1",
      action: "tick",
    });

    fireEvent.change(screen.getByLabelText(/TPS for demo-sim/i), {
      target: { value: "12" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Apply controls/i }));
    expect(mocks.actionMutate.mock.calls[1][0]).toEqual({
      runId: "run-1",
      action: "controls",
      controls: { tps: 12, batch_size: 10 },
    });
  });

  it("shows disabled unavailable state and API errors explicitly", () => {
    mocks.status.mockReturnValue(
      query({ ...statusData, status: "DISABLED", enabled: false })
    );
    const { rerender } = render(<SimulatorPage />);
    expect(screen.getAllByText("DISABLED").length).toBeGreaterThan(0);
    expect(screen.getByText(/enabled false/i)).toBeTruthy();

    mocks.status.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      isFetching: false,
      error: { response: { data: { detail: "Simulator backend unavailable" } } },
      refetch: vi.fn(),
    });
    rerender(<SimulatorPage />);
    expect(screen.getByText("Simulator backend unavailable")).toBeTruthy();
  });

  it("does not call the backend or fabricate runs in demo mode", () => {
    mocks.demoMode = true;
    mocks.status.mockReturnValue(query(undefined));
    mocks.runs.mockReturnValue(query(undefined));
    render(<SimulatorPage />);
    expect(screen.getByText(/Demo mode is enabled/i)).toBeTruthy();
    expect(screen.getByText(/no simulator runs are started or fabricated/i)).toBeTruthy();
    expect(mocks.status.mock.calls[0][0]).toBe(false);
    expect(mocks.runs.mock.calls[0][0]).toBe(false);
  });
});
