"use client";

import React, { useMemo, useState } from "react";
import { PageHeader } from "@/components/ui/page-header";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import {
  useCreateCaseFromMlAlert,
  useMlAlerts,
  useMlModels,
  useMlReplaySamples,
  useScoreMlEvent,
} from "@/hooks/api";
import { CreateCaseAction } from "@/components/ml/CreateCaseAction";
import type { MlDataset, MlScoreResponse } from "@/types/api";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  RotateCcw,
  Send,
  ShieldAlert,
} from "lucide-react";

interface ScenarioPreset {
  dataset: MlDataset;
  label: string;
  subtitle: string;
  mode: "realtime" | "post_hoc_audit";
  record: Record<string, unknown>;
}

const SCENARIO_PRESETS: ScenarioPreset[] = [
  {
    dataset: "baf",
    label: "Account Onboarding (BAF)",
    subtitle: "Bank account application risk scoring",
    mode: "realtime",
    record: {
      income: 0.2,
      name_email_similarity: 0.12,
      prev_address_months_count: 2,
      current_address_months_count: 6,
      customer_age: 54,
      days_since_request: 0.05,
      intended_balcon_amount: 42.5,
      payment_type: "AB",
      zip_count_4w: 8,
      velocity_6h: 4120.5,
      velocity_24h: 5900.2,
      velocity_4w: 4800.0,
      bank_branch_count_8w: 3,
      date_of_birth_distinct_emails_4w: 6,
      employment_status: "CA",
      credit_risk_score: 185,
      email_is_free: 1,
      housing_status: "BA",
      phone_home_valid: 0,
      phone_mobile_valid: 1,
      bank_months_count: 1,
      has_other_cards: 0,
      proposed_credit_limit: 1500.0,
      foreign_request: 0,
      source: "INTERNET",
      session_length_in_minutes: 3.4,
      device_os: "linux",
      keep_alive_session: 0,
      device_distinct_emails_8w: 3,
      device_fraud_count: 1,
      month: 7,
    },
  },
  {
    dataset: "ieee_cis",
    label: "Card Payment (IEEE-CIS)",
    subtitle: "Card-not-present e-commerce transaction",
    mode: "realtime",
    record: {
      TransactionDT: 14500000,
      TransactionAmt: 489.5,
      ProductCD: "W",
      card1: 12695,
      card2: 490.0,
      card3: 150.0,
      card4: "visa",
      card5: 226.0,
      card6: "debit",
      addr1: 325.0,
      addr2: 87.0,
      P_emaildomain: "gmail.com",
      R_emaildomain: "gmail.com",
      DeviceType: "mobile",
      DeviceInfo: "SM-G960F",
    },
  },
  {
    dataset: "paysim",
    label: "Mobile Wallet (PaySim)",
    subtitle: "Rapid transfer / cash-out velocity (realtime mode)",
    mode: "realtime",
    record: {
      step: 320,
      type: "TRANSFER",
      amount: 185000.0,
      nameOrig: "C1000019",
      oldbalanceOrg: 185000.0,
      nameDest: "C2000084",
      oldbalanceDest: 0.0,
    },
  },
  {
    dataset: "ibm_aml",
    label: "Account Transfer (IBM AML)",
    subtitle: "Cross-account wire / ACH laundering check",
    mode: "realtime",
    record: {
      Timestamp: "2022/09/12 14:25",
      From_Account: "8000A1B2C",
      To_Account: "8000F9E8D",
      Amount_Received: 9850.0,
      Receiving_Currency: "US Dollar",
      Amount_Paid: 9850.0,
      Payment_Currency: "US Dollar",
      Payment_Format: "ACH",
    },
  },
];

export default function LiveScoringPage() {
  const [selectedDataset, setSelectedDataset] = useState<MlDataset>("baf");
  const [scoringMode, setScoringMode] = useState<"realtime" | "replay">("realtime");
  const [selectedTxId, setSelectedTxId] = useState<string>("");
  const activePreset = useMemo(
    () => SCENARIO_PRESETS.find((p) => p.dataset === selectedDataset) ?? SCENARIO_PRESETS[0],
    [selectedDataset],
  );
  const [jsonText, setJsonText] = useState<string>(() =>
    JSON.stringify(SCENARIO_PRESETS[0].record, null, 2),
  );
  const [parseError, setParseError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<MlScoreResponse | null>(null);

  const modelsQuery = useMlModels();
  const alertsQuery = useMlAlerts({ flagged_only: false, limit: 8 });
  const replaySamplesQuery = useMlReplaySamples(selectedDataset, scoringMode === "replay");
  const scoreMutation = useScoreMlEvent();
  const createCaseMutation = useCreateCaseFromMlAlert();
  const [createdCaseMap, setCreatedCaseMap] = useState<Record<string, { case_id: string; case_number: string }>>({});
  const [creatingCase, setCreatingCase] = useState(false);

  async function handleCreateCase(eventId: string) {
    if (creatingCase) return;
    setCreatingCase(true);
    try {
      const res = await createCaseMutation.mutateAsync(eventId);
      setCreatedCaseMap((prev) => ({
        ...prev,
        [eventId]: { case_id: res.case_id, case_number: res.case_number },
      }));
    } finally {
      setCreatingCase(false);
    }
  }

  const effectiveTxId =
    selectedTxId || replaySamplesQuery.data?.samples?.[0]?.transaction_id || "0";

  const mlOffline =
    modelsQuery.data?.ml_service_status === "offline" ||
    (scoreMutation.error &&
      String((scoreMutation.error as { response?: { status?: number } })?.response?.status) ===
        "503");

  const handleSelectScenario = (dataset: MlDataset) => {
    setSelectedDataset(dataset);
    const defaultMode = dataset === "ieee_cis" || dataset === "ibm_aml" ? "replay" : "realtime";
    setScoringMode(defaultMode);
    setSelectedTxId("");
    const preset = SCENARIO_PRESETS.find((p) => p.dataset === dataset) ?? SCENARIO_PRESETS[0];
    setJsonText(JSON.stringify(preset.record, null, 2));
    setParseError(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setParseError(null);

    if (scoringMode === "replay") {
      scoreMutation.mutate(
        {
          dataset: selectedDataset,
          mode: "replay",
          transaction_id: effectiveTxId,
          top_k: 5,
        },
        {
          onSuccess: (data) => {
            setLastResult(data);
          },
        },
      );
      return;
    }

    let parsed: Record<string, unknown>;
    try {
      const raw = JSON.parse(jsonText);
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        setParseError("Payload must be a JSON object.");
        return;
      }
      parsed = raw as Record<string, unknown>;
    } catch (err) {
      setParseError(err instanceof Error ? err.message : "Invalid JSON");
      return;
    }

    scoreMutation.mutate(
      {
        dataset: selectedDataset,
        mode: "realtime",
        top_k: 5,
        record: parsed,
      },
      {
        onSuccess: (data) => {
          setLastResult(data);
        },
      },
    );
  };

  const totalAbsImpact = useMemo(() => {
    if (!lastResult?.top_reasons?.length) return 1;
    const sum = lastResult.top_reasons.reduce(
      (acc, r) => acc + Math.abs(Number(r.shap_impact) || 0),
      0,
    );
    return Math.max(1e-6, sum);
  }, [lastResult]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Live ML Scoring"
        description="Submit onboarding, card, wallet, or transfer records to the standalone ML inference service and inspect SHAP attributions."
      />

      {mlOffline && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-md border border-danger/25 bg-danger/[0.06] px-4 py-3 text-sm text-foreground"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <div>
            <p className="font-medium text-foreground">ML service offline</p>
            <p className="text-xs leading-5 text-muted-foreground">
              The standalone ML scoring service on port 8080 is unreachable. Start it with{" "}
              <code className="rounded bg-danger/10 px-1 py-0.5 font-mono text-danger">scripts/dev.ps1</code> or{" "}
              <code className="rounded bg-danger/10 px-1 py-0.5 font-mono text-danger">
                uvicorn src.api.app:app --port 8080
              </code>
              .
            </p>
          </div>
        </div>
      )}

      <div className="rounded-md border border-warning/25 bg-warning/[0.06] px-4 py-2.5 text-xs leading-5 text-foreground">
        <strong className="font-medium text-warning">Research prototype notice:</strong> Models are trained on public/synthetic datasets
        (BAF, IEEE-CIS, PaySim, IBM AML Small) and are not validated for production use on live
        customer rails.
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Scenario picker & JSON payload */}
        <Card className="p-5 lg:col-span-7">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="mb-2 block text-xs font-medium text-muted-foreground">
                1. Select scoring scenario
              </label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {SCENARIO_PRESETS.map((preset) => {
                  const active = preset.dataset === selectedDataset;
                  return (
                    <button
                      key={preset.dataset}
                      type="button"
                      onClick={() => handleSelectScenario(preset.dataset)}
                      className={`rounded-md border p-3 text-left transition-colors ${
                        active
                          ? "border-ring/60 bg-accent text-foreground shadow-xs"
                          : "border-border bg-card text-foreground hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-medium">{preset.label}</span>
                        <Badge variant="outline">{preset.dataset}</Badge>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">{preset.subtitle}</p>
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-muted-foreground">
                  2. Scoring mode &amp; input
                </span>
                <div className="inline-flex rounded-md border border-border bg-muted p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() => setScoringMode("replay")}
                    className={`rounded px-2.5 py-1 transition-colors ${
                      scoringMode === "replay"
                        ? "bg-card text-foreground shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    Replay (Test Split)
                  </button>
                  <button
                    type="button"
                    onClick={() => setScoringMode("realtime")}
                    className={`rounded px-2.5 py-1 transition-colors ${
                      scoringMode === "realtime"
                        ? "bg-card text-foreground shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    Single-Record (Realtime)
                  </button>
                </div>
              </div>

              {scoringMode === "replay" ? (
                <div className="space-y-3 rounded-md border border-border/60 bg-muted/20 p-4">
                  <label
                    htmlFor="replay-tx-select"
                    className="block text-xs font-medium text-foreground"
                  >
                    Select Test-Split Transaction (includes precomputed prior_* &amp; graph_* features)
                  </label>
                  <select
                    id="replay-tx-select"
                    value={effectiveTxId}
                    onChange={(e) => setSelectedTxId(e.target.value)}
                    className="h-9 w-full rounded-md border border-input bg-card px-3 font-mono text-xs text-foreground shadow-xs"
                  >
                    {(replaySamplesQuery.data?.samples ?? []).map((s) => (
                      <option key={s.transaction_id} value={s.transaction_id}>
                        TX {s.transaction_id} · {s.ground_truth_label === 1 ? "FRAUD" : "LEGIT"}
                        {s.amount !== null ? ` · $${s.amount.toFixed(2)}` : ""}
                      </option>
                    ))}
                    {!replaySamplesQuery.data?.samples?.length && (
                      <option value={effectiveTxId}>TX {effectiveTxId}</option>
                    )}
                  </select>
                  <p className="text-2xs leading-5 text-muted-foreground">
                    Replay mode looks up the exact cached test-split feature vector so scores match
                    the offline evaluation pipeline.
                  </p>
                </div>
              ) : (
                <>
                  <div className="mb-2 flex items-center justify-between">
                    <label
                      htmlFor="ml-record-json"
                      className="text-xs font-medium text-muted-foreground"
                    >
                      Event record payload (JSON)
                    </label>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setJsonText(JSON.stringify(activePreset.record, null, 2));
                        setParseError(null);
                      }}
                    >
                      <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
                      Reset Preset
                    </Button>
                  </div>
                  <textarea
                    id="ml-record-json"
                    rows={12}
                    value={jsonText}
                    onChange={(e) => setJsonText(e.target.value)}
                    spellCheck={false}
                    className="w-full rounded-md border border-input bg-card p-3 font-mono text-xs text-foreground shadow-xs focus-visible:border-ring focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/15"
                  />
                </>
              )}
              {parseError && (
                <p className="mt-1.5 text-xs text-danger" role="alert">
                  JSON error: {parseError}
                </p>
              )}
              {scoreMutation.isError && (
                <p className="mt-1.5 text-xs text-danger" role="alert">
                  {(scoreMutation.error as { response?: { data?: { detail?: string } } })?.response
                    ?.data?.detail ?? "Scoring request failed. Verify the ML service is running."}
                </p>
              )}
            </div>

            <div className="flex items-center justify-between pt-1">
              <span className="text-xs text-muted-foreground">
                Mode: <code className="font-mono text-foreground">{scoringMode}</code>
              </span>
              <Button type="submit" disabled={scoreMutation.isPending}>
                <Send className="mr-2 h-4 w-4" />
                {scoreMutation.isPending ? "Scoring..." : "Score Event"}
              </Button>
            </div>
          </form>
        </Card>

        {/* Right: Result + SHAP reasons */}
        <Card className="p-5 lg:col-span-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-foreground">Scoring Result &amp; Reasons</h2>
            <div className="flex items-center gap-2">
              {lastResult && (
                <CreateCaseAction
                  flagged={lastResult.flagged}
                  caseId={createdCaseMap[lastResult.event_id]?.case_id ?? lastResult.case_id}
                  caseNumber={createdCaseMap[lastResult.event_id]?.case_number ?? lastResult.case_number}
                  pending={creatingCase}
                  onCreate={() => void handleCreateCase(lastResult.event_id)}
                />
              )}
              {lastResult && <RiskBadge level={lastResult.risk_band} />}
            </div>
          </div>

          {!lastResult ? (
            <EmptyState
              icon={Cpu}
              title="No event scored yet"
              description="Choose a scenario preset on the left and click Score Event to view risk score, threshold decision, and SHAP feature drivers."
            />
          ) : (
            <div className="space-y-5">
              <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border shadow-xs">
                <div className="bg-card p-4">
                  <p className="text-xs text-muted-foreground">Fraud / mule score</p>
                  <p className="mt-1 text-2xl font-semibold tabular text-foreground">
                    {(lastResult.score * 100).toFixed(1)}%
                  </p>
                  <p className="text-2xs leading-5 text-muted-foreground">
                    Raw: {lastResult.score.toFixed(4)} · Threshold: {lastResult.threshold.toFixed(2)}
                  </p>
                </div>
                <div className="flex flex-col items-end justify-center bg-card p-4">
                  {lastResult.flagged ? (
                    <span className="inline-flex h-6 items-center gap-1.5 rounded border border-risk-critical/30 bg-risk-critical/10 px-2 text-xs font-medium text-risk-critical">
                      <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                      Flagged Alert
                    </span>
                  ) : (
                    <span className="inline-flex h-6 items-center gap-1.5 rounded border border-success/30 bg-success/10 px-2 text-xs font-medium text-success">
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Below Threshold
                    </span>
                  )}
                  <span className="mt-2 text-right text-2xs leading-5 text-muted-foreground">
                    {lastResult.model_name} · {lastResult.latency_ms.toFixed(1)} ms ·{" "}
                    {Math.round((lastResult.feature_completeness ?? 1) * 100)}% features
                  </span>
                </div>
              </div>

              {((lastResult.feature_completeness ?? 1) < 1 || lastResult.warning) && (
                <div
                  role="alert"
                  className="rounded-md border border-warning/25 bg-warning/[0.06] px-3 py-2 text-xs leading-5 text-foreground"
                >
                  <strong className="font-medium text-warning">Partial Feature Completeness ({Math.round((lastResult.feature_completeness ?? 0) * 100)}%):</strong>{" "}
                  {lastResult.warning ??
                    "Some history/graph features were defaulted in single-record mode."}
                </div>
              )}

              {(lastResult.dataset === "paysim" || lastResult.dataset === "ibm_aml") && (
                <div
                  role="note"
                  className="rounded-md border border-warning/25 bg-warning/[0.06] px-3 py-2 text-xs leading-5 text-foreground"
                >
                  <strong className="font-medium text-warning">Synthetic Benchmark Warning:</strong>{" "}
                  {lastResult.dataset === "paysim"
                    ? "PaySim is a synthetic mobile-wallet simulation; scores are inflated by simulator artifact (full_drain_flag) and must not be read as real-world accuracy."
                    : "IBM AML is a synthetic laundering benchmark and does not reflect live banking rail distributions."}
                </div>
              )}

              <div>
                <h3 className="mb-2.5 text-xs font-medium text-muted-foreground">
                  Top Feature Attributions (Relative % of Top-K |SHAP|)
                </h3>
                <div className="space-y-2.5">
                  {lastResult.top_reasons.map((reason) => {
                    const pct = Math.min(
                      100,
                      (Math.abs(reason.shap_impact) / totalAbsImpact) * 100,
                    );
                    const positive = reason.shap_impact >= 0;
                    const rawTooltip = `Raw SHAP: ${positive ? "+" : ""}${reason.shap_impact.toFixed(5)} | Value: ${String(reason.value)}`;
                    return (
                      <div key={reason.feature} className="space-y-1" title={rawTooltip}>
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-mono text-foreground">
                            {reason.feature}{" "}
                            <span className="text-muted-foreground">= {String(reason.value)}</span>
                          </span>
                          <span
                            title={rawTooltip}
                            className={`font-mono tabular ${
                              positive ? "text-risk-critical" : "text-risk-low"
                            }`}
                          >
                            {positive ? "+" : "-"}
                            {pct.toFixed(1)}%
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                          <div
                            className={`h-full rounded-full ${
                              positive ? "bg-risk-critical" : "bg-risk-low"
                            }`}
                            style={{ width: `${Math.max(4, Math.round(pct))}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </Card>
      </div>

      {/* Recent Live Scored Events */}
      <Card className="p-5">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-foreground">Recent live scored events</h2>
          </div>
          <span className="text-xs text-muted-foreground">
            Persisted in PostgreSQL/SQLite (<code className="font-mono">ml_scored_events</code>)
          </span>
        </div>

        {alertsQuery.isLoading ? (
          <p className="text-xs text-muted-foreground">Loading recent live scores...</p>
        ) : !alertsQuery.data?.items?.length ? (
          <p className="text-xs text-muted-foreground">
            No live ML events scored yet in this organization.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border text-2xs font-medium text-muted-foreground">
                  <th className="py-2 pr-4">Dataset</th>
                  <th className="py-2 pr-4">Model</th>
                  <th className="py-2 pr-4">Score</th>
                  <th className="py-2 pr-4">Risk band</th>
                  <th className="py-2 pr-4">Latency</th>
                  <th className="py-2">Top driver</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {alertsQuery.data.items.map((ev) => (
                  <tr key={ev.id} className="text-foreground hover:bg-muted/40">
                    <td className="py-2 pr-4 font-mono">{ev.dataset}</td>
                    <td className="py-2 pr-4 text-muted-foreground">{ev.model_name}</td>
                    <td className="py-2 pr-4 tabular">{(ev.score * 100).toFixed(1)}%</td>
                    <td className="py-2 pr-4">
                      <RiskBadge level={ev.risk_band} />
                    </td>
                    <td className="py-2 pr-4 tabular text-muted-foreground">
                      {ev.latency_ms.toFixed(1)} ms
                    </td>
                    <td className="py-2 font-mono text-muted-foreground">
                      {ev.top_reasons?.[0]?.feature ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
