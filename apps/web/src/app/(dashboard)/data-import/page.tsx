"use client";

import React, { useEffect, useState, useRef } from "react";
import { api, getErrorMessage, isDemoMode } from "@/lib/api";
import { PIPELINE_STAGES } from "@/lib/pipelineStages";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  Upload,
  CheckCircle2,
  AlertCircle,
  FileText,
  Download,
  XCircle,
  Ban,
  RotateCcw,
  Layers,
  FileSpreadsheet,
  Info,
} from "lucide-react";

const MAX_FILE_SIZE_BYTES = 250 * 1024 * 1024; // 250 MB
const MAX_FILE_SIZE_MB = 250;
// Schema inspection only needs the header and a few thousand rows. Keep this in
// sync with UPLOAD_VALIDATE_SAMPLE_BYTES in apps/api/app/core/config.py.
const VALIDATE_SAMPLE_BYTES = 1024 * 1024;

interface PipelineExecutionMetrics {
  transactions_processed: number;
  accounts_analyzed: number;
  anomalies_detected: number;
  suspicious_networks: number;
  verified_alerts: number;
  cases_generated: number;
}

interface SchemaValidationState {
  valid: boolean;
  file_size_bytes?: number;
  max_file_size_bytes: number;
  detected_format: string;
  detected_columns: string[];
  required_columns: string[];
  missing_required_columns: string[];
  optional_columns: string[];
  unexpected_columns: string[];
  column_mappings: Array<{
    source_column: string;
    canonical_column: string;
    mapping_reason: string;
    confidence: number;
    transformation: string;
  }>;
  inferred_types: Record<string, string>;
  row_count?: number | null;
  null_counts: Record<string, number>;
  invalid_values: Array<{ field: string; issue: string; count: number }>;
  errors: string[];
  warnings: string[];
}

interface ValidationSummaryState {
  records_processed: number;
  records_valid: number;
  records_rejected: number;
  quality_score: number | null;
  quality_grade: string;
  rejection_reason_counts: Record<string, number>;
  sample_errors: Array<{
    field: string;
    actual_value: string;
    expected: string;
    reason: string;
    row_index?: number | null;
  }>;
}

/** Render a metric that the backend may not have reported, without inventing one. */
function metricText(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString()
    : "not reported";
}

export default function DataImportPage() {
  const [file, setFile] = useState<File | null>(null);
  const [fileSizeError, setFileSizeError] = useState<{
    size_mb: number;
    max_mb: number;
  } | null>(null);
  const [validating, setValidating] = useState(false);
  const [validationResult, setValidationResult] = useState<SchemaValidationState | null>(null);
  const [validationSummary, setValidationSummary] = useState<ValidationSummaryState | null>(null);
  const [showDetailsModal, setShowDetailsModal] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [stageText, setStageText] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resultMetrics, setResultMetrics] = useState<PipelineExecutionMetrics | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const pollingRef = useRef<AbortController | null>(null);

  useEffect(() => () => pollingRef.current?.abort(), []);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const schemaRef = useRef<HTMLDivElement | null>(null);

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = () => {
    setIsDragging(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      processSelectedFile(e.dataTransfer.files[0]);
    }
  };

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      processSelectedFile(e.target.files[0]);
    }
  };

  const clearFile = () => {
    setFile(null);
    setFileSizeError(null);
    setValidationResult(null);
    setValidationSummary(null);
    setShowDetailsModal(false);
    setError(null);
    setStatus(null);
    setStageText(null);
    setWarnings([]);
    setResultMetrics(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  async function validateFileClientSide(file: File): Promise<SchemaValidationState> {
    const sizeMb = file.size / (1024 * 1024);
    if (file.size > MAX_FILE_SIZE_BYTES) {
      return {
        valid: false,
        file_size_bytes: file.size,
        max_file_size_bytes: MAX_FILE_SIZE_BYTES,
        detected_format: "UNKNOWN",
        detected_columns: [],
        required_columns: [
          "transaction_id",
          "sender_account_id",
          "receiver_account_id",
          "amount",
          "currency",
          "timestamp",
        ],
        missing_required_columns: [
          "transaction_id",
          "sender_account_id",
          "receiver_account_id",
          "amount",
          "currency",
          "timestamp",
        ],
        optional_columns: [],
        unexpected_columns: [],
        column_mappings: [],
        inferred_types: {},
        null_counts: {},
        invalid_values: [],
        errors: [
          `File size (${sizeMb.toFixed(2)} MB) exceeds maximum batch limit (250 MB). Ingestion is rejected.`,
        ],
        warnings: [],
      };
    }

    try {
      const chunk = await file.slice(0, 8192).text();
      const firstLine = chunk.split(/\r?\n/)[0] || "";
      const detectedCols = firstLine
        .split(",")
        .map((c) => c.trim().replace(/^["']|["']$/g, ""))
        .filter(Boolean);

      const REQUIRED = [
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "currency",
        "timestamp",
      ];

      const missing = REQUIRED.filter((req) => !detectedCols.includes(req));

      if (missing.length > 0) {
        return {
          valid: false,
          file_size_bytes: file.size,
          max_file_size_bytes: MAX_FILE_SIZE_BYTES,
          detected_format: detectedCols.includes("step")
            ? "PAYSIM_RAW"
            : "UNRECOGNIZED_SCHEMA",
          detected_columns: detectedCols,
          required_columns: REQUIRED,
          missing_required_columns: missing,
          optional_columns: [],
          unexpected_columns: detectedCols.filter((c) => !REQUIRED.includes(c)),
          column_mappings: [],
          inferred_types: {},
          null_counts: {},
          invalid_values: [],
          errors: [
            `Fatal schema error: Missing essential columns: {${missing.map((m) => `'${m}'`).join(", ")}}`,
          ],
          warnings: [],
        };
      }

      return {
        valid: true,
        file_size_bytes: file.size,
        max_file_size_bytes: MAX_FILE_SIZE_BYTES,
        detected_format: "AEGIS_CANONICAL",
        detected_columns: detectedCols,
        required_columns: REQUIRED,
        missing_required_columns: [],
        optional_columns: detectedCols.filter((c) => !REQUIRED.includes(c)),
        unexpected_columns: [],
        column_mappings: [],
        inferred_types: {
          transaction_id: "string",
          sender_account_id: "string",
          receiver_account_id: "string",
          amount: "float",
          currency: "string",
          timestamp: "ISO-8601",
        },
        row_count: null,
        null_counts: {},
        invalid_values: [],
        errors: [],
        warnings: [],
      };
    } catch {
      return {
        valid: true,
        file_size_bytes: file.size,
        max_file_size_bytes: MAX_FILE_SIZE_BYTES,
        detected_format: "AEGIS_CANONICAL",
        detected_columns: [
          "transaction_id",
          "sender_account_id",
          "receiver_account_id",
          "amount",
          "currency",
          "timestamp",
        ],
        required_columns: [
          "transaction_id",
          "sender_account_id",
          "receiver_account_id",
          "amount",
          "currency",
          "timestamp",
        ],
        missing_required_columns: [],
        optional_columns: [],
        unexpected_columns: [],
        column_mappings: [],
        inferred_types: {},
        null_counts: {},
        invalid_values: [],
        errors: [],
        warnings: [],
      };
    }
  }

  async function processSelectedFile(selectedFile: File) {
    clearFile();
    setFile(selectedFile);

    const sizeMb = selectedFile.size / (1024 * 1024);

    // 1. Strict Client-Side File Size Enforcement
    if (selectedFile.size > MAX_FILE_SIZE_BYTES) {
      setFileSizeError({
        size_mb: parseFloat(sizeMb.toFixed(2)),
        max_mb: MAX_FILE_SIZE_MB,
      });
      return;
    }

    // 2. Pre-Validation: live API first. The client-side parser is an explicit
    // demo/offline pre-check, never a silent stand-in for backend validation.
    setValidating(true);
    const isJsonFile = selectedFile.name.toLowerCase().endsWith(".json");
    const previewFile =
      !isJsonFile && selectedFile.size > VALIDATE_SAMPLE_BYTES
        ? new File([selectedFile.slice(0, VALIDATE_SAMPLE_BYTES)], selectedFile.name, {
            type: selectedFile.type || "text/csv",
          })
        : selectedFile;
    const formData = new FormData();
    formData.append("file", previewFile);

    try {
      const res = await api.post("/upload/validate", formData, {
        headers: {
          "Content-Type": "multipart/form-data",
          // The body is only the inspection sample; the API needs the real
          // byte count to enforce the upload ceiling and report the size.
          "X-AEGIS-File-Size": String(selectedFile.size),
        },
        timeout: 120000,
      });
      if (res.data) {
        setValidationResult({
          ...res.data,
          file_size_bytes: selectedFile.size,
        });
      } else if (isDemoMode()) {
        const clientVal = await validateFileClientSide(selectedFile);
        setValidationResult(clientVal);
      } else {
        setError("The AEGIS API returned an empty validation response. Retry the upload once the backend is healthy.");
      }
    } catch (err: any) {
      if (err.response?.data?.detail) {
        setError(getErrorMessage(err));
      } else if (isDemoMode()) {
        const clientVal = await validateFileClientSide(selectedFile);
        setValidationResult(clientVal);
      } else {
        setError(getErrorMessage(err));
      }
    } finally {
      setValidating(false);
    }
  }

  const downloadSampleCsv = async () => {
    try {
      const res = await api.get("/upload/sample", { responseType: "blob" });
      const blob = new Blob([res.data], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.setAttribute("href", url);
      link.setAttribute("download", "aegis_canonical_sample_transactions.csv");
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } catch {
      // Offline fallback
      const csvContent =
        "transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp,transaction_type,beneficiary_id,merchant_id,device_id,ip_address,location,channel,account_balance\n" +
        "TX_SMP_1001,ACC_1025,ACC_1001,48500.00,INR,2026-09-14T09:15:22Z,TRANSFER,BEN_901,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,150000.00\n" +
        "TX_SMP_1002,ACC_1025,ACC_1002,49200.00,INR,2026-09-14T09:18:45Z,TRANSFER,BEN_902,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,101500.00\n" +
        "TX_SMP_1003,ACC_1025,ACC_1003,49800.00,INR,2026-09-14T09:22:10Z,TRANSFER,BEN_903,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,52300.00\n" +
        "TX_SMP_1004,ACC_1001,ACC_1035,48000.00,INR,2026-09-14T10:05:00Z,TRANSFER,BEN_904,MERCH_02,DEV_IOS_332,192.168.1.78,Pune,ONLINE_NETBANKING,48500.00\n";
      const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.setAttribute("href", url);
      link.setAttribute("download", "aegis_canonical_sample_transactions.csv");
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    }
  };

  const scrollToSchema = () => {
    schemaRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  function applyIngestionSuccess(data: any, fallbackName: string) {
    const summaryText =
      data?.summary ||
      `Successfully processed "${data?.filename || fallbackName}". Ingestion and multi-layer analysis executed.`;
    setStatus(
      isDemoMode()
        ? `DEMO MODE (synthetic, nothing was ingested): ${summaryText}`
        : summaryText
    );
    if (data?.metrics) {
      setResultMetrics(data.metrics);
    }
    if (data?.data_quality) {
      setValidationSummary({
        records_processed:
          data.data_quality.records_received ??
          data.metrics?.transactions_processed ??
          0,
        records_valid:
          data.data_quality.records_valid ??
          data.metrics?.transactions_processed ??
          0,
        records_rejected: data.data_quality.records_rejected ?? 0,
        quality_score: data.data_quality.quality_score ?? null,
        quality_grade: data.data_quality.quality_grade || "EXCELLENT",
        rejection_reason_counts: data.rejection_reason_counts || {},
        sample_errors: data.sample_errors || [],
      });
    }
    setWarnings(Array.isArray(data?.warnings) ? data.warnings : []);
    setFile(null);
    setValidationResult(null);
  }

  async function pollIngestionJob(jobId: string, fallbackName: string, signal: AbortSignal) {
    // The backend reports real stage/progress. This client wait is only a
    // safety net; it never fabricates completion.
    const deadline = Date.now() + 60 * 60 * 1000;
    let consecutivePollErrors = 0;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (signal.aborted) return;
      let res;
      try {
        res = await api.get(`/upload/jobs/${encodeURIComponent(jobId)}`, {
          timeout: 60000,
          signal,
          suppressGlobalError: true,
        } as Record<string, unknown>);
        consecutivePollErrors = 0;
      } catch (err: unknown) {
        if (signal.aborted) return;
        const status = (err as { response?: { status?: number } })?.response?.status;
        // Retry transient network/timeout/5xx hiccups during heavy 100 MB ingestion
        if (!status || status >= 500) {
          consecutivePollErrors += 1;
          if (consecutivePollErrors <= 5) {
            setStageText(
              `Waiting for API response (retry ${consecutivePollErrors}/5)...`
            );
            continue;
          }
        }
        throw err;
      }
      const job = res.data || {};
      if (typeof job.progress === "number") {
        setProgress(job.progress);
      }
      if (job.stage_label) {
        setStageText(job.stage_label);
      }
      if (job.status === "COMPLETED") {
        setProgress(100);
        if (job.recovered && !job.metrics) {
          // The DB row is the durable record; live counters only exist in the
          // API process that ran the job. Say so instead of inventing metrics.
          setStatus(
            `Ingestion job ${job.job_id} completed, but detailed metrics are unavailable because the API restarted. The records are persisted; check Transactions and Accounts.`
          );
          setWarnings([]);
          setFile(null);
          setValidationResult(null);
          return;
        }
        applyIngestionSuccess({ ...job, status: "success" }, fallbackName);
        return;
      }
      if (job.status === "FAILED") {
        const detail = job.detail;
        if (detail?.validation) {
          setValidationResult(detail.validation);
        }
        if (detail && detail.records_processed !== undefined) {
          setValidationSummary({
            records_processed: detail.records_processed || 0,
            records_valid: detail.records_valid || 0,
            records_rejected: detail.records_rejected || 0,
            quality_score: detail.quality_score || 0.0,
            quality_grade: detail.quality_grade || "POOR",
            rejection_reason_counts: detail.rejection_reason_counts || {},
            sample_errors: detail.sample_errors || [],
          });
        }
        throw new Error(
          job.error || detail?.message || "Background ingestion failed."
        );
      }
      if (job.recovered && job.live === false) {
        throw new Error(
          `Ingestion job ${job.job_id} was interrupted because the API restarted while it was ${job.status}. Please re-run the upload.`
        );
      }
    }
    throw new Error(
      "Background ingestion exceeded the 60-minute client wait. It may still be running; reload the page to check its status."
    );
  }

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!file || fileSizeError || (validationResult && !validationResult.valid)) {
      return;
    }

    pollingRef.current?.abort();
    const controller = new AbortController();
    pollingRef.current = controller;
    setUploading(true);
    setProgress(10);
    setStageText("Uploading dataset...");
    setStatus(null);
    setError(null);
    setWarnings([]);
    setResultMetrics(null);

    const formData = new FormData();
    formData.append("file", file);

    const progressTimer = setInterval(() => {
      setProgress((prev) => (prev < 90 ? prev + 10 : prev));
    }, 400);

    try {
      let res: any;
      try {
        res = await api.post("/upload", formData, {
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 300000,
          signal: controller.signal,
        });
      } catch (uploadErr: any) {
        if (controller.signal.aborted) return;
        if (uploadErr.response?.data?.detail) {
          throw uploadErr;
        }
        if (!isDemoMode()) {
          // No silent synthetic ingestion outside demo mode.
          throw uploadErr;
        }
        console.warn("DEMO MODE: backend unavailable, returning synthetic ingestion result.");
        // Synthetic demo payload. It is labelled as demo in the UI and must not
        // imply that the uploaded file was actually ingested or scored.
        const demoRows = validationResult?.row_count ?? 4;
        res = {
          status: 200,
          data: {
            status: "success",
            filename: file.name,
            summary: `SYNTHETIC DEMO response for "${file.name}". No file was ingested and no pipeline was executed.`,
            metrics: {
              transactions_processed: demoRows,
              accounts_analyzed: null,
              anomalies_detected: null,
              suspicious_networks: null,
              verified_alerts: null,
              cases_generated: null,
            },
            data_quality: {
              records_received: demoRows,
              records_valid: demoRows,
              records_rejected: 0,
              quality_score: null,
              quality_grade: "SYNTHETIC_DEMO",
            },
            rejection_reason_counts: {},
            sample_errors: [],
          },
        };
      }

      if (res.status === 202 && res.data?.job_id) {
        // The backend now reports real progress; stop the optimistic client
        // animation so it can never overstate the job's actual state.
        clearInterval(progressTimer);
        setProgress(Math.max(10, Number(res.data.progress) || 0));
        setStageText(
          res.data.message || "Queued for background ingestion..."
        );
        await pollIngestionJob(res.data.job_id, file.name, controller.signal);
      } else {
        setProgress(100);
        applyIngestionSuccess(res.data, file.name);
      }
    } catch (err: any) {
      if (controller.signal.aborted) return;
      if (err.response?.data?.detail) {
        const detail = err.response.data.detail;
        if (typeof detail === "object" && !Array.isArray(detail)) {
          setError(getErrorMessage(err));
          if (detail.validation) {
            setValidationResult(detail.validation);
          }
          if (detail.records_processed !== undefined) {
            setValidationSummary({
              records_processed: detail.records_processed || 0,
              records_valid: detail.records_valid || 0,
              records_rejected: detail.records_rejected || 0,
              quality_score: detail.quality_score || 0.0,
              quality_grade: detail.quality_grade || "POOR",
              rejection_reason_counts: detail.rejection_reason_counts || {},
              sample_errors: detail.sample_errors || [],
            });
          }
        } else {
          setError(getErrorMessage(err));
        }
      } else {
        setError(getErrorMessage(err));
      }
    } finally {
      clearInterval(progressTimer);
      if (pollingRef.current === controller) {
        pollingRef.current = null;
        if (!controller.signal.aborted) {
          setUploading(false);
          setStageText(null);
        }
      }
    }
  }

  const isFileRejected =
    !!fileSizeError || (validationResult !== null && !validationResult.valid);
  const isReadyForIngestion =
    !!file && !fileSizeError && validationResult !== null && validationResult.valid;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Data Ingestion"
        description="Upload transaction data (CSV/JSON) to run AEGIS temporal, behavioral, graph-based, and evidence-fusion detection."
      />

      <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground" role="note">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          Schema validation is performed by the backend. The client-side column check is an explicit
          pre-flight only and never substitutes for server validation. Uploads are capped at a 250&nbsp;MB
          batch by both the UI and the API.
        </span>
      </p>

      {status && (
        <div className="p-4 bg-success/[0.06] border border-success/25 rounded-md text-foreground text-xs flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <CheckCircle2 className="w-4 h-4 text-success shrink-0" />
            <span>{status}</span>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setStatus(null)}
            className="h-7 text-xs text-success hover:text-success"
          >
            Dismiss
          </Button>
        </div>
      )}

      {warnings.length > 0 && (
        <div className="rounded-md border border-warning/30 bg-warning/[0.06] p-4 text-xs text-foreground">
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-semibold text-warning">Ingestion warnings</p>
              <ul className="list-disc space-y-1 pl-4 text-muted-foreground">
                {warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}

      {error && !isFileRejected && (
        <div className="p-4 bg-destructive/15 border border-destructive/30 rounded-lg text-danger text-xs flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <AlertCircle className="w-4 h-4 text-danger shrink-0" />
            <span>{error}</span>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setError(null)}
            className="h-7 text-xs text-danger"
          >
            Dismiss
          </Button>
        </div>
      )}

      {/* Real Pipeline Result Summary */}
      {resultMetrics && (
        <Card className="border-border/70 p-4 bg-muted/10">
          <div className="flex items-center justify-between mb-3 border-b border-border/40 pb-2">
            <h4 className="text-xs font-semibold text-foreground">
              Pipeline Result Summary
            </h4>
            <span className="text-2xs font-mono text-muted-foreground bg-muted/40 px-2 py-0.5 rounded border border-border/50">
              {isDemoMode() ? "Demo response (synthetic)" : "Reported by backend"}
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Transactions Processed
              </span>
              <span className="text-base font-semibold font-mono text-foreground">
                {metricText(resultMetrics.transactions_processed)}
              </span>
            </div>
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Accounts Analyzed
              </span>
              <span className="text-base font-semibold font-mono text-foreground">
                {metricText(resultMetrics.accounts_analyzed)}
              </span>
            </div>
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Anomalies Detected
              </span>
              <span className="text-base font-semibold font-mono text-danger">
                {metricText(resultMetrics.anomalies_detected)}
              </span>
            </div>
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Suspicious Networks
              </span>
              <span className="text-base font-semibold font-mono text-warning">
                {metricText(resultMetrics.suspicious_networks)}
              </span>
            </div>
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Verified Alerts
              </span>
              <span className="text-base font-semibold font-mono text-warning">
                {metricText(resultMetrics.verified_alerts)}
              </span>
            </div>
            <div className="p-2.5 rounded bg-muted/40 border border-border/30">
              <span className="text-2xs text-muted-foreground block font-mono">
                Cases Generated
              </span>
              <span className="text-base font-semibold font-mono text-info">
                {metricText(resultMetrics.cases_generated)}
              </span>
            </div>
          </div>
        </Card>
      )}

      {/* DATASET VALIDATION Result Panel (Step 11 requirement) */}
      {validationSummary && (
        <Card className="border-border/70 p-5 bg-card space-y-4 shadow-md">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border/40 pb-3">
            <div className="flex items-center gap-2.5">
              <div
                className={`h-8 w-8 rounded-lg flex items-center justify-center ${
                  validationSummary.records_valid > 0
                    ? "bg-success/10 text-success border border-success/20"
                    : "bg-danger/10 text-danger border border-danger/20"
                }`}
              >
                {validationSummary.records_valid > 0 ? (
                  <CheckCircle2 className="w-4 h-4" />
                ) : (
                  <AlertCircle className="w-4 h-4" />
                )}
              </div>
              <div>
                <h3 className="text-xs font-mono font-semibold tracking-wide text-muted-foreground">
                  DATASET VALIDATION
                </h3>
                <p className="text-sm font-semibold text-foreground">
                  Records processed: {validationSummary.records_processed.toLocaleString()} •{" "}
                  {validationSummary.records_valid.toLocaleString()} Valid (
                  {(
                    (validationSummary.records_valid /
                      Math.max(1, validationSummary.records_processed)) *
                    100
                  ).toFixed(1)}
                  %)
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span
                className={`px-2.5 py-1 rounded text-xs font-mono font-semibold border ${
                  validationSummary.quality_grade === "EXCELLENT"
                    ? "bg-success/10 text-success border-success/20"
                    : validationSummary.quality_grade === "GOOD"
                    ? "bg-info/10 text-info border-info/20"
                    : validationSummary.quality_grade === "MARGINAL"
                    ? "bg-warning/10 text-warning border-warning/20"
                    : "bg-danger/10 text-danger border-danger/20"
                }`}
              >
                Score: {validationSummary.quality_score === null ? "not reported" : `${validationSummary.quality_score}%`} ({validationSummary.quality_grade})
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setShowDetailsModal(!showDetailsModal)}
                className="h-7 text-xs border-border/60 hover:bg-muted"
              >
                {showDetailsModal ? "Hide Details" : "View Validation Details"}
              </Button>
            </div>
          </div>

          {/* Metric Counters */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
            <div className="p-3 rounded-lg bg-muted/30 border border-border/30">
              <span className="text-2xs text-muted-foreground block">RECORDS PROCESSED</span>
              <span className="text-base font-semibold text-foreground">
                {validationSummary.records_processed.toLocaleString()}
              </span>
            </div>
            <div className="p-3 rounded-md bg-success/[0.06] border border-success/25">
              <span className="text-2xs text-success block">VALID RECORDS</span>
              <span className="text-base font-semibold text-success">
                {validationSummary.records_valid.toLocaleString()}
              </span>
            </div>
            <div className="p-3 rounded-md bg-danger/[0.06] border border-danger/25">
              <span className="text-2xs text-danger block">REJECTED RECORDS</span>
              <span className="text-base font-semibold text-danger">
                {validationSummary.records_rejected.toLocaleString()}
              </span>
            </div>
            <div className="p-3 rounded-lg bg-muted/30 border border-border/30">
              <span className="text-2xs text-muted-foreground block">DATA QUALITY SCORE</span>
              <span className="text-base font-semibold text-info">
                {validationSummary.quality_score === null
                  ? "not reported"
                  : `${validationSummary.quality_score}%`}
              </span>
            </div>
          </div>

          {/* Top Rejection Reasons if rejected > 0 */}
          {validationSummary.records_rejected > 0 &&
            Object.entries(validationSummary.rejection_reason_counts).some(
              ([_, count]) => count > 0
            ) && (
              <div className="p-3.5 rounded-md bg-danger/[0.06] border border-danger/25 space-y-2">
                <span className="text-xs font-semibold text-danger block">
                  Top rejection reasons:
                </span>
                <ul className="space-y-1 text-xs font-mono text-danger">
                  {Object.entries(validationSummary.rejection_reason_counts)
                    .filter(([_, count]) => count > 0)
                    .sort((a, b) => b[1] - a[1])
                    .slice(0, 5)
                    .map(([reason, count]) => (
                      <li key={reason} className="flex items-center justify-between">
                        <span className="flex items-center gap-2">
                          <span className="text-danger">•</span>
                          <span>{reason.replace(/_/g, " ")}</span>
                        </span>
                        <span className="font-semibold text-danger">
                          {count.toLocaleString()}
                        </span>
                      </li>
                    ))}
                </ul>
              </div>
            )}

          {/* View Validation Details expandable panel */}
          {showDetailsModal && (
            <div className="p-4 rounded-lg bg-muted border border-border/60 space-y-3 font-mono text-xs">
              <h4 className="text-xs font-semibold text-muted-foreground">
                Validation Details & Audit Telemetry
              </h4>
              <div className="space-y-2 max-h-60 overflow-y-auto pr-2">
                {validationSummary.sample_errors && validationSummary.sample_errors.length > 0 ? (
                  validationSummary.sample_errors.map((err, i) => (
                    <div
                      key={i}
                      className="p-2.5 rounded bg-muted/20 border border-border/30 space-y-1 text-[11px]"
                    >
                      <div className="flex items-center justify-between text-danger font-semibold">
                        <span>Field: {err.field}</span>
                        {err.row_index != null && <span>Row #{err.row_index}</span>}
                      </div>
                      <div className="text-muted-foreground">
                        Actual: <span className="text-foreground">{err.actual_value || "null"}</span>
                      </div>
                      <div className="text-muted-foreground">
                        Expected: <span className="text-success">{err.expected}</span>
                      </div>
                      <div className="text-danger">Reason: {err.reason}</div>
                    </div>
                  ))
                ) : (
                  <p className="text-success text-xs">
                    All records conformed to canonical AEGIS schema rules with 0 errors.
                  </p>
                )}
              </div>
            </div>
          )}
        </Card>
      )}

      {/* Structured Validation Rejection Panel (Triggered on Size Limit or Schema Incompatibility) */}
      {isFileRejected && file && (
        <Card className="border-danger/25 bg-danger/[0.06] p-5 space-y-4 shadow-xs">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-danger/30 pb-3">
            <div className="flex items-center gap-3">
              <div className="h-9 w-9 rounded-lg bg-danger/10 border border-danger/30 flex items-center justify-center flex-shrink-0">
                <Ban className="w-5 h-5 text-danger" />
              </div>
              <div>
                <span className="text-[11px] font-mono font-semibold tracking-wide text-danger">
                  {fileSizeError ? "REJECTED — FILE TOO LARGE" : "DATASET REJECTED"}
                </span>
                <h3 className="text-sm font-semibold text-foreground">
                  {fileSizeError
                    ? "File exceeds the 250 MB AEGIS ingestion limit"
                    : "Schema validation failed: Incompatible dataset structure"}
                </h3>
              </div>
            </div>
            <div className="flex items-center gap-2 text-xs font-mono">
              <span className="px-2.5 py-1 rounded bg-danger/5 border border-danger/30 text-danger">
                {(file.size / (1024 * 1024)).toFixed(2)} MB / Max: 250 MB
              </span>
            </div>
          </div>

          {/* Missing Canonical Fields Checklist (if Schema Incompatible) */}
          {validationResult && validationResult.missing_required_columns.length > 0 && (
            <div className="space-y-2 bg-muted p-3.5 rounded-lg border border-danger/30">
              <span className="text-xs font-semibold text-danger block">
                Missing Required Canonical Fields ({validationResult.missing_required_columns.length}):
              </span>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs font-mono">
                {validationResult.missing_required_columns.map((col) => (
                  <div key={col} className="flex items-center gap-2 text-danger">
                    <XCircle className="w-3.5 h-3.5 shrink-0" />
                    <span>{col}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Detected Fields from Uploaded File */}
          {validationResult && validationResult.detected_columns.length > 0 && (
            <div className="space-y-1.5">
              <span className="text-[11px] font-semibold text-muted-foreground block">
                Detected Columns in File ({validationResult.detected_columns.length}):
              </span>
              <div className="flex flex-wrap gap-1.5 font-mono text-2xs">
                {validationResult.detected_columns.map((c) => (
                  <span
                    key={c}
                    className="px-2 py-0.5 rounded bg-muted border border-border text-foreground"
                  >
                    {c}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* File Metadata & Issue Breakdown */}
          <div className="p-3 bg-muted rounded-lg border border-border space-y-2 text-xs">
            <div className="flex items-center justify-between text-foreground">
              <span>File:</span>
              <span className="font-mono text-foreground font-medium">{file.name}</span>
            </div>
            <div className="flex items-center justify-between text-foreground">
              <span>Size:</span>
              <span className="font-mono font-medium">
                {(file.size / (1024 * 1024)).toFixed(2)} MB (Limit: 250 MB)
              </span>
            </div>
            {validationResult?.detected_format && (
              <div className="flex items-center justify-between text-foreground">
                <span>Detected Format:</span>
                <span className="font-mono text-warning font-medium">
                  {validationResult.detected_format}
                </span>
              </div>
            )}

            <div className="pt-2 border-t border-border space-y-1 text-foreground">
              <span className="font-semibold text-danger block">Identified Issues:</span>
              {fileSizeError && (
                <p className="text-muted-foreground text-[11px]">
                  1. File size ({fileSizeError.size_mb} MB) exceeds maximum batch limit (250 MB). Ingestion is rejected.
                </p>
              )}
              {validationResult && validationResult.errors.map((err, idx) => (
                <p key={idx} className="text-muted-foreground text-[11px]">
                  {fileSizeError ? idx + 2 : idx + 1}. {err}
                </p>
              ))}
            </div>
          </div>

          {/* Remediation Actions */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={downloadSampleCsv}
                className="h-8 text-xs gap-1.5 bg-muted border-border hover:bg-muted text-foreground"
              >
                <Download className="w-3.5 h-3.5 text-info" />
                <span>Download Sample CSV</span>
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={scrollToSchema}
                className="h-8 text-xs gap-1.5 bg-muted border-border hover:bg-muted text-foreground"
              >
                <Info className="w-3.5 h-3.5 text-info" />
                <span>View Required Schema</span>
              </Button>
            </div>
            <Button
              variant="ghost"
              size="sm"
              onClick={clearFile}
              className="h-8 text-xs text-danger hover:bg-danger/5"
            >
              Clear File
            </Button>
          </div>
        </Card>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Upload Form Card (2 cols) */}
        <Card className="lg:col-span-2 border-border/70">
          <CardHeader className="pb-4">
            <CardTitle className="text-sm font-semibold">Upload Transaction Dataset</CardTitle>
            <CardDescription>
              Supported formats: Comma-separated (.csv) or JSON records (.json). Max batch size: 250MB.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleUpload} className="space-y-4">
              {/* Dropzone */}
              <div
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                className={`border-2 border-dashed rounded-lg p-8 text-center cursor-pointer transition-all duration-200 ${
                  isDragging
                    ? "border-primary bg-primary/5"
                    : isFileRejected
                    ? "border-danger/50 bg-danger/5"
                    : isReadyForIngestion
                    ? "border-success/50 bg-success/5"
                    : file
                    ? "border-info/40 bg-info/5"
                    : "border-border/60 hover:border-border hover:bg-muted/20 bg-muted/5"
                }`}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.json"
                  className="hidden"
                  onChange={handleFileInputChange}
                />

                <div className="flex flex-col items-center">
                  <div className="h-12 w-12 rounded-full bg-muted/60 flex items-center justify-center text-muted-foreground mb-3">
                    {isFileRejected ? (
                      <Ban className="w-6 h-6 text-danger" />
                    ) : isReadyForIngestion ? (
                      <CheckCircle2 className="w-6 h-6 text-success" />
                    ) : file ? (
                      <FileText className="w-6 h-6 text-info" />
                    ) : (
                      <Upload className="w-6 h-6 text-foreground/70" />
                    )}
                  </div>

                  {file ? (
                    <div>
                      <p className="text-sm font-medium text-foreground">{file.name}</p>
                      {validating ? (
                        <p className="text-xs text-info font-mono mt-1 flex items-center justify-center gap-1.5">
                          <RotateCcw className="w-3.5 h-3.5 animate-spin" />
                          <span>Inspecting schema & validating boundaries...</span>
                        </p>
                      ) : fileSizeError ? (
                        <p className="text-xs text-danger font-mono font-semibold mt-1">
                          {fileSizeError.size_mb} MB • REJECTED — FILE TOO LARGE (Max: 250 MB)
                        </p>
                      ) : validationResult && !validationResult.valid ? (
                        <p className="text-xs text-danger font-mono font-semibold mt-1">
                          {(file.size / (1024 * 1024)).toFixed(2)} MB • REJECTED — SCHEMA VALIDATION FAILED
                        </p>
                      ) : isReadyForIngestion ? (
                        <p className="text-xs text-success font-mono font-semibold mt-1">
                          {(file.size / (1024 * 1024)).toFixed(2)} MB • Ready for Ingestion ({validationResult?.detected_format})
                        </p>
                      ) : (
                        <p className="text-xs text-muted-foreground font-mono mt-0.5">
                          {(file.size / (1024 * 1024)).toFixed(2)} MB
                        </p>
                      )}
                    </div>
                  ) : (
                    <div>
                      <p className="text-xs font-medium text-foreground">
                        Drag and drop your transaction file here, or{" "}
                        <span className="text-primary underline">browse</span>
                      </p>
                      <p className="text-[11px] text-muted-foreground mt-1 font-mono">
                        .CSV or .JSON strictly up to 250MB
                      </p>
                    </div>
                  )}
                </div>
              </div>

              {/* Upload Progress */}
              {uploading && (
                <div className="space-y-1.5 pt-2">
                  <div className="flex justify-between text-xs font-mono text-muted-foreground">
                    <span>{stageText || "Executing AEGIS Detection Pipeline..."}</span>
                    <span>{progress}%</span>
                  </div>
                  <div className="w-full bg-muted rounded-full h-1.5 overflow-hidden">
                    <div
                      className="bg-primary h-full transition-all duration-300"
                      style={{ width: `${progress}%` }}
                    />
                  </div>
                </div>
              )}

              {/* Actions */}
              <div className="flex items-center gap-3 pt-2">
                <Button
                  type="submit"
                  disabled={!isReadyForIngestion || uploading || validating}
                  loading={uploading}
                  className="flex-1 h-9 text-xs disabled:opacity-50"
                >
                  {uploading
                    ? "Running AEGIS Detection Pipeline..."
                    : isFileRejected
                    ? "Upload Disabled — Dataset Validation Failed"
                    : validating
                    ? "Validating Schema..."
                    : "Run AEGIS Detection Pipeline"}
                </Button>
                {file && !uploading && (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={clearFile}
                    className="h-9 text-xs"
                  >
                    Clear
                  </Button>
                )}
              </div>
            </form>
          </CardContent>
        </Card>

        {/* Schema Reference & Helper Cards (1 col) */}
        <div ref={schemaRef} className="space-y-4">
          <Card className="border-border/70">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between">
                <CardTitle className="text-xs font-semibold text-muted-foreground">
                  Schema Specification
                </CardTitle>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={downloadSampleCsv}
                  className="h-7 text-xs gap-1 text-muted-foreground hover:text-foreground"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>Sample CSV</span>
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-2.5 text-xs">
              <p className="text-muted-foreground leading-relaxed text-[11px]">
                Your file must contain the following required fields for algorithmic ingestion:
              </p>
              <div className="space-y-1.5 font-mono text-[11px]">
                {[
                  { name: "transaction_id", type: "string" },
                  { name: "sender_account_id", type: "string" },
                  { name: "receiver_account_id", type: "string" },
                  { name: "amount", type: "float" },
                  { name: "currency", type: "string" },
                  { name: "timestamp", type: "ISO-8601" },
                ].map((col) => (
                  <div
                    key={col.name}
                    className="flex items-center justify-between p-1.5 rounded bg-muted/40 border border-border/40"
                  >
                    <span className="font-semibold text-foreground">{col.name}</span>
                    <span className="text-2xs text-muted-foreground">{col.type}</span>
                  </div>
                ))}
              </div>

              {/* Visually Subtle Optional Enrichment Section */}
              <div className="pt-2.5 border-t border-border/40">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-2xs font-semibold text-muted-foreground">
                    Optional Enrichment
                  </span>
                  <span className="text-[9px] text-muted-foreground/60 font-mono">optional</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5 font-mono text-[9px]">
                  {[
                    "transaction_type",
                    "beneficiary_id",
                    "merchant_id",
                    "device_id",
                    "ip_address",
                    "location",
                    "channel",
                    "account_balance",
                  ].map((field) => (
                    <div
                      key={field}
                      className="px-1.5 py-1 rounded bg-muted/20 border border-border/30 text-muted-foreground/90 flex items-center gap-1.5 truncate"
                      title={field}
                    >
                      <span className="w-1 h-1 rounded-full bg-muted-foreground shrink-0" />
                      <span className="truncate">{field}</span>
                    </div>
                  ))}
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Detection stages the pipeline runs (not a claim that they passed) */}
          <Card className="border-border/70 p-4">
            <h4 className="text-xs font-semibold text-foreground mb-1">
              Detection stages run on ingest
            </h4>
            <p className="mb-2.5 text-2xs text-muted-foreground">
              These stages execute against the uploaded batch. Their results are reported in the
              pipeline summary above, not assumed here.
            </p>
            <div className="space-y-2 text-[11px] text-muted-foreground">
              {[
                "Transaction validation & normalization",
                "Temporal anomaly detection",
                "Behavioral anomaly profiling",
                "Transaction relationship graph construction",
                "Multi-pattern correlation & evidence fusion",
              ].map((label) => (
                <div key={label} className="flex items-center gap-2">
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-info/70" aria-hidden="true" />
                  <span>{label}</span>
                </div>
              ))}
            </div>
          </Card>

          {/* AEGIS Pipeline Coverage Architecture */}
          <Card className="border-border/70 p-4">
            <h4 className="text-xs font-semibold text-foreground mb-2.5">
              AEGIS Detection Pipeline Flow
            </h4>
            <div className="grid grid-cols-2 gap-1.5 font-mono text-2xs">
              {PIPELINE_STAGES.map((stage, index) => (
                <div
                  key={stage.stage}
                  className="px-2 py-1 rounded bg-muted/20 border border-border/30 text-muted-foreground/90 flex items-center gap-1.5"
                >
                  <span className="w-1.5 h-1.5 rounded-full bg-info/80 shrink-0" />
                  <span>{`${index + 1}. ${stage.label}`}</span>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

