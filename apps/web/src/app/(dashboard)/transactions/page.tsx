"use client";

import React, { useEffect, useState } from "react";
import { useTransactions } from "@/hooks/api";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { TransactionItem } from "@/types/api";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { formatCurrency, looksLikeXrpl, truncateMiddle } from "@/lib/utils";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/page-header";
import { Button } from "@/components/ui/button";
import { DataTable, type Column } from "@/components/ui/data-table";
import { PaginationFooter } from "@/components/ui/pagination";
import { SearchBar } from "@/components/ui/search-bar";
import { Dialog } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/loading-state";
import { InfoHint } from "@/components/ui/tooltip";
import {
  ArrowLeftRight,
  ArrowRight,
  Check,
  Copy,
  Filter,
  RefreshCw,
} from "lucide-react";

const PAGE_SIZE = 20;

export default function TransactionsPage() {
  const [accountInput, setAccountInput] = useState("");
  const accountFilter = useDebouncedValue(accountInput, 300);
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<TransactionItem | null>(null);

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
      header: "Transaction",
      className: "min-w-[150px]",
      cell: (tx) => (
        <div className="flex items-center gap-1.5">
          <span className="font-mono text-[13px] text-foreground" title={tx.transaction_id}>
            {truncateMiddle(tx.transaction_id, 10, 6)}
          </span>
          <button
            type="button"
            onClick={(event) => copy(tx.transaction_id, event)}
            aria-label={`Copy transaction id ${tx.transaction_id}`}
            className="rounded-md p-1 text-muted-foreground hover:bg-hover hover:text-foreground"
          >
            {copiedId === tx.transaction_id ? (
              <Check className="h-3.5 w-3.5 text-success" aria-hidden="true" />
            ) : (
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
        </div>
      ),
    },
    {
      key: "from",
      header: "Sender",
      className: "min-w-[125px]",
      cell: (tx) => (
        <span className="font-mono text-xs text-foreground/90" title={tx.sender_account_id}>
          {tx.sender_account_id || "—"}
        </span>
      ),
    },
    {
      key: "to",
      header: "Receiver",
      className: "min-w-[125px]",
      cell: (tx) => (
        <span className="font-mono text-xs text-foreground/90" title={tx.receiver_account_id}>
          {tx.receiver_account_id || "—"}
        </span>
      ),
    },
    {
      key: "amount",
      header: "Amount",
      className: "w-32 text-right",
      headerClassName: "text-right",
      cell: (tx) => (
        <span className="tabular whitespace-nowrap text-[13px] font-semibold text-foreground">
          {formatCurrency(tx.amount, tx.currency)}
        </span>
      ),
    },
    {
      key: "timestamp",
      header: "Date & time",
      className: "w-44 whitespace-nowrap",
      cell: (tx) => (
        <span className="whitespace-nowrap text-xs text-muted-foreground">
          {formatDateTime(tx.timestamp)}
        </span>
      ),
    },
    {
      key: "risk",
      header: "Risk",
      className: "w-40",
      cell: (tx) => <RiskBadge level={tx.risk_level} className="whitespace-nowrap" />,
    },
    {
      key: "status",
      header: "Status",
      className: "w-28",
      cell: (tx) => {
        const rail = tx.rail ?? (looksLikeXrpl(tx.tx_hash) ? "XRPL" : "BANK");
        return (
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={
                tx.is_flagged
                  ? "inline-flex h-6 items-center rounded-full border border-danger/25 bg-danger/10 px-2.5 text-xs font-medium text-danger"
                  : "inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-muted-foreground"
              }
            >
              {tx.is_flagged ? "Flagged" : "Processed"}
            </span>
            <span className="text-2xs font-medium text-muted-foreground">
              {rail === "XRPL" ? "XRPL" : "Bank"}
            </span>
          </div>
        );
      },
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Transaction Ledger"
        description="Bank and XRPL transactions with currency-aware amounts and anomaly flags. Each amount is shown in its own currency, never silently converted."
        badge={
          <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 text-xs font-medium text-muted-foreground">
            {total.toLocaleString()} transfers
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
          className="gap-2"
        >
          <RefreshCw className={`h-4 w-4 ${query.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </Button>
      </PageHeader>

      {query.isError && (
        <ErrorState
          title="Transactions could not be loaded"
          message={query.error instanceof Error ? query.error.message : "Please retry."}
          onRetry={() => void query.refetch()}
        />
      )}

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={flaggedOnly ? "default" : "outline"}
            size="sm"
            onClick={() => setFlaggedOnly((value) => !value)}
            aria-pressed={flaggedOnly}
            className="gap-2"
          >
            <Filter className="h-4 w-4" aria-hidden="true" />
            {flaggedOnly ? "Showing flagged only" : "Flagged anomalies only"}
          </Button>
          <InfoHint
            label="About amount currencies"
            text="Pagination is applied by the server. Amounts use the row's own currency; a missing currency code falls back to the raw code instead of assuming a symbol."
          />
        </div>

        <SearchBar
          placeholder="Filter by account ID"
          aria-label="Filter transactions by account"
          value={accountInput}
          onValueChange={setAccountInput}
          containerClassName="w-full sm:w-80"
        />
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <DataTable
          className="rounded-none border-0 shadow-none"
          columns={columns}
          rows={rows}
          rowKey={(tx) => tx.id || tx.transaction_id}
          loading={query.isLoading}
          onRowClick={(tx) => setSelected(tx)}
          rowProps={(tx) => ({ "aria-label": `Transaction ${tx.transaction_id}` })}
          empty={{
            icon: ArrowLeftRight,
            title: "No transactions found",
            description:
              accountFilter || flaggedOnly
                ? "No transfers match the current filters."
                : "No transaction logs have been ingested for this organization yet.",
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

      <Dialog
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title="Transaction details"
        description={selected ? selected.transaction_id : undefined}
      >
        {selected && (
          <div className="space-y-5 text-sm">
            <div className="flex items-center justify-between gap-3 rounded-xl border border-border bg-muted/30 p-4">
              <div>
                <p className="text-xs text-muted-foreground">Amount</p>
                <p className="tabular mt-1 text-2xl font-semibold text-foreground">
                  {formatCurrency(selected.amount, selected.currency)}
                </p>
              </div>
              <RiskBadge level={selected.risk_level} qualifier="risk index" />
            </div>

            <dl className="divide-y divide-border rounded-xl border border-border">
              {[
                ["Sender", selected.sender_account_id || "Not reported", true],
                ["Receiver", selected.receiver_account_id || "Not reported", true],
                ["Date & time", formatDateTime(selected.timestamp), false],
                ["Status", selected.is_flagged ? "Flagged for review" : "Processed", false],
                ["Risk score (index)", typeof selected.risk_score === "number" ? String(selected.risk_score) : "Not reported", false],
                [
                  "Rail",
                  selected.rail ?? (looksLikeXrpl(selected.tx_hash) ? "XRPL" : "Bank ledger"),
                  false,
                ],
              ].map(([label, value, mono]) => (
                <div key={String(label)} className="flex items-start justify-between gap-4 px-4 py-3">
                  <dt className="text-xs text-muted-foreground">{label}</dt>
                  <dd className={`text-right text-[13px] text-foreground ${mono ? "font-mono" : ""}`}>{value}</dd>
                </div>
              ))}
            </dl>

            {selected.tx_hash && (
              <div className="rounded-xl border border-border bg-muted/30 p-4">
                <p className="text-xs font-medium text-muted-foreground">XRPL transaction hash</p>
                <p className="mt-1 break-all font-mono text-xs text-foreground">{selected.tx_hash}</p>
              </div>
            )}

            <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              Risk scores are evidence-weighted indexes for prioritization, not fraud probabilities.
            </p>
          </div>
        )}
      </Dialog>
    </div>
  );
}
