"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api, getErrorMessage } from "@/lib/api";
import { PageHeader } from "@/components/ui/page-header";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Activity, RefreshCw, ShieldAlert, Database, Link2 } from "lucide-react";

interface ServiceState {
  status?: string;
  [key: string]: unknown;
}

interface PipelineHealth {
  status: string;
  system?: string;
  services: Record<string, ServiceState>;
  degraded_services: string[];
  model_registry_health?: Record<string, unknown>;
}

function statusVariant(status: string): "success" | "warning" | "destructive" | "cyan" | "secondary" {
  const value = status?.toUpperCase();
  if (["OPERATIONAL", "HEALTHY", "CONNECTED", "VERIFIED", "SUCCESS"].includes(value)) {
    return "success";
  }
  if (["DEGRADED", "EXPERIMENTAL", "DETERMINISTIC_FALLBACK", "EMPTY", "NOT_APPLICABLE"].includes(value)) {
    return "warning";
  }
  if (["UNAVAILABLE", "BROKEN", "FAILED", "DISCONNECTED"].includes(value)) {
    return "destructive";
  }
  return "secondary";
}

function DetailValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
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
  return <span className="font-mono break-all">{String(value)}</span>;
}

export default function SystemHealthPage() {
  const [health, setHealth] = useState<PipelineHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    setLoading(true);
    try {
      const response = await api.get<PipelineHealth>("/system/pipeline-health");
      setHealth(response.data);
    } catch (err) {
      setHealth(null);
      setError(getErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const services = health ? Object.entries(health.services ?? {}) : [];
  const degraded = health?.degraded_services ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="System Health"
        description="Every value below comes from a live check performed for this request: database round-trip, artifact re-verification, provider availability and hash-chain validation."
        badge={
          health?.status ? (
            <Badge variant={statusVariant(health.status)}>{health.status}</Badge>
          ) : null
        }
      >
        <Button variant="outline" size="sm" onClick={load} loading={loading}>
          <RefreshCw className="w-4 h-4 mr-2" />
          Re-check
        </Button>
      </PageHeader>

      {error && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive">
          {error}
        </div>
      )}

      {loading && !health && (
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
                <ShieldAlert className="w-4 h-4" />
                Degraded services
              </div>
              <p className="mt-1 text-xs text-amber-200/80 font-mono">
                {degraded.join(", ")}
              </p>
              <p className="mt-2 text-xs text-muted-foreground">
                These components are excluded or fall back deterministically; they
                are not silently counted as healthy.
              </p>
            </div>
          )}

          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {services.map(([name, service]) => (
              <Card key={name}>
                <CardHeader className="pb-3">
                  <div className="flex items-start justify-between gap-2">
                    <CardTitle className="flex items-center gap-2 text-sm font-semibold">
                      <Activity className="w-4 h-4 text-muted-foreground" />
                      {name.replace(/_/g, " ")}
                    </CardTitle>
                    <Badge variant={statusVariant(String(service.status ?? "UNKNOWN"))}>
                      {String(service.status ?? "UNKNOWN")}
                    </Badge>
                  </div>
                  <CardDescription className="font-mono text-[10px]">
                    {name}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-2 text-xs">
                  {Object.entries(service)
                    .filter(([key]) => key !== "status")
                    .map(([key, value]) => (
                      <div key={key}>
                        <p className="text-muted-foreground">{key.replace(/_/g, " ")}</p>
                        <DetailValue value={value} />
                      </div>
                    ))}
                </CardContent>
              </Card>
            ))}
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Database className="w-4 h-4 text-muted-foreground" />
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
                  <Link2 className="w-4 h-4 text-muted-foreground" />
                  Audit chain
                </CardTitle>
                <CardDescription>
                  Tenant-isolated SHA-256 chain with optional Ed25519 signatures and external checkpoint anchoring.
                </CardDescription>
              </CardHeader>
              <CardContent className="text-xs">
                <DetailValue value={health.services?.audit_trail ?? {}} />
              </CardContent>
            </Card>
          </div>

          <p className="text-[11px] text-muted-foreground">
            {health.system ?? "AEGIS"} · reported at request time. No uptime
            percentage or latency figure is shown unless it was actually measured.
          </p>
        </>
      )}
    </div>
  );
}
