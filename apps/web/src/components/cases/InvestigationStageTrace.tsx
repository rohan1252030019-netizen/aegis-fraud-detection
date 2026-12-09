"use client";

import React from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Circle,
} from "lucide-react";
import { Card } from "@/components/ui/card";

export interface StageState {
  stage: string;
  label: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED";
  duration_ms?: number | null;
  input_count?: number | null;
  output_count?: number | null;
  error?: string | null;
}

function durationLabel(ms: number | null | undefined) {
  if (ms === null || ms === undefined) return "not reported";
  return ms > 1000 ? `${(ms / 1000).toFixed(2)}s` : `${ms}ms`;
}

/** Live multi-stage execution checklist shown while a job runs. */
export function InvestigationStageTrace({ stages }: { stages: StageState[] }) {
  const completed = stages.filter((s) => s.status === "COMPLETED").length;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between px-1 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        <span>AEGIS multi-layer execution checklist</span>
        <span className="font-mono">
          {completed} / {stages.length} finished
        </span>
      </div>

      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        {stages.map((stageItem, index) => {
          const isRunning = stageItem.status === "RUNNING";
          const isCompleted = stageItem.status === "COMPLETED";
          const isFailed = stageItem.status === "FAILED";

          return (
            <div
              key={stageItem.stage}
              className={`flex items-start gap-3 rounded-lg border p-3 transition-colors ${
                isRunning
                  ? "border-primary/60 bg-primary/[0.06] shadow-sm"
                  : isCompleted
                    ? "border-border/70 bg-muted/20"
                    : isFailed
                      ? "border-risk-critical/50 bg-risk-critical/10"
                      : "border-border/40 bg-muted/10 opacity-70"
              }`}
            >
              <div className="mt-0.5 flex-shrink-0">
                {isCompleted ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
                ) : isRunning ? (
                  <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
                ) : isFailed ? (
                  <AlertTriangle className="h-4 w-4 text-risk-critical" aria-hidden="true" />
                ) : (
                  <Circle className="h-4 w-4 text-muted-foreground/50" aria-hidden="true" />
                )}
              </div>

              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-semibold text-foreground">
                    {stageItem.label || stageItem.stage}
                  </span>
                  <StatusChip stage={stageItem} index={index} />
                </div>
                <div className="mt-1 flex items-center gap-2 text-[10px] text-muted-foreground">
                  <span className="font-mono">[{stageItem.stage}]</span>
                  {stageItem.input_count !== null && stageItem.input_count !== undefined && (
                    <span>
                      {stageItem.input_count} in
                      {stageItem.output_count !== null && stageItem.output_count !== undefined
                        ? ` / ${stageItem.output_count} out`
                        : ""}
                    </span>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function StatusChip({ stage, index }: { stage: StageState; index: number }) {
  if (stage.status === "COMPLETED") {
    return (
      <span className="whitespace-nowrap rounded border border-emerald-500/20 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-400">
        {durationLabel(stage.duration_ms)}
      </span>
    );
  }
  if (stage.status === "RUNNING") {
    return (
      <span className="whitespace-nowrap font-mono text-[10px] text-primary">running…</span>
    );
  }
  if (stage.status === "FAILED") {
    return (
      <span className="whitespace-nowrap font-mono text-[10px] text-risk-critical">failed</span>
    );
  }
  if (stage.status === "CANCELLED") {
    return (
      <span className="whitespace-nowrap font-mono text-[10px] text-amber-400">cancelled</span>
    );
  }
  return (
    <span className="whitespace-nowrap font-mono text-[10px] text-muted-foreground/70">
      queued ({index + 1})
    </span>
  );
}

/** Compact grid of the executed stages shown in the completed dossier. */
export function PipelineTraceGrid({
  stages,
  totalMs,
}: {
  stages: any[];
  totalMs: number | null | undefined;
}) {
  return (
    <Card className="space-y-3 p-5">
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Activity className="h-4 w-4 text-cyan-400" aria-hidden="true" />
          Pipeline execution trace
        </h3>
        <span className="font-mono text-xs text-muted-foreground">
          Total monotonic: {totalMs ?? "not reported"}ms
        </span>
      </div>
      {stages.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          The backend did not return a per-stage pipeline trace for this investigation.
        </p>
      ) : (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
          {stages.map((stage: any) => (
            <div key={stage.stage} className="rounded-lg border border-border/60 bg-muted/20 p-2.5">
              <div className="truncate font-mono text-[10px] text-muted-foreground" title={stage.stage}>
                {stage.stage}
              </div>
              <div className="mt-1 flex items-center justify-between text-xs font-bold">
                <span
                  className={
                    stage.status === "COMPLETED"
                      ? "text-[11px] text-emerald-400"
                      : stage.status === "FAILED"
                        ? "text-[11px] text-risk-critical"
                        : "text-[11px] text-muted-foreground"
                  }
                >
                  {stage.status || "not reported"}
                </span>
                <span className="font-mono text-[10px] text-muted-foreground">
                  {durationLabel(stage.duration_ms)}
                </span>
              </div>
              {stage.input_count !== null && stage.input_count !== undefined && (
                <div className="mt-0.5 font-mono text-[9px] text-muted-foreground/70">
                  {stage.input_count} in
                  {stage.output_count !== null && stage.output_count !== undefined
                    ? ` / ${stage.output_count} out`
                    : ""}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
