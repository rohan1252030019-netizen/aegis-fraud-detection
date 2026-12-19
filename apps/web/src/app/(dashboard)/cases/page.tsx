"use client";

import React, { useEffect, useRef, useState } from "react";
import { api, getErrorMessage, isDemoMode } from "@/lib/api";
import { MOCK_CASES, MOCK_INVESTIGATION_RESULT } from "@/lib/mockData";
import { PIPELINE_STAGES } from "@/lib/pipelineStages";
import { downloadDossier, printDossier } from "@/lib/dossierExports";
import { CaseList, type CaseItem } from "@/components/cases/CaseList";
import {
  InvestigationStageTrace,
  PipelineTraceGrid,
  type StageState,
} from "@/components/cases/InvestigationStageTrace";
import { EvidenceFusionPanel } from "@/components/cases/EvidenceFusionPanel";
import { MlCaseEvidencePanel } from "@/components/cases/MlCaseEvidencePanel";
import { DossierExportDialog } from "@/components/cases/DossierExportDialog";
import { PageHeader } from "@/components/ui/page-header";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Timeline, type TimelineItem } from "@/components/ui/timeline";
import { StatusBadge } from "@/components/ui/status-badge";
import { formatDateTime, formatStatusLabel } from "@/lib/format";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Clock,
  Download,
  FileSpreadsheet,
  FileText,
  FolderKanban,
  History,
  Play,
  Printer,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

interface PipelineStageState extends StageState {
  started_at?: string | null;
  completed_at?: string | null;
  [key: string]: any;
}

interface InvestigationJob {
  job_id: string;
  case_id: string;
  account_id: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED";
  current_stage: string;
  current_stage_label: string;
  started_at: string;
  completed_at: string | null;
  elapsed_ms: number;
  stages: PipelineStageState[];
  error: string | null;
  failed_stage: string | null;
  result: any;
}

const DEFAULT_STAGES: StageState[] = PIPELINE_STAGES.map<StageState>(({ stage, label }) => ({
  stage,
  label,
  status: "PENDING",
  duration_ms: null,
  input_count: null,
  output_count: null,
  error: null,
}));

function extractAccountIdFromCase(c: CaseItem | null): string {
  if (!c) return "";
  const combined = `${c.title || ""} ${c.description || ""}`;
  const match = combined.match(/\b((?:ACC|PG_ACC)[A-Za-z0-9_-]*)\b/);
  return match ? match[1] : "";
}

function durationLabel(ms: number | null | undefined) {
  if (typeof ms !== "number") return "not reported";
  return ms > 1000 ? `${(ms / 1000).toFixed(2)}s` : `${ms}ms`;
}


function CaseTimeline({ caseItem, jobs }: { caseItem: CaseItem | null; jobs: InvestigationJob[] }) {
  if (!caseItem) {
    return (
      <Card className="p-10 text-center">
        <History className="mx-auto h-8 w-8 text-muted-foreground/60" aria-hidden="true" />
        <p className="mt-3 text-sm font-medium text-foreground">Select a case to view its timeline</p>
        <p className="mt-1 text-xs text-muted-foreground">Case events, investigations and analyst notes appear here.</p>
      </Card>
    );
  }
  const relatedJobs = jobs.filter(
    (job) =>
      job.case_id === caseItem.id ||
      job.case_id === caseItem.case_number ||
      (job.account_id && `${caseItem.title} ${caseItem.description}`.includes(job.account_id))
  );
  const items: TimelineItem[] = [
    ...(caseItem.created_at
      ? [
          {
            id: "case-created",
            title: "Case created",
            description: `${caseItem.case_number} · ${formatStatusLabel(caseItem.status)}`,
            timestamp: formatDateTime(caseItem.created_at),
            tone: "info" as const,
          },
        ]
      : []),
    ...(caseItem.updated_at && caseItem.updated_at !== caseItem.created_at
      ? [
          {
            id: "case-updated",
            title: "Case updated",
            description: `Priority ${formatStatusLabel(caseItem.priority)}${caseItem.assigned_to ? ` · Assigned to ${caseItem.assigned_to}` : ""}`,
            timestamp: formatDateTime(caseItem.updated_at),
            tone: "default" as const,
          },
        ]
      : []),
    ...(caseItem.evidence_json
      ? [
          {
            id: "case-evidence",
            title: "Evidence attached",
            description: "Case evidence and model context are available in the Overview tab.",
            timestamp: formatDateTime(caseItem.created_at),
            tone: "default" as const,
          },
        ]
      : []),
    ...relatedJobs.map((job) => ({
      id: `job-${job.job_id}`,
      title: `Investigation ${formatStatusLabel(job.status).toLowerCase()}`,
      description: `${job.account_id}${job.current_stage_label ? ` · ${job.current_stage_label}` : ""}`,
      timestamp: formatDateTime(job.completed_at || job.started_at),
      tone: job.status === "COMPLETED" ? ("success" as const) : job.status === "FAILED" ? ("danger" as const) : ("warning" as const),
    })),
    ...(caseItem.notes_json ?? []).map((note, index): TimelineItem => ({
      id: `note-${index}`,
      title: `Analyst note${note.author ? ` · ${note.author}` : ""}`,
      description: note.text,
      tone: "default" as const,
    })),
    ...(caseItem.briefing_json
      ? [
          {
            id: "case-briefing",
            title: "Investigation briefing generated",
            description: caseItem.briefing_json.briefing || "Briefing ready in the Overview tab.",
            timestamp: formatDateTime(caseItem.briefing_json.generated_at),
            tone: "info" as const,
          },
        ]
      : []),
  ];
  if (items.length === 0) {
    return (
      <Card className="p-10 text-center">
        <History className="mx-auto h-8 w-8 text-muted-foreground/60" aria-hidden="true" />
        <p className="mt-3 text-sm font-medium text-foreground">No timeline events recorded yet</p>
        <p className="mt-1 text-xs text-muted-foreground">Actions on this case will appear here as they are recorded.</p>
      </Card>
    );
  }
  return (
    <Card className="p-6">
      <h3 className="mb-4 text-[15px] font-semibold text-foreground">Case timeline</h3>
      <Timeline items={items} />
    </Card>
  );
}

export default function CasesPage() {
  const demo = isDemoMode();
  const [cases, setCases] = useState<CaseItem[]>(demo ? (MOCK_CASES as any) : []);
  const [selectedCase, setSelectedCase] = useState<CaseItem | null>(
    demo ? (MOCK_CASES[0] as any) : null
  );
  const [targetAccountId, setTargetAccountId] = useState<string>(demo ? "ACC_1025" : "");
  const [jobHistory, setJobHistory] = useState<InvestigationJob[]>([]);
  const [investigating, setInvestigating] = useState(false);
  const [activeJob, setActiveJob] = useState<InvestigationJob | null>(null);
  const [investigationData, setInvestigationData] = useState<any>(
    demo ? MOCK_INVESTIGATION_RESULT : null
  );
  const [isCancelling, setIsCancelling] = useState(false);
  const [liveElapsedSeconds, setLiveElapsedSeconds] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [feedbackSuccess, setFeedbackSuccess] = useState("");
  const [showExportModal, setShowExportModal] = useState(false);
  const [caseTab, setCaseTab] = useState<"overview" | "investigation" | "timeline">("overview");

  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollGeneration = useRef(0);
  const elapsedTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    void loadCases();
    return () => {
      clearTimers();
    };
  }, []);

  function clearTimers() {
    pollGeneration.current += 1;
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    if (elapsedTimerRef.current) {
      clearInterval(elapsedTimerRef.current);
      elapsedTimerRef.current = null;
    }
  }

  async function loadCases() {
    setLoading(true);
    try {
      const [res, jobsRes] = await Promise.allSettled([
        api.get("/cases"),
        api.get("/cases/investigations?limit=15"),
      ]);
      if (jobsRes.status === "fulfilled" && jobsRes.value?.data?.items) {
        setJobHistory(jobsRes.value.data.items);
      }
      if (res.status === "fulfilled" && res.value.data?.items && res.value.data.items.length > 0) {
        const items: CaseItem[] = res.value.data.items;
        setCases(items);
        const requestedId =
          typeof window !== "undefined"
            ? new URLSearchParams(window.location.search).get("case_id")
            : null;
        const initial =
          (requestedId && items.find((c) => c.id === requestedId || c.case_number === requestedId)) ||
          items[0];
        setSelectedCase(initial);
        setTargetAccountId((prev) => prev || extractAccountIdFromCase(initial) || "");
      } else if (isDemoMode()) {
        setCases(MOCK_CASES as any);
        setSelectedCase(MOCK_CASES[0] as any);
        setTargetAccountId("ACC_1025");
      } else {
        setCases([]);
        setSelectedCase(null);
      }
    } catch (err) {
      if (isDemoMode()) {
        setCases(MOCK_CASES as any);
        setSelectedCase(MOCK_CASES[0] as any);
      } else {
        setError(getErrorMessage(err));
        setCases([]);
        setSelectedCase(null);
      }
    } finally {
      setLoading(false);
    }
  }

  async function triggerInvestigation(caseId: string, accountId?: string) {
    const resolvedAccount = (
      accountId ||
      targetAccountId ||
      extractAccountIdFromCase(selectedCase) ||
      ""
    ).trim();
    if (!resolvedAccount) {
      setError("Enter a target account ID before running an investigation.");
      return;
    }

    clearTimers();
    const generation = pollGeneration.current;
    setInvestigating(true);
    setCaseTab("investigation");
    setError("");
    setFeedbackSuccess("");
    setInvestigationData(null);
    setIsCancelling(false);
    setLiveElapsedSeconds(0);

    const startTime = Date.now();
    elapsedTimerRef.current = setInterval(() => {
      setLiveElapsedSeconds(parseFloat(((Date.now() - startTime) / 1000).toFixed(1)));
    }, 100);

    try {
      const startRes = await api.post(
        `/cases/${caseId}/investigate/${encodeURIComponent(resolvedAccount)}`
      );
      if (generation !== pollGeneration.current) return;
      const initialJob: InvestigationJob = startRes.data;
      setActiveJob(initialJob);

      const jobId = initialJob.job_id;
      let pollInFlight = false;
      pollTimerRef.current = setInterval(async () => {
        if (pollInFlight || generation !== pollGeneration.current) return;
        pollInFlight = true;
        try {
          const pollRes = await api.get(`/cases/investigations/${jobId}`);
          if (generation !== pollGeneration.current) return;
          const job: InvestigationJob = pollRes.data;
          setActiveJob(job);

          if (job.status === "COMPLETED") {
            clearTimers();
            setInvestigationData(job.result);
            setCaseTab("investigation");
            setInvestigating(false);
          } else if (job.status === "FAILED") {
            clearTimers();
            setError(job.error || `Investigation failed at stage: ${job.failed_stage}`);
            setInvestigating(false);
          } else if (job.status === "CANCELLED") {
            clearTimers();
            setInvestigating(false);
          }
        } catch (pollErr) {
          if (generation !== pollGeneration.current) return;
          clearTimers();
          setError(getErrorMessage(pollErr));
          setInvestigating(false);
        } finally {
          pollInFlight = false;
        }
      }, 300);
    } catch (err) {
      if (generation !== pollGeneration.current) return;
      clearTimers();
      setError(getErrorMessage(err));
      setInvestigating(false);
    }
  }

  async function cancelInvestigation() {
    if (!activeJob) return;
    setIsCancelling(true);
    try {
      await api.post(`/cases/investigations/${activeJob.job_id}/cancel`);
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setIsCancelling(false);
    }
  }

  async function submitDecision(caseId: string, decision: string) {
    try {
      await api.post(`/cases/${caseId}/feedback`, {
        decision,
        account_id: investigationData?.account_id || targetAccountId.trim() || undefined,
        notes: `Investigator recorded ${decision} after reviewing tiered evidence and SHAP drivers.`,
      });
      setFeedbackSuccess(`Case decision recorded: ${decision}. Feedback queued for review.`);
      void loadCases();
    } catch (err) {
      setError(getErrorMessage(err));
    }
  }

  const dossierInput = {
    data: investigationData,
    caseNumber: selectedCase?.case_number || "",
  };

  function guardDemoExport(): boolean {
    if (!isDemoMode()) return false;
    setShowExportModal(false);
    setError(
      "Regulatory dossier export is disabled in demo mode because the data is synthetic. Disable NEXT_PUBLIC_DEMO_MODE and run a live investigation to export."
    );
    return true;
  }

  function exportDossier(format: "csv" | "html" | "md" | "txt" | "json") {
    if (!investigationData || guardDemoExport()) return;
    downloadDossier(format, dossierInput);
  }

  function exportPdf() {
    if (!investigationData || guardDemoExport()) return;
    printDossier(dossierInput);
  }

  const currentStages: StageState[] =
    activeJob?.stages && activeJob.stages.length > 0 ? activeJob.stages : DEFAULT_STAGES;

  const showProgressPanel =
    investigating ||
    (activeJob &&
      ["RUNNING", "CANCELLED", "FAILED"].includes(activeJob.status) &&
      !investigationData);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Case Management & Investigation"
        description="Auditable dossiers with evidence verification, SHAP attribution and threat-memory corroboration. Every score is an evidence-weighted risk index, not a calibrated probability."
        badge={
          <span className="inline-flex h-5 items-center rounded border border-border bg-muted px-1.5 text-2xs leading-none text-muted-foreground">
            {cases.length} cases
          </span>
        }
      >
      </PageHeader>

      {selectedCase && (
        <div className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4 shadow-xs xl:flex-row xl:items-center xl:justify-between">
          <div className="min-w-0">
            <p className="text-[13px] font-semibold text-foreground">Case workspace</p>
            <p className="mt-0.5 truncate text-xs text-muted-foreground">
              {selectedCase.case_number} ? {selectedCase.title}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowExportModal(true)}
              disabled={!investigationData}
              className="gap-2"
              title={investigationData ? "Export the dossier in 6 formats" : "Run an investigation before exporting"}
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              Export report
            </Button>
            {investigating ? (
              <Button variant="destructive" size="sm" onClick={cancelInvestigation} disabled={isCancelling} className="gap-2">
                <Ban className="h-4 w-4" aria-hidden="true" />
                {isCancelling ? "Cancelling..." : "Cancel investigation"}
              </Button>
            ) : (
              <>
                <div className="w-48">
                  <Input
                    value={targetAccountId}
                    onChange={(event) => setTargetAccountId(event.target.value)}
                    placeholder="Target account (e.g. ACC_.)"
                    aria-label="Target account ID"
                    className="h-9 font-mono text-xs"
                  />
                </div>
                <Button
                  size="sm"
                  onClick={() =>
                    triggerInvestigation(
                      selectedCase.case_number,
                      targetAccountId || extractAccountIdFromCase(selectedCase) || undefined
                    )
                  }
                  className="gap-2"
                >
                  <Play className="h-4 w-4" aria-hidden="true" />
                  {investigationData ? "Re-run" : "Run investigation"}
                </Button>
              </>
            )}
          </div>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 rounded-md border border-destructive/25 bg-destructive/[0.06] p-3.5 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="flex-1">{error}</div>
          <button
            type="button"
            onClick={() => setError("")}
            className="text-xs underline-offset-2 hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {feedbackSuccess && (
        <div className="flex items-center gap-2 rounded-md border border-success/25 bg-success/[0.06] p-3.5 text-sm text-foreground">
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackSuccess}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <CaseList
          cases={cases}
          selectedCaseId={selectedCase?.id ?? null}
          disabled={investigating}
          onSelect={(item) => {
            setSelectedCase(item);
            setTargetAccountId(extractAccountIdFromCase(item));
            setInvestigationData(null);
            setActiveJob(null);
            setCaseTab("overview");
          }}
        />

        <div className="min-w-0 space-y-6 lg:col-span-2">
          {selectedCase && (
            <Tabs value={caseTab} onValueChange={(value) => setCaseTab(value as "overview" | "investigation" | "timeline")} className="w-auto">
              <TabsList aria-label="Case workspace sections">
                <TabsTrigger value="overview">Overview</TabsTrigger>
                <TabsTrigger value="investigation">Investigation results</TabsTrigger>
                <TabsTrigger value="timeline">Timeline</TabsTrigger>
              </TabsList>
            </Tabs>
          )}
          {caseTab === "investigation" ? (
            showProgressPanel ? (
            <Card className="space-y-6 p-6">
              <div className="flex flex-col justify-between gap-4 border-b border-border/60 pb-4 sm:flex-row sm:items-center">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-muted-foreground">
                      Multi-layer investigation pipeline
                    </span>
                    <span className="rounded border border-primary/30 bg-primary/10 px-2 py-0.5 font-mono text-xs text-primary">
                      Target: {activeJob?.account_id || targetAccountId || "unassigned"}
                    </span>
                  </div>
                  <h2 className="mt-1 text-lg font-semibold text-foreground">
                    {activeJob?.status === "CANCELLED"
                      ? "Investigation cancelled"
                      : activeJob?.status === "FAILED"
                        ? "Investigation failed"
                        : "Executing AEGIS pipeline"}
                  </h2>
                </div>
                <div className="flex items-center gap-3">
                  <div className="flex items-center gap-2 rounded-lg border border-border/60 bg-muted/30 px-3 py-1.5">
                    <Clock className="h-4 w-4 text-info" aria-hidden="true" />
                    <span className="text-xs text-muted-foreground">Elapsed:</span>
                    <span className="font-mono text-sm font-semibold text-foreground">
                      {liveElapsedSeconds.toFixed(1)}s
                    </span>
                  </div>
                  {activeJob?.status === "RUNNING" && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={cancelInvestigation}
                      disabled={isCancelling}
                      className="h-8 text-xs"
                    >
                      {isCancelling ? "Cancelling…" : "Cancel"}
                    </Button>
                  )}
                </div>
              </div>

              {activeJob?.status === "RUNNING" && (
                <div className="flex items-center gap-3 rounded-lg border border-primary/40 bg-primary/[0.06] p-4">
                  <RotateCcw className="h-5 w-5 animate-spin text-primary" aria-hidden="true" />
                  <div>
                    <div className="text-sm font-semibold text-foreground">
                      {activeJob.current_stage_label || "Processing…"}
                    </div>
                    <div className="mt-0.5 text-xs text-muted-foreground">
                      Completed {currentStages.filter((s) => s.status === "COMPLETED").length} of{" "}
                      {currentStages.length} stages
                    </div>
                  </div>
                </div>
              )}

              {activeJob?.status === "CANCELLED" && (
                <div className="flex items-center gap-3 rounded-md border border-warning/25 bg-warning/[0.06] p-4">
                  <Ban className="h-5 w-5 text-warning" aria-hidden="true" />
                  <div>
                    <div className="text-sm font-semibold text-warning">Investigation cancelled</div>
                    <p className="mt-0.5 text-xs text-warning">
                      The run was terminated. Restart when you are ready.
                    </p>
                  </div>
                </div>
              )}

              {activeJob?.status === "FAILED" && (
                <div className="flex items-center gap-3 rounded-lg border border-risk-critical/40 bg-risk-critical/10 p-4">
                  <AlertTriangle className="h-5 w-5 text-risk-critical" aria-hidden="true" />
                  <div>
                    <div className="text-sm font-semibold text-risk-critical">
                      Pipeline failed at stage: {activeJob.failed_stage}
                    </div>
                    <p className="mt-0.5 text-xs text-risk-critical/80">
                      {activeJob.error || "An error occurred during multi-layer execution."}
                    </p>
                  </div>
                </div>
              )}

              <InvestigationStageTrace stages={currentStages} />
            </Card>
          ) : investigationData ? (
            <div className="space-y-6">
              <div className="flex flex-col justify-between gap-3 rounded-lg border border-success/30 bg-success/7 p-3.5 text-xs sm:flex-row sm:items-center">
                <div className="flex items-center gap-2.5 text-success">
                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    Investigation complete in{" "}
                    <strong className="font-mono text-success">
                      {durationLabel(investigationData.total_execution_ms)}
                    </strong>{" "}
                    · {investigationData.pipeline_trace?.length ?? 0} pipeline stages
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    onClick={() => setShowExportModal(true)}
                    disabled={demo}
                    title={demo ? "Exports are disabled for synthetic demo dossiers" : "Export report"}
                    className="h-8 gap-1.5 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    {demo ? "Export disabled (demo)" : "Export (6 formats)"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={exportPdf}
                    disabled={demo}
                    className="h-8 gap-1.5 text-xs"
                  >
                    <Printer className="h-3.5 w-3.5" aria-hidden="true" />
                    PDF
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => exportDossier("csv")}
                    disabled={demo}
                    className="h-8 gap-1.5 text-xs"
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
                    CSV
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => exportDossier("json")}
                    disabled={demo}
                    className="h-8 gap-1.5 text-xs"
                  >
                    <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                    JSON
                  </Button>
                  {selectedCase && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        triggerInvestigation(
                          selectedCase.case_number,
                          investigationData.account_id || targetAccountId
                        )
                      }
                      className="h-8 gap-1.5 text-xs"
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Run again
                    </Button>
                  )}
                </div>
              </div>

              {jobHistory.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-2xs text-muted-foreground">
                  <span className="font-semibold">Recent worker jobs:</span>
                  {jobHistory.slice(0, 4).map((job) => (
                    <span
                      key={job.job_id}
                      className="rounded border border-border/50 bg-background px-2 py-0.5 font-mono"
                    >
                      {job.account_id} · {job.status}
                    </span>
                  ))}
                </div>
              )}

              <EvidenceFusionPanel data={investigationData} />

              <PipelineTraceGrid
                stages={investigationData.pipeline_trace || []}
                totalMs={investigationData.total_execution_ms}
              />

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <Card className="space-y-3 p-5">
                  <div className="flex items-center justify-between">
                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <ShieldCheck className="h-4 w-4 text-success" aria-hidden="true" />
                      Evidence verification
                    </h3>
                    <span className="text-xs font-semibold text-success">
                      {investigationData.formal_verification?.overall_status || "not reported"}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {investigationData.formal_verification?.summary || "No verification summary reported."}
                  </p>
                  <div className="space-y-1.5 text-xs">
                    {(investigationData.formal_verification?.checks || []).slice(0, 6).map((chk: any, idx: number) => (
                      <div
                        key={`${chk.check_name}-${idx}`}
                        className="flex flex-col gap-0.5 border-b border-border/40 py-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono text-2xs text-foreground">
                            {chk.check_name}
                          </span>
                          <span className="font-mono text-2xs font-semibold text-success">
                            {chk.status}
                          </span>
                        </div>
                        <span className="text-2xs text-muted-foreground">{chk.details}</span>
                      </div>
                    ))}
                  </div>
                </Card>

                <Card className="space-y-3 p-5">
                  <div className="flex items-center justify-between">
                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Sparkles className="h-4 w-4 text-info" aria-hidden="true" />
                      SHAP explainability
                    </h3>
                    <span className="font-mono text-2xs text-muted-foreground">
                      {investigationData.explainability?.model_used || "not reported"}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {investigationData.explainability?.narrative || "No attribution narrative reported."}
                  </p>
                  {investigationData.explainability?.fallback_reason && (
                    <p className="text-2xs italic text-warning">
                      {investigationData.explainability.fallback_reason}
                    </p>
                  )}
                  <div className="space-y-1.5 text-xs">
                    {(investigationData.explainability?.contributions || []).slice(0, 6).map((c: any) => (
                      <div
                        key={c.feature}
                        className="flex items-center justify-between border-b border-border/40 py-1"
                      >
                        <span className="truncate font-mono text-foreground">{c.feature}</span>
                        <span className="font-mono font-semibold text-info">
                          {c.contribution > 0 ? `+${c.contribution}` : c.contribution}
                        </span>
                      </div>
                    ))}
                  </div>
                </Card>
              </div>

              {investigationData.threat_memory_matches && investigationData.threat_memory_matches.length > 0 && (
                <Card className="space-y-3 p-5">
                  <div className="flex items-center justify-between">
                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <History className="h-4 w-4 text-warning" aria-hidden="true" />
                      Threat memory corroboration ({investigationData.threat_memory_matches.length})
                    </h3>
                    <span className="font-mono text-2xs text-muted-foreground">
                      vector cosine matching
                    </span>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {investigationData.threat_memory_matches.map((match: any) => (
                      <div
                        key={match.pattern_id}
                        className="space-y-1.5 rounded-lg border border-border/60 bg-muted/20 p-3"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-xs font-semibold text-warning">
                            {match.pattern_id}
                          </span>
                          <span className="rounded border border-border/50 bg-background px-2 py-0.5 font-mono text-2xs text-muted-foreground">
                            {Math.round(match.similarity_score * 100)}%
                          </span>
                        </div>
                        <div className="text-xs font-medium text-foreground">
                          {match.topology_description}
                        </div>
                        <div className="text-2xs italic text-muted-foreground">
                          Prior resolution: {match.confirmed_status} · {match.analyst_notes}
                        </div>
                      </div>
                    ))}
                  </div>
                </Card>
              )}

              <Card className="space-y-3 p-5">
                <div className="flex items-center justify-between">
                  <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                    <Sparkles className="h-4 w-4 text-abstain" aria-hidden="true" />
                    Investigation intelligence brief
                  </h3>
                  <span className="rounded border border-border/50 bg-muted/40 px-2 py-0.5 font-mono text-2xs text-muted-foreground">
                    {investigationData.investigation_brief?.model || "not reported"}
                  </span>
                </div>
                <div className="rounded-lg border border-border/60 bg-muted/20 p-3.5 text-xs leading-relaxed text-foreground">
                  {investigationData.investigation_brief?.narrative || "No narrative available."}
                </div>
                {investigationData.investigation_brief?.disclaimer && (
                  <p className="text-2xs italic text-muted-foreground">
                    {investigationData.investigation_brief.disclaimer}
                  </p>
                )}
              </Card>

              <Card className="flex flex-wrap items-center justify-between gap-3 p-4">
                <span className="text-xs font-medium text-muted-foreground">
                  Investigator actions &amp; reporting
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    onClick={() => setShowExportModal(true)}
                    className="h-8 gap-1.5 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Export report
                  </Button>
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={() => selectedCase && submitDecision(selectedCase.case_number, "TRUE_POSITIVE")}
                    className="h-8 text-xs"
                  >
                    Confirm mule (true positive)
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => selectedCase && submitDecision(selectedCase.case_number, "FALSE_POSITIVE")}
                    className="h-8 text-xs"
                  >
                    Mark false positive
                  </Button>
                </div>
              </Card>
            </div>
          ) : (
            <Card className="p-10 text-center">
              <FolderKanban className="mx-auto h-8 w-8 text-muted-foreground/60" aria-hidden="true" />
              <h3 className="mt-3 text-[15px] font-semibold text-foreground">
                {loading ? "Loading cases..." : "No investigation results yet"}
              </h3>
              <p className="mx-auto mt-1.5 max-w-md text-sm leading-6 text-muted-foreground">
                Choose a case and select <strong>Run investigation</strong> to execute the multi-layer pipeline. Case details, evidence and notes stay available in the Overview tab.
              </p>
            </Card>
          )
          ) : caseTab === "overview" ? (
            selectedCase ? (
              <MlCaseEvidencePanel
                caseItem={selectedCase}
                onCaseUpdated={(updated) => {
                  setSelectedCase(updated);
                  setCases((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
                }}
              />
            ) : (
              <Card className="p-12 text-center">
                <FolderKanban className="mx-auto h-12 w-12 text-muted-foreground/50" aria-hidden="true" />
                <h3 className="mt-4 text-base font-semibold text-foreground">
                  {loading ? "Loading cases..." : "No cases yet"}
                </h3>
                <p className="mx-auto mt-1 max-w-md text-sm leading-6 text-muted-foreground">
                  Score a transaction on Live Scoring or Batch Scoring, then create a case from a flagged alert or mule cluster, or import a CRITICAL account via Data Import.
                </p>
              </Card>
            )
          ) : (
            <CaseTimeline caseItem={selectedCase} jobs={jobHistory} />
          )}
        </div>
      </div>

      <DossierExportDialog
        open={showExportModal}
        onClose={() => setShowExportModal(false)}
        data={investigationData}
        caseNumber={selectedCase?.case_number || ""}
        demo={demo}
        onBlocked={guardDemoExport}
      />
    </div>
  );
}
