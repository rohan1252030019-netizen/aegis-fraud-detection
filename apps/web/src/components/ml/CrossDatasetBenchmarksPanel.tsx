"use client";

import React from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useMlModels } from "@/hooks/api";
import { AlertTriangle, BarChart3, Scale } from "lucide-react";

function fmtNum(val: number | null | undefined, digits = 4): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return val.toFixed(digits);
}

export function CrossDatasetBenchmarksPanel() {
  const { data, isLoading, isError } = useMlModels();

  return (
    <div className="space-y-4">
      {/* Synthetic & Simulator Limitation Banner */}
      <div
        role="note"
        className="flex items-start gap-3 rounded-lg border border-amber-500/40 bg-amber-950/30 px-4 py-3 text-xs text-amber-200"
      >
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
        <div className="space-y-1">
          <p className="font-semibold text-amber-100">
            Benchmark Caveats &amp; Simulator Artifact Warning
          </p>
          <p className="text-amber-200/90">
            {data?.limitations ??
              "PaySim and IBM AML are synthetic benchmarks; PaySim scores are inflated by a simulator artifact (full_drain_flag) and must not be read as real-world accuracy. Research prototype only — not validated on live customer rails."}
          </p>
        </div>
      </div>

      {/* BAF Fairness Disparity Card */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Scale className="h-4 w-4 text-indigo-400" />
              <CardTitle className="text-sm">BAF Age-Group Fairness Disparity</CardTitle>
            </div>
            <Badge variant="warning">Fairness Audit</Badge>
          </div>
          <CardDescription>
            False positive rate comparison across protected customer age groups on BAF Base.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded-md border border-rose-500/30 bg-rose-950/20 p-3">
            <p className="text-[11px] uppercase tracking-wider text-zinc-400">Age &gt;= 50 FPR</p>
            <p className="mt-1 text-xl font-semibold tabular-nums text-rose-300">
              {((data?.fairness_disparity?.group_gte_50_fpr ?? 0.0516) * 100).toFixed(2)}%
            </p>
          </div>
          <div className="rounded-md border border-emerald-500/30 bg-emerald-950/20 p-3">
            <p className="text-[11px] uppercase tracking-wider text-zinc-400">Age &lt; 50 FPR</p>
            <p className="mt-1 text-xl font-semibold tabular-nums text-emerald-300">
              {((data?.fairness_disparity?.group_lt_50_fpr ?? 0.0146) * 100).toFixed(2)}%
            </p>
          </div>
        </CardContent>
      </Card>

      {/* Cross-Dataset Comparison Table */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-indigo-400" />
              <CardTitle className="text-sm">Cross-Dataset Model Performance</CardTitle>
            </div>
            <Badge
              variant={data?.ml_service_status === "ok" ? "success" : "destructive"}
            >
              ML Service: {data?.ml_service_status ?? (isLoading ? "checking" : "offline")}
            </Badge>
          </div>
          <CardDescription>
            Metrics loaded from <code className="text-zinc-300">reports/model_comparison.csv</code>{" "}
            via <code className="text-zinc-300">GET /api/v1/ml/models</code>.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <p className="py-4 text-xs text-zinc-400">Loading cross-dataset benchmarks...</p>
          ) : isError ? (
            <p className="py-4 text-xs text-rose-400">
              Failed to load model comparison table from backend.
            </p>
          ) : !data?.models?.length ? (
            <p className="py-4 text-xs text-zinc-500">No benchmark rows found.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-zinc-800 text-zinc-400">
                    <th className="py-2 pr-4">Dataset</th>
                    <th className="py-2 pr-4">Model</th>
                    <th className="py-2 pr-4">PR-AUC</th>
                    <th className="py-2 pr-4">ROC-AUC</th>
                    <th className="py-2 pr-4">Recall@1%FPR</th>
                    <th className="py-2 pr-4">Prevalence</th>
                    <th className="py-2">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-900">
                  {data.models.map((row, idx) => (
                    <tr key={`${row.dataset}-${row.model}-${idx}`} className="text-zinc-200">
                      <td className="py-2 pr-4 font-mono">{row.dataset}</td>
                      <td className="py-2 pr-4">{row.model}</td>
                      <td className="py-2 pr-4 font-mono tabular-nums">{fmtNum(row.pr_auc)}</td>
                      <td className="py-2 pr-4 font-mono tabular-nums">{fmtNum(row.roc_auc)}</td>
                      <td className="py-2 pr-4 font-mono tabular-nums">
                        {fmtNum(row.recall_at_1pct_fpr)}
                      </td>
                      <td className="py-2 pr-4 font-mono tabular-nums">
                        {fmtNum(row.prevalence)}
                      </td>
                      <td className="py-2 text-zinc-400">{row.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
