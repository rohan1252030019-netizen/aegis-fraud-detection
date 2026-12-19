"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useAlerts, useCases, useTransactions, useUpdateAlert } from "@/hooks/api";
import { usePagination } from "@/hooks/usePagination";
import { AlertItem } from "@/types/api";
import { SeverityBadge } from "@/components/ui/SeverityBadge";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Select } from "@/components/ui/select";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import { Dialog } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/loading-state";
import { SearchBar } from "@/components/ui/search-bar";
import { InfoHint } from "@/components/ui/tooltip";
import { TechnicalDetails } from "@/components/ui/technical-details";
import { useToast } from "@/components/ui/toast";
import { usePermissions } from "@/components/ui/rbac";
import { ALERT_SEVERITIES } from "@/lib/risk";
import { formatDateTime, formatRelativeTime, formatStatusLabel } from "@/lib/format";
import { LiveMlAlertsPanel } from "@/components/ml/LiveMlAlertsPanel";
import {
  ArrowRight,
  Check,
  CheckCircle2,
  Copy,
  RefreshCw,
  ShieldAlert,
  XCircle,
  Clock,
} from "lucide-react";

const severityLabels: Record<string, string> = {
  ALL: "All",
  CRITICAL: "Critical",
  HIGH: "High",
  MEDIUM: "Medium",
  LOW: "Low",
};

function statusTone(status: string | null | undefined): string {
  const value = (status ?? "").toUpperCase();
  if (value === "RESOLVED") return "border-success/25 bg-success/10 text-success";
  if (value === "DISMISSED") return "border-border bg-muted text-muted-foreground";
  if (value === "ACKNOWLEDGED") return "border-info/25 bg-info/10 text-info";
  return "border-warning/25 bg-warning/10 text-warning";
}

function AlertDetailPanel({
  alert,
  onClose,
}: {
  alert: AlertItem;
  onClose: () => void;
}) {
  const perms = usePermissions();
  const { toast } = useToast();
  const update = useUpdateAlert();
  const [actionError, setActionError] = useState<string | null>(null);
  const relatedTransactions = useTransactions({
    page: 1,
    pageSize: 5,
    accountId: alert.entity_id,
    flaggedOnly: false,
  });
  const casesQuery = useCases();
  const relatedCases = useMemo(() => {
    const items = casesQuery.data?.items ?? [];
    return items.filter((item) => {
      const haystack = `${item.title} ${item.description} ${item.case_number} ${JSON.stringify(item.evidence_json ?? {})}`;
      return (
        (alert.entity_id && haystack.includes(alert.entity_id)) ||
        haystack.includes(alert.id) ||
        (alert.title && haystack.includes(alert.title))
      );
    });
  }, [casesQuery.data, alert]);

  function transition(status: string) {
    setActionError(null);
    update.mutate(
      { alertId: alert.id, status },
      {
        onSuccess: (data) => {
          toast({
            title: `Alert ${formatStatusLabel(data.status).toLowerCase()}`,
            description: "The status change was saved and recorded in the audit trail.",
            tone: "success",
          });
        },
        onError: (error) => {
          setActionError(error instanceof Error ? error.message : "Could not update alert status.");
        },
      }
    );
  }

  const status = (alert.status ?? "").toUpperCase();
  const canAcknowledge = status !== "ACKNOWLEDGED" && status !== "RESOLVED" && status !== "DISMISSED";
  const canResolve = status !== "RESOLVED";
  const canDismiss = status !== "DISMISSED";

  return (
    <Dialog
      open
      onClose={onClose}
      title="Alert details"
      description={alert.title}
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={!perms.canWrite || update.isPending || !canAcknowledge}
              title={!perms.canWrite ? "Your role is read-only." : undefined}
              onClick={() => transition("ACKNOWLEDGED")}
              className="gap-1.5"
            >
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              Acknowledge
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!perms.canWrite || update.isPending || !canResolve}
              title={!perms.canWrite ? "Your role is read-only." : undefined}
              onClick={() => transition("RESOLVED")}
              className="gap-1.5"
            >
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              Resolve
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={!perms.canWrite || update.isPending || !canDismiss}
              title={!perms.canWrite ? "Your role is read-only." : undefined}
              onClick={() => transition("DISMISSED")}
              className="gap-1.5"
            >
              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
              Dismiss
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-5 text-sm">
        {actionError && <ErrorState title="Update failed" message={actionError} />}
        {!perms.canWrite && (
          <p className="rounded-lg border border-border bg-muted/40 px-3.5 py-2.5 text-xs text-muted-foreground">
            Your role is read-only. Alert status actions are disabled.
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <SeverityBadge severity={alert.severity} />
          <RiskBadge level={alert.risk_level} qualifier="risk index" />
          <span className={`inline-flex h-6 items-center rounded-full border px-2.5 text-xs font-medium ${statusTone(alert.status)}`}>
            {formatStatusLabel(alert.status)}
          </span>
        </div>

        <div>
          <p className="text-xs font-medium text-muted-foreground">Alert</p>
          <p className="mt-1 text-[15px] font-semibold text-foreground">{alert.title}</p>
          {alert.description && <p className="mt-1 text-[13px] leading-5 text-muted-foreground">{alert.description}</p>}
        </div>

        <dl className="divide-y divide-border rounded-xl border border-border">
          {[
            ["Account", alert.entity_id || "Not reported", true],
            ["Detection source", formatStatusLabel(alert.alert_type), false],
            ["Risk score (index)", typeof alert.risk_score === "number" ? String(alert.risk_score) : "Not reported", false],
            ["Raised", formatDateTime(alert.created_at), false],
          ].map(([label, value, mono]) => (
            <div key={String(label)} className="flex items-start justify-between gap-4 px-4 py-3">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className={`text-right text-[13px] text-foreground ${mono ? "font-mono" : ""}`}>{value}</dd>
            </div>
          ))}
        </dl>

        <div>
          <p className="mb-2 text-[13px] font-semibold text-foreground">Related transactions</p>
          {relatedTransactions.isLoading ? (
            <p className="text-xs text-muted-foreground">Loading related transactions...</p>
          ) : relatedTransactions.data?.items?.length ? (
            <ul className="divide-y divide-border rounded-xl border border-border">
              {relatedTransactions.data.items.map((tx) => (
                <li key={tx.id || tx.transaction_id} className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs">
                  <span className="font-mono text-foreground">{tx.transaction_id}</span>
                  <span className="whitespace-nowrap text-muted-foreground">
                    {tx.amount} {tx.currency} · {formatDateTime(tx.timestamp)}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">No recent transactions found for this account.</p>
          )}
        </div>

        <div>
          <p className="mb-2 text-[13px] font-semibold text-foreground">Related cases</p>
          {relatedCases.length > 0 ? (
            <ul className="space-y-1.5">
              {relatedCases.slice(0, 4).map((item) => (
                <li key={item.id}>
                  <Link
                    href={`/cases?case_id=${encodeURIComponent(item.id)}`}
                    onClick={onClose}
                    className="flex items-center justify-between gap-3 rounded-lg border border-border px-3.5 py-2.5 text-[13px] hover:bg-hover"
                  >
                    <span className="min-w-0">
                      <span className="block truncate font-medium text-foreground">{item.title}</span>
                      <span className="mt-0.5 block text-xs text-muted-foreground">{item.case_number}</span>
                    </span>
                    <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">No case is linked to this alert yet. Open the account in Graph or create a case from the investigation workspace.</p>
          )}
        </div>

        <div className="flex flex-wrap gap-2">
          <Link
            href={alert.entity_id ? `/graph?account=${encodeURIComponent(alert.entity_id)}` : "/graph"}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border bg-card px-3 text-xs font-medium text-foreground shadow-xs hover:bg-hover"
          >
            Inspect graph
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
          <Link
            href={alert.entity_id ? `/accounts?search=${encodeURIComponent(alert.entity_id)}` : "/accounts"}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border bg-card px-3 text-xs font-medium text-foreground shadow-xs hover:bg-hover"
          >
            View account
          </Link>
        </div>

        <TechnicalDetails summary="Technical alert metadata">
          <div className="space-y-1">
            <p>alert_id: <span className="text-foreground">{alert.id}</span></p>
            <p>alert_type: <span className="text-foreground">{alert.alert_type}</span></p>
            <p>risk_level: <span className="text-foreground">{alert.risk_level}</span></p>
            <p>created_at: <span className="text-foreground">{alert.created_at ?? "not reported"}</span></p>
          </div>
        </TechnicalDetails>

        <p className="flex items-start gap-1.5 text-xs leading-5 text-muted-foreground">
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Severity classifies the alert; risk level is the evidence-weighted risk index. Neither is a
          calibrated fraud probability.
        </p>
      </div>
    </Dialog>
  );
}

export default function AlertsPage() {
  const { data, isLoading, isFetching, isError, error, refetch } = useAlerts();
  const [severityFilter, setSeverityFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const alerts = useMemo(() => data?.items ?? [], [data]);
  const selectedAlert = alerts.find((item) => item.id === selectedAlertId) ?? null;

  const statuses = useMemo(() => {
    const unique = new Set<string>();
    alerts.forEach((alert) => {
      if (alert.status) unique.add(alert.status.toUpperCase());
    });
    return Array.from(unique).sort();
  }, [alerts]);

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return alerts.filter((alert) => {
      const matchesSeverity =
        severityFilter === "ALL" || (alert.severity ?? "").toUpperCase() === severityFilter;
      const matchesStatus =
        statusFilter === "ALL" || (alert.status ?? "").toUpperCase() === statusFilter;
      const matchesSearch =
        !q ||
        (alert.title ?? "").toLowerCase().includes(q) ||
        (alert.entity_id ?? "").toLowerCase().includes(q) ||
        (alert.alert_type ?? "").toLowerCase().includes(q);
      return matchesSeverity && matchesStatus && matchesSearch;
    });
  }, [alerts, severityFilter, statusFilter, searchQuery]);

  const pagination = usePagination({ total: filtered.length, pageSize: 12 });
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
      header: "Alert",
      className: "min-w-[260px]",
      cell: (alert) => (
        <div className="min-w-0">
          <p className="truncate text-[13px] font-medium text-foreground">{alert.title}</p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {formatStatusLabel(alert.alert_type)}
          </p>
        </div>
      ),
    },
    {
      key: "entity",
      header: "Account",
      className: "w-44",
      cell: (alert) => (
        <div className="flex items-center gap-1 font-mono text-xs text-foreground/90">
          <span className="truncate">{alert.entity_id || "—"}</span>
          {alert.entity_id && (
            <button
              type="button"
              onClick={(event) => copy(alert.entity_id, event)}
              aria-label={`Copy entity id ${alert.entity_id}`}
              className="rounded-md p-1 text-muted-foreground hover:bg-hover hover:text-foreground"
            >
              {copiedId === alert.entity_id ? (
                <Check className="h-3.5 w-3.5 text-success" aria-hidden="true" />
              ) : (
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          )}
        </div>
      ),
    },
    {
      key: "risk",
      header: "Risk level",
      className: "w-32",
      cell: (alert) => <RiskBadge level={alert.risk_level} />,
    },
    {
      key: "status",
      header: "Status",
      className: "w-36",
      cell: (alert) => (
        <span className={`inline-flex h-6 items-center rounded-full border px-2.5 text-xs font-medium ${statusTone(alert.status)}`}>
          {formatStatusLabel(alert.status)}
        </span>
      ),
    },
    {
      key: "created",
      header: "Raised",
      className: "w-36 whitespace-nowrap text-right",
      headerClassName: "text-right",
      cell: (alert) => (
        <span className="text-xs text-muted-foreground" title={formatDateTime(alert.created_at)}>
          {formatRelativeTime(alert.created_at)}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Security Alerts"
        description="Triage detections raised by the multi-layer pipeline. Severity classifies the alert; risk level reflects the evidence-weighted risk index."
        badge={
          <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-muted-foreground">
            {data?.total ?? 0} alerts
          </span>
        }
      >
        <Button variant="outline" size="sm" onClick={() => void refetch()} disabled={isFetching} className="gap-2">
          <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </Button>
      </PageHeader>

      {isError && (
        <ErrorState
          title="Alerts could not be loaded"
          message={error instanceof Error ? error.message : "Please retry."}
          onRetry={() => void refetch()}
        />
      )}

      <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <Tabs
            value={severityFilter}
            onValueChange={(value) => {
              setSeverityFilter(value);
              pagination.reset();
            }}
            className="w-auto max-w-full"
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
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value);
              pagination.reset();
            }}
            containerClassName="w-40 shrink-0"
            className="w-full"
          >
            <option value="ALL">All statuses</option>
            {statuses.map((status) => (
              <option key={status} value={status}>
                {formatStatusLabel(status)}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex w-full items-center gap-2 xl:w-auto">
          <SearchBar
            placeholder="Search alerts"
            aria-label="Search alerts"
            value={searchQuery}
            onValueChange={(value) => {
              setSearchQuery(value);
              pagination.reset();
            }}
            containerClassName="min-w-0 flex-1 sm:flex-none sm:w-72"
          />
          <InfoHint
            label="About alert filtering"
            text={`Filtering and paging apply to the latest ${alerts.length} alerts returned by the server. No synthetic alerts are generated.`}
          />
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <DataTable
          className="rounded-none border-0 shadow-none"
          columns={columns}
          rows={pageRows}
          rowKey={(alert) => alert.id}
          loading={isLoading}
          isRowSelected={(alert) => selectedAlertId === alert.id}
          rowProps={(alert) => ({ "aria-label": `${alert.severity} alert: ${alert.title}` })}
          onRowClick={(alert) => setSelectedAlertId(alert.id)}
          empty={{
            icon: ShieldAlert,
            title: "No matching alerts",
            description:
              severityFilter !== "ALL" || statusFilter !== "ALL" || searchQuery
                ? "No alerts match the current filters."
                : "The backend returned zero alerts. That is not a clearance — open cases may still exist.",
            actionLabel: severityFilter !== "ALL" || statusFilter !== "ALL" || searchQuery ? "Reset filters" : undefined,
            onAction: () => {
              setSearchQuery("");
              setSeverityFilter("ALL");
              setStatusFilter("ALL");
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

      {selectedAlert && (
        <AlertDetailPanel alert={selectedAlert} onClose={() => setSelectedAlertId(null)} />
      )}

      <LiveMlAlertsPanel />
    </div>
  );
}
