"use client";

import React from "react";
import { usePipelineHealth } from "@/hooks/api";
import { serviceStatus } from "@/lib/status";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AlertTriangle,
  Info,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";

function humanize(key: string) {
  const text = key.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function DetailValue({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground">not reported</span>;
  }
  if (typeof value === "boolean") {
    return <span>{value ? "Yes" : "No"}</span>;
  }
  if (Array.isArray(value)) {
    return value.length ? <span className="break-words font-mono">{value.map(String).join(", ")}</span> : <span className="text-muted-foreground">none</span>;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return <span className="text-muted-foreground">not reported</span>;
    return <KeyValueRows entries={entries} />;
  }
  return <span className="break-all font-mono">{String(value)}</span>;
}

function KeyValueRows({ entries }: { entries: [string, unknown][] }) {
  return (
    <dl className="divide-y divide-border/70">
      {entries.map(([key, value]) => (
        <div key={key} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 py-2 text-xs">
          <dt className="text-muted-foreground">{humanize(key)}</dt>
          <dd className="min-w-0 text-right text-foreground">
            {value !== null && typeof value === "object" && !Array.isArray(value) ? (
              <span className="break-words font-mono text-2xs text-muted-foreground">
                {Object.entries(value as Record<string, unknown>)
                  .map(([k, v]) => `${k}=${typeof v === "object" ? "…" : String(v)}`)
                  .join(" · ") || "not reported"}
              </span>
            ) : (
              <DetailValue value={value} />
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

const TONE_TEXT: Record<string, string> = {
  ok: "text-success",
  bad: "text-danger",
};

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
                ? "rounded border border-success/30 bg-success/10 px-2 py-0.5 font-mono text-xs text-success"
                : overall.tone === "bad"
                  ? "rounded border border-danger/30 bg-danger/10 px-2 py-0.5 font-mono text-xs text-danger"
                  : "rounded border border-warning/30 bg-warning/10 px-2 py-0.5 font-mono text-xs text-warning"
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
        <div className="flex items-start gap-2 rounded-md border border-destructive/25 bg-destructive/[0.06] p-3.5 text-sm text-foreground">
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
            <div className="rounded-md border border-warning/25 bg-warning/[0.06] p-4">
              <div className="flex items-center gap-2 text-sm font-medium text-warning">
                <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                Degraded services
              </div>
              <p className="mt-1 font-mono text-xs text-warning">{degraded.join(", ")}</p>
              <p className="mt-2 text-xs text-muted-foreground">
                These components are excluded or fall back deterministically. They are not counted as
                healthy.
              </p>
            </div>
          )}

          <Card className="overflow-hidden">
            <CardHeader>
              <CardTitle>Pipeline services</CardTitle>
              <CardDescription>{services.length} components reported by the readiness check.</CardDescription>
            </CardHeader>
            <div className="divide-y divide-border border-t border-border">
              {services.map(([name, service]) => {
                const status = serviceStatus(String(service.status ?? ""));
                const details = Object.entries(service).filter(
                  ([key, value]) => key !== "status" && value !== null && value !== undefined
                );
                return (
                  <div key={name} className="grid gap-x-6 gap-y-1 px-5 py-3 md:grid-cols-[220px_120px_minmax(0,1fr)]">
                    <p className="text-[13px] font-medium text-foreground">{humanize(name)}</p>
                    <p className={`flex items-center gap-1.5 text-xs font-medium ${TONE_TEXT[status.tone] ?? "text-warning"}`}>
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${status.tone === "ok" ? "bg-success" : status.tone === "bad" ? "bg-danger" : "bg-warning"}`}
                        aria-hidden="true"
                      />
                      {(status.label.charAt(0) + status.label.slice(1).toLowerCase()).replace(/_/g, " ")}
                    </p>
                    <p className="min-w-0 text-xs text-muted-foreground">
                      {details.length === 0
                        ? "No further detail reported."
                        : details.map(([key, value]) => (
                            <span key={key} className="mr-4 inline-block max-w-full break-words">
                              {humanize(key)}:{" "}
                              <span className="text-foreground">
                                {typeof value === "object" ? "reported" : typeof value === "boolean" ? (value ? "yes" : "no") : String(value)}
                              </span>
                            </span>
                          ))}
                    </p>
                  </div>
                );
              })}
            </div>
          </Card>

          {/* Optional layers: never invented, always flagged when absent. */}
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2 text-sm">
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
                  <p className="font-mono text-foreground">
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
                  <p className="font-mono text-warning">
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
              ? "font-mono text-2xs text-success"
              : "font-mono text-2xs text-warning"
            : "font-mono text-2xs text-risk-unknown"
        }
      >
        {keyName ? status.label : "Signal missing"}
      </span>
    </div>
  );
}
