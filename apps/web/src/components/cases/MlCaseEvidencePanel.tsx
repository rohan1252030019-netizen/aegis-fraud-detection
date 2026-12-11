"use client";

import React, { useState } from "react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { useGenerateCaseBriefing, useUpdateCase } from "@/hooks/api";
import type { CaseItem } from "@/types/api";
import { AlertTriangle, CheckCircle2, FileText, ShieldCheck, Sparkles, XCircle } from "lucide-react";

interface MlCaseEvidencePanelProps {
  caseItem: CaseItem;
  onCaseUpdated: (updated: CaseItem) => void;
}

const STATUS_OPTIONS = ["OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED", "CLOSED"];

export function MlCaseEvidencePanel({ caseItem, onCaseUpdated }: MlCaseEvidencePanelProps) {
  const evidence = (caseItem.evidence_json ?? null) as Record<string, any> | null;
  const source = caseItem.source ?? "ingestion";
  const updateMutation = useUpdateCase();
  const briefingMutation = useGenerateCaseBriefing();

  const [statusVal, setStatusVal] = useState(caseItem.status || "OPEN");
  const [assigneeVal, setAssigneeVal] = useState(caseItem.assigned_to || "");
  const [noteText, setNoteText] = useState("");
  const [actionError, setActionError] = useState("");
  const [actionMsg, setActionMsg] = useState("");

  // Sync form fields when the selected case changes
  React.useEffect(() => {
    setStatusVal(caseItem.status || "OPEN");
    setAssigneeVal(caseItem.assigned_to || "");
  }, [caseItem.id, caseItem.status, caseItem.assigned_to]);

  React.useEffect(() => {
    setNoteText("");
    setActionError("");
    setActionMsg("");
  }, [caseItem.id]);

  async function handleSaveMeta(e: React.FormEvent) {
    e.preventDefault();
    setActionError("");
    setActionMsg("");
    try {
      const updated = await updateMutation.mutateAsync({
        caseId: caseItem.id,
        status: statusVal,
        assigned_to: assigneeVal,
      });
      onCaseUpdated(updated);
      setActionMsg("Case status and assignment saved.");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to update case.");
    }
  }

  async function handleAddNote(e: React.FormEvent) {
    e.preventDefault();
    if (!noteText.trim()) return;
    setActionError("");
    setActionMsg("");
    try {
      const updated = await updateMutation.mutateAsync({
        caseId: caseItem.id,
        note: noteText.trim(),
      });
      onCaseUpdated(updated);
      setNoteText("");
      setActionMsg("Investigation note added.");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to add note.");
    }
  }

  async function handleGenerateBriefing() {
    setActionError("");
    try {
      const result = await briefingMutation.mutateAsync(caseItem.id);
      onCaseUpdated({ ...caseItem, briefing_json: result });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to generate briefing.");
    }
  }

  const topReasons: Array<{ feature: string; value?: unknown; shap_impact: number }> =
    Array.isArray(evidence?.top_reasons) ? evidence.top_reasons : [];
  const absSum = topReasons.reduce((acc, r) => acc + Math.abs(Number(r.shap_impact || 0)), 0) || 1;
  const briefing = caseItem.briefing_json ?? null;
  const notes = caseItem.notes_json ?? [];

  return (
    <div className="space-y-4">
      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="font-mono">
              {source === "ml_score" ? "ML score" : source === "ml_cluster" ? "Mule cluster" : "Ingestion"}
            </Badge>
            {caseItem.severity && <RiskBadge level={caseItem.severity} />}
            {evidence?.is_replay !== undefined && (
              <Badge variant="outline" className="text-2xs">
                {evidence.is_replay ? "Replay / Demo Data" : "Realtime Payload"}
              </Badge>
            )}
          </div>
          <span className="font-mono text-xs text-muted-foreground">{caseItem.case_number}</span>
        </div>

        <div>
          <h3 className="text-base font-semibold text-foreground">{caseItem.title}</h3>
          {caseItem.description && (
            <p className="mt-1 text-xs text-muted-foreground">{caseItem.description}</p>
          )}
        </div>

        {evidence?.synthetic_notice && (
          <div
            role="note"
            className="flex items-start gap-2 rounded-md border border-warning/25 bg-warning/[0.06] p-3 text-xs text-foreground"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
            <span>{String(evidence.synthetic_notice)}</span>
          </div>
        )}

        {evidence?.kind === "ml_score" && (
          <div className="space-y-4 rounded-md border border-border/60 bg-muted/20 p-4">
            <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
              <div>
                <p className="text-muted-foreground">Score</p>
                <p className="font-mono text-sm font-semibold text-foreground">
                  {Number(evidence.score ?? 0).toFixed(4)}
                </p>
              </div>
              <div>
                <p className="text-muted-foreground">Threshold</p>
                <p className="font-mono text-sm font-semibold text-foreground">
                  {Number(evidence.threshold ?? 0).toFixed(4)}
                </p>
              </div>
              <div>
                <p className="text-muted-foreground">Dataset</p>
                <p className="font-mono text-sm font-semibold text-foreground">{String(evidence.dataset)}</p>
              </div>
              <div>
                <p className="text-muted-foreground">Model Version</p>
                <p className="truncate font-mono text-xs font-medium text-foreground" title={String(evidence.model_version)}>
                  {String(evidence.model_version)}
                </p>
              </div>
            </div>

            {topReasons.length > 0 && (
              <div className="space-y-2">
                <p className="text-xs font-medium text-muted-foreground">Top SHAP Drivers</p>
                {topReasons.map((r) => {
                  const pct = Math.round((Math.abs(Number(r.shap_impact || 0)) / absSum) * 100);
                  return (
                    <div key={r.feature} className="space-y-1 text-xs" title={`raw shap_impact: ${r.shap_impact}`}>
                      <div className="flex justify-between font-mono text-foreground">
                        <span>{r.feature}</span>
                        <span className="text-muted-foreground">{pct}%</span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                        <div className="h-full rounded-full bg-info/80" style={{ width: `${Math.max(4, pct)}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {evidence?.kind === "ml_cluster" && (
          <div className="space-y-2 rounded-md border border-border/60 bg-muted/20 p-4 text-xs">
            <div className="flex flex-wrap gap-4">
              <span>
                Cluster: <strong className="font-mono">{String(evidence.cluster_id)}</strong>
              </span>
              <span>
                Pattern: <strong>{String(evidence.pattern)}</strong>
              </span>
              <span>
                Laundering Tx: <strong className="font-mono">{String(evidence.total_laundering_tx)}</strong>
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {(Array.isArray(evidence.nodes) ? evidence.nodes : []).map((n: any) => (
                <Badge key={String(n.id)} variant="outline" className="font-mono text-[11px]">
                  {String(n.id)}
                </Badge>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* Case Workflow Controls: Status, Assignment, Notes */}
      <Card className="space-y-4 p-5">
        <h4 className="text-sm font-semibold text-foreground">Case Controls &amp; Notes</h4>

        {actionError && (
          <div className="rounded border border-danger/25 bg-danger/[0.06] p-2.5 text-xs text-foreground" role="alert">
            {actionError}
          </div>
        )}
        {actionMsg && (
          <div className="rounded border border-success/25 bg-success/[0.06] p-2.5 text-xs text-foreground" role="status">
            {actionMsg}
          </div>
        )}

        <form onSubmit={handleSaveMeta} className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="case-status-select" className="mb-1 block text-xs text-muted-foreground">
              Status
            </label>
            <select
              id="case-status-select"
              value={statusVal}
              onChange={(e) => setStatusVal(e.target.value)}
              className="h-9 w-full rounded-md border border-input bg-card px-2.5 text-xs text-foreground shadow-xs"
            >
              {STATUS_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="case-assignee-input" className="mb-1 block text-xs text-muted-foreground">
              Assigned Investigator
            </label>
            <Input
              id="case-assignee-input"
              value={assigneeVal}
              onChange={(e) => setAssigneeVal(e.target.value)}
              placeholder="analyst@aegis.local"
              className="h-9 text-xs"
            />
          </div>
          <div className="flex items-end">
            <Button type="submit" size="sm" disabled={updateMutation.isPending} className="h-9 w-full text-xs">
              {updateMutation.isPending ? "Saving..." : "Save Status / Assignee"}
            </Button>
          </div>
        </form>

        <form onSubmit={handleAddNote} className="flex gap-2">
          <Input
            value={noteText}
            onChange={(e) => setNoteText(e.target.value)}
            placeholder="Add investigator note..."
            aria-label="Investigation note"
            className="h-9 flex-1 text-xs"
          />
          <Button type="submit" variant="outline" size="sm" disabled={updateMutation.isPending || !noteText.trim()} className="h-9 text-xs">
            Add Note
          </Button>
        </form>

        {notes.length > 0 && (
          <ul className="space-y-2 border-t border-border/50 pt-3">
            {notes.map((n, idx) => (
              <li key={`${n.created_at}-${idx}`} className="rounded border border-border/50 bg-muted/20 p-2.5 text-xs">
                <p className="text-foreground">{n.text}</p>
                <p className="mt-1 font-mono text-2xs text-muted-foreground">
                  {n.author} · {new Date(n.created_at).toLocaleString()}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {/* Briefing & Claim Verification */}
      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-info" aria-hidden="true" />
            <h4 className="text-sm font-semibold text-foreground">Investigation Briefing &amp; Claim Verification</h4>
          </div>
          <Button
            type="button"
            size="sm"
            onClick={() => void handleGenerateBriefing()}
            disabled={briefingMutation.isPending}
            className="h-8 gap-1.5 text-xs"
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            {briefingMutation.isPending ? "Generating..." : briefing ? "Regenerate Briefing" : "Generate Briefing"}
          </Button>
        </div>

        {!briefing ? (
          <p className="text-xs text-muted-foreground">
            Click Generate Briefing to produce an evidence-grounded summary (Ollama when available, or deterministic fallback) and verify every claim against stored evidence.
          </p>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <Badge variant="outline" className="font-mono text-2xs">
                Provider: {briefing.provider}
              </Badge>
              <Badge
                variant={briefing.verification.is_grounded ? "success" : "destructive"}
                className="gap-1 text-2xs"
              >
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                {briefing.verification.overall_status} ({briefing.verification.verified_count} verified,{" "}
                {briefing.verification.rejected_count} rejected)
              </Badge>
            </div>

            <pre className="whitespace-pre-wrap rounded-md border border-border/60 bg-muted/20 p-3.5 font-sans text-xs leading-relaxed text-foreground">
              {briefing.briefing}
            </pre>

            {briefing.verification.claims.length > 0 && (
              <div className="space-y-1.5">
                <p className="text-xs font-medium text-muted-foreground">Claim Verification Checks</p>
                <ul className="space-y-1">
                  {briefing.verification.claims.map((c, idx) => (
                    <li
                      key={`${c.claim}-${idx}`}
                      className="flex items-start gap-2 rounded border border-border/40 bg-muted/10 px-2.5 py-1.5 text-xs"
                    >
                      {c.status === "VERIFIED" ? (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" aria-hidden="true" />
                      ) : (
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
                      )}
                      <div>
                        <span className="font-mono font-medium">{c.claim}</span>
                        <span className="ml-2 text-muted-foreground">— {c.reason}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
