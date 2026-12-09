"use client";

import React from "react";
import { usePipelineHealth } from "@/hooks/api";
import { serviceStatus } from "@/lib/status";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Activity,
  AlertTriangle,
  Database,
  Info,
  Link2,
  RefreshCw,
  ShieldAlert,
  ShieldQuestion,
} from "lucide-react";

function DetailValue({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground">not reported</span>;
  }
  if (typeof value === "boolean") {
    return <span className="font-mono">{value ? "true" : "false"}</span>;
  }
  if (typeof value === "object") {
    return (
      <pre className="mt-1 overflow-x-auto rounded bg-muted/40 p-2 text-[10px] leading-relaxed">
        {JSON.stringify(value, null, 2)}
      </pre>
    );
  }
  return <span className="break-all font-mono">{String(value)}</span>;
}

export default function SystemHealthPage() {
  const query = usePipelineHealth();
  const health = query.data;

  const services = health ? Object.entries(health.services ?? {}) : [];
  const degraded = health?.degraded_services ?? [];
  const overall = serviceStatus(health?.status);

  const gnnKey = services.find(([name]) => name.toLowerCase().includes("gnn"))?.[0] ?? null;
  const ja3Key = services.find(([name]) => name.toLowerCase().includes("ja3"))?.[0] ?? null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="System Health"
        description="Every value below comes from the live readiness check for this request. A component that is not reported is shown as missing, never as healthy."
        badge={
          <span
            className={
              overall.tone === "ok"
                ? "rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-xs text-emerald-400"
                : overall.tone === "bad"
                  ? "rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 font-mono text-xs text-rose-400"
                  : "rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-xs text-amber-400"
            }
          >
            {query.isLoading ? "CHECKING" : overall.label}
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
          className="gap-1.5"
        >
          <RefreshCw className={`h-4 w-4 ${query.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Re-check
        </Button>
      </PageHeader>

      {query.isError && (
        <div className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3.5 text-sm text-destructive">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            {query.error instanceof Error ? query.error.message : "System health could not be loaded."}
          </span>
        </div>
      )}

      {query.isLoading && !health && (
        <div className="grid gap-4 md:grid-cols-2">
          <Skeleton className="h-48 w-full" />
          <Skeleton className="h-48 w-full" />
        </div>
      )}

      {health && (
        <>
          {degraded.length > 0 && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4">
              <div className="flex items-center gap-2 text-sm font-medium text-amber-400">
                <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                Degraded services
              </div>
              <p className="mt-1 font-mono text-xs text-amber-200/80">{degraded.join(", ")}</p>
              <p className="mt-2 text-xs text-muted-foreground">
                These components are excluded or fall back deterministically. They are not counted as
                healthy.
              </p>
            </div>
          )}

          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {services.map(([name, service]) => {
              const status = serviceStatus(String(service.status ?? ""));
              return (
                <Card key={name}>
                  <CardHeader className="pb-3">
                    <div className="flex items-start justify-between gap-2">
                      <CardTitle className="flex items-center gap-2 text-sm font-semibold">
                        <Activity className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                        {name.replace(/_/g, " ")}
                      </CardTitle>
                      <span
                        className={
                          status.tone === "ok"
                            ? "rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400"
                            : status.tone === "bad"
                              ? "rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 font-mono text-[10px] text-rose-400"
                              : "rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-400"
                        }
                      >
                        {status.label}
                      </span>
                    </div>
                    <CardDescription className="font-mono text-[10px]">{name}</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-2 text-xs">
                    {Object.entries(service)
                      .filter(([key, value]) => key !== "status" && value !== null && value !== undefined)
                      .map(([key, value]) => (
                        <div key={key}>
                          <p className="text-muted-foreground">{key.replace(/_/g, " ")}</p>
                          <DetailValue value={value} />
                        </div>
                      ))}
                  </CardContent>
                </Card>
              );
            })}
          </div>

          {/* Optional layers: never invented, always flagged when absent. */}
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2 text-sm">
                <ShieldQuestion className="h-4 w-4 text-violet-400" aria-hidden="true" />
                Optional intelligence layers
              </CardTitle>
              <CardDescription>
                GNN and JA3 are only shown when the pipeline health endpoint reports them.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 text-xs sm:grid-cols-2">
              <LayerStatus label="GNN graph layer" keyName={gnnKey} services={health.services} />
              <LayerStatus label="JA3 fingerprint layer" keyName={ja3Key} services={health.services} />
              <div className="sm:col-span-2 flex items-start gap-2 rounded-md border border-border/50 bg-muted/20 p-2.5 text-[11px] text-muted-foreground">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>
                  When a layer is absent from this endpoint the UI shows &quot;Signal missing&quot; and the
                  fusion panel excludes it. That is a reported backend gap, not a zero score.
                </span>
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Database className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                  Model registry
                </CardTitle>
              </CardHeader>
              <CardContent className="text-xs">
                <DetailValue value={health.model_registry_health ?? {}} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Link2 className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                  Audit chain
                </CardTitle>
                <CardDescription>
                  Tenant-isolated SHA-256 chain with optional Ed25519 signatures and external anchors.
                </CardDescription>
              </CardHeader>
              <CardContent className="text-xs">
                <DetailValue value={health.services?.audit_trail ?? {}} />
              </CardContent>
            </Card>
          </div>

          {health.intelligence_v2_status && (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm">Intelligence engine v2</CardTitle>
                <CardDescription>
                  Score provenance reported by the backend. Unvalidated indexes are labelled as such.
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
                <div>
                  <p className="text-muted-foreground">Score type</p>
                  <p className="font-mono text-amber-300">
                    {health.intelligence_v2_status.score_type || "not reported"}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground">Validation</p>
                  <p className="font-mono">{health.intelligence_v2_status.validation_status || "not reported"}</p>
                </div>
                <div>
                  <p className="text-muted-foreground">Calibration</p>
                  <p className="font-mono">{health.intelligence_v2_status.calibration_status || "not reported"}</p>
                </div>
                <div>
                  <p className="text-muted-foreground">Excluded layers</p>
                  <p className="font-mono text-amber-300">
                    {health.intelligence_v2_status.excluded_layers?.length
                      ? health.intelligence_v2_status.excluded_layers.join(", ")
                      : "none reported"}
                  </p>
                </div>
              </CardContent>
            </Card>
          )}

          <p className="text-[11px] text-muted-foreground">
            {health.system ?? "AEGIS"} · reported at request time. No uptime percentage or latency
            figure is shown unless it was actually measured.
          </p>
        </>
      )}
    </div>
  );
}

function LayerStatus({
  label,
  keyName,
  services,
}: {
  label: string;
  keyName: string | null;
  services: Record<string, { status?: string }>;
}) {
  const value = keyName ? services[keyName]?.status : undefined;
  const status = serviceStatus(value);
  return (
    <div className="flex items-center justify-between rounded-md border border-border/60 bg-muted/20 p-2.5">
      <span className="font-medium text-foreground">{label}</span>
      <span
        className={
          keyName
            ? status.tone === "ok"
              ? "font-mono text-[10px] text-emerald-400"
              : "font-mono text-[10px] text-amber-400"
            : "font-mono text-[10px] text-risk-unknown"
        }
      >
        {keyName ? status.label : "Signal missing"}
      </span>
    </div>
  );
}
