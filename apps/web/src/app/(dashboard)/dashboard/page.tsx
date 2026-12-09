"use client";

import React from "react";
import Link from "next/link";
import { useOverview, useRecentAlerts, usePipelineHealth, useModelDrift } from "@/hooks/api";
import { usePermissions } from "@/components/ui/rbac";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { SeverityBadge } from "@/components/ui/SeverityBadge";
import { PageHeader } from "@/components/ui/page-header";
import { RISK_FILTER_TIERS, riskMeta } from "@/lib/risk";
import { formatDriftStatus, serviceStatus } from "@/lib/status";
import {
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  Boxes,
  Cpu,
  FolderKanban,
  Info,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Users,
} from "lucide-react";

export default function DashboardPage() {
  const overview = useOverview();
  const alerts = useRecentAlerts(5);
  const health = usePipelineHealth();
  const perms = usePermissions();
  const drift = useModelDrift(perms.canAdmin);

  const metrics = overview.data;
  const breakdown = metrics?.risk_breakdown ?? null;
  const breakdownRows = breakdown
    ? RISK_FILTER_TIERS.map((tier) => ({
        tier,
        count: typeof breakdown[tier] === "number" ? (breakdown[tier] as number) : null,
      })).filter((row) => row.count !== null)
    : [];
  const breakdownTotal = breakdownRows.reduce((sum, row) => sum + (row.count ?? 0), 0);

  const refreshing =
    overview.isFetching || alerts.isFetching || health.isFetching || drift.isFetching;

  function refreshAll() {
    void overview.refetch();
    void alerts.refetch();
    void health.refetch();
    if (perms.canAdmin) void drift.refetch();
  }

  const registry = health.data?.model_registry_health;
  const v2 = health.data?.intelligence_v2_status;
  const services = health.data?.services ?? {};
  const coreServices = ["database", "temporal_engine", "fraud_engine", "graph_engine"];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Security &amp; Fraud Overview"
        description="Live detection posture for your organisation. Every figure is either returned by the backend or explicitly marked as not reported."
      >
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={refreshAll}
            disabled={refreshing}
            className="h-8 gap-1.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh
          </Button>
          <Link
            href="/alerts"
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90"
          >
            View alerts
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </PageHeader>

      {overview.isError && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3.5 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {overview.error instanceof Error
                ? overview.error.message
                : "Overview metrics could not be loaded."}
            </span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void overview.refetch()} className="h-7 text-xs">
            Retry
          </Button>
        </div>
      )}

      {/* Primary KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Monitored accounts"
          value={metrics ? metrics.total_accounts.toLocaleString() : "—"}
          icon={Users}
          loading={overview.isLoading}
          description="Persisted account records in this org"
        />
        <StatCard
          title="High-risk index accounts"
          value={metrics ? metrics.high_risk_accounts.toLocaleString() : "—"}
          icon={ShieldAlert}
          loading={overview.isLoading}
          description="Over the high-risk index threshold; not an analyst disposition"
        />
        <StatCard
          title="Active alerts"
          value={metrics ? metrics.active_alerts.toLocaleString() : "—"}
          icon={AlertTriangle}
          loading={overview.isLoading}
          description="Unresolved detections"
        />
        <StatCard
          title="Open cases"
          value={metrics ? metrics.open_cases.toLocaleString() : "—"}
          icon={FolderKanban}
          loading={overview.isLoading}
          description="Awaiting investigator review"
        />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Risk distribution — uses the backend breakdown only */}
        <Card className="lg:col-span-2">
          <CardHeader className="flex flex-row items-start justify-between gap-2 pb-3">
            <div>
              <CardTitle className="text-sm font-semibold">Account risk distribution</CardTitle>
              <CardDescription>
                From <code className="font-mono">/analytics/overview → risk_breakdown</code>. Missing
                tiers are not inferred.
              </CardDescription>
            </div>
            <span className="rounded border border-border/40 bg-muted px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
              {breakdown ? `${breakdownTotal.toLocaleString()} classified` : "not reported"}
            </span>
          </CardHeader>
          <CardContent>
            {overview.isLoading ? (
              <div className="space-y-3">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} className="h-10 w-full" />
                ))}
              </div>
            ) : breakdownRows.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border/60 p-8 text-center text-xs text-muted-foreground">
                <Info className="mx-auto mb-2 h-5 w-5" aria-hidden="true" />
                <p>The backend did not return a risk breakdown for this organisation.</p>
                <p className="mt-1">No distribution is drawn, because an empty chart would imply zero accounts.</p>
              </div>
            ) : (
              <div className="space-y-3">
                {breakdownRows.map(({ tier, count }) => {
                  const meta = riskMeta(tier);
                  const value = count ?? 0;
                  const pct = breakdownTotal > 0 ? (value / breakdownTotal) * 100 : 0;
                  return (
                    <div key={tier} className="space-y-1">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="flex items-center gap-1.5 font-medium text-foreground">
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{ backgroundColor: meta.color }}
                            aria-hidden="true"
                          />
                          {meta.label}
                        </span>
                        <span className="font-mono text-muted-foreground">
                          {value.toLocaleString()} · {pct.toFixed(1)}%
                        </span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full border border-border/30 bg-muted/60">
                        <div
                          className="h-full rounded-full"
                          style={{ width: `${pct}%`, backgroundColor: meta.color }}
                        />
                      </div>
                    </div>
                  );
                })}
                <p className="pt-1 text-[11px] text-muted-foreground">
                  Tiers not present in <code className="font-mono">risk_breakdown</code> are shown as
                  missing, not as zero.
                </p>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Evidence quality and abstention */}
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm font-semibold">
              <Layers className="h-4 w-4 text-violet-400" aria-hidden="true" />
              Evidence quality
            </CardTitle>
            <CardDescription>Score provenance reported by the pipeline.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {health.isLoading ? (
              <Skeleton className="h-32 w-full" />
            ) : v2 ? (
              <>
                <Field label="Score type" value={v2.score_type} mono warn={v2.score_type === "UNVALIDATED_RISK_INDEX"} />
                <Field label="Validation" value={v2.validation_status} mono warn={v2.validation_status !== "VALIDATED"} />
                <Field label="Calibration" value={v2.calibration_status} mono warn={v2.calibration_status !== "CALIBRATED"} />
                <Field
                  label="Active model"
                  value={
                    v2.active_primary_model
                      ? `${v2.active_primary_model}${v2.model_version ? ` v${v2.model_version}` : ""}`
                      : undefined
                  }
                  mono
                />
                <div className="rounded-md border border-border/50 bg-muted/30 p-2.5">
                  <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
                    Excluded layers
                  </p>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {v2.excluded_layers?.length ? (
                      v2.excluded_layers.map((layer) => (
                        <span
                          key={layer}
                          className="rounded border border-risk-unknown/30 bg-risk-unknown/10 px-1.5 py-0.5 font-mono text-[10px] text-risk-unknown"
                        >
                          {layer} · signal missing
                        </span>
                      ))
                    ) : (
                      <span className="font-mono text-[10px] text-muted-foreground">not reported</span>
                    )}
                  </div>
                </div>
                <Link href="/models" className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline">
                  Open model governance
                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                </Link>
              </>
            ) : (
              <div className="rounded-md border border-dashed border-border/60 p-3 text-muted-foreground">
                <p>Intelligence-v2 status was not reported by <code className="font-mono">/system/pipeline-health</code>.</p>
                <p className="mt-1">Abstain rate is not exposed by this endpoint (backend gap).</p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Pipeline services — no hardcoded PASSING/ONLINE */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold">Pipeline services</CardTitle>
              <span
                className={
                  health.data?.status === "HEALTHY"
                    ? "rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400"
                    : "rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-400"
                }
              >
                {health.isLoading ? "CHECKING" : health.data?.status ?? "NOT REPORTED"}
              </span>
            </div>
            <CardDescription>
              {health.data
                ? health.data.degraded_services?.length
                  ? `Degraded: ${health.data.degraded_services.join(", ")}`
                  : "No degraded services reported."
                : "Live service states are unknown until the backend responds."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {health.isLoading
              ? [0, 1, 2].map((i) => <Skeleton key={i} className="h-10 w-full" />)
              : coreServices.map((key) => {
                  const status = serviceStatus(services[key]?.status);
                  return (
                    <div
                      key={key}
                      className="flex items-center justify-between rounded-md border border-border/60 bg-muted/20 p-2.5"
                    >
                      <div className="flex items-center gap-2">
                        <Cpu className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                        <span className="font-mono text-xs text-foreground">{key}</span>
                      </div>
                      <span
                        className={
                          status.tone === "ok"
                            ? "font-mono text-[10px] text-emerald-400"
                            : status.tone === "warn"
                              ? "font-mono text-[10px] text-amber-400"
                              : "font-mono text-[10px] text-muted-foreground"
                        }
                      >
                        {status.label}
                      </span>
                    </div>
                  );
                })}
            <Link href="/health" className="inline-flex items-center gap-1 pt-1 text-[11px] text-primary hover:underline">
              Full system health
              <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          </CardContent>
        </Card>

        {/* Drift / registry — admin-gated */}
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm font-semibold">
              <Boxes className="h-4 w-4 text-cyan-400" aria-hidden="true" />
              Registry &amp; drift
            </CardTitle>
            <CardDescription>Model artifact and drift status.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <Field label="Registry" value={registry?.status} mono warn={registry?.status !== "HEALTHY"} />
            <Field
              label="Models"
              value={
                typeof registry?.models_total === "number" ? String(registry.models_total) : undefined
              }
              mono
            />
            <Field
              label="Unavailable"
              value={registry?.unavailable_models?.length ? registry.unavailable_models.join(", ") : "none reported"}
              mono
              warn={Boolean(registry?.unavailable_models?.length)}
            />
            {perms.ready && !perms.canAdmin ? (
              <p className="rounded-md border border-border/50 bg-muted/30 p-2.5 text-[11px] text-muted-foreground">
                Drift requires an administrator role. The registry list is enforced server-side.
              </p>
            ) : drift.isLoading ? (
              <Skeleton className="h-10 w-full" />
            ) : drift.isError ? (
              <p className="text-[11px] text-amber-300">Drift status could not be loaded.</p>
            ) : (
              <Field
                label="Drift"
                value={formatDriftStatus(drift.data)}
                mono
                warn={drift.data?.status !== "OK" && drift.data?.status !== "STABLE"}
              />
            )}
            <Link href="/models" className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline">
              Model lifecycle
              <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          </CardContent>
        </Card>

        {/* Recent alerts */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-3">
            <div>
              <CardTitle className="text-sm font-semibold">Latest alerts</CardTitle>
              <CardDescription>Newest detections in this org.</CardDescription>
            </div>
            <Link href="/alerts" className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline">
              All
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          </CardHeader>
          <CardContent>
            {alerts.isLoading ? (
              <div className="space-y-2">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} className="h-12 w-full" />
                ))}
              </div>
            ) : (alerts.data?.items?.length ?? 0) === 0 ? (
              <div className="py-8 text-center text-xs text-muted-foreground">
                <ShieldCheck className="mx-auto mb-2 h-6 w-6" aria-hidden="true" />
                <p>No alerts were returned.</p>
                <p className="mt-1">This is not a clearance: open cases can still exist.</p>
              </div>
            ) : (
              <div className="divide-y divide-border/50">
                {alerts.data?.items?.slice(0, 5).map((alert) => (
                  <Link
                    key={alert.id}
                    href="/alerts"
                    className="flex items-center justify-between gap-2 py-2.5 text-xs hover:bg-muted/30"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-medium text-foreground">{alert.title}</p>
                      <div className="mt-0.5 flex items-center gap-2 font-mono text-[11px] text-muted-foreground">
                        <SeverityBadge severity={alert.severity} />
                        <span className="truncate">{alert.entity_id}</span>
                      </div>
                    </div>
                    <RiskBadge level={alert.risk_level} />
                  </Link>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function Field({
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
    <div className="flex items-center justify-between gap-3">
      <span className="text-muted-foreground">{label}</span>
      <span
        className={
          (mono ? "font-mono " : "") +
          (warn ? "text-amber-300" : "text-foreground") +
          " text-right"
        }
      >
        {value || "not reported"}
      </span>
    </div>
  );
}
