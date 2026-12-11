"use client";

import React, { useMemo, useState } from "react";
import { PageHeader } from "@/components/ui/page-header";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { EmptyState } from "@/components/ui/empty-state";
import { useMlSchema, useScoreBatchCsv } from "@/hooks/api";
import type { MlBatchScoreResponse, MlDataset } from "@/types/api";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Upload,
} from "lucide-react";

const DATASET_CHOICES: Array<{ value: MlDataset; label: string; hint: string }> = [
  { value: "baf", label: "BAF (Account Onboarding)", hint: "Required: income, customer_age, credit_risk_score, velocity_6h, month" },
  { value: "ieee_cis", label: "IEEE-CIS (Card Payment)", hint: "Required: TransactionDT, TransactionAmt" },
  { value: "paysim", label: "PaySim (Mobile Wallet)", hint: "Required: step, type, amount, nameOrig, oldbalanceOrg, nameDest, oldbalanceDest" },
  { value: "ibm_aml", label: "IBM AML (Account Transfer)", hint: "Required: timestamp_sec/Timestamp, from_account, to_account, amount_paid, amount_received" },
];

export default function BatchScoringPage() {
  const [dataset, setDataset] = useState<MlDataset>("baf");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [csvHeaders, setCsvHeaders] = useState<string[]>([]);
  const [columnMapping, setColumnMapping] = useState<Record<string, string>>({});
  const [dragActive, setDragActive] = useState(false);
  const [result, setResult] = useState<MlBatchScoreResponse | null>(null);

  const schemaQuery = useMlSchema(dataset);
  const batchMutation = useScoreBatchCsv();

  const handleFilePicked = async (file: File) => {
    setSelectedFile(file);
    setColumnMapping({});
    setResult(null);
    try {
      const slice = await file.slice(0, 16384).text();
      const firstLine = slice.split(/\r?\n/)[0] ?? "";
      const cols = firstLine
        .split(",")
        .map((c) => c.trim().replace(/^"|"$/g, ""))
        .filter(Boolean);
      setCsvHeaders(cols);
    } catch {
      setCsvHeaders([]);
    }
  };

  const schemaCheck = useMemo(() => {
    const required = schemaQuery.data?.required_columns ?? [];
    if (!csvHeaders.length || !required.length) {
      return { missing: [] as string[], mappedSet: new Set<string>() };
    }
    const effective = new Set(csvHeaders.map((h) => columnMapping[h] || h));
    const missing = required.filter((req) => !effective.has(req));
    return { missing, mappedSet: effective };
  }, [csvHeaders, columnMapping, schemaQuery.data]);

  const handleRunBatch = () => {
    if (!selectedFile) return;
    batchMutation.mutate(
      { dataset, file: selectedFile, columnMapping },
      {
        onSuccess: (data) => {
          setResult(data);
        },
      },
    );
  };

  const handleDownloadCsv = () => {
    if (!result?.scored_csv) return;
    const blob = new Blob([result.scored_csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${result.summary.dataset}_scored.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const maxBinCount = useMemo(() => {
    if (!result?.summary.score_histogram.length) return 1;
    return Math.max(1, ...result.summary.score_histogram.map((b) => b.count));
  }, [result]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Batch CSV Scoring"
        description="Upload a transaction or onboarding CSV (max 50 MB / 500k rows) for point-in-time feature engineering, drift check, and scored CSV export."
      />

      <div
        role="note"
        className="flex items-start gap-3 rounded-md border border-warning/25 bg-warning/[0.06] px-4 py-3 text-xs leading-5 text-foreground"
      >
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
        <div>
          <strong className="font-medium text-warning">Generalization &amp; Synthetic Data Warning:</strong> Models are trained on
          public/synthetic benchmarks and may not generalize to other institutions&apos; data; PaySim
          and IBM AML are synthetic benchmarks.
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Dataset picker, dropzone, schema & column mapping */}
        <Card className="space-y-5 p-5 lg:col-span-5">
          <div>
            <label
              htmlFor="batch-dataset-select"
              className="mb-2 block text-xs font-medium text-muted-foreground"
            >
              1. Target dataset model
            </label>
            <select
              id="batch-dataset-select"
              value={dataset}
              onChange={(e) => {
                setDataset(e.target.value as MlDataset);
                setColumnMapping({});
                setResult(null);
              }}
              className="h-9 w-full rounded-md border border-input bg-card px-3 text-xs text-foreground shadow-xs"
            >
              {DATASET_CHOICES.map((d) => (
                <option key={d.value} value={d.value}>
                  {d.label}
                </option>
              ))}
            </select>
            <p className="mt-1.5 text-2xs leading-5 text-muted-foreground">
              {DATASET_CHOICES.find((d) => d.value === dataset)?.hint}
            </p>
          </div>

          <div>
            <label className="mb-2 block text-xs font-medium text-muted-foreground">
              2. Upload CSV file
            </label>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragActive(true);
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragActive(false);
                const f = e.dataTransfer.files?.[0];
                if (f) void handleFilePicked(f);
              }}
              className={`rounded-md border-2 border-dashed p-5 text-center transition-colors ${
                dragActive
                  ? "border-ring bg-accent"
                  : "border-border bg-muted/20"
              }`}
            >
              <Upload className="mx-auto mb-2 h-6 w-6 text-muted-foreground" aria-hidden="true" />
              <p className="text-xs text-foreground">
                Drag and drop a <code>.csv</code> file here, or choose from disk
              </p>
              <input
                aria-label="Upload CSV file"
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleFilePicked(f);
                }}
                className="mt-3 block w-full text-xs text-muted-foreground file:mr-3 file:rounded file:border file:border-border file:bg-card file:px-3 file:py-1.5 file:text-xs file:text-foreground"
              />
              {selectedFile && (
                <p className="mt-2 font-mono text-2xs text-info">
                  Selected: {selectedFile.name} ({(selectedFile.size / 1024).toFixed(1)} KB)
                </p>
              )}
            </div>
          </div>

          {/* Schema check preview + column mapping editor */}
          {csvHeaders.length > 0 && schemaQuery.data && (
            <div className="space-y-3 rounded-md border border-border/60 bg-muted/20 p-3.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-medium text-foreground">Schema Check Preview</span>
                {schemaCheck.missing.length === 0 ? (
                  <Badge variant="success">Schema Ready</Badge>
                ) : (
                  <Badge variant="destructive">
                    {schemaCheck.missing.length} Missing Required
                  </Badge>
                )}
              </div>

              {schemaCheck.missing.length > 0 && (
                <div className="space-y-2">
                  <p className="text-2xs leading-5 text-danger">
                    Missing: <code>{schemaCheck.missing.join(", ")}</code>. Map your CSV columns
                    below:
                  </p>
                  {schemaCheck.missing.map((reqCol) => {
                    const mappedFrom =
                      Object.entries(columnMapping).find(([, target]) => target === reqCol)?.[0] ??
                      "";
                    return (
                      <div key={reqCol} className="flex items-center gap-2">
                        <span className="w-32 shrink-0 font-mono text-2xs text-foreground">
                          {reqCol} ←
                        </span>
                        <select
                          aria-label={`Map column to ${reqCol}`}
                          value={mappedFrom}
                          onChange={(e) => {
                            const srcCol = e.target.value;
                            setColumnMapping((prev) => {
                              const next = { ...prev };
                              for (const [k, v] of Object.entries(next)) {
                                if (v === reqCol) delete next[k];
                              }
                              if (srcCol) next[srcCol] = reqCol;
                              return next;
                            });
                          }}
                          className="h-8 w-full rounded border border-input bg-card px-2 font-mono text-2xs text-foreground"
                        >
                          <option value="">-- choose CSV column --</option>
                          {csvHeaders.map((h) => (
                            <option key={h} value={h}>
                              {h}
                            </option>
                          ))}
                        </select>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {batchMutation.isError && (
            <div role="alert" className="rounded-md border border-danger/25 bg-danger/[0.06] p-3 text-xs leading-5 text-foreground">
              {(() => {
                const detail = (
                  batchMutation.error as {
                    response?: { data?: { detail?: string | { message?: string; missing_columns?: string[] } } };
                  }
                )?.response?.data?.detail;
                if (typeof detail === "string") return detail;
                if (detail && typeof detail === "object") {
                  return `${detail.message ?? "Schema validation failed."} Missing: ${(detail.missing_columns ?? []).join(", ")}`;
                }
                return "Batch scoring failed. Verify the ML service is running.";
              })()}
            </div>
          )}

          <Button
            type="button"
            className="w-full"
            disabled={!selectedFile || batchMutation.isPending}
            onClick={handleRunBatch}
          >
            {batchMutation.isPending ? "Processing & Scoring Batch..." : "Run Batch Scoring"}
          </Button>
        </Card>

        {/* Right: Summary, histogram, drift, metrics, top flagged rows */}
        <Card className="space-y-5 p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-foreground">Batch Results &amp; Drift</h2>
            {result && (
              <Button type="button" variant="outline" size="sm" onClick={handleDownloadCsv}>
                <Download className="mr-1.5 h-3.5 w-3.5" />
                Download Scored CSV
              </Button>
            )}
          </div>

          {!result ? (
            <EmptyState
              icon={FileSpreadsheet}
              title="No batch scored yet"
              description="Upload a CSV on the left to compute point-in-time features, score all rows, inspect drift, and download the scored CSV."
            />
          ) : (
            <div className="space-y-5">
              {/* Summary KPIs */}
              <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border shadow-xs sm:grid-cols-4">
                <div className="bg-card p-3.5">
                  <p className="text-2xs font-medium text-muted-foreground">Rows scored</p>
                  <p className="mt-1 text-lg font-semibold tabular text-foreground">
                    {result.summary.row_count.toLocaleString()}
                  </p>
                </div>
                <div className="bg-card p-3.5">
                  <p className="text-2xs font-medium text-muted-foreground">Flagged (&gt;= {result.summary.threshold.toFixed(2)})</p>
                  <p className="mt-1 text-lg font-semibold tabular text-risk-critical">
                    {result.summary.flagged_count.toLocaleString()}
                  </p>
                </div>
                <div className="bg-card p-3.5">
                  <p className="text-2xs font-medium text-muted-foreground">Completeness</p>
                  <p className="mt-1 text-lg font-semibold tabular text-foreground">
                    {(result.summary.mean_completeness * 100).toFixed(0)}%
                  </p>
                </div>
                <div className="bg-card p-3.5">
                  <p className="text-2xs font-medium text-muted-foreground">Feature drift</p>
                  <p
                    className={`mt-1 text-lg font-semibold ${
                      result.summary.drift.status === "HIGH"
                        ? "text-risk-critical"
                        : result.summary.drift.status === "MODERATE"
                          ? "text-risk-elevated"
                          : "text-success"
                    }`}
                  >
                    {result.summary.drift.status} (PSI {result.summary.drift.max_psi.toFixed(2)})
                  </p>
                </div>
              </div>

              {/* Warnings */}
              {result.summary.warnings.length > 0 && (
                <div role="alert" className="space-y-1 rounded-md border border-warning/25 bg-warning/[0.06] p-3 text-xs leading-5 text-foreground">
                  {result.summary.warnings.map((w, i) => (
                    <p key={i}>• {w}</p>
                  ))}
                </div>
              )}

              {/* Label Metrics (if ground truth present) */}
              {result.summary.metrics && (
                <div className="rounded-md border border-border/60 bg-muted/20 p-3.5">
                  <div className="mb-2 flex items-center gap-2 text-xs font-medium text-foreground">
                    <CheckCircle2 className="h-3.5 w-3.5 text-success" aria-hidden="true" />
                    Evaluation Metrics (Label: <code>{result.summary.metrics.label_column}</code>, Prevalence{" "}
                    {(result.summary.metrics.prevalence * 100).toFixed(2)}%)
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                    <div>PR-AUC: <strong>{result.summary.metrics.pr_auc.toFixed(4)}</strong></div>
                    <div>ROC-AUC: <strong>{result.summary.metrics.roc_auc.toFixed(4)}</strong></div>
                    <div>Recall@1%FPR: <strong>{result.summary.metrics.recall_at_1pct_fpr.toFixed(4)}</strong></div>
                    <div>Prec@Thresh: <strong>{result.summary.metrics.precision_at_threshold.toFixed(4)}</strong></div>
                  </div>
                </div>
              )}

              {/* Score Histogram */}
              <div>
                <p className="mb-2 text-xs font-medium text-muted-foreground">
                  Score distribution
                </p>
                <div className="flex h-20 items-end gap-1.5 rounded-md border border-border/60 bg-muted/20 p-2">
                  {result.summary.score_histogram.map((b) => (
                    <div key={b.bin} className="flex flex-1 flex-col items-center gap-1" title={`${b.bin}: ${b.count}`}>
                      <div
                        className="w-full rounded-t bg-foreground/40"
                        style={{ height: `${Math.max(4, Math.round((b.count / maxBinCount) * 52))}px` }}
                      />
                      <span className="text-2xs text-muted-foreground">{b.bin.split("-")[0]}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Top Flagged Rows */}
              <div>
                <p className="mb-2 text-xs font-medium text-muted-foreground">
                  Top flagged rows ({result.top_flagged_rows.length})
                </p>
                {result.top_flagged_rows.length === 0 ? (
                  <p className="text-xs text-muted-foreground">No rows exceeded the threshold.</p>
                ) : (
                  <div className="max-h-64 overflow-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border text-2xs font-medium text-muted-foreground">
                          <th className="py-1.5 pr-3">Row #</th>
                          <th className="py-1.5 pr-3">Score</th>
                          <th className="py-1.5 pr-3">Band</th>
                          <th className="py-1.5">Top reasons</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/60">
                        {result.top_flagged_rows.slice(0, 20).map((row) => (
                          <tr key={row.row_index}>
                            <td className="py-1.5 pr-3 font-mono text-muted-foreground">#{row.row_index}</td>
                            <td className="py-1.5 pr-3 font-mono tabular text-foreground">
                              {(row.score * 100).toFixed(1)}%
                            </td>
                            <td className="py-1.5 pr-3">
                              <RiskBadge level={row.risk_band} />
                            </td>
                            <td className="py-1.5 font-mono text-2xs text-muted-foreground">
                              {row.top_reasons.map((r) => r.feature).join(", ") || "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
