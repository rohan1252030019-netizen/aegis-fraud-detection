"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useAccounts } from "@/hooks/api";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { AccountListItem } from "@/types/api";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { formatCurrency } from "@/lib/utils";
import { RISK_FILTER_TIERS, riskMeta } from "@/lib/risk";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import { SearchBar } from "@/components/ui/search-bar";
import { ErrorState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { InfoHint } from "@/components/ui/tooltip";
import {
  ArrowDownLeft,
  ArrowUpRight,
  History,
  RefreshCw,
  Share2,
  Star,
  Users,
  X,
} from "lucide-react";
import { AccountRiskHistoryPanel } from "@/components/accounts/AccountRiskHistoryPanel";

const PAGE_SIZE = 20;

function riskTabLabel(tier: string) {
  return riskMeta(tier).label;
}

function accountInitials(accountId: string): string {
  const clean = accountId.replace(/[^A-Za-z0-9]/g, "");
  return clean.slice(0, 2).toUpperCase() || "AC";
}

function AccountsContent() {
  const searchParams = useSearchParams();
  const searchParamValue = searchParams.get("search") ?? "";
  const [searchInput, setSearchInput] = useState(searchParamValue);
  const [lastSearchParam, setLastSearchParam] = useState(searchParamValue);
  if (searchParamValue !== lastSearchParam) {
    // Keep the filter in sync with deep links such as /accounts?search=ACC_1001
    // (from Quick Find and the Graph account inspector).
    setLastSearchParam(searchParamValue);
    setSearchInput(searchParamValue);
  }
  const search = useDebouncedValue(searchInput, 300);
  const [riskFilter, setRiskFilter] = useState("ALL");
  const [page, setPage] = useState(1);
  const [historyAccount, setHistoryAccount] = useState<string | null>(null);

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

  useEffect(() => {
    if (!historyAccount) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setHistoryAccount(null);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [historyAccount]);

  const columns: Column<AccountListItem>[] = [
    {
      key: "account",
      header: "Account",
      className: "min-w-[160px]",
      cell: (account) => (
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/10 text-2xs font-semibold text-primary">
            {accountInitials(account.account_id || "")}
          </span>
          <div className="min-w-0">
            <p className="truncate whitespace-nowrap font-mono text-[13px] font-medium text-foreground">
              {account.account_id || "Not reported"}
            </p>
            <p className="mt-0.5 whitespace-nowrap text-xs text-muted-foreground">
              {account.is_watchlisted ? (
                <span className="inline-flex items-center gap-1 text-warning">
                  <Star className="h-3 w-3 fill-warning text-warning" aria-hidden="true" />
                  Watchlisted
                </span>
              ) : (
                "Monitored account"
              )}
            </p>
          </div>
        </div>
      ),
    },
    {
      key: "classification",
      header: "Status",
      className: "w-32",
      cell: (account) =>
        account.classification ? (
          <span className="inline-flex h-6 items-center whitespace-nowrap rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-foreground">
            {account.classification}
          </span>
        ) : (
          <span className="text-xs text-muted-foreground">Not reported</span>
        ),
    },
    {
      key: "risk",
      header: "Risk level",
      className: "w-24",
      cell: (account) => <RiskBadge level={account.risk_level} />,
    },
    {
      key: "score",
      header: "Risk score (index)",
      className: "w-32",
      headerClassName: "whitespace-nowrap",
      cell: (account) => {
        const score = account.composite_risk_score;
        const valid = typeof score === "number" && Number.isFinite(score);
        if (!valid) return <span className="text-xs text-muted-foreground">Not reported</span>;
        const percent = Math.min(100, Math.max(0, score));
        const color =
          percent >= 75 ? "bg-risk-critical" : percent >= 50 ? "bg-risk-elevated" : percent >= 25 ? "bg-risk-moderate" : "bg-risk-low";
        return (
          <div className="flex items-center gap-2.5">
            <div
              className="h-2 w-16 overflow-hidden rounded-full bg-muted"
              role="img"
              aria-label={`Risk score ${score} of 100`}
            >
              <div className={`h-full rounded-full ${color}`} style={{ width: `${percent}%` }} />
            </div>
            <span className="tabular text-xs font-semibold text-foreground">{score}</span>
          </div>
        );
      },
    },
    {
      key: "tx",
      header: "Activity",
      className: "w-24 text-center",
      headerClassName: "text-center",
      cell: (account) => (
        <span className="tabular whitespace-nowrap text-xs text-muted-foreground">
          {typeof account.total_transactions === "number" ? `${account.total_transactions} txns` : "—"}
        </span>
      ),
    },
    {
      key: "sent",
      header: "Total sent",
      className: "w-36 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-foreground">
          <ArrowUpRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          {formatCurrency(account.total_sent, account.currency ?? "INR")}
        </span>
      ),
    },
    {
      key: "received",
      header: "Total received",
      className: "w-36 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-foreground">
          <ArrowDownLeft className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          {formatCurrency(account.total_received, account.currency ?? "INR")}
        </span>
      ),
    },
    {
      key: "actions",
      header: "",
      className: "w-36 text-right",
      headerClassName: "text-right",
      cell: (account) => (
        <div className="flex items-center justify-end gap-0.5 whitespace-nowrap">
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              setHistoryAccount(account.account_id);
            }}
            className="inline-flex h-8 items-center gap-1 rounded-lg px-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
            title="View account risk history"
          >
            <History className="h-3.5 w-3.5" aria-hidden="true" />
            Risk
          </button>
          <Link
            href={`/graph?account=${encodeURIComponent(account.account_id)}`}
            onClick={(event) => event.stopPropagation()}
            className="inline-flex h-8 items-center gap-1 rounded-lg px-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
            title="Inspect this account in the graph"
          >
            <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
            Graph
          </Link>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Monitored Accounts"
        description="Review account risk, classification and activity. Open an account to inspect its risk history, alerts and connected transactions."
        badge={
          <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-muted-foreground">
            {total.toLocaleString()} accounts
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void activeQuery.refetch()}
          disabled={activeQuery.isFetching}
          className="gap-2"
        >
          <RefreshCw className={`h-4 w-4 ${activeQuery.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </Button>
      </PageHeader>

      {activeQuery.isError && (
        <ErrorState
          title="Accounts could not be loaded"
          message={activeQuery.error instanceof Error ? activeQuery.error.message : "Please retry."}
          onRetry={() => void activeQuery.refetch()}
        />
      )}

      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <Tabs value={riskFilter} onValueChange={setRiskFilter} className="w-auto max-w-full">
          <TabsList aria-label="Filter by risk level">
            <TabsTrigger value="ALL">All</TabsTrigger>
            {RISK_FILTER_TIERS.map((tier) => (
              <TabsTrigger key={tier} value={tier}>
                {riskTabLabel(tier)}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <SearchBar
          placeholder="Search by account ID"
          aria-label="Search accounts"
          value={searchInput}
          onValueChange={setSearchInput}
          containerClassName="w-full lg:w-80"
        />
      </div>

      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <span>Amounts use the account currency where available; otherwise INR.</span>
        <InfoHint
          label="About account amounts"
          text="Pagination and risk-level filtering are applied by the server. The accounts endpoint does not return a currency code, so amounts are shown in INR unless a currency is supplied."
        />
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <DataTable
          className="rounded-none border-0 shadow-none"
          columns={columns}
          rows={rows}
          rowKey={(account) => account.id || account.account_id}
          loading={isLoading}
          onRowClick={(account) => setHistoryAccount(account.account_id)}
          empty={{
            icon: Users,
            title: "No accounts found",
            description:
              search || riskFilter !== "ALL"
                ? "No accounts match the current filters."
                : "No accounts have been ingested into this organization yet.",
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

      {historyAccount && (
        <div className="fixed inset-0 z-50 flex justify-end animate-fade-in">
          <div
            className="fixed inset-0 bg-slate-950/45"
            onClick={() => setHistoryAccount(null)}
            aria-hidden="true"
          />
          <aside
            className="relative z-50 h-full w-full max-w-xl overflow-y-auto border-l border-border bg-popover shadow-xl animate-slide-in"
            aria-label={`Account details for ${historyAccount}`}
          >
            <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-popover/95 px-5 py-3 backdrop-blur-sm">
              <p className="text-sm font-semibold text-foreground">Account details</p>
              <button
                type="button"
                onClick={() => setHistoryAccount(null)}
                aria-label="Close account details"
                className="rounded-lg p-1.5 text-muted-foreground hover:bg-hover hover:text-foreground"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="p-5">
              <AccountRiskHistoryPanel accountId={historyAccount} />
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}

export default function AccountsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-6">
          <Skeleton className="h-10 w-64" />
          <Skeleton className="h-10 w-full max-w-md" />
          <Skeleton className="h-96 w-full rounded-xl" />
        </div>
      }
    >
      <AccountsContent />
    </Suspense>
  );
}
