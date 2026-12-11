"use client";

import React, { useState } from "react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { useCreateCaseFromMlAlert, useMlAlerts } from "@/hooks/api";
import { CreateCaseAction } from "@/components/ml/CreateCaseAction";
import type { MlScoredAlertItem } from "@/types/api";
import { Activity, ChevronLeft, ChevronRight, Filter, ShieldAlert } from "lucide-react";

const DATASET_OPTIONS = [
  { value: "", label: "All datasets" },
  { value: "baf", label: "BAF (Onboarding)" },
  { value: "ieee_cis", label: "IEEE-CIS (Card)" },
  { value: "paysim", label: "PaySim (Wallet)" },
  { value: "ibm_aml", label: "IBM AML (Transfer)" },
];

const BAND_OPTIONS = [
  { value: "", label: "All bands" },
  { value: "CRITICAL", label: "Critical" },
  { value: "HIGH", label: "High" },
  { value: "MEDIUM", label: "Medium" },
  { value: "LOW", label: "Low" },
];

export function LiveMlAlertsPanel() {
  const [dataset, setDataset] = useState("");
  const [riskBand, setRiskBand] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [flaggedOnly, setFlaggedOnly] = useState(true);
  const [sortBy, setSortBy] = useState<"created_at" | "score">("created_at");
  const [sortDir, setSortDir] = useState<"desc" | "asc">("desc");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<MlScoredAlertItem | null>(null);
  const [creatingId, setCreatingId] = useState<string | null>(null);
  const [caseError, setCaseError] = useState("");
  const createCaseMutation = useCreateCaseFromMlAlert();
  const limit = 10;

  async function handleCreateCase(eventId: string) {
    if (creatingId) return;
    setCaseError("");
    setCreatingId(eventId);
    try {
      await createCaseMutation.mutateAsync(eventId);
    } catch (err) {
      setCaseError(err instanceof Error ? err.message : "Failed to create case.");
    } finally {
      setCreatingId(null);
    }
  }

  const { data, isLoading, isError } = useMlAlerts({
    dataset: dataset || undefined,
    risk_band: riskBand || undefined,
    flagged_only: flaggedOnly,
    date_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
    sort_by: sortBy,
    sort_dir: sortDir,
    limit,
    offset: page * limit,
  });

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <Card className="p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-foreground">
              Live ML Scored Alerts &amp; History
            </h2>
            <p className="text-xs text-muted-foreground">
              Persisted events from <code className="font-mono text-foreground">POST /api/v1/ml/score</code>{" "}
              above threshold or all scored events.
            </p>
          </div>
        </div>
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <input
            type="checkbox"
            checked={flaggedOnly}
            onChange={(e) => {
              setFlaggedOnly(e.target.checked);
              setPage(0);
            }}
            className="h-3.5 w-3.5 rounded border-input bg-card accent-primary"
          />
          Flagged above threshold only
        </label>
      </div>

      {/* Filters */}
      <div className="mb-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
        <select
          aria-label="Filter by dataset"
          value={dataset}
          onChange={(e) => {
            setDataset(e.target.value);
            setPage(0);
          }}
          className="h-9 rounded-md border border-input bg-card px-3 text-xs text-foreground shadow-xs"
        >
          {DATASET_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by risk band"
          value={riskBand}
          onChange={(e) => {
            setRiskBand(e.target.value);
            setPage(0);
          }}
          className="h-9 rounded-md border border-input bg-card px-3 text-xs text-foreground shadow-xs"
        >
          {BAND_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>

        <Input
          type="date"
          aria-label="From date"
          value={dateFrom}
          onChange={(e) => {
            setDateFrom(e.target.value);
            setPage(0);
          }}
          className="h-9 text-xs"
        />

        <select
          aria-label="Sort field"
          value={`${sortBy}:${sortDir}`}
          onChange={(e) => {
            const [sb, sd] = e.target.value.split(":") as [
              "created_at" | "score",
              "asc" | "desc",
            ];
            setSortBy(sb);
            setSortDir(sd);
          }}
          className="h-9 rounded-md border border-input bg-card px-3 text-xs text-foreground shadow-xs"
        >
          <option value="created_at:desc">Newest first</option>
          <option value="created_at:asc">Oldest first</option>
          <option value="score:desc">Highest score</option>
          <option value="score:asc">Lowest score</option>
        </select>

        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            setDataset("");
            setRiskBand("");
            setDateFrom("");
            setFlaggedOnly(true);
            setSortBy("created_at");
            setSortDir("desc");
            setPage(0);
          }}
        >
          <Filter className="mr-1.5 h-3.5 w-3.5" />
          Reset Filters
        </Button>
      </div>

      {isLoading ? (
        <p className="py-6 text-center text-xs text-muted-foreground">Loading scored ML alerts...</p>
      ) : isError ? (
        <p className="py-6 text-center text-xs text-danger" role="alert">
          Failed to load live ML alerts from the backend.
        </p>
      ) : items.length === 0 ? (
        <EmptyState
          icon={ShieldAlert}
          title="No matching ML alerts"
          description="Submit an event on the Live ML Scoring page or widen your dataset/band filters."
        />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border text-2xs font-medium text-muted-foreground">
                  <th className="py-2 pr-4">Timestamp</th>
                  <th className="py-2 pr-4">Dataset</th>
                  <th className="py-2 pr-4">Model</th>
                  <th className="py-2 pr-4">Score</th>
                  <th className="py-2 pr-4">Band</th>
                  <th className="py-2 pr-4">Top reason</th>
                  <th className="py-2 pr-4">Case</th>
                  <th className="py-2 text-right">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {items.map((item) => (
                  <tr key={item.id} className="hover:bg-muted/40">
                    <td className="py-2.5 pr-4 font-mono text-muted-foreground">
                      {item.created_at ? new Date(item.created_at).toLocaleString() : "—"}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-foreground">{item.dataset}</td>
                    <td className="py-2.5 pr-4 text-foreground">{item.model_name}</td>
                    <td className="py-2.5 pr-4 font-mono tabular text-foreground">
                      {(item.score * 100).toFixed(1)}%
                    </td>
                    <td className="py-2.5 pr-4">
                      <RiskBadge level={item.risk_band} />
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-muted-foreground">
                      {item.top_reasons?.[0]?.feature ?? "—"}
                    </td>
                    <td className="py-2.5 pr-4">
                      <CreateCaseAction
                        flagged={item.flagged}
                        caseId={item.case_id}
                        caseNumber={item.case_number}
                        pending={creatingId === item.id}
                        onCreate={() => void handleCreateCase(item.id)}
                      />
                    </td>
                    <td className="py-2.5 text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setSelected(item)}
                      >
                        Inspect
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-4 flex items-center justify-between text-xs text-muted-foreground">
            <span>
              Page {page + 1} of {totalPages} ({total} total)
            </span>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={page === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Prev
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={page + 1 >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        </>
      )}

      <Dialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        title="Live ML Alert Explanation"
      >
        {selected && (
          <div className="space-y-4 text-xs">
            <div className="flex items-center justify-between rounded-md border border-border/60 bg-muted/20 p-3">
              <div>
                <p className="font-mono text-foreground">{selected.dataset}</p>
                <p className="text-2xs text-muted-foreground">{selected.model_version}</p>
              </div>
              <div className="text-right">
                <p className="text-base font-semibold tabular text-foreground">
                  {(selected.score * 100).toFixed(1)}%
                </p>
                <RiskBadge level={selected.risk_band} />
              </div>
            </div>

            <div>
              <p className="mb-2 text-xs font-medium text-muted-foreground">
                SHAP feature attributions
              </p>
              <div className="space-y-2">
                {selected.top_reasons.map((r) => (
                  <div
                    key={r.feature}
                    className="flex items-center justify-between rounded border border-border/60 bg-muted/20 px-3 py-2"
                  >
                    <span className="font-mono text-foreground">
                      {r.feature} = {String(r.value)}
                    </span>
                    <span
                      className={`font-mono ${
                        r.shap_impact >= 0 ? "text-risk-critical" : "text-risk-low"
                      }`}
                    >
                      {r.shap_impact >= 0 ? "+" : ""}
                      {r.shap_impact.toFixed(4)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </Dialog>
    </Card>
  );
}
