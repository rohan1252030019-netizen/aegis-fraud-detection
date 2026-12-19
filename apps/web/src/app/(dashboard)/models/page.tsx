"use client";

import React, { useState } from "react";
import { useModelDrift, useModels, usePipelineHealth } from "@/hooks/api";
import { usePermissions } from "@/components/ui/rbac";
import { api, getErrorMessage } from "@/lib/api";
import { formatDriftStatus, serviceStatus } from "@/lib/status";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Dialog } from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { truncateMiddle } from "@/lib/utils";
import { RegisteredModel } from "@/types/api";
import { CrossDatasetBenchmarksPanel } from "@/components/ml/CrossDatasetBenchmarksPanel";
import {
  AlertTriangle,
  Check,
  Copy,
  RefreshCw,
  ShieldX,
} from "lucide-react";

type LifecycleAction = "approve" | "activate" | "rollback";

interface PendingAction {
  model: RegisteredModel;
  action: LifecycleAction;
}

const ACTION_COPY: Record<LifecycleAction, { title: string; description: string; confirm: string }> = {
  approve: {
    title: "Approve this model version?",
    description: "Approval records a governance decision for this artifact. It does not deploy the model by itself.",
    confirm: "Approve version",
  },
  activate: {
    title: "Activate this model version?",
    description:
      "Activation changes which model produces composite scores. Confirm the artifact hash and validation status first.",
    confirm: "Activate version",
  },
  rollback: {
    title: "Roll back to this model version?",
    description: "Rollback replaces the active version. It is an audited, admin-only lifecycle action.",
    confirm: "Roll back",
  },
};

function statusVariant(status: string | null | undefined): "success" | "warning" | "destructive" | "secondary" {
  const value = (status ?? "").toUpperCase();
  if (["DEPLOYED", "ACTIVE", "SERVING", "VERIFIED", "HEALTHY"].includes(value)) return "success";
  if (["SHADOW", "DEGRADED", "EXPERIMENTAL", "PENDING"].includes(value)) return "warning";
  if (["UNAVAILABLE", "BROKEN", "FAILED"].includes(value)) return "destructive";
  return "secondary";
}

function metric(model: RegisteredModel, keys: string[]): string {
  for (const key of keys) {
    const value = model.metrics?.[key];
    if (typeof value === "number" && Number.isFinite(value)) return value.toFixed(3);
    if (typeof value === "string" && value.trim()) return value;
  }
  return "not reported";
}

function asText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "not reported";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function ModelIntelligencePage() {
  const perms = usePermissions();
  const allowed = perms.ready && perms.canAdmin;
  const canGovern = perms.role === "SUPER_ADMIN";

  const modelsQuery = useModels(allowed);
  const driftQuery = useModelDrift(allowed);
  const healthQuery = usePipelineHealth();

  const [error, setError] = useState("");
  const [actionMsg, setActionMsg] = useState("");
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [copiedHash, setCopiedHash] = useState<string | null>(null);

  const models = modelsQuery.data ?? [];
  const health = healthQuery.data?.model_registry_health;
  const v2 = healthQuery.data?.intelligence_v2_status;
  const drift = driftQuery.data;

  function refresh() {
    void modelsQuery.refetch();
    void driftQuery.refetch();
    void healthQuery.refetch();
  }

  async function runLifecycleAction() {
    if (!pending || !canGovern) return;
    setError("");
    setActionMsg("");
    setSubmitting(true);
    try {
      const res = await api.post(`/models/${pending.model.key}/${pending.action}`, {
        version: pending.model.version,
      });
      setActionMsg(
        `${pending.model.key}@${res.data.version ?? pending.model.version}: lifecycle stage → ${
          res.data.stage ?? "reported by backend"
        }`
      );
      setPending(null);
      refresh();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  function copyHash(hash: string) {
    void navigator.clipboard.writeText(hash);
    setCopiedHash(hash);
    window.setTimeout(() => setCopiedHash(null), 1500);
  }

  if (perms.ready && !allowed) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Model Intelligence &amp; Lifecycle"
          description="Administrators can read the registry. Global lifecycle changes require a super administrator."
        />
        <Card>
          <CardContent className="flex items-start gap-3 p-6 text-sm text-muted-foreground">
            <ShieldX className="mt-0.5 h-5 w-5 shrink-0 text-warning" aria-hidden="true" />
            <div>
              <p className="font-medium text-foreground">Administrator access required</p>
              <p className="mt-1 text-xs">
                The backend protects <code className="font-mono">/models</code> with administrator
                authentication. The console does not call it for other roles, so no 403 noise is
                generated.
              </p>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="min-w-0 space-y-6 overflow-x-hidden">
      <PageHeader
        title="Model Intelligence &amp; Lifecycle"
        description="Artifact-hash-verified registry, calibration posture and drift. A model is never labelled deployed just because a manifest exists."
        badge={
          health?.status ? <Badge variant={statusVariant(health.status)}>{health.status}</Badge> : null
        }
      >
        <Button variant="outline" size="sm" onClick={refresh} disabled={modelsQuery.isFetching} className="gap-1.5">
          <RefreshCw
            className={`h-4 w-4 ${modelsQuery.isFetching ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          Refresh
        </Button>
      </PageHeader>

      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <span>Organization</span>
        <span className="font-mono text-foreground">org {perms.orgId ?? "not reported"}</span>
        <span aria-hidden="true">?</span>
        <span>Model lifecycle actions require a super administrator.</span>
      </p>

      {(error || modelsQuery.isError) && (
        <div className="flex items-start gap-2 rounded-md border border-destructive/25 bg-destructive/[0.06] p-3.5 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            {error ||
              (modelsQuery.error instanceof Error ? modelsQuery.error.message : "Registry could not be loaded.")}
          </span>
        </div>
      )}
      {actionMsg && (
        <div className="rounded-md border border-success/25 bg-success/[0.06] p-3.5 text-sm text-foreground">
          {actionMsg}
        </div>
      )}

      {v2 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center justify-between text-sm">
              <span>Live intelligence engine v2 posture</span>
              <Badge variant={v2.score_type === "UNVALIDATED_RISK_INDEX" ? "warning" : "success"}>
                {v2.score_type || "score type not reported"}
              </Badge>
            </CardTitle>
            <CardDescription className="text-xs">
              Synthetic benchmark results are kept separate from live banking validation.{" "}
              {v2.real_world_banking_validated
                ? "The backend reports real-world banking validation."
                : "The backend does not report real-world banking validation."}
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-6">
            <PostureField label="Active primary model" value={v2.active_primary_model} mono />
            <PostureField
              label="Version / schema"
              value={
                v2.model_version || v2.feature_schema_version
                  ? `v${v2.model_version ?? "?"} · ${v2.feature_schema_version ?? "?"}`
                  : undefined
              }
              mono
            />
            <PostureField label="Dataset provenance" value={v2.dataset_provenance} mono />
            <PostureField label="Calibration" value={v2.calibration_status} mono warn />
            <PostureField label="Validation" value={v2.validation_status} mono warn />
            <div>
              <p className="text-muted-foreground">Excluded layers</p>
              <p className="font-mono text-warning">
                {v2.excluded_layers?.length ? v2.excluded_layers.join(", ") : "none reported"}
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4 text-xs">
          <div className="flex items-center gap-2">
            <span className="font-semibold">Live feature drift (PSI / KS):</span>
            <Badge
              variant={
                drift?.status === "DRIFT_DETECTED"
                  ? "destructive"
                  : drift?.status === "WARNING"
                    ? "warning"
                    : "secondary"
              }
            >
              {driftQuery.isLoading
                ? "computing drift…"
                : driftQuery.isError
                  ? "drift unavailable — retry"
                  : formatDriftStatus(drift)}
            </Badge>
            {drift?.reason && <span className="text-muted-foreground">{drift.reason}</span>}
            {drift?.cached && typeof drift.cache_age_seconds === "number" && (
              <span className="text-muted-foreground">
                cached {Math.round(drift.cache_age_seconds)}s ago
              </span>
            )}
          </div>
          {typeof drift?.max_psi === "number" && (
            <span className="font-mono text-muted-foreground">
              max PSI {drift.max_psi.toFixed(3)} · alerts {drift.alerts?.length ?? 0}
            </span>
          )}
        </CardContent>
      </Card>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Summary label="Registered components" value={models.length} />
        <Summary
          label="Verified artifacts"
          value={models.filter((model) => model.artifact?.verification_status === "VERIFIED").length}
        />
        <Summary
          label="Unavailable"
          value={models.filter((model) => model.status === "UNAVAILABLE").length}
        />
        <Summary label="Used in fused score" value={models.filter((model) => model.used_in_fused_score).length} />
      </div>

      {modelsQuery.isLoading && models.length === 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      )}

      {!modelsQuery.isLoading && models.length === 0 && !modelsQuery.isError && (
        <Card>
          <CardContent className="p-8 text-sm text-muted-foreground">
            The registry returned no components. This is reported as-is rather than filled with
            placeholder models.
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {models.map((model) => {
          const sha = typeof model.artifact?.sha256 === "string" ? model.artifact.sha256 : null;
          return (
            <Card key={model.key}>
              <CardHeader>
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      {model.model_name}
                    </CardTitle>
                    <CardDescription className="mt-1 font-mono">
                      {model.key} · v{model.version}
                    </CardDescription>
                  </div>
                  <div className="flex flex-col items-end gap-1.5">
                    <Badge variant={statusVariant(model.status)}>{model.status || "not reported"}</Badge>
                    <span className="font-mono text-2xs text-muted-foreground">
                      {model.deployment_status || "deployment not reported"}
                    </span>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="grid grid-cols-2 gap-3">
                  <PostureField label="Type" value={asText(model.model_type)} />
                  <PostureField label="Artifact verification" value={asText(model.artifact?.verification_status)} />
                  <div className="col-span-2">
                    <p className="text-muted-foreground">SHA-256</p>
                    <div className="flex items-center gap-1.5">
                      <span className="break-all font-mono text-2xs" title={sha ?? undefined}>
                        {sha ? truncateMiddle(sha, 18, 10) : "not reported"}
                      </span>
                      {sha && (
                        <button
                          type="button"
                          onClick={() => copyHash(sha)}
                          aria-label="Copy SHA-256"
                          className="rounded p-0.5 text-muted-foreground hover:text-foreground"
                        >
                          {copiedHash === sha ? (
                            <Check className="h-3 w-3 text-success" aria-hidden="true" />
                          ) : (
                            <Copy className="h-3 w-3" aria-hidden="true" />
                          )}
                        </button>
                      )}
                    </div>
                  </div>
                  <PostureField label="PR-AUC" value={metric(model, ["pr_auc", "pr_auc_score", "average_precision"])} mono />
                  <PostureField label="ROC-AUC" value={metric(model, ["roc_auc", "roc_auc_score", "auc"])} mono />
                  <PostureField label="Precision" value={metric(model, ["precision"])} mono />
                  <PostureField label="Recall" value={metric(model, ["recall"])} mono />
                  <PostureField label="Probability calibrated" value={asText(model.calibration?.probability_calibrated)} />
                  <PostureField label="Calibration method" value={asText(model.calibration?.method)} />
                  <PostureField label="Used in fused score" value={model.used_in_fused_score ? "yes" : "no"} />
                  <PostureField label="Lifecycle stage" value={model.lifecycle?.stage} mono />
                </div>

                {model.notes && (
                  <p className="border-t border-border/40 pt-3 leading-relaxed text-muted-foreground">
                    {model.notes}
                  </p>
                )}
                {model.artifact?.reason && (
                  <p className="leading-relaxed text-warning">
                    Artifact reason: {asText(model.artifact.reason)}
                  </p>
                )}

                <div className="flex flex-wrap items-center gap-2 border-t border-border/40 pt-2">
                  <Button variant="outline" size="sm" disabled={!canGovern} onClick={() => setPending({ model, action: "approve" })}>
                    Approve
                  </Button>
                  <Button variant="outline" size="sm" disabled={!canGovern} onClick={() => setPending({ model, action: "activate" })}>
                    Activate
                  </Button>
                  <Button variant="ghost" size="sm" disabled={!canGovern} onClick={() => setPending({ model, action: "rollback" })}>
                    Roll back
                  </Button>
                  {model.lifecycle?.is_active && (
                    <span className="ml-auto rounded border border-success/30 bg-success/10 px-2 py-0.5 font-mono text-2xs text-success">
                      ACTIVE
                    </span>
                  )}
                </div>

                <details className="border-t border-border/40 pt-3">
                  <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                    Provenance, features and raw metrics
                  </summary>
                  <div className="mt-2 space-y-2">
                    <div>
                      <p className="text-muted-foreground">Feature schema</p>
                      <p className="break-all font-mono">
                        {(model.feature_schema ?? []).join(", ") || "not reported"}
                      </p>
                    </div>
                    <pre className="overflow-x-auto rounded bg-muted/40 p-2 text-2xs leading-relaxed">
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
          );
        })}
      </div>

      <p className="text-2xs text-muted-foreground">
        Verified at {models[0]?.verified_at ?? "not reported"}. Metrics are shown exactly as recorded;
        a missing evaluation is labelled &quot;not reported&quot; rather than estimated.
      </p>

      <Dialog
        open={Boolean(pending)}
        onClose={() => setPending(null)}
        title={pending ? ACTION_COPY[pending.action].title : ""}
        description={pending ? ACTION_COPY[pending.action].description : undefined}
        side="center"
        widthClassName="max-w-lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={() => setPending(null)}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void runLifecycleAction()} loading={submitting}>
              {pending ? ACTION_COPY[pending.action].confirm : "Confirm"}
            </Button>
          </div>
        }
      >
        {pending && (
          <dl className="space-y-2 text-xs">
            <Row label="Model" value={`${pending.model.model_name} (${pending.model.key})`} />
            <Row label="Version" value={pending.model.version} />
            <Row label="Artifact" value={asText(pending.model.artifact?.verification_status)} />
            <Row label="SHA-256" value={pending.model.artifact?.sha256 ? String(pending.model.artifact.sha256) : "not reported"} mono />
          </dl>
        )}
      </Dialog>

      <CrossDatasetBenchmarksPanel />
    </div>
  );
}

function PostureField({
  label,
  value,
  mono,
  warn,
}: {
  label: string;
  value: string | null | undefined;
  mono?: boolean;
  warn?: boolean;
}) {
  return (
    <div>
      <p className="text-muted-foreground">{label}</p>
      <p className={`${mono ? "font-mono " : ""}${warn ? "text-warning" : "font-semibold"}`}>
        {value || "not reported"}
      </p>
    </div>
  );
}

function Summary({
  label,
  value,
  icon,
}: {
  label: string;
  value: number;
  icon?: React.ReactNode;
}) {
  return (
    <div className="rounded-xl border border-border bg-card px-5 py-4 shadow-xs">
      <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        {icon}
        {label}
      </p>
      <p className="tabular mt-2 text-[28px] font-semibold leading-9 tracking-[-0.02em]">{value}</p>
    </div>
  );
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className={`${mono ? "font-mono" : ""} break-all text-right text-foreground`}>{value}</dd>
    </div>
  );
}
