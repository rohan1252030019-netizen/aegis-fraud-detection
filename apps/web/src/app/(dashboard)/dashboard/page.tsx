"use client";

import React, { useMemo } from "react";
import Link from "next/link";
import {
  ArrowRight,
  ArrowUpRight,
  Bell,
  BriefcaseBusiness,
  Building2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useAlerts, useCases, useOverview, usePipelineHealth, useRecentAlerts } from "@/hooks/api";
import { usePermissions } from "@/components/ui/rbac";
import { PageHeader } from "@/components/ui/page-header";
import { StatCard, StatGrid } from "@/components/ui/stat-card";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ChartContainer } from "@/components/ui/chart-container";
import { Button } from "@/components/ui/button";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { SeverityBadge } from "@/components/ui/SeverityBadge";
import { StatusBadge } from "@/components/ui/status-badge";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState, LoadingState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { InfoHint } from "@/components/ui/tooltip";
import { useResolvedTheme, CHART_COLORS } from "@/hooks/useResolvedTheme";
import { RISK_FILTER_TIERS, riskMeta } from "@/lib/risk";
import { formatDateTime, formatNumber, formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const SERVICE_LABELS: Record<string, string> = {
  database: "Database",
  temporal_engine: "Temporal analysis",
  fraud_engine: "Fraud scoring",
  graph_engine: "Graph analysis",
  behavioral_engine: "Behavioural analysis",
  transformer_engine: "Sequence model",
  redis: "Redis cache",
  neo4j: "Graph store",
  clickhouse: "Analytics store",
  ml_service: "ML service",
  kafka: "Event stream",
};

const PRIORITY_ORDER: Record<string, number> = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 };
const SEVERITY_ORDER: Record<string, number> = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 };

function ChartTooltip({
  active,
  payload,
  label,
  kind,
}: {
  active?: boolean;
  payload?: Array<{ value?: number; payload?: Record<string, unknown> }>;
  label?: string;
  kind: "count" | "amount" | "risk" | "alert";
}) {
  if (!active || !payload?.length) return null;
  const item = payload[0];
  const name = (item.payload?.name as string) ?? label ?? "";
  return (
    <div className="rounded-lg border border-border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-lg">
      <p className="font-medium">{name}</p>
      <p className="mt-0.5 text-muted-foreground">
        {kind === "risk"
          ? `${formatNumber(Number(item.value ?? 0))} accounts`
          : kind === "alert"
            ? `${formatNumber(Number(item.value ?? 0))} alerts`
            : kind === "amount"
              ? `Volume: ${formatNumber(Number(item.value ?? 0), 2)}`
              : `${formatNumber(Number(item.value ?? 0))} transactions`}
      </p>
    </div>
  );
}

export default function DashboardPage() {
  const overview = useOverview();
  const alerts = useRecentAlerts(6);
  const health = usePipelineHealth();
  const cases = useCases();
  const alertWindow = useAlerts();
  const perms = usePermissions();
  const theme = useResolvedTheme();
  const palette = CHART_COLORS[theme];

  const metrics = overview.data;
  const breakdown = metrics?.risk_breakdown ?? null;

  const riskRows = useMemo(() => {
    if (!breakdown) return [];
    return RISK_FILTER_TIERS.map((tier) => {
      const raw = breakdown[tier];
      return {
        tier,
        name: riskMeta(tier).label,
        count: typeof raw === "number" ? raw : null,
      };
    }).filter((row) => row.count !== null) as Array<{ tier: string; name: string; count: number }>;
  }, [breakdown]);

  const riskTotal = riskRows.reduce((sum, row) => sum + row.count, 0);

  const severityRows = useMemo(() => {
    const items = alertWindow.data?.items ?? [];
    const counts = new Map<string, number>();
    for (const alert of items) {
      const key = (alert.severity ?? "UNKNOWN").toUpperCase();
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return Array.from(counts.entries())
      .map(([severity, count]) => ({
        severity,
        name: severity.charAt(0) + severity.slice(1).toLowerCase(),
        count,
      }))
      .sort((a, b) => (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9));
  }, [alertWindow.data]);

  const alertWindowSize = alertWindow.data?.items.length ?? 0;

  const priorityCases = useMemo(() => {
    const items = cases.data?.items ?? [];
    return [...items]
      .filter((item) => !["CLOSED", "REJECTED"].includes((item.status ?? "").toUpperCase()))
      .sort((a, b) => {
        const pa = PRIORITY_ORDER[(a.priority ?? "").toUpperCase()] ?? 9;
        const pb = PRIORITY_ORDER[(b.priority ?? "").toUpperCase()] ?? 9;
        if (pa !== pb) return pa - pb;
        return (b.created_at ?? "").localeCompare(a.created_at ?? "");
      })
      .slice(0, 4);
  }, [cases.data]);

  const recentAlerts = alerts.data?.items ?? [];
  const refreshing =
    overview.isFetching || alerts.isFetching || health.isFetching || alertWindow.isFetching || cases.isFetching;

  function refreshAll() {
    void overview.refetch();
    void alerts.refetch();
    void health.refetch();
    void alertWindow.refetch();
    void cases.refetch();
  }

  const services = health.data?.services ?? {};
  const serviceKeys = Object.keys(services).slice(0, 6);
  const degradedNames = health.data?.degraded_services ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Security & Fraud Overview"
        description="Your organization's current detection posture, investigation priorities and system health."
      >
        <Button variant="outline" size="sm" onClick={refreshAll} disabled={refreshing} className="gap-2">
          <RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} aria-hidden="true" />
          Refresh
        </Button>
        <Link
          href="/alerts"
          className="inline-flex h-9 items-center gap-2 rounded-lg bg-primary px-3.5 text-xs font-medium text-primary-foreground shadow-xs transition-colors hover:bg-primary/90"
        >
          View alerts
          <ArrowRight className="h-4 w-4" aria-hidden="true" />
        </Link>
      </PageHeader>

      {overview.isError && (
        <ErrorState
          title="Overview metrics could not be loaded"
          message={overview.error instanceof Error ? overview.error.message : "Please retry."}
          onRetry={() => void overview.refetch()}
        />
      )}

      <StatGrid>
        <StatCard
          title="Monitored accounts"
          value={metrics ? formatNumber(metrics.total_accounts) : "—"}
          icon={Building2}
          loading={overview.isLoading}
          description="Accounts in your organization"
        />
        <StatCard
          title="High-risk accounts"
          value={metrics ? formatNumber(metrics.high_risk_accounts) : "—"}
          icon={ShieldAlert}
          loading={overview.isLoading}
          description="Above the high-risk threshold"
        />
        <StatCard
          title="Active alerts"
          value={metrics ? formatNumber(metrics.active_alerts) : "—"}
          icon={Bell}
          loading={overview.isLoading}
          description="Unresolved detections awaiting triage"
        />
        <StatCard
          title="Open cases"
          value={metrics ? formatNumber(metrics.open_cases) : "—"}
          icon={BriefcaseBusiness}
          loading={overview.isLoading}
          description="Investigations in progress"
        />
      </StatGrid>

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartContainer
          className="min-w-0 lg:col-span-2"
          title="Alert volume by severity"
          description={
            alertWindow.data
              ? `Severity mix across the latest ${formatNumber(alertWindowSize)} alerts in this organization.`
              : "Severity mix of recent alerts."
          }
          action={
            <Link href="/alerts" className="text-xs font-medium text-link hover:underline">
              Open alerts
            </Link>
          }
          summary={
            severityRows.length
              ? `Latest ${alertWindowSize} alerts by severity: ${severityRows.map((item) => `${item.name}: ${item.count}`).join(", ")}.`
              : "No alerts available to chart."
          }
        >
          {alertWindow.isLoading ? (
            <div className="flex h-full items-center justify-center">
              <Skeleton className="h-48 w-full" />
            </div>
          ) : alertWindow.isError ? (
            <div className="flex h-full items-center justify-center">
              <ErrorState
                title="Alert volume unavailable"
                message={alertWindow.error instanceof Error ? alertWindow.error.message : "Could not load alerts."}
                onRetry={() => void alertWindow.refetch()}
                className="w-full"
              />
            </div>
          ) : severityRows.length === 0 ? (
            <div className="flex h-full items-center justify-center">
              <EmptyState
                icon={Bell}
                title="No alerts to chart yet"
                description="Severity counts appear once alerts are raised for this organization. No estimated or synthetic volume is drawn."
                className="py-6"
              />
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={severityRows} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
                <CartesianGrid stroke={palette.grid} strokeDasharray="4 4" vertical={false} />
                <XAxis
                  dataKey="name"
                  tick={{ fill: palette.axis, fontSize: 12 }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  allowDecimals={false}
                  tick={{ fill: palette.axis, fontSize: 12 }}
                  axisLine={false}
                  tickLine={false}
                />
                <RechartsTooltip
                  cursor={{ fill: palette.grid, opacity: 0.35 }}
                  content={(props) => <ChartTooltip {...(props as any)} kind="alert" />}
                />
                <Bar dataKey="count" name="Alerts" radius={[6, 6, 0, 0]} maxBarSize={72} isAnimationActive={false}>
                  {severityRows.map((row) => (
                    <Cell key={row.severity} fill={palette.severity[row.severity] ?? palette.primary} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </ChartContainer>

        <Card className="min-w-0">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between gap-2">
              <CardTitle>Account risk distribution</CardTitle>
              <InfoHint
                label="About risk distribution"
                text="Risk tiers come from the evidence-weighted risk index. They help prioritize investigations and are not calibrated fraud probabilities."
              />
            </div>
            <CardDescription>
              {riskTotal > 0 ? `${formatNumber(riskTotal)} classified accounts` : "Awaiting classification data"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {overview.isLoading ? (
              <div className="space-y-3">
                <Skeleton className="mx-auto h-40 w-40 rounded-full" />
                <Skeleton className="h-4 w-full" />
              </div>
            ) : riskRows.length === 0 ? (
              <EmptyState
                icon={ShieldCheck}
                title="No risk breakdown yet"
                description="The backend did not return a risk distribution for this organization. No tiers are inferred."
                className="py-6"
              />
            ) : (
              <>
                <div className="h-[190px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={riskRows}
                        dataKey="count"
                        nameKey="name"
                        innerRadius={52}
                        outerRadius={78}
                        paddingAngle={2}
                        stroke="transparent"
                        isAnimationActive={false}
                      >
                        {riskRows.map((row) => (
                          <Cell key={row.tier} fill={palette.risk[row.tier] ?? palette.primary} />
                        ))}
                      </Pie>
                      <RechartsTooltip content={(props) => <ChartTooltip {...(props as any)} kind="risk" />} />
                    </PieChart>
                  </ResponsiveContainer>
                </div>
                <ul className="mt-2 space-y-2">
                  {riskRows.map((row) => (
                    <li key={row.tier} className="flex items-center justify-between gap-3 text-[13px]">
                      <span className="flex items-center gap-2 text-muted-foreground">
                        <span
                          className="h-2.5 w-2.5 rounded-full"
                          style={{ backgroundColor: palette.risk[row.tier] ?? palette.primary }}
                          aria-hidden="true"
                        />
                        {row.name}
                      </span>
                      <span className="tabular text-foreground">
                        {formatNumber(row.count)}
                        <span className="ml-1.5 text-xs text-muted-foreground">
                          {riskTotal > 0 ? `${((row.count / riskTotal) * 100).toFixed(1)}%` : ""}
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
                <p className="mt-4 border-t border-border pt-3 text-xs leading-5 text-muted-foreground">
                  Scores prioritize investigations and are not fraud probabilities.{" "}
                  {perms.canAdmin && (
                    <Link href="/models" className="font-medium text-link hover:underline">
                      Model governance
                    </Link>
                  )}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="min-w-0 lg:col-span-2">
          <CardHeader className="flex flex-row items-start justify-between gap-3 pb-3">
            <div className="min-w-0 flex-1">
              <CardTitle>Recent alerts</CardTitle>
              <CardDescription>Latest detections raised for your organization.</CardDescription>
            </div>
            <Link href="/alerts" className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap pt-0.5 text-xs font-medium text-link hover:underline">
              View all
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </CardHeader>
          <CardContent className="px-0 pb-0">
            {alerts.isLoading ? (
              <div className="space-y-3 px-5 pb-5">
                {[0, 1, 2].map((index) => (
                  <Skeleton key={index} className="h-14 w-full" />
                ))}
              </div>
            ) : alerts.isError ? (
              <div className="px-5 pb-5">
                <ErrorState
                  title="Alerts unavailable"
                  message={alerts.error instanceof Error ? alerts.error.message : "Could not load alerts."}
                  onRetry={() => void alerts.refetch()}
                />
              </div>
            ) : recentAlerts.length === 0 ? (
              <EmptyState
                icon={ShieldCheck}
                title="No alerts yet"
                description="No detections have been raised for this organization. This is not a clearance on its own."
                className="py-8"
              />
            ) : (
              <ul className="divide-y divide-border border-t border-border">
                {recentAlerts.map((alert) => (
                  <li key={alert.id} className="flex min-w-0 flex-col gap-1.5 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0 flex-1">
                      <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
                        <SeverityBadge severity={alert.severity} />
                        <span className="min-w-0 max-w-full truncate text-sm font-medium text-foreground">{alert.title}</span>
                      </div>
                      <p className="mt-1 truncate text-xs text-muted-foreground">
                        <span className="font-mono text-foreground/80">{alert.entity_id || "Unknown entity"}</span>
                        {" · "}
                        {formatRelativeTime(alert.created_at)}
                        {" · "}
                        {alert.status ? alert.status.toLowerCase().replace(/_/g, " ") : "status not reported"}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {alert.risk_level && <RiskBadge level={alert.risk_level} qualifier="risk index" />}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <div className="min-w-0 space-y-6">
          <Card className="min-w-0">
            <CardHeader className="flex flex-row items-start justify-between gap-3 pb-3">
              <div className="min-w-0 flex-1">
                <CardTitle>Priority investigations</CardTitle>
                <CardDescription>Open cases ordered by priority.</CardDescription>
              </div>
              <Link href="/cases" className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap pt-0.5 text-xs font-medium text-link hover:underline">
                Cases
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </CardHeader>
            <CardContent>
              {cases.isLoading ? (
                <div className="space-y-3">
                  {[0, 1, 2].map((index) => (
                    <Skeleton key={index} className="h-12 w-full" />
                  ))}
                </div>
              ) : priorityCases.length === 0 ? (
                <EmptyState
                  icon={BriefcaseBusiness}
                  title="No open cases"
                  description="Open investigations will appear here when an analyst creates or escalates one."
                  className="py-5"
                />
              ) : (
                <ul className="space-y-1">
                  {priorityCases.map((item) => (
                    <li key={item.id}>
                      <Link
                        href={`/cases?case_id=${encodeURIComponent(item.id)}`}
                        className="flex items-start justify-between gap-3 rounded-lg px-2.5 py-2.5 transition-colors hover:bg-hover"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-[13px] font-medium text-foreground">{item.title}</p>
                          <p className="mt-0.5 text-xs text-muted-foreground">
                            {item.case_number} · {item.status ? item.status.toLowerCase().replace(/_/g, " ") : "status unknown"}
                          </p>
                        </div>
                        <span
                          className={cn(
                            "shrink-0 rounded-full border px-2 py-0.5 text-2xs font-medium",
                            ["CRITICAL", "HIGH"].includes((item.priority ?? "").toUpperCase())
                              ? "border-danger/25 bg-danger/10 text-danger"
                              : "border-border bg-muted text-muted-foreground"
                          )}
                        >
                          {item.priority ? item.priority.charAt(0) + item.priority.slice(1).toLowerCase() : "Normal"}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card className="min-w-0">
            <CardHeader className="flex flex-row items-start justify-between gap-3 pb-3">
              <div className="min-w-0 flex-1">
                <CardTitle>System health</CardTitle>
                <CardDescription>Core services at a glance.</CardDescription>
              </div>
              <Link href="/health" className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap pt-0.5 text-xs font-medium text-link hover:underline">
                Details
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </CardHeader>
            <CardContent>
              {health.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-6 w-full" />
                  <Skeleton className="h-6 w-3/4" />
                </div>
              ) : health.isError || !health.data ? (
                <ErrorState
                  title="Health unavailable"
                  message={health.error instanceof Error ? health.error.message : "Could not load system health."}
                  onRetry={() => void health.refetch()}
                />
              ) : (
                <>
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <StatusBadge status={health.data.status} label={health.data.status === "HEALTHY" ? "All systems operational" : undefined} />
                    {degradedNames.length > 0 && (
                      <span className="text-xs text-muted-foreground">
                        {degradedNames.length} service{degradedNames.length === 1 ? "" : "s"} need attention
                      </span>
                    )}
                  </div>
                  {serviceKeys.length > 0 ? (
                    <ul className="space-y-2">
                      {serviceKeys.slice(0, 4).map((key) => {
                        const state = services[key]?.status ?? "UNKNOWN";
                        const ok = ["HEALTHY", "OPERATIONAL", "CONNECTED", "READY"].includes(String(state).toUpperCase());
                        return (
                          <li key={key} className="flex items-center justify-between gap-3 text-[13px]">
                            <span className="text-muted-foreground">{SERVICE_LABELS[key] ?? key.replace(/_/g, " ")}</span>
                            <span className={cn("flex items-center gap-1.5 font-medium", ok ? "text-success" : "text-warning")}>
                              <span className={cn("h-1.5 w-1.5 rounded-full", ok ? "bg-success" : "bg-warning")} aria-hidden="true" />
                              {ok ? "Healthy" : "Attention"}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p className="text-xs text-muted-foreground">No service statuses were reported.</p>
                  )}
                </>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {overview.data && (
        <p className="text-xs text-muted-foreground">
          Last updated {formatDateTime(new Date().toISOString())}. Every metric is returned by the backend or
          marked as unavailable; no values are estimated.
        </p>
      )}
    </div>
  );
}
