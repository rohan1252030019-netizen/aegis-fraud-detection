"use client";

import React, { useEffect, useState } from "react";
import { useTransactions } from "@/hooks/api";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { TransactionItem } from "@/types/api";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { formatCurrency, looksLikeXrpl, truncateMiddle } from "@/lib/utils";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import {
  AlertTriangle,
  ArrowLeftRight,
  ArrowRight,
  Check,
  Copy,
  Filter,
  Info,
  RefreshCw,
  Search,
} from "lucide-react";

const PAGE_SIZE = 20;

export default function TransactionsPage() {
  const [accountInput, setAccountInput] = useState("");
  const accountFilter = useDebouncedValue(accountInput, 300);
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const query = useTransactions({
    page,
    pageSize: PAGE_SIZE,
    accountId: accountFilter,
    flaggedOnly,
  });

  const total = query.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rows = query.data?.items ?? [];

  useEffect(() => {
    setPage(1);
  }, [accountFilter, flaggedOnly]);

  useEffect(() => {
    if (total > 0 && page > totalPages) setPage(totalPages);
  }, [page, total, totalPages]);

  function copy(text: string, event: React.MouseEvent) {
    event.stopPropagation();
    void navigator.clipboard.writeText(text);
    setCopiedId(text);
    window.setTimeout(() => setCopiedId(null), 1500);
  }

  const columns: Column<TransactionItem>[] = [
    {
      key: "tx",
      header: "Transaction ID",
      className: "w-44",
      cell: (tx) => (
        <div className="flex items-center gap-1 font-mono text-xs text-foreground/90">
          <span title={tx.transaction_id}>{truncateMiddle(tx.transaction_id, 10, 6)}</span>
          <button
            type="button"
            onClick={(event) => copy(tx.transaction_id, event)}
            aria-label={`Copy transaction id ${tx.transaction_id}`}
            className="rounded p-0.5 text-muted-foreground hover:text-foreground"
          >
            {copiedId === tx.transaction_id ? (
              <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
            ) : (
              <Copy className="h-3 w-3" aria-hidden="true" />
            )}
          </button>
        </div>
      ),
    },
    {
      key: "flow",
      header: "Transfer flow",
      cell: (tx) => (
        <div className="flex items-center gap-2 font-mono text-xs">
          <span className="rounded border border-border/40 bg-muted/60 px-1.5 py-0.5 text-foreground">
            {tx.sender_account_id || "—"}
          </span>
          <ArrowRight className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="rounded border border-border/40 bg-muted/60 px-1.5 py-0.5 text-foreground">
            {tx.receiver_account_id || "—"}
          </span>
        </div>
      ),
    },
    {
      key: "amount",
      header: "Amount",
      className: "w-44 text-right",
      headerClassName: "text-right",
      cell: (tx) => (
        <span className="font-mono text-xs font-semibold text-foreground">
          {formatCurrency(tx.amount, tx.currency)}
        </span>
      ),
    },
    {
      key: "rail",
      header: "Rail",
      className: "w-32",
      cell: (tx) => {
        const rail = tx.rail ?? (looksLikeXrpl(tx.tx_hash) ? "XRPL" : "BANK");
        return (
          <span
            className={
              rail === "XRPL"
                ? "rounded border border-rail-xrpl/30 bg-rail-xrpl/10 px-2 py-0.5 font-mono text-[10px] text-rail-xrpl"
                : "rounded border border-rail-bank/30 bg-rail-bank/10 px-2 py-0.5 font-mono text-[10px] text-rail-bank"
            }
            title={rail === "XRPL" ? "XRPL rail" : "Bank ledger rail"}
          >
            {rail === "XRPL" ? "XRPL" : "BANK"}
          </span>
        );
      },
    },
    {
      key: "flag",
      header: "Flag state",
      className: "w-32 text-center",
      headerClassName: "text-center",
      cell: (tx) =>
        tx.is_flagged ? (
          <span className="inline-flex items-center gap-1 rounded-full border border-risk-critical/30 bg-risk-critical/10 px-2 py-0.5 font-mono text-[10px] text-risk-critical">
            <AlertTriangle className="h-3 w-3" aria-hidden="true" />
            FLAGGED
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 rounded-full border border-border/40 bg-muted/40 px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
            <Check className="h-3 w-3" aria-hidden="true" />
            NOT FLAGGED
          </span>
        ),
    },
    {
      key: "risk",
      header: "Risk tier",
      className: "w-32",
      cell: (tx) => <RiskBadge level={tx.risk_level} />,
    },
    {
      key: "hash",
      header: "XRPL hash",
      className: "w-44",
      cell: (tx) =>
        tx.tx_hash ? (
          <div className="flex items-center gap-1 font-mono text-[11px] text-muted-foreground">
            <span title={tx.tx_hash}>{truncateMiddle(tx.tx_hash)}</span>
            <button
              type="button"
              onClick={(event) => copy(tx.tx_hash as string, event)}
              aria-label="Copy XRPL transaction hash"
              className="rounded p-0.5 hover:text-foreground"
            >
              {copiedId === tx.tx_hash ? (
                <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
              ) : (
                <Copy className="h-3 w-3" aria-hidden="true" />
              )}
            </button>
          </div>
        ) : (
          <span className="font-mono text-[11px] text-muted-foreground/60">not applicable</span>
        ),
    },
    {
      key: "timestamp",
      header: "Timestamp (local)",
      className: "w-44 text-right",
      headerClassName: "text-right",
      cell: (tx) => (
        <span className="font-mono text-xs text-muted-foreground">
          {tx.timestamp ? new Date(tx.timestamp).toLocaleString() : "not reported"}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Transaction Ledger"
        description="Bank-ledger and XRPL transactions with currency-aware amounts and anomaly flags. Amounts are shown in their own currency, never silently converted."
        badge={
          <span className="rounded-full border border-border/50 bg-muted/50 px-2 py-0.5 font-mono text-xs text-muted-foreground">
            {total.toLocaleString()} transfers
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
          className="h-8 gap-1.5 text-xs"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${query.isFetching ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          Refresh
        </Button>
      </PageHeader>

      {query.isError && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/10 p-3.5 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {query.error instanceof Error
                ? query.error.message
                : "Transactions could not be loaded."}
            </span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void query.refetch()} className="h-7 text-xs">
            Retry
          </Button>
        </div>
      )}

      <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
        <Button
          variant={flaggedOnly ? "destructive" : "outline"}
          size="sm"
          onClick={() => setFlaggedOnly((value) => !value)}
          aria-pressed={flaggedOnly}
          className="h-9 gap-1.5 text-xs"
        >
          <Filter className="h-3.5 w-3.5" aria-hidden="true" />
          {flaggedOnly ? "Showing flagged only" : "Filter flagged anomalies"}
        </Button>

        <div className="w-full sm:w-72">
          <Input
            placeholder="Filter by account ID…"
            aria-label="Filter transactions by account"
            value={accountInput}
            onChange={(event) => setAccountInput(event.target.value)}
            icon={<Search className="h-3.5 w-3.5" />}
            className="h-9 text-xs"
          />
        </div>
      </div>

      <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground" role="note">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          Pagination is server-side. Amounts use the row&apos;s own currency; missing currencies fall
          back to the raw code rather than an assumed symbol.
        </span>
      </p>

      <div className="overflow-hidden rounded-lg border border-border/70 bg-card/70">
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(tx) => tx.id || tx.transaction_id}
          loading={query.isLoading}
          empty={{
            icon: ArrowLeftRight,
            title: "No transactions found",
            description:
              accountFilter || flaggedOnly
                ? "No transfers match the current filters."
                : "No transaction logs have been ingested for this organisation yet.",
            actionLabel: accountFilter || flaggedOnly ? "Reset filters" : undefined,
            onAction: () => {
              setAccountInput("");
              setFlaggedOnly(false);
            },
          }}
        />
        <PaginationFooter
          rangeStart={total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1}
          rangeEnd={total === 0 ? 0 : Math.min(page * PAGE_SIZE, total)}
          total={total}
          page={page}
          totalPages={totalPages}
          canPrev={page > 1}
          canNext={page < totalPages}
          onPrev={() => setPage((value) => Math.max(1, value - 1))}
          onNext={() => setPage((value) => Math.min(totalPages, value + 1))}
          noun="transfers"
        />
      </div>
    </div>
  );
}
