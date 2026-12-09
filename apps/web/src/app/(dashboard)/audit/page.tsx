"use client";

import React, { useState } from "react";
import { useAuditCheckpoints, useAuditEvents, useAuditVerify } from "@/hooks/api";
import { usePermissions } from "@/components/ui/rbac";
import { PermissionButton } from "@/components/ui/rbac";
import { api, getErrorMessage } from "@/lib/api";
import { auditChainStatus } from "@/lib/status";
import { truncateMiddle } from "@/lib/utils";
import { AuditEventItem } from "@/types/api";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { DataTable, type Column } from "@/components/ui/data-table";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import {
  AlertTriangle,
  Download,
  Info,
  KeyRound,
  Link2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  ShieldX,
} from "lucide-react";

export default function AuditPage() {
  const perms = usePermissions();
  const allowed = perms.ready && perms.canReadAudit;

  const eventsQuery = useAuditEvents(allowed);
  const verifyQuery = useAuditVerify(allowed);
  const checkpointsQuery = useAuditCheckpoints(allowed);

  const [error, setError] = useState("");
  const [actionMsg, setActionMsg] = useState("");
  const [confirmSeal, setConfirmSeal] = useState(false);
  const [sealing, setSealing] = useState(false);
  const [exporting, setExporting] = useState(false);

  const verify = verifyQuery.data;
  const status = auditChainStatus(verify?.status);
  const loading = eventsQuery.isLoading || verifyQuery.isLoading || checkpointsQuery.isLoading;

  function refresh() {
    void eventsQuery.refetch();
    void verifyQuery.refetch();
    void checkpointsQuery.refetch();
  }

  async function sealCheckpoint() {
    setError("");
    setActionMsg("");
    setSealing(true);
    try {
      const res = await api.post("/audit/checkpoints");
      setActionMsg(`Sealed signed checkpoint through seq #${res.data.to_seq ?? "unknown"}.`);
      setConfirmSeal(false);
      refresh();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setSealing(false);
    }
  }

  async function exportManifest() {
    setError("");
    setExporting(true);
    try {
      const res = await api.get("/audit/export");
      const blob = new Blob([JSON.stringify(res.data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `aegis-audit-manifest-${res.data.chain_id || "tenant"}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setExporting(false);
    }
  }

  const columns: Column<AuditEventItem>[] = [
    {
      key: "seq",
      header: "Seq",
      className: "w-20",
      cell: (event) => <span className="font-mono text-xs">#{event.seq}</span>,
    },
    {
      key: "action",
      header: "Action",
      cell: (event) => <span className="font-mono text-xs font-medium">{event.action}</span>,
    },
    {
      key: "entity",
      header: "Entity",
      className: "w-44",
      cell: (event) => (
        <span className="font-mono text-[11px] text-muted-foreground">
          {event.entity_type}
          {event.entity_id ? ` · ${truncateMiddle(event.entity_id, 8, 6)}` : ""}
        </span>
      ),
    },
    {
      key: "actor",
      header: "Actor",
      className: "w-52",
      cell: (event) => (
        <span className="text-xs text-muted-foreground">{event.actor_email || "system"}</span>
      ),
    },
    {
      key: "outcome",
      header: "Outcome",
      className: "w-32",
      cell: (event) => (
        <span
          className={
            event.outcome === "SUCCESS"
              ? "rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400"
              : "rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 font-mono text-[10px] text-rose-400"
          }
        >
          {event.outcome || "not reported"}
        </span>
      ),
    },
    {
      key: "hash",
      header: "Entry hash / key",
      className: "w-56",
      cell: (event) => (
        <span className="font-mono text-[11px] text-muted-foreground" title={event.entry_hash}>
          {truncateMiddle(event.entry_hash, 12, 8)}
          {event.key_id ? ` (${event.key_id})` : " (unsigned)"}
        </span>
      ),
    },
    {
      key: "created",
      header: "Timestamp (local)",
      className: "w-44 text-right",
      headerClassName: "text-right",
      cell: (event) => (
        <span className="font-mono text-xs text-muted-foreground">
          {event.created_at ? new Date(event.created_at).toLocaleString() : "not reported"}
        </span>
      ),
    },
  ];

  if (perms.ready && !allowed) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Cryptographic Audit Trail"
          description="The audit chain is restricted to roles with dossier read permission."
        />
        <Card>
          <CardContent className="flex items-start gap-3 p-6 text-sm text-muted-foreground">
            <ShieldX className="mt-0.5 h-5 w-5 shrink-0 text-amber-400" aria-hidden="true" />
            <div>
              <p className="font-medium text-foreground">Audit access is not available for your role</p>
              <p className="mt-1 text-xs">
                The backend enforces dossier-level access on <code className="font-mono">/audit/*</code>.
                Viewers are intentionally excluded. Contact an administrator if you need audit access.
              </p>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cryptographic Audit Trail"
        description="Tenant-isolated SHA-256 hash chains with optional Ed25519 signatures and external checkpoint proofs. A verification result is shown exactly as reported."
        badge={
          <span
            className={
              status.tone === "ok"
                ? "rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-xs text-emerald-400"
                : status.tone === "bad"
                  ? "rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 font-mono text-xs text-rose-400"
                  : "rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-xs text-amber-400"
            }
          >
            {loading ? "CHECKING" : status.label}
          </span>
        }
      >
        <Button variant="outline" size="sm" onClick={refresh} disabled={loading} className="gap-1.5">
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          Re-verify chain
        </Button>
        <PermissionButton
          permission="admin"
          variant="outline"
          size="sm"
          onClick={() => setConfirmSeal(true)}
          className="gap-1.5"
          deniedReason="Only administrators can seal an audit checkpoint."
        >
          <Link2 className="h-4 w-4" aria-hidden="true" />
          Seal checkpoint
        </PermissionButton>
        <PermissionButton
          permission="admin"
          size="sm"
          onClick={() => void exportManifest()}
          loading={exporting}
          className="gap-1.5"
          deniedReason="Only administrators can export the verification manifest."
        >
          <Download className="h-4 w-4" aria-hidden="true" />
          Export manifest
        </PermissionButton>
      </PageHeader>

      {(error || eventsQuery.isError) && (
        <div className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3.5 text-sm text-destructive">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error || (eventsQuery.error instanceof Error ? eventsQuery.error.message : "Audit chain could not be loaded.")}</span>
        </div>
      )}
      {actionMsg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3.5 text-sm text-emerald-300">
          {actionMsg}
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">Verification</p>
            <div className="mt-1 flex items-center gap-2">
              {status.tone === "ok" ? (
                <ShieldCheck className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              ) : status.tone === "bad" ? (
                <ShieldAlert className="h-4 w-4 text-rose-400" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-amber-400" aria-hidden="true" />
              )}
              <span className="text-lg font-semibold">{loading ? "…" : status.label}</span>
            </div>
            {verify?.reason && <p className="mt-1 text-[11px] text-muted-foreground">{verify.reason}</p>}
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">Chained events</p>
            <p className="mt-1 font-mono text-lg font-semibold">
              {typeof verify?.events === "number" ? verify.events : "not reported"}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">Ed25519 signed</p>
            <p className="mt-1 flex items-center gap-1.5 font-mono text-lg font-semibold">
              <KeyRound className="h-4 w-4 text-cyan-400" aria-hidden="true" />
              {typeof verify?.signed_events === "number" ? verify.signed_events : "not reported"}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <p className="text-xs text-muted-foreground">Anchored checkpoints</p>
            <p className="mt-1 font-mono text-lg font-semibold">
              {typeof verify?.checkpoints_verified === "number"
                ? verify.checkpoints_verified
                : checkpointsQuery.data?.items?.length ?? "not reported"}
            </p>
          </CardContent>
        </Card>
      </div>

      {verify?.broken_at !== undefined && verify?.broken_at !== null && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3.5 text-sm text-rose-300">
          <strong>Chain broken at sequence #{String(verify.broken_at)}.</strong> Do not treat the
          audit trail as intact; escalate before exporting.
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Anchored external checkpoints</CardTitle>
          <CardDescription>Periodic chain seals recorded outside the primary mutable tables.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs">
          {checkpointsQuery.isLoading ? (
            <Skeleton className="h-16 w-full" />
          ) : (checkpointsQuery.data?.items?.length ?? 0) === 0 ? (
            <p className="text-muted-foreground">
              No checkpoints have been sealed. That is reported as zero, not as a verified state.
            </p>
          ) : (
            checkpointsQuery.data?.items?.map((checkpoint) => (
              <div
                key={checkpoint.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-border/50 p-2.5"
              >
                <div className="font-mono">
                  seq {checkpoint.from_seq}..{checkpoint.to_seq} · head{" "}
                  {truncateMiddle(checkpoint.head_hash, 14, 8)}
                </div>
                <div className="text-muted-foreground">
                  {checkpoint.anchor_backend || "anchor not reported"}{" "}
                  {checkpoint.key_id ? `· key ${checkpoint.key_id}` : "· unsigned"}
                </div>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <div className="overflow-hidden rounded-lg border border-border/70 bg-card/70">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="text-sm font-semibold">Recent tenant audit events</h2>
          <span className="font-mono text-[11px] text-muted-foreground">
            {eventsQuery.data?.total ?? 0} total
          </span>
        </div>
        <DataTable
          columns={columns}
          rows={eventsQuery.data?.items ?? []}
          rowKey={(event) => event.id}
          loading={eventsQuery.isLoading}
          empty={{
            icon: ShieldAlert,
            title: "No audit events",
            description: "The tenant chain is empty. Nothing has been recorded yet.",
          }}
        />
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-border/60 bg-muted/20 p-3.5 text-[11px] text-muted-foreground">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <p>
          <strong className="text-foreground">Offline verification.</strong> Export the manifest as an
          administrator and verify it with your independent verifier of record. This console does not
          re-verify signatures in the browser, and an export is not a filed regulatory submission.
        </p>
      </div>

      <Dialog
        open={confirmSeal}
        onClose={() => setConfirmSeal(false)}
        title="Seal a signed checkpoint?"
        description="This records a checkpoint over the current verified chain tail. It is an audited, admin-only action."
        side="center"
        widthClassName="max-w-lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={() => setConfirmSeal(false)}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void sealCheckpoint()} loading={sealing}>
              Seal checkpoint
            </Button>
          </div>
        }
      >
        <p className="text-xs text-muted-foreground">
          Only seal a checkpoint after the chain reports <code className="font-mono">VERIFIED</code>{" "}
          or <code className="font-mono">EMPTY</code>. A broken chain must be escalated, not sealed.
        </p>
      </Dialog>
    </div>
  );
}
