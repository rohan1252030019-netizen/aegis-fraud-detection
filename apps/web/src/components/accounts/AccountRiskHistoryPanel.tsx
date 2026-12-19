"use client";

import React from "react";
import { AlertTriangle, Clock, X } from "lucide-react";
import { useAccountRiskHistory } from "@/hooks/api";
import { formatApiDetail, getErrorMessage } from "@/lib/api";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

function apiErrorText(error: unknown): string {
  const detail = (
    error as { response?: { data?: { detail?: unknown } } } | null
  )?.response?.data?.detail;
  const formatted = formatApiDetail(detail);
  if (formatted) return formatted;
  return getErrorMessage(error);
}

function formatTime(value: string | null | undefined): string {
  return value || "not reported";
}

export function AccountRiskHistoryPanel({
  accountId,
  onClose,
}: {
  accountId: string;
  onClose?: () => void;
}) {
  const query = useAccountRiskHistory(accountId, accountId.length > 0);
  const data = query.data;

  return (
    <Card className="rounded-none border-0 shadow-none">
      <CardHeader className="px-0 pb-3 pt-0">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle className="text-lg">Account risk history · {accountId}</CardTitle>
            <CardDescription>
              Risk scores, alerts, transactions and monitoring evidence for this account.
            </CardDescription>
          </div>
          {onClose && (
            <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close risk history">
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-5 px-0 pb-0">
        {query.isLoading && <Skeleton className="h-28 w-full" />}
        {query.isError && (
          <div className="flex items-start gap-2 rounded-lg border border-danger/25 bg-danger/10 p-3 text-xs">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{apiErrorText(query.error)}</span>
          </div>
        )}
        {data && (
          <>
            <div className="grid grid-cols-2 gap-3 rounded-xl border border-border bg-muted/30 p-4 text-xs sm:grid-cols-4">
              <div>
                <p className="text-muted-foreground">Risk tier</p>
                <div className="mt-1">
                  <RiskBadge level={data.account.risk_level} />
                </div>
              </div>
              <div>
                <p className="text-muted-foreground">Composite score</p>
                <p className="font-mono text-foreground">{data.account.composite_risk_score}</p>
              </div>
              <div>
                <p className="text-muted-foreground">Transactions</p>
                <p className="font-mono text-foreground">{data.account.total_transactions}</p>
              </div>
              <div>
                <p className="text-muted-foreground">Classification</p>
                <p className="font-mono text-foreground">{data.account.classification || "not reported"}</p>
              </div>
            </div>

            {data.insufficient_data && (
              <p className="text-sm text-muted-foreground">
                No persisted investigation history, alerts or transactions exist for this account yet.
              </p>
            )}

            <div>
              <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Risk timeline ({data.risk_timeline.length})
              </p>
              {data.risk_timeline.length === 0 ? (
                <p className="text-xs text-muted-foreground">No investigation history recorded.</p>
              ) : (
                <div className="divide-y divide-border">
                  {data.risk_timeline.map((entry) => (
                    <div key={entry.investigation_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
                      <span className="font-mono text-foreground">{entry.composite_score}</span>
                      <span className="text-muted-foreground">
                        {entry.risk_level} · {entry.classification}
                        {entry.risk_delta != null ? ` · delta ${entry.risk_delta > 0 ? "+" : ""}${entry.risk_delta}` : ""}
                      </span>
                      <span className="flex items-center gap-1 font-mono text-2xs text-muted-foreground">
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        {formatTime(entry.timestamp)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <div>
                <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Monitoring ({data.monitoring.status})
                </p>
                {data.monitoring.status === "DISABLED" ? (
                  <p className="text-xs text-muted-foreground">
                    Mule monitoring is disabled on this backend.
                  </p>
                ) : data.monitoring.status === "UNAVAILABLE" ? (
                  <p className="text-xs text-muted-foreground">
                    Monitoring state unavailable ({data.monitoring.reason ?? "error"}).
                  </p>
                ) : (
                  <div className="space-y-2 text-xs">
                    {data.monitoring.state ? (
                      <p className="font-mono text-foreground">
                        {data.monitoring.state.monitoring_state} · score{" "}
                        {data.monitoring.state.composite_score} · evidence{" "}
                        {data.monitoring.state.evidence_count}
                      </p>
                    ) : (
                      <p className="text-muted-foreground">No monitoring record for this account yet.</p>
                    )}
                    {(data.monitoring.evidence ?? []).slice(0, 8).map((item) => (
                      <p key={item.id} className="text-muted-foreground">
                        <span className="font-mono text-foreground">{item.evidence_type}</span>{" "}
                        {item.summary} · {formatTime(item.occurred_at)}
                      </p>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Alerts ({data.alerts.length})
                </p>
                {data.alerts.length === 0 ? (
                  <p className="text-xs text-muted-foreground">No alerts recorded for this account.</p>
                ) : (
                  <div className="space-y-1 text-xs">
                    {data.alerts.slice(0, 8).map((alert) => (
                      <p key={alert.id} className="text-muted-foreground">
                        <span className="font-mono text-foreground">{alert.severity}</span>{" "}
                        {alert.title} · {alert.status} · {formatTime(alert.created_at)}
                      </p>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div>
              <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Continuous ML review ({data.continuous_ml?.items?.length ?? 0})
              </p>
              {!data.continuous_ml || !data.continuous_ml.enabled || data.continuous_ml.status === "DISABLED" ? (
                <p className="text-xs text-muted-foreground">
                  Continuous ML review is disabled on this backend.
                </p>
              ) : data.continuous_ml.items.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No continuous ML decisions recorded for this account yet.
                </p>
              ) : (
                <div className="space-y-1 text-xs">
                  {data.continuous_ml.items.slice(0, 8).map((item, index) => {
                    const row = item as Record<string, unknown>;
                    const score = row.score;
                    return (
                      <p key={String(row.id ?? index)} className="flex flex-wrap justify-between gap-2 text-muted-foreground">
                        <span className="font-mono text-foreground">
                          {String(row.dataset ?? "model")} · {String(row.status ?? "recorded")}
                          {row.risk_band ? ` · ${String(row.risk_band)}` : ""}
                        </span>
                        <span>
                          score {typeof score === "number" ? score.toFixed(3) : "not reported"} · 
                          {row.flagged ? "flagged" : "not flagged"} · {formatTime(row.created_at as string | null | undefined)}
                        </span>
                      </p>
                    );
                  })}
                </div>
              )}
            </div>

            <div>
              <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Recent transactions ({data.recent_transactions.length})
              </p>
              {data.recent_transactions.length === 0 ? (
                <p className="text-xs text-muted-foreground">No transactions recorded for this account.</p>
              ) : (
                <div className="space-y-1 text-xs">
                  {data.recent_transactions.slice(0, 10).map((tx) => (
                    <p key={tx.transaction_id} className="flex flex-wrap justify-between gap-2 text-muted-foreground">
                      <span className="font-mono text-foreground">{tx.transaction_id}</span>
                      <span>
                        {tx.direction} {tx.amount} {tx.currency} · {formatTime(tx.timestamp)}
                      </span>
                    </p>
                  ))}
                </div>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
