"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useAccounts } from "@/hooks/api";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { AccountListItem } from "@/types/api";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { formatCurrency } from "@/lib/utils";
import { RISK_FILTER_TIERS, riskMeta } from "@/lib/risk";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import { AlertTriangle, ArrowDownLeft, ArrowUpRight, Info, RefreshCw, Search, Share2, Star, Users } from "lucide-react";

const PAGE_SIZE = 20;

function riskTabLabel(tier: string) {
  return riskMeta(tier).label;
}

export default function AccountsPage() {
  const [searchInput, setSearchInput] = useState("");
  const search = useDebouncedValue(searchInput, 300);
  const [riskFilter, setRiskFilter] = useState("ALL");
  const [page, setPage] = useState(1);

  const query = useAccounts({
    page,
    pageSize: PAGE_SIZE,
    search,
    riskLevel: riskFilter,
  });

  const total = query.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rows = query.data?.items ?? [];
  const isLoading = query.isLoading;
  const activeQuery = query;

  const pagination = {
    page,
    total,
    totalPages,
    rangeStart: total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1,
    rangeEnd: total === 0 ? 0 : Math.min(page * PAGE_SIZE, total),
    canPrev: page > 1,
    canNext: page < totalPages,
    prev: () => setPage((p) => Math.max(1, p - 1)),
    next: () => setPage((p) => Math.min(totalPages, p + 1)),
  };

  useEffect(() => {
    setPage(1);
  }, [search, riskFilter]);

  useEffect(() => {
    if (total > 0 && page > totalPages) setPage(totalPages);
  }, [page, total, totalPages]);

  const columns: Column<AccountListItem>[] = [
    {
      key: "account",
      header: "Account ID",
      className: "w-52",
      cell: (account) => (
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-md border border-border/60 bg-muted/60 font-mono text-[10px] font-semibold text-muted-foreground">
            {(account.account_id || "??").slice(-3)}
          </div>
          <span className="flex items-center gap-1.5 font-mono text-xs font-semibold text-foreground">
            {account.account_id || "not reported"}
            {account.is_watchlisted && (
              <span title="Watchlisted" aria-label="Watchlisted">
                <Star className="h-3 w-3 fill-amber-400 text-amber-400" aria-hidden="true" />
              </span>
            )}
          </span>
        </div>
      ),
    },
    {
      key: "classification",
      header: "Classification",
      className: "w-44",
      cell: (account) => (
        <span className="rounded border border-border/40 bg-muted/60 px-2 py-0.5 text-xs font-medium text-muted-foreground">
          {account.classification || "not reported"}
        </span>
      ),
    },
    {
      key: "risk",
      header: "Risk tier",
      className: "w-32",
      cell: (account) => <RiskBadge level={account.risk_level} />,
    },
    {
      key: "score",
      header: "Composite index",
      className: "w-44",
      cell: (account) => {
        const score = account.composite_risk_score;
        const valid = typeof score === "number" && Number.isFinite(score);
        const percent = valid ? Math.min(100, Math.max(0, score)) : 0;
        const color =
          percent >= 75
            ? "bg-risk-critical"
            : percent >= 50
              ? "bg-risk-elevated"
              : "bg-risk-low";
        return (
          <div className="flex items-center gap-2.5">
            <div
              className="h-1.5 w-20 overflow-hidden rounded-full border border-border/30 bg-muted/70"
              role="img"
              aria-label={valid ? `Composite index ${score} of 100` : "Composite index not reported"}
            >
              <div className={`h-full rounded-full ${color}`} style={{ width: `${percent}%` }} />
            </div>
            <span className="font-mono text-xs font-semibold text-foreground/90">
              {valid ? score : "—"}
            </span>
          </div>
        );
      },
    },
    {
      key: "tx",
      header: "Txns",
      className: "w-20 text-center",
      headerClassName: "text-center",
      cell: (account) => (
        <span className="font-mono text-xs text-muted-foreground">
          {typeof account.total_transactions === "number" ? account.total_transactions : "—"}
        </span>
      ),
    },
    {
      key: "sent",
      header: "Total sent",
      className: "w-40 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <span className="inline-flex items-center gap-0.5 font-mono text-xs font-medium text-rose-400">
          <ArrowUpRight className="h-3 w-3 text-rose-400/80" aria-hidden="true" />
          {formatCurrency(account.total_sent, account.currency ?? "INR")}
        </span>
      ),
    },
    {
      key: "received",
      header: "Total received",
      className: "w-40 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <span className="inline-flex items-center gap-0.5 font-mono text-xs font-medium text-emerald-400">
          <ArrowDownLeft className="h-3 w-3 text-emerald-400/80" aria-hidden="true" />
          {formatCurrency(account.total_received, account.currency ?? "INR")}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Network",
      className: "w-24 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <Link
          href={`/graph?account=${encodeURIComponent(account.account_id)}`}
          className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
          title="Inspect this account in the network graph"
        >
          <Share2 className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
          Graph
        </Link>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Monitored Accounts"
        description="Composite risk index, mule classification and watchlist state per financial node. Tenant-scoped by your organisation."
        badge={
          <span className="rounded-full border border-border/50 bg-muted/50 px-2 py-0.5 font-mono text-xs text-muted-foreground">
            {total.toLocaleString()} accounts
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void activeQuery.refetch()}
          disabled={activeQuery.isFetching}
          className="h-8 gap-1.5 text-xs"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${activeQuery.isFetching ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          Refresh
        </Button>
      </PageHeader>

      {activeQuery.isError && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3.5 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {activeQuery.error instanceof Error
                ? activeQuery.error.message
                : "Accounts could not be loaded."}
            </span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void activeQuery.refetch()} className="h-7 text-xs">
            Retry
          </Button>
        </div>
      )}

      <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
        <Tabs
          value={riskFilter}
          onValueChange={setRiskFilter}
          className="w-auto max-w-full overflow-x-auto"
        >
          <TabsList aria-label="Filter by risk tier">
            <TabsTrigger value="ALL">All</TabsTrigger>
            {RISK_FILTER_TIERS.map((tier) => (
              <TabsTrigger key={tier} value={tier}>
                {riskTabLabel(tier)}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="w-full sm:w-72">
          <Input
            placeholder="Search account ID…"
            aria-label="Search accounts"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            icon={<Search className="h-3.5 w-3.5" />}
            className="h-9 text-xs"
          />
        </div>
      </div>

      <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground" role="note">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          Pagination and risk-tier filtering are server-side. <code className="font-mono">/accounts</code>{" "}
          does not return a currency code, so amounts are rendered as INR per the ingestion contract.
        </span>
      </p>

      <div className="overflow-hidden rounded-lg border border-border/70 bg-card/70">
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(account) => account.id || account.account_id}
          loading={isLoading}
          empty={{
            icon: Users,
            title: "No accounts found",
            description:
              search || riskFilter !== "ALL"
                ? "No accounts match the current filters."
                : "No accounts have been ingested into this organisation yet.",
            actionLabel: search || riskFilter !== "ALL" ? "Clear filters" : undefined,
            onAction: () => {
              setSearchInput("");
              setRiskFilter("ALL");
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
          noun="accounts"
        />
      </div>
    </div>
  );
}
