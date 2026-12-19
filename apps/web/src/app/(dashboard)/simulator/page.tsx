"use client";

import React, { useMemo, useState } from "react";
import { AlertTriangle, ChevronDown, Info, Pause, Play, RefreshCw, RotateCcw, Square, StepForward } from "lucide-react";
import {
  useSimulatorAction,
  useSimulatorRuns,
  useSimulatorStatus,
  useStartSimulatorRun,
} from "@/hooks/api";
import { formatApiDetail, getErrorMessage, isDemoMode } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusBadge } from "@/components/ui/status-badge";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { TechnicalDetails } from "@/components/ui/technical-details";
import type { SimulatorRun } from "@/types/api";

function apiErrorText(error: unknown): string {
  const detail = (
    error as { response?: { data?: { detail?: unknown } } } | null
  )?.response?.data?.detail;
  const formatted = formatApiDetail(detail);
  if (formatted) return formatted;
  return getErrorMessage(error);
}

function formatSimTime(value: string | null | undefined): string {
  if (!value) return "Not reported";
  return formatDateTime(value);
}

function RunRow({
  run,
  busy,
  onAction,
  onControls,
}: {
  run: SimulatorRun;
  busy: boolean;
  onAction: (runId: string, action: "pause" | "resume" | "stop" | "tick") => void;
  onControls: (runId: string, controls: { tps?: number; speed?: number; batch_size?: number }) => void;
}) {
  const [tps, setTps] = useState(String(run.tps ?? ""));
  const [batch, setBatch] = useState(String(run.batch_size ?? ""));
  const total = run.total_events ?? null;
  const emitted = Number(run.emitted_events ?? 0);
  const pct = total && total > 0 ? Math.min(100, Math.round((emitted / total) * 100)) : null;

  return (
    <li className="rounded-xl border border-border bg-card p-4 shadow-xs">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="truncate text-sm font-semibold text-foreground">{run.name}</p>
            <StatusBadge
              status={run.status}
              tone={run.status === "RUNNING" ? "ok" : run.status === "PAUSED" ? "warn" : run.status === "FAILED" ? "bad" : "unknown"}
            />
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {run.mode} simulation · {run.source || "simulator"} · created {formatSimTime(run.created_at)}
          </p>
        </div>
        <span className="shrink-0 tabular text-xs text-muted-foreground">
          emitted <strong className="font-semibold text-foreground">{emitted}</strong>
          {total !== null ? ` / ${total}` : " (open-ended)"}
        </span>
      </div>

      <div className="mt-3">
        <div
          className="h-2 w-full overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={total ?? undefined}
          aria-valuenow={total ? Math.min(emitted, total) : undefined}
          aria-label={pct !== null ? `${run.name} progress ${pct}%` : `${run.name} open-ended progress`}
        >
          <div
            className={`h-full rounded-full ${run.status === "FAILED" ? "bg-danger" : run.status === "STOPPED" ? "bg-muted-foreground/50" : "bg-primary"}`}
            style={{ width: pct !== null ? `${pct}%` : emitted > 0 ? "15%" : "0%" }}
          />
        </div>
        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>
            {pct !== null ? `${pct}% complete` : "Open-ended run"} · cursor {run.cursor ?? 0}
          </span>
          <span>
            TPS {run.tps ?? "—"} · speed {run.speed ?? "—"} · batch {run.batch_size ?? "—"}
          </span>
        </div>
      </div>

      {run.last_error && (
        <p className="mt-3 flex items-start gap-1.5 rounded-lg border border-danger/25 bg-danger/10 px-3 py-2 text-xs text-danger">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Last error: {run.last_error}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {run.status === "RUNNING" && (
          <>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => onAction(run.id, "tick")} className="gap-1.5">
              <StepForward className="h-3.5 w-3.5" aria-hidden="true" />
              Tick now
            </Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => onAction(run.id, "pause")} className="gap-1.5">
              <Pause className="h-3.5 w-3.5" aria-hidden="true" />
              Pause
            </Button>
          </>
        )}
        {(run.status === "PAUSED" || run.status === "FAILED") && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => onAction(run.id, "resume")} className="gap-1.5">
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Resume from checkpoint
          </Button>
        )}
        {["RUNNING", "PAUSED", "FAILED"].includes(run.status) && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => onAction(run.id, "stop")} className="gap-1.5">
            <Square className="h-3.5 w-3.5" aria-hidden="true" />
            Stop
          </Button>
        )}
      </div>

      {!["STOPPED", "COMPLETED"].includes(run.status) && (
        <div className="mt-3 grid gap-3 rounded-lg border border-border bg-muted/30 p-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <label className="space-y-1.5 text-xs">
            <span className="block font-medium text-muted-foreground">Transactions per second</span>
            <Input
              aria-label={`TPS for ${run.name}`}
              type="number"
              min="0.1"
              step="0.1"
              value={tps}
              onChange={(event) => setTps(event.target.value)}
              className="h-9 text-sm"
            />
          </label>
          <label className="space-y-1.5 text-xs">
            <span className="block font-medium text-muted-foreground">Batch size</span>
            <Input
              aria-label={`Batch size for ${run.name}`}
              type="number"
              min="1"
              step="1"
              value={batch}
              onChange={(event) => setBatch(event.target.value)}
              className="h-9 text-sm"
            />
          </label>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              const parsedTps = Number(tps);
              const parsedBatch = Number(batch);
              onControls(run.id, {
                tps: Number.isFinite(parsedTps) && parsedTps > 0 ? parsedTps : undefined,
                batch_size: Number.isFinite(parsedBatch) && parsedBatch >= 1 ? parsedBatch : undefined,
              });
            }}
          >
            Apply controls
          </Button>
        </div>
      )}
    </li>
  );
}

export default function SimulatorPage() {
  const demoMode = isDemoMode();
  const statusQuery = useSimulatorStatus(!demoMode);
  const runsQuery = useSimulatorRuns(!demoMode);
  const startRun = useStartSimulatorRun();
  const action = useSimulatorAction();

  const [name, setName] = useState("dashboard-sim");
  const [mode, setMode] = useState("continuous");
  const [tps, setTps] = useState("5");
  const [speed, setSpeed] = useState("1");
  const [batchSize, setBatchSize] = useState("10");
  const [totalEvents, setTotalEvents] = useState("50");
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [lastAction, setLastAction] = useState<string | null>(null);

  const status = statusQuery.data;
  const runs = useMemo(() => runsQuery.data?.items ?? [], [runsQuery.data]);
  const busy = action.isPending || startRun.isPending;

  const errorText = demoMode
    ? null
    : statusQuery.isError
      ? apiErrorText(statusQuery.error)
      : runsQuery.isError
        ? apiErrorText(runsQuery.error)
        : actionError;

  function submitStart(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);
    setActionError(null);
    const parsedTps = Number(tps);
    const parsedSpeed = Number(speed);
    const parsedBatch = Number(batchSize);
    const parsedTotal = Number(totalEvents);
    if (!name.trim()) {
      setFormError("Run name is required.");
      return;
    }
    if (!Number.isFinite(parsedTps) || parsedTps <= 0) {
      setFormError("Transactions per second must be greater than zero.");
      return;
    }
    if (!Number.isFinite(parsedSpeed) || parsedSpeed <= 0) {
      setFormError("Speed must be greater than zero.");
      return;
    }
    if (!Number.isFinite(parsedBatch) || parsedBatch < 1) {
      setFormError("Batch size must be at least 1.");
      return;
    }
    startRun.mutate(
      {
        name: name.trim(),
        mode,
        tps: parsedTps,
        speed: parsedSpeed,
        batch_size: parsedBatch,
        total_events: Number.isFinite(parsedTotal) && parsedTotal >= 0 ? parsedTotal : undefined,
      },
      {
        onSuccess: () => setLastAction("Simulation started. Activity is synthetic and marked accordingly."),
        onError: (error) => setFormError(apiErrorText(error)),
      }
    );
  }

  function runAction(runId: string, kind: "pause" | "resume" | "stop" | "tick") {
    setActionError(null);
    action.mutate(
      { runId, action: kind },
      {
        onSuccess: (data) => {
          const ticked =
            "ticked" in data && typeof (data as { ticked?: boolean }).ticked === "boolean"
              ? (data as { ticked: boolean }).ticked
              : null;
          setLastAction(
            ticked == null
              ? `Simulation action "${kind}" applied.`
              : `Tick ${ticked ? "emitted a bounded batch" : "did not run"} (${(data as { status?: string }).status ?? "unknown"}).`
          );
        },
        onError: (error) => setActionError(apiErrorText(error)),
      }
    );
  }

  function updateControls(runId: string, controls: { tps?: number; speed?: number; batch_size?: number }) {
    setActionError(null);
    action.mutate(
      { runId, action: "controls", controls },
      {
        onSuccess: () => setLastAction("Simulation controls updated."),
        onError: (error) => setActionError(apiErrorText(error)),
      }
    );
  }

  const overallStatus = demoMode
    ? "DEMO MODE"
    : statusQuery.isLoading && !status
      ? "CHECKING"
      : status?.status ?? (statusQuery.isError ? "UNAVAILABLE" : "WAITING");

  return (
    <div className="space-y-6">
      <PageHeader
        title="Streaming Simulator"
        description="Run controlled synthetic simulations through unified ingestion, monitor progress and pause, resume or stop runs. Simulated activity is always labeled and never replaces real customer evidence."
        badge={
          <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 font-mono text-xs font-medium text-muted-foreground">
            {overallStatus}
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void statusQuery.refetch();
            void runsQuery.refetch();
          }}
          disabled={demoMode || statusQuery.isFetching || runsQuery.isFetching}
          className="gap-2"
        >
          <RefreshCw className={`h-4 w-4 ${statusQuery.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </Button>
      </PageHeader>

      {demoMode && (
        <div className="flex items-start gap-2.5 rounded-xl border border-warning/25 bg-warning/10 p-4 text-sm">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
          <span>
            Demo mode is enabled. Simulator controls require a real backend connection; no simulator runs are started or fabricated in demo mode.
          </span>
        </div>
      )}

      {status?.data_notice && !demoMode && (
        <div className="flex items-start gap-2.5 rounded-xl border border-info/25 bg-info/10 p-4 text-sm">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-info" aria-hidden="true" />
          <span>{status.data_notice}</span>
        </div>
      )}

      {errorText && <ErrorState title="Simulator request failed" message={errorText} />}

      {lastAction && (
        <p className="rounded-lg border border-success/25 bg-success/10 px-3.5 py-2.5 text-[13px] text-success" role="status">
          {lastAction}
        </p>
      )}

      {statusQuery.isLoading && !status && <Skeleton className="h-36 w-full" />}

      {status && (
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle>Simulator status</CardTitle>
                <CardDescription>{status.data_notice}</CardDescription>
              </div>
              <StatusBadge status={status.status} />
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <p className="text-xs text-muted-foreground">
              {status.status} · enabled {String(status.enabled)} · unified ingestion{" "}
              {String(status.unified_ingestion_enabled)} · scheduler {String(status.scheduler_enabled)} · max batch{" "}
              {status.max_batch_per_tick}
            </p>
            <dl className="grid gap-4 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-muted-foreground">Run counts</dt>
                <dd className="mt-1 font-medium text-foreground">
                  {Object.keys(status.counts ?? {}).length
                    ? Object.entries(status.counts)
                        .map(([key, value]) => `${key} ${value}`)
                        .join(" · ")
                    : "None yet"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Backpressure limit reached</dt>
                <dd className="tabular mt-1 font-medium text-foreground">{status.backpressure_limit_reached}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Available modes</dt>
                <dd className="mt-1 font-medium capitalize text-foreground">{(status.modes ?? []).join(", ")}</dd>
              </div>
            </dl>
            <TechnicalDetails summary="Simulator runtime details">
              <div className="space-y-1">
                <p>org_id: <span className="text-foreground">{status.org_id}</span></p>
                <p>tick_interval_seconds: <span className="text-foreground">{status.tick_interval_seconds}</span></p>
                <p>scheduler_enabled: <span className="text-foreground">{String(status.scheduler_enabled)}</span></p>
              </div>
            </TechnicalDetails>
          </CardContent>
        </Card>
      )}

      <div className="grid gap-6 xl:grid-cols-5">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>Start a simulation</CardTitle>
            <CardDescription>
              1. Choose a mode · 2. Set the rate · 3. Start · 4. Monitor progress · 5. Pause, resume or stop.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submitStart} className="space-y-4">
              {formError && (
                <p role="alert" className="rounded-lg border border-danger/25 bg-danger/10 px-3.5 py-2.5 text-xs text-danger">
                  {formError}
                </p>
              )}

              <div className="space-y-1.5">
                <label htmlFor="sim-name" className="block text-[13px] font-medium text-foreground">
                  Name
                </label>
                <Input
                  id="sim-name"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  disabled={demoMode}
                  placeholder="e.g. morning-volume-test"
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <Select
                  label="Simulation mode"
                  aria-label="Simulator mode"
                  value={mode}
                  onChange={(event) => setMode(event.target.value)}
                  disabled={demoMode}
                >
                  {["continuous", "synthetic", "historical", "accelerated"].map((item) => (
                    <option key={item} value={item}>
                      {item.charAt(0).toUpperCase() + item.slice(1)}
                    </option>
                  ))}
                </Select>
                <div className="space-y-1.5">
                  <label htmlFor="sim-total" className="block text-[13px] font-medium text-foreground">
                    Total events
                  </label>
                  <Input
                    id="sim-total"
                    type="number"
                    min="0"
                    value={totalEvents}
                    onChange={(event) => setTotalEvents(event.target.value)}
                    disabled={demoMode}
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label htmlFor="sim-tps" className="block text-[13px] font-medium text-foreground">
                  Transactions per second
                </label>
                <Input
                  id="sim-tps"
                  type="number"
                  min="0.1"
                  step="0.1"
                  value={tps}
                  onChange={(event) => setTps(event.target.value)}
                  disabled={demoMode}
                />
              </div>

              <details open className="rounded-lg border border-border bg-muted/30">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3.5 py-2.5 text-[13px] font-medium text-foreground [&::-webkit-details-marker]:hidden">
                  Advanced configuration
                  <ChevronDown className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                </summary>
                <div className="grid gap-3 border-t border-border p-3.5 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label htmlFor="sim-speed" className="block text-xs font-medium text-muted-foreground">
                      Speed multiplier
                    </label>
                    <Input
                      id="sim-speed"
                      type="number"
                      min="0.1"
                      step="0.1"
                      value={speed}
                      onChange={(event) => setSpeed(event.target.value)}
                      disabled={demoMode}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label htmlFor="sim-batch" className="block text-xs font-medium text-muted-foreground">
                      Batch size
                    </label>
                    <Input
                      id="sim-batch"
                      type="number"
                      min="1"
                      step="1"
                      value={batchSize}
                      onChange={(event) => setBatchSize(event.target.value)}
                      disabled={demoMode}
                    />
                  </div>
                </div>
              </details>

              <Button type="submit" disabled={demoMode || busy} loading={startRun.isPending} className="w-full gap-2">
                <Play className="h-4 w-4" aria-hidden="true" />
                Start run
              </Button>
              <p className="text-xs leading-5 text-muted-foreground">
                Runs advance when you tick them or when a configured scheduler is active. Synthetic data is never treated as live customer evidence.
              </p>
            </form>
          </CardContent>
        </Card>

        <Card className="xl:col-span-3">
          <CardHeader className="flex flex-row items-center justify-between gap-3 pb-3">
            <div>
              <CardTitle>Simulation runs</CardTitle>
              <CardDescription>Durable checkpoints and controls scoped to your organization.</CardDescription>
            </div>
            <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-muted-foreground">
              {runs.length} run{runs.length === 1 ? "" : "s"}
            </span>
          </CardHeader>
          <CardContent>
            {runsQuery.isLoading ? (
              <div className="space-y-3">
                {[0, 1].map((index) => (
                  <Skeleton key={index} className="h-28 w-full" />
                ))}
              </div>
            ) : runsQuery.isError ? (
              <ErrorState
                title="Simulations could not be loaded"
                message={apiErrorText(runsQuery.error)}
                onRetry={() => void runsQuery.refetch()}
              />
            ) : runs.length === 0 ? (
              <EmptyState
                icon={Play}
                title="No simulations yet"
                description="Start a run using the form. Progress and emitted transactions will appear here with pause, resume and stop controls."
                className="py-8"
              />
            ) : (
              <ul className="space-y-3">
                {runs.map((run) => (
                  <RunRow
                    key={run.id}
                    run={run}
                    busy={busy}
                    onAction={runAction}
                    onControls={updateControls}
                  />
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
