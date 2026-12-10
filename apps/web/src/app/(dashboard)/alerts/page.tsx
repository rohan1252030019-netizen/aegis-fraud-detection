"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useAlerts } from "@/hooks/api";
import { usePagination } from "@/hooks/usePagination";
import { AlertItem } from "@/types/api";
import { SeverityBadge } from "@/components/ui/SeverityBadge";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ALERT_SEVERITIES } from "@/lib/risk";
import { LiveMlAlertsPanel } from "@/components/ml/LiveMlAlertsPanel";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Copy,
  Info,
  RefreshCw,
  Search,
  ShieldAlert,
} from "lucide-react";

const severityLabels: Record<string, string> = {
  ALL: "All severities",
  CRITICAL: "Critical",
  HIGH: "High",
  MEDIUM: "Medium",
  LOW: "Low",
};

export default function AlertsPage() {
  const { data, isLoading, isFetching, isError, error, refetch } = useAlerts();
  const [severityFilter, setSeverityFilter] = useState("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedAlert, setSelectedAlert] = useState<AlertItem | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const alerts = data?.items ?? [];

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return alerts.filter((alert) => {
      const matchesSeverity =
        severityFilter === "ALL" ||
        (alert.severity ?? "").toUpperCase() === severityFilter;
      const matchesSearch =
        !q ||
        (alert.title ?? "").toLowerCase().includes(q) ||
        (alert.entity_id ?? "").toLowerCase().includes(q) ||
        (alert.alert_type ?? "").toLowerCase().includes(q);
      return matchesSeverity && matchesSearch;
    });
  }, [alerts, severityFilter, searchQuery]);

  const pagination = usePagination({ total: filtered.length, pageSize: 15 });
  const pageRows = filtered.slice(
    (pagination.page - 1) * pagination.pageSize,
    pagination.page * pagination.pageSize
  );

  function copy(text: string, event: React.MouseEvent) {
    event.stopPropagation();
    void navigator.clipboard.writeText(text);
    setCopiedId(text);
    window.setTimeout(() => setCopiedId(null), 1500);
  }

  const columns: Column<AlertItem>[] = [
    {
      key: "severity",
      header: "Severity",
      className: "w-32",
      cell: (alert) => <SeverityBadge severity={alert.severity} />,
    },
    {
      key: "title",
      header: "Alert event",
      cell: (alert) => (
        <span className="text-xs font-medium text-foreground">{alert.title}</span>
      ),
    },
    {
      key: "entity",
      header: "Entity target",
      className: "w-44",
      cell: (alert) => (
        <div className="flex items-center gap-1 font-mono text-xs text-foreground/90">
          <span>{alert.entity_id || "—"}</span>
          {alert.entity_id && (
            <button
              type="button"
              onClick={(event) => copy(alert.entity_id, event)}
              aria-label={`Copy entity id ${alert.entity_id}`}
              className="rounded p-0.5 text-muted-foreground hover:text-foreground"
            >
              {copiedId === alert.entity_id ? (
                <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
              ) : (
                <Copy className="h-3 w-3" aria-hidden="true" />
              )}
            </button>
          )}
        </div>
      ),
    },
    {
      key: "type",
      header: "Detection layer",
      className: "w-48",
      cell: (alert) => (
        <span className="rounded border border-border/40 bg-muted/70 px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
          {alert.alert_type || "not reported"}
        </span>
      ),
    },
    {
      key: "risk",
      header: "Risk tier",
      className: "w-32",
      cell: (alert) => <RiskBadge level={alert.risk_level} />,
    },
    {
      key: "status",
      header: "Status",
      className: "w-28",
      cell: (alert) => (
        <span className="rounded border border-border/40 bg-muted/40 px-2 py-0.5 font-mono text-[10px] uppercase text-muted-foreground">
          {alert.status || "not reported"}
        </span>
      ),
    },
    {
      key: "created",
      header: "Timestamp (local)",
      className: "w-40 text-right",
      headerClassName: "text-right",
      cell: (alert) => (
        <span className="font-mono text-xs text-muted-foreground">
          {alert.created_at ? new Date(alert.created_at).toLocaleString() : "not reported"}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Security Alerts"
        description="Detections raised by the multi-layer pipeline. Severity is an alert classification; risk tier is the evidence-fusion index."
        badge={
          <span className="rounded-full border border-border/50 bg-muted/50 px-2 py-0.5 font-mono text-xs text-muted-foreground">
            {data?.total ?? 0} alerts returned
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void refetch()}
          disabled={isFetching}
          className="h-8 gap-1.5 text-xs"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </Button>
      </PageHeader>

      {isError && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3.5 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{error instanceof Error ? error.message : "Alerts could not be loaded."}</span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void refetch()} className="h-7 text-xs">
            Retry
          </Button>
        </div>
      )}

      <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
        <Tabs
          value={severityFilter}
          onValueChange={(value) => {
            setSeverityFilter(value);
            pagination.reset();
          }}
        >
          <TabsList aria-label="Filter by alert severity">
            <TabsTrigger value="ALL">All</TabsTrigger>
            {ALERT_SEVERITIES.map((severity) => (
              <TabsTrigger key={severity} value={severity}>
                {severityLabels[severity]}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="w-full sm:w-72">
          <Input
            placeholder="Search entity, title or type…"
            aria-label="Search alerts"
            value={searchQuery}
            onChange={(event) => {
              setSearchQuery(event.target.value);
              pagination.reset();
            }}
            icon={<Search className="h-3.5 w-3.5" />}
            className="h-9 text-xs"
          />
        </div>
      </div>

      <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground" role="note">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          Filtering and paging run over the latest {alerts.length} alerts returned by
          <code className="mx-1 font-mono">/alerts</code>
          because the endpoint does not yet accept <code className="font-mono">severity</code> or
          <code className="mx-1 font-mono">search</code> parameters (tracked backend gap).
        </span>
      </p>

      <div className="overflow-hidden rounded-lg border border-border/70 bg-card/70">
        <DataTable
          columns={columns}
          rows={pageRows}
          rowKey={(alert) => alert.id}
          loading={isLoading}
          isRowSelected={(alert) => selectedAlert?.id === alert.id}
          rowProps={(alert) => ({ "aria-label": `${alert.severity} alert: ${alert.title}` })}
          onRowClick={(alert) => setSelectedAlert(alert)}
          empty={{
            icon: ShieldAlert,
            title: "No matching alerts",
            description:
              severityFilter !== "ALL" || searchQuery
                ? "No alerts match the current filters in the returned window."
                : "The backend returned zero alerts. That is not a clearance — open cases may still exist.",
            actionLabel: severityFilter !== "ALL" || searchQuery ? "Reset filters" : undefined,
            onAction: () => {
              setSearchQuery("");
              setSeverityFilter("ALL");
            },
          }}
        />
        <PaginationFooter
          rangeStart={pagination.rangeStart}
          rangeEnd={pagination.rangeEnd}
          total={pagination.total}
          page={pagination.page}
          totalPages={pagination.totalPages}
          canPrev={pagination.canPrev}
          canNext={pagination.canNext}
          onPrev={pagination.prev}
          onNext={pagination.next}
          noun="alerts"
        />
      </div>

      <Dialog
        open={Boolean(selectedAlert)}
        onClose={() => setSelectedAlert(null)}
        title="Alert detail"
        description={
          selectedAlert
            ? `Severity ${selectedAlert.severity || "not reported"} · status ${selectedAlert.status || "not reported"}`
            : undefined
        }
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="ghost" size="sm" onClick={() => setSelectedAlert(null)}>
              Close
            </Button>
            <Link
              href={
                selectedAlert?.entity_id
                  ? `/graph?account=${encodeURIComponent(selectedAlert.entity_id)}`
                  : "/graph"
              }
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border/70 px-3 text-xs font-medium hover:bg-accent"
            >
              Inspect network
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        }
      >
        {selectedAlert && (
          <div className="space-y-4 text-xs">
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                Alert event
              </p>
              <p className="mt-1 text-sm font-medium text-foreground">{selectedAlert.title}</p>
              {selectedAlert.description && (
                <p className="mt-1 text-muted-foreground">{selectedAlert.description}</p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-md border border-border/50 bg-muted/30 p-3">
                <p className="text-[10px] uppercase text-muted-foreground">Severity</p>
                <div className="mt-1">
                  <SeverityBadge severity={selectedAlert.severity} />
                </div>
              </div>
              <div className="rounded-md border border-border/50 bg-muted/30 p-3">
                <p className="text-[10px] uppercase text-muted-foreground">Risk tier</p>
                <div className="mt-1">
                  <RiskBadge level={selectedAlert.risk_level} />
                </div>
              </div>
            </div>

            <dl className="space-y-2 rounded-md border border-border/50 bg-muted/30 p-3">
              <div className="flex items-center justify-between gap-3">
                <dt className="text-muted-foreground">Entity</dt>
                <dd className="font-mono text-foreground">{selectedAlert.entity_id || "—"}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-muted-foreground">Detection layer</dt>
                <dd className="font-mono text-foreground">
                  {selectedAlert.alert_type || "not reported"}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-muted-foreground">Risk score (index)</dt>
                <dd className="font-mono text-foreground">
                  {typeof selectedAlert.risk_score === "number"
                    ? selectedAlert.risk_score
                    : "not reported"}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-muted-foreground">Raised at</dt>
                <dd className="font-mono text-foreground">
                  {selectedAlert.created_at
                    ? new Date(selectedAlert.created_at).toLocaleString()
                    : "not reported"}
                </dd>
              </div>
            </dl>

            <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                The alert endpoint does not expose a mutation route in this build, so there is no
                acknowledge action here. Triage decisions are recorded on the case dossier.
              </span>
            </p>
          </div>
        )}
      </Dialog>

      <LiveMlAlertsPanel />
    </div>
  );
}
