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
import { Boxes, RefreshCw, ShieldCheck, ShieldAlert } from "lucide-react";

interface RegisteredModel {
  key: string;
  model_name: string;
  version: string;
  model_type: string;
  status: string;
  deployment_status: string;
  feature_schema: string[];
  training: Record<string, unknown>;
  metrics: Record<string, unknown>;
  calibration: Record<string, unknown>;
  artifact: Record<string, unknown>;
  lifecycle?: {
    stage?: string;
    is_active?: boolean;
    approved_by?: string | null;
  } | null;
  used_in_fused_score: boolean;
  notes: string;
  deployed_at: string | null;
  verified_at: string;
}

interface DriftSummary {
  status?: string;
  max_psi?: number;
  baseline_samples?: number;
  current_samples?: number;
  alerts?: Array<{ feature: string; severity: string; psi: number }>;
  reason?: string;
}

interface RegistryHealth {
  status?: string;
  models_total?: number;
  degraded_models?: string[];
  unavailable_models?: string[];
  verified_artifacts?: string[];
}

interface IntelligenceV2Status {
  active_primary_model?: string;
  model_version?: string;
  validation_status?: string;
  dataset_provenance?: string;
  calibration_status?: string;
  score_type?: string;
  excluded_layers?: string[];
  feature_schema_version?: string;
  real_world_banking_validated?: boolean;
}

function statusVariant(status: string): "success" | "warning" | "destructive" | "cyan" | "secondary" {
  const value = status?.toUpperCase();
  if (["DEPLOYED", "ACTIVE", "SERVING", "VERIFIED", "HEALTHY"].includes(value)) return "success";
  if (["DEGRADED", "EXPERIMENTAL"].includes(value)) return "warning";
  if (["UNAVAILABLE", "BROKEN", "FAILED"].includes(value)) return "destructive";
  return "secondary";
}

function asText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "not reported";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function ModelIntelligencePage() {
  const [models, setModels] = useState<RegisteredModel[]>([]);
  const [health, setHealth] = useState<RegistryHealth | null>(null);
  const [v2Status, setV2Status] = useState<IntelligenceV2Status | null>(null);
  const [drift, setDrift] = useState<DriftSummary | null>(null);
  const [actionMsg, setActionMsg] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    setLoading(true);
    try {
      const [modelsRes, healthRes, driftRes] = await Promise.allSettled([
        api.get<RegisteredModel[]>("/models"),
        api.get("/system/pipeline-health"),
        api.get<DriftSummary>("/models/drift"),
      ]);
      if (modelsRes.status === "fulfilled") {
        setModels(modelsRes.value.data ?? []);
      } else {
        setModels([]);
        setError(getErrorMessage(modelsRes.reason));
      }
      setHealth(healthRes.status === "fulfilled" ? healthRes.value.data?.model_registry_health ?? null : null);
      setV2Status(healthRes.status === "fulfilled" ? healthRes.value.data?.intelligence_v2_status ?? null : null);
      setDrift(driftRes.status === "fulfilled" ? driftRes.value.data ?? null : null);
    } catch (err) {
      setModels([]);
      setHealth(null);
      setError(getErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  async function runLifecycleAction(modelKey: string, action: "approve" | "activate" | "rollback", version: string) {
    setError("");
    setActionMsg("");
    try {
      const res = await api.post(`/models/${modelKey}/${action}`, { version });
      setActionMsg(`${modelKey}@${res.data.version}: lifecycle stage -> ${res.data.stage}`);
      await load();
    } catch (err) {
      setError(getErrorMessage(err));
    }
  }

  useEffect(() => {
    load();
  }, [load]);

  const verified = models.filter(
    (model) => model.artifact?.verification_status === "VERIFIED"
  ).length;
  const unavailable = models.filter((model) => model.status === "UNAVAILABLE").length;
  const fused = models.filter((model) => model.used_in_fused_score).length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Model Intelligence"
        description="Live registry read from disk on every request. A model is never labelled deployed because a manifest exists: its artifact hash and deployment gate are re-verified."
        badge={
          health?.status ? (
            <Badge variant={statusVariant(health.status)}>{health.status}</Badge>
          ) : null
        }
      >
        <Button variant="outline" size="sm" onClick={load} loading={loading}>
          <RefreshCw className="w-4 h-4 mr-2" />
          Refresh
        </Button>
      </PageHeader>

      {error && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive">
          {error}
        </div>
      )}

      {actionMsg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-4 text-sm text-emerald-300">
          {actionMsg}
        </div>
      )}

      {v2Status && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center justify-between">
              <span>Live Intelligence Engine V2 Posture</span>
              <Badge variant={v2Status.validation_status === "PROMOTED" ? "success" : "warning"}>
                {v2Status.validation_status || "UNVERIFIED"}
              </Badge>
            </CardTitle>
            <CardDescription className="text-xs">
              Synthetic benchmark results are strictly separated from live banking validation ({v2Status.real_world_banking_validated ? "bank-validated" : "synthetic provenance only"}).
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
            <div>
              <p className="text-muted-foreground">Active Primary Model</p>
              <p className="font-mono font-semibold">{v2Status.active_primary_model || "not reported"}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Version / Schema</p>
              <p className="font-mono">v{v2Status.model_version} · {v2Status.feature_schema_version}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Dataset Provenance</p>
              <p className="font-mono">{v2Status.dataset_provenance || "not reported"}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Calibration Status</p>
              <p className="font-mono">{v2Status.calibration_status || "UNAVAILABLE"}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Risk Score Type</p>
              <p className="font-mono">{v2Status.score_type || "UNVALIDATED_RISK_INDEX"}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Excluded Layers</p>
              <p className="font-mono text-amber-400">
                {v2Status.excluded_layers?.length ? v2Status.excluded_layers.join(", ") : "none"}
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      {drift && (
        <Card>
          <CardContent className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div>
              <span className="font-semibold">Live Feature Drift (PSI / KS): </span>
              <Badge variant={drift.status === "DRIFT_DETECTED" ? "destructive" : drift.status === "WARNING" ? "warning" : "secondary"}>
                {drift.status || "UNKNOWN"}
              </Badge>
              {drift.reason && <span className="ml-2 text-muted-foreground">{drift.reason}</span>}
            </div>
            {drift.max_psi !== undefined && (
              <span className="font-mono text-muted-foreground">
                max PSI: {drift.max_psi} · alerts: {drift.alerts?.length ?? 0}
              </span>
            )}
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="p-5">
            <p className="text-xs text-muted-foreground">Registered components</p>
            <p className="text-2xl font-semibold mt-1">{models.length}</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-5">
            <p className="text-xs text-muted-foreground flex items-center gap-1.5">
              <ShieldCheck className="w-3.5 h-3.5" /> Verified artifacts
            </p>
            <p className="text-2xl font-semibold mt-1">{verified}</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-5">
            <p className="text-xs text-muted-foreground flex items-center gap-1.5">
              <ShieldAlert className="w-3.5 h-3.5" /> Unavailable
            </p>
            <p className="text-2xl font-semibold mt-1">{unavailable}</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-5">
            <p className="text-xs text-muted-foreground">Used in fused score</p>
            <p className="text-2xl font-semibold mt-1">{fused}</p>
          </CardContent>
        </Card>
      </div>

      {loading && models.length === 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      )}

      {!loading && models.length === 0 && !error && (
        <Card>
          <CardContent className="p-8 text-sm text-muted-foreground">
            The registry returned no components. This is reported as-is rather than
            filled with placeholder models.
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {models.map((model) => (
          <Card key={model.key}>
            <CardHeader>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Boxes className="w-4 h-4 text-muted-foreground" />
                    {model.model_name}
                  </CardTitle>
                  <CardDescription className="mt-1 font-mono">
                    {model.key} · v{model.version}
                  </CardDescription>
                </div>
                <div className="flex flex-col items-end gap-1.5">
                  <Badge variant={statusVariant(model.status)}>{model.status}</Badge>
                  <span className="text-[10px] font-mono text-muted-foreground">
                    {model.deployment_status}
                  </span>
                </div>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <p className="text-muted-foreground">Type</p>
                  <p className="font-medium">{asText(model.model_type)}</p>
                </div>
                <div>
                  <p className="text-muted-foreground">Artifact verification</p>
                  <p className="font-medium">
                    {asText(model.artifact?.verification_status)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground">SHA-256</p>
                  <p className="font-mono break-all">
                    {model.artifact?.sha256
                      ? `${String(model.artifact.sha256).slice(0, 16)}…`
                      : "not reported"}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground">Probability calibrated</p>
                  <p className="font-medium">
                    {asText(model.calibration?.probability_calibrated)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground">Calibration method</p>
                  <p className="font-medium">{asText(model.calibration?.method)}</p>
                </div>
                <div>
                  <p className="text-muted-foreground">Used in fused score</p>
                  <p className="font-medium">{model.used_in_fused_score ? "yes" : "no"}</p>
                </div>
              </div>

              {model.notes && (
                <p className="text-muted-foreground leading-relaxed border-t border-border/40 pt-3">
                  {model.notes}
                </p>
              )}

              {model.artifact?.reason && (
                <p className="text-amber-400/90 leading-relaxed">
                  Artifact reason: {asText(model.artifact.reason)}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-border/40">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => runLifecycleAction(model.key, "approve", model.version)}
                >
                  Approve
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => runLifecycleAction(model.key, "activate", model.version)}
                >
                  Activate
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => runLifecycleAction(model.key, "rollback", model.version)}
                >
                  Rollback
                </Button>
                {model.lifecycle?.stage && (
                  <span className="ml-auto font-mono text-[10px] text-muted-foreground">
                    Lifecycle: {model.lifecycle.stage}
                  </span>
                )}
              </div>

              <details className="border-t border-border/40 pt-3">
                <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                  Provenance, features and metrics
                </summary>
                <div className="mt-2 space-y-2">
                  <div>
                    <p className="text-muted-foreground">Feature schema</p>
                    <p className="font-mono break-all">
                      {(model.feature_schema ?? []).join(", ") || "not reported"}
                    </p>
                  </div>
                  <pre className="overflow-x-auto rounded bg-muted/40 p-2 text-[10px] leading-relaxed">
                    {JSON.stringify(
                      {
                        training: model.training,
                        metrics: model.metrics,
                        calibration: model.calibration,
                        artifact: model.artifact,
                      },
                      null,
                      2
                    )}
                  </pre>
                </div>
              </details>
            </CardContent>
          </Card>
        ))}
      </div>

      <p className="text-[11px] text-muted-foreground">
        Verified at {models[0]?.verified_at ?? "not reported"}. Metrics are shown
        exactly as recorded; missing evaluation is labelled &quot;not reported&quot;
        rather than estimated.
      </p>
    </div>
  );
}
