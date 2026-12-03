"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { api, getErrorMessage, isDemoMode } from "@/lib/api";
import { MOCK_OVERVIEW_METRICS, MOCK_ALERTS } from "@/lib/mockData";
import {
  Users,
  AlertTriangle,
  ShieldAlert,
  FolderKanban,
  RefreshCw,
  ArrowUpRight,
  TrendingUp,
  Activity,
  ShieldCheck,
  Zap,
  Layers,
  ArrowRight,
} from "lucide-react";
import { PageHeader } from "@/components/ui/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AreaChart,
  Area,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
  LabelList,
} from "recharts";

interface OverviewMetrics {
  total_accounts: number;
  total_transactions?: number;
  high_risk_accounts: number;
  flagged_entities?: number;
  active_alerts: number;
  open_cases: number;
  risk_breakdown?: Record<string, number>;
}

interface RecentAlert {
  id: string;
  title: string;
  severity: string;
  entity_id: string;
  risk_level: string;
  created_at: string;
}

interface PipelineHealth {
  status: string;
  degraded_services: string[];
  model_registry_health?: {
    status?: string;
    models_total?: number;
    degraded_models?: string[];
    unavailable_models?: string[];
  };
  services?: Record<string, any>;
}

const velocityData = [
  { time: "00:00", transactions: 1240, flagged: 12 },
  { time: "04:00", transactions: 890, flagged: 8 },
  { time: "08:00", transactions: 3420, flagged: 34 },
  { time: "12:00", transactions: 5120, flagged: 48 },
  { time: "16:00", transactions: 4890, flagged: 39 },
  { time: "20:00", transactions: 3100, flagged: 25 },
  { time: "23:59", transactions: 2150, flagged: 18 },
];

const EMPTY_METRICS: OverviewMetrics = {
  total_accounts: 0,
  high_risk_accounts: 0,
  active_alerts: 0,
  open_cases: 0,
};

export default function DashboardPage() {
  const demo = isDemoMode();
  const [metrics, setMetrics] = useState<OverviewMetrics>(
    demo ? MOCK_OVERVIEW_METRICS : EMPTY_METRICS
  );
  const [recentAlerts, setRecentAlerts] = useState<RecentAlert[]>(
    demo ? MOCK_ALERTS.slice(0, 5) : []
  );
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [health, setHealth] = useState<PipelineHealth | null>(null);

  async function loadData() {
    setError("");
    try {
      const [overviewRes, alertsRes, healthRes] = await Promise.allSettled([
        api.get("/analytics/overview"),
        api.get("/alerts?page_size=5"),
        api.get("/system/pipeline-health"),
      ]);

      if (healthRes.status === "fulfilled" && healthRes.value?.data) {
        setHealth(healthRes.value.data);
      } else {
        setHealth(null);
      }

      if (overviewRes.status === "fulfilled" && overviewRes.value?.data) {
        setMetrics(overviewRes.value.data);
      } else if (demo) {
        setMetrics(MOCK_OVERVIEW_METRICS);
      } else {
        setMetrics(EMPTY_METRICS);
        setError(getErrorMessage(overviewRes.status === "rejected" ? overviewRes.reason : "Overview unavailable"));
      }

      if (alertsRes.status === "fulfilled" && alertsRes.value?.data?.items) {
        setRecentAlerts(alertsRes.value.data.items);
      } else if (demo) {
        setRecentAlerts(MOCK_ALERTS.slice(0, 5));
      } else {
        setRecentAlerts([]);
      }
    } catch (err) {
      if (demo) {
        setMetrics(MOCK_OVERVIEW_METRICS);
        setRecentAlerts(MOCK_ALERTS.slice(0, 5));
      } else {
        setMetrics(EMPTY_METRICS);
        setRecentAlerts([]);
        setError(getErrorMessage(err));
      }
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }

  useEffect(() => {
    loadData();
  }, []);

  const handleRefresh = () => {
    setRefreshing(true);
    loadData();
  };

  const [riskViewMode, setRiskViewMode] = useState<"cohorts" | "all">("cohorts");

  const breakdown = metrics.risk_breakdown || {};
  const totalAcc = metrics.total_accounts ?? (demo ? 1959 : 0);
  const criticalCount =
    breakdown.CRITICAL !== undefined || breakdown.HIGH !== undefined
      ? (breakdown.CRITICAL || 0) + (breakdown.HIGH || 0)
      : metrics.high_risk_accounts ?? (demo ? 14 : 0);
  const elevatedCount = breakdown.ELEVATED ?? (demo ? 18 : 0);
  const moderateCount = breakdown.MODERATE ?? (demo ? 24 : 0);
  const lowRiskCount =
    breakdown.LOW !== undefined
      ? breakdown.LOW
      : Math.max(0, totalAcc - criticalCount - elevatedCount - moderateCount);
  const flaggedTotal = metrics.flagged_entities ?? criticalCount + elevatedCount + moderateCount;
  const compactCount = (val: number) =>
    val >= 1000 ? `${(val / 1000).toFixed(1)}k` : String(val);
  const pct = (count: number, denom: number) =>
    denom > 0 ? ((count / denom) * 100).toFixed(1) : "0.0";

  // When focusing on Risk Cohorts (Moderate, Elevated, Critical/High - 56 accounts)
  const riskCohortsData = [
    {
      tier: "Critical / High",
      count: criticalCount,
      percentage: pct(criticalCount, flaggedTotal),
      fill: "#ef4444",
    },
    {
      tier: "Elevated",
      count: elevatedCount,
      percentage: pct(elevatedCount, flaggedTotal),
      fill: "#f97316",
    },
    {
      tier: "Moderate",
      count: moderateCount,
      percentage: pct(moderateCount, flaggedTotal),
      fill: "#eab308",
    },
  ];

  // When viewing All Population
  const allPopulationData = [
    {
      tier: "Critical / High",
      count: criticalCount,
      percentage: pct(criticalCount, totalAcc),
      fill: "#ef4444",
    },
    {
      tier: "Elevated",
      count: elevatedCount,
      percentage: pct(elevatedCount, totalAcc),
      fill: "#f97316",
    },
    {
      tier: "Moderate",
      count: moderateCount,
      percentage: pct(moderateCount, totalAcc),
      fill: "#eab308",
    },
    {
      tier: "Low Risk",
      count: lowRiskCount,
      percentage: pct(lowRiskCount, totalAcc),
      fill: "#10b981",
    },
  ];

  const activeRiskData = riskViewMode === "cohorts" ? riskCohortsData : allPopulationData;

  return (
    <div className="space-y-6">
      {/* Top Header */}
      <PageHeader
        title="Security & Fraud Overview"
        description="Multi-layer detection overview, account behavioral health, and anomaly velocity."
      >
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={handleRefresh}
            disabled={refreshing}
            className="h-8 gap-1.5 text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>Sync Engine</span>
          </Button>
          <Link href="/alerts">
            <Button size="sm" className="h-8 gap-1.5 text-xs">
              <span>View Alerts</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </Button>
          </Link>
        </div>
      </PageHeader>

      {/* Error banner */}
      {error && (
        <div className="p-3.5 bg-destructive/15 border border-destructive/30 rounded-lg text-rose-300 text-xs flex items-center justify-between">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
            <span>{error}</span>
          </div>
          <Button variant="ghost" size="sm" onClick={loadData} className="h-7 text-xs text-rose-300 hover:text-white">
            Retry
          </Button>
        </div>
      )}

      {/* Live pipeline health: derived from the backend, never hardcoded */}
      {health && (
        <div className="bg-card border border-border/60 rounded-xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span
              className={`w-2.5 h-2.5 rounded-full ${
                health.status === "HEALTHY" ? "bg-emerald-400" : "bg-amber-400"
              }`}
            />
            <div>
              <div className="text-sm font-semibold text-foreground flex items-center gap-2">
                Pipeline Health
                <span
                  className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
                    health.status === "HEALTHY"
                      ? "text-emerald-400 border-emerald-500/30 bg-emerald-500/10"
                      : "text-amber-400 border-amber-500/30 bg-amber-500/10"
                  }`}
                >
                  {health.status}
                </span>
              </div>
              <p className="text-[11px] text-muted-foreground mt-0.5">
                {health.degraded_services?.length
                  ? `Degraded: ${health.degraded_services.join(", ")}`
                  : "All wired services report operational."}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted-foreground font-mono">
            <span>
              db:{" "}
              <span className="text-foreground">
                {health.services?.database?.dialect || "unknown"}
              </span>
            </span>
            <span>
              transformer:{" "}
              <span className="text-amber-300">
                {health.services?.temporal_engine?.transformer?.status || "unknown"}
              </span>
            </span>
            <span>
              registry:{" "}
              <span
                className={
                  health.model_registry_health?.status === "HEALTHY"
                    ? "text-emerald-300"
                    : "text-amber-300"
                }
              >
                {health.model_registry_health?.status || "unknown"}
              </span>
            </span>
            <span className="text-slate-500">
              score is a risk index, not a calibrated probability
            </span>
          </div>
        </div>
      )}

      {/* Primary Metrics Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          title="Monitored Accounts"
          value={metrics.total_accounts.toLocaleString()}
          icon={Users}
          loading={loading}
          trend={{ value: "Current snapshot", neutral: true }}
          description="Persisted account records"
          badge="Active Pool"
          badgeVariant="default"
        />
        <StatCard
          title="Mule Candidates"
          value={metrics.high_risk_accounts.toLocaleString()}
          icon={ShieldAlert}
          loading={loading}
          trend={{ value: metrics.high_risk_accounts > 0 ? "Action Required" : "Clean", positive: metrics.high_risk_accounts === 0 }}
          description="Composite risk index ≥ 60"
          badge={metrics.high_risk_accounts > 0 ? "High Risk" : "Zero Mules"}
          badgeVariant={metrics.high_risk_accounts > 0 ? "destructive" : "success"}
        />
        <StatCard
          title="Active Security Alerts"
          value={metrics.active_alerts.toLocaleString()}
          icon={AlertTriangle}
          loading={loading}
          trend={{ value: "Current snapshot", neutral: true }}
          description="Unresolved incidents"
          badge="Triggered"
          badgeVariant="warning"
        />
        <StatCard
          title="Open Cases Under Review"
          value={metrics.open_cases.toLocaleString()}
          icon={FolderKanban}
          loading={loading}
          trend={{ value: "Current snapshot", neutral: true }}
          description="Assigned investigators"
          badge="SOC Queue"
          badgeVariant="cyan"
        />
      </div>

      {/* Visual Analytics Section */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Anomaly Velocity Chart (2 cols) */}
        <Card className="lg:col-span-2">
          <CardHeader className="pb-2 flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold">Transaction Velocity & Anomaly Trends</CardTitle>
              <CardDescription>
                {demo
                  ? "Synthetic demo telemetry. Not production data."
                  : "No time-series telemetry endpoint is wired; this chart is empty outside demo mode."}
              </CardDescription>
            </div>
            <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-muted text-muted-foreground border border-border/40">
              {demo ? "Synthetic demo" : "Not wired"}
            </span>
          </CardHeader>
          <CardContent>
            <div className="h-64 w-full pt-4 relative">
              {!demo && (
                <div className="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-card/90 text-xs text-muted-foreground px-6 text-center">
                  No time-series telemetry endpoint is wired. The chart is intentionally
                  empty outside demo mode.
                </div>
              )}
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={demo ? velocityData : []} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
                  <defs>
                    <linearGradient id="txGradient" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.25} />
                      <stop offset="95%" stopColor="#3b82f6" stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id="flaggedGradient" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#ef4444" stopOpacity={0.4} />
                      <stop offset="95%" stopColor="#ef4444" stopOpacity={0.05} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#27272a" vertical={false} />
                  <XAxis dataKey="time" stroke="#71717a" fontSize={11} tickLine={false} />
                  {/* Primary Axis: Transactions Volume (0 - 6k) */}
                  <YAxis
                    yAxisId="left"
                    stroke="#71717a"
                    fontSize={11}
                    tickLine={false}
                    tickFormatter={(val) => (val >= 1000 ? `${(val / 1000).toFixed(0)}k` : val)}
                  />
                  {/* Secondary Axis: Flagged Anomalies (0 - 60) to eliminate line squashing */}
                  <YAxis
                    yAxisId="right"
                    orientation="right"
                    stroke="#f87171"
                    fontSize={11}
                    tickLine={false}
                    domain={[0, 60]}
                    tickFormatter={(val) => `${val}`}
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#18181b",
                      borderColor: "#27272a",
                      borderRadius: "8px",
                      fontSize: "12px",
                      color: "#f4f4f5",
                    }}
                  />
                  <Area
                    yAxisId="left"
                    type="monotone"
                    dataKey="transactions"
                    name="Transactions"
                    stroke="#3b82f6"
                    strokeWidth={2}
                    fillOpacity={1}
                    fill="url(#txGradient)"
                  />
                  <Area
                    yAxisId="right"
                    type="monotone"
                    dataKey="flagged"
                    name="Flagged Anomalies"
                    stroke="#ef4444"
                    strokeWidth={2.5}
                    fillOpacity={1}
                    fill="url(#flaggedGradient)"
                    dot={{ r: 3, fill: "#ef4444", strokeWidth: 1, stroke: "#18181b" }}
                    activeDot={{ r: 5, fill: "#ef4444", stroke: "#fff", strokeWidth: 2 }}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
            <div className="flex items-center justify-center gap-6 mt-3 text-xs text-muted-foreground border-t border-border/40 pt-3">
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-blue-500" />
                <span>Legitimate Volume (Left Axis)</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-rose-500" />
                <span className="text-rose-400 font-medium">Flagged Deviations (Right Axis)</span>
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Risk Distribution Breakdown (1 col) */}
        <Card className="flex flex-col justify-between">
          <CardHeader className="pb-2 flex flex-row items-start justify-between gap-2">
            <div>
              <CardTitle className="text-sm font-semibold">Account Risk Distribution</CardTitle>
              <CardDescription>
                {riskViewMode === "cohorts"
                  ? demo
                    ? `${flaggedTotal} flagged accounts in elevated cohorts (synthetic demo)`
                    : `${criticalCount} high/critical accounts; the overview endpoint does not break out elevated or moderate tiers`
                  : `${totalAcc.toLocaleString()} persisted accounts`}
              </CardDescription>
            </div>
            {/* View Mode Switcher */}
            <div className="flex items-center gap-1 bg-muted/60 p-0.5 rounded-lg border border-border/40 shrink-0">
              <button
                type="button"
                onClick={() => setRiskViewMode("cohorts")}
                className={`px-2 py-0.5 text-[10px] font-medium rounded transition-all ${
                  riskViewMode === "cohorts"
                    ? "bg-primary text-primary-foreground shadow-xs font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                }`}
                title="Focus on anomalous cohorts (Moderate, Elevated, Critical)"
              >
                Risk Cohorts
              </button>
              <button
                type="button"
                onClick={() => setRiskViewMode("all")}
                className={`px-2 py-0.5 text-[10px] font-medium rounded transition-all ${
                  riskViewMode === "all"
                    ? "bg-primary text-primary-foreground shadow-xs font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                }`}
                title="View complete population including low risk baseline"
              >
                All ({compactCount(totalAcc)})
              </button>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {/* Quick summary badges */}
            <div className="grid grid-cols-4 gap-1.5 text-center">
              <div className="p-1 rounded bg-emerald-500/10 border border-emerald-500/20">
                <div className="text-[9px] text-muted-foreground font-mono">Low</div>
                <div className="text-xs font-bold text-emerald-400 font-mono">{compactCount(lowRiskCount)}</div>
              </div>
              <div className="p-1 rounded bg-amber-500/10 border border-amber-500/20">
                <div className="text-[9px] text-muted-foreground font-mono">Mod</div>
                <div className="text-xs font-bold text-amber-400 font-mono">{moderateCount}</div>
              </div>
              <div className="p-1 rounded bg-orange-500/10 border border-orange-500/20">
                <div className="text-[9px] text-muted-foreground font-mono">Elev</div>
                <div className="text-xs font-bold text-orange-400 font-mono">{elevatedCount}</div>
              </div>
              <div className="p-1 rounded bg-rose-500/10 border border-rose-500/20">
                <div className="text-[9px] text-muted-foreground font-mono">Crit</div>
                <div className="text-xs font-bold text-rose-400 font-mono">{criticalCount}</div>
              </div>
            </div>

            <div className="h-48 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={activeRiskData}
                  layout="vertical"
                  margin={{ top: 5, right: 35, left: 10, bottom: 5 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#27272a" horizontal={false} />
                  <XAxis
                    type="number"
                    stroke="#71717a"
                    fontSize={10}
                    domain={[0, "auto"]}
                    tickFormatter={(val) => (val >= 1000 ? `${(val / 1000).toFixed(0)}k` : val)}
                  />
                  <YAxis
                    dataKey="tier"
                    type="category"
                    stroke="#71717a"
                    fontSize={11}
                    width={riskViewMode === "cohorts" ? 95 : 80}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: "rgba(255, 255, 255, 0.05)" }}
                    contentStyle={{
                      backgroundColor: "#18181b",
                      borderColor: "#27272a",
                      borderRadius: "8px",
                      fontSize: "12px",
                      color: "#f4f4f5",
                    }}
                    formatter={(val: any, name: any, item: any) => [
                      `${val} accounts (${item.payload.percentage}% of ${riskViewMode === "cohorts" ? "flagged cohort" : "total"})`,
                      "Population",
                    ]}
                  />
                  <Bar dataKey="count" radius={[0, 4, 4, 0]} minPointSize={14}>
                    <LabelList
                      dataKey="count"
                      position="right"
                      fill="#e4e4e7"
                      fontSize={11}
                      fontWeight={600}
                      formatter={(val: any) => `${val}`}
                    />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="mt-2 text-[11px] text-muted-foreground/80 border-t border-border/40 pt-2 flex items-center justify-between">
              <span>
                {riskViewMode === "cohorts"
                  ? `${flaggedTotal.toLocaleString()} Flagged Entities`
                  : `${totalAcc.toLocaleString()} Total Entities`}
              </span>
              <span className="font-mono text-rose-400 font-semibold">
                {criticalCount.toLocaleString()} High-Risk Candidates
              </span>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Detection Pipeline Telemetry & Recent Incidents */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Detection Pipeline Engine Architecture (1 col) */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold">Multi-Layer Architecture</CardTitle>
              <span className="flex items-center gap-1 text-[10px] text-emerald-400 font-medium">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                Engaged
              </span>
            </div>
            <CardDescription>Active algorithmic pipeline inspecting streaming events.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex items-center justify-between p-2.5 rounded-md border border-border/60 bg-muted/20">
              <div className="flex items-center gap-2.5">
                <Zap className="w-4 h-4 text-amber-400" />
                <div>
                  <p className="text-xs font-medium text-foreground">Layer 1: Velocity Thresholds</p>
                  <p className="text-[10px] text-muted-foreground">Burst frequency & rapid liquidation</p>
                </div>
              </div>
              <span className="text-[10px] font-mono text-emerald-400 font-medium">PASSING</span>
            </div>

            <div className="flex items-center justify-between p-2.5 rounded-md border border-border/60 bg-muted/20">
              <div className="flex items-center gap-2.5">
                <Layers className="w-4 h-4 text-blue-400" />
                <div>
                  <p className="text-xs font-medium text-foreground">Layer 2: Graph Clustering</p>
                  <p className="text-[10px] text-muted-foreground">Topological fan-in/fan-out cycles</p>
                </div>
              </div>
              <span className="text-[10px] font-mono text-emerald-400 font-medium">SCANNING</span>
            </div>

            <div className="flex items-center justify-between p-2.5 rounded-md border border-border/60 bg-muted/20">
              <div className="flex items-center gap-2.5">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <div>
                  <p className="text-xs font-medium text-foreground">Layer 3: Behavioral ML Scorer</p>
                  <p className="text-[10px] text-muted-foreground">Isolation Forest + graph rules</p>
                </div>
              </div>
              <span className="text-[10px] font-mono text-emerald-400 font-medium">ONLINE</span>
            </div>
          </CardContent>
        </Card>

        {/* Live Incident Stream (2 cols) */}
        <Card className="lg:col-span-2">
          <CardHeader className="pb-3 flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold">Latest Security Alerts</CardTitle>
              <CardDescription>Recent suspicious activities requiring compliance review.</CardDescription>
            </div>
            <Link href="/alerts">
              <Button variant="ghost" size="sm" className="h-7 text-xs gap-1">
                <span>All Alerts</span>
                <ArrowRight className="w-3 h-3" />
              </Button>
            </Link>
          </CardHeader>
          <CardContent>
            {loading ? (
              <div className="space-y-2">
                {[1, 2, 3].map((i) => (
                  <Skeleton key={i} className="h-12 w-full" />
                ))}
              </div>
            ) : recentAlerts.length === 0 ? (
              <div className="py-8 text-center text-xs text-muted-foreground">
                No active security alerts in this cycle. System state is clean.
              </div>
            ) : (
              <div className="divide-y divide-border/50">
                {recentAlerts.map((alert) => (
                  <div key={alert.id} className="py-2.5 flex items-center justify-between gap-3 text-xs">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="h-2 w-2 rounded-full bg-rose-500 shrink-0" />
                      <div className="min-w-0">
                        <p className="font-medium text-foreground truncate">{alert.title}</p>
                        <div className="flex items-center gap-2 mt-0.5 text-[11px] text-muted-foreground font-mono">
                          <span>Target: {alert.entity_id}</span>
                          <span>•</span>
                          <span>{new Date(alert.created_at).toLocaleTimeString()}</span>
                        </div>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <RiskBadge level={alert.risk_level} />
                      <Link href="/alerts">
                        <Button variant="ghost" size="icon" className="h-7 w-7 text-muted-foreground hover:text-foreground">
                          <ArrowUpRight className="w-3.5 h-3.5" />
                        </Button>
                      </Link>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
