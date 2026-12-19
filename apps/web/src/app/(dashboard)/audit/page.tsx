"use client";

import React, { useMemo, useState } from "react";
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
import { SearchBar } from "@/components/ui/search-bar";
import { Select } from "@/components/ui/select";
import { StatusBadge } from "@/components/ui/status-badge";
import { formatDateTime } from "@/lib/format";
import { TechnicalDetails } from "@/components/ui/technical-details";
import { StatCard, StatGrid } from "@/components/ui/stat-card";
import {
  AlertTriangle,
  Download,
  Info,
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
  const [search, setSearch] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("ALL");
  const [selectedEvent, setSelectedEvent] = useState<AuditEventItem | null>(null);

  const verify = verifyQuery.data;
  const status = auditChainStatus(verify?.status);
  const signingConfigured = verify?.signing?.signing_configured;
  const loading = eventsQuery.isLoading || verifyQuery.isLoading || checkpointsQuery.isLoading;

  const filteredEvents = useMemo(() => {
    const rows = eventsQuery.data?.items ?? [];
    const query = search.trim().toLowerCase();
    return rows.filter((event) => {
      const matchesOutcome = outcomeFilter === "ALL" || (event.outcome ?? "").toUpperCase() === outcomeFilter;
      const haystack = `${event.action} ${event.entity_type} ${event.entity_id ?? ""} ${event.actor_email ?? ""} ${event.entry_hash}`.toLowerCase();
      return matchesOutcome && (!query || haystack.includes(query));
    });
  }, [eventsQuery.data, search, outcomeFilter]);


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
      const kind = res.data?.signed === true ? "signed" : "unsigned";
      setActionMsg(`Sealed ${kind} checkpoint through seq #${res.data.to_seq ?? "unknown"}.`);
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
      className: "w-16 whitespace-nowrap",
      cell: (event) => <span className="font-mono text-xs">#{event.seq}</span>,
    },
    {
      key: "action",
      header: "Action",
      className: "whitespace-nowrap",
      cell: (event) => <span className="font-mono text-xs font-medium">{event.action}</span>,
    },
    {
      key: "entity",
      header: "Entity",
      className: "w-44",
      cell: (event) => {
        const entityText = `${event.entity_type}${event.entity_id ? ` · ${truncateMiddle(event.entity_id, 6, 4)}` : ""}`;
        return (
          <span className="block max-w-[160px] truncate font-mono text-2xs text-muted-foreground" title={entityText}>
            {entityText}
          </span>
        );
      },
    },
    {
      key: "actor",
      header: "Actor",
      className: "w-40",
      cell: (event) => (
        <span className="block max-w-[150px] truncate text-xs text-muted-foreground" title={event.actor_email || "system"}>
          {event.actor_email || "system"}
        </span>
      ),
    },
    {
      key: "outcome",
      header: "Outcome",
      className: "w-28 whitespace-nowrap",
      cell: (event) => (
        <span
          className={
            event.outcome === "SUCCESS"
              ? "rounded border border-success/30 bg-success/10 px-2 py-0.5 font-mono text-2xs text-success"
              : "rounded border border-danger/30 bg-danger/10 px-2 py-0.5 font-mono text-2xs text-danger"
          }
        >
          {event.outcome || "not reported"}
        </span>
      ),
    },
    {
      key: "hash",
      header: "Entry hash / key",
      className: "w-44",
      cell: (event) => {
        const hashText = `${truncateMiddle(event.entry_hash, 10, 6)}${event.key_id ? ` (${event.key_id})` : " (unsigned)"}`;
        return (
          <span className="block max-w-[165px] truncate font-mono text-2xs text-muted-foreground" title={`${event.entry_hash}${event.key_id ? ` (${event.key_id})` : " (unsigned)"}`}>
            {hashText}
          </span>
        );
      },
    },
    {
      key: "created",
      header: "Timestamp (local)",
      className: "whitespace-nowrap text-right",
      headerClassName: "text-right",
      cell: (event) => (
        <span className="whitespace-nowrap font-mono text-xs text-muted-foreground">
          {formatDateTime(event.created_at)}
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
            <ShieldX className="mt-0.5 h-5 w-5 shrink-0 text-warning" aria-hidden="true" />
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
                ? "rounded border border-success/30 bg-success/10 px-2 py-0.5 font-mono text-xs text-success"
                : status.tone === "bad"
                  ? "rounded border border-danger/30 bg-danger/10 px-2 py-0.5 font-mono text-xs text-danger"
                  : "rounded border border-warning/30 bg-warning/10 px-2 py-0.5 font-mono text-xs text-warning"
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
        <div className="flex items-start gap-2 rounded-md border border-destructive/25 bg-destructive/[0.06] p-3.5 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error || (eventsQuery.error instanceof Error ? eventsQuery.error.message : "Audit chain could not be loaded.")}</span>
        </div>
      )}
      {actionMsg && (
        <div className="rounded-md border border-success/25 bg-success/[0.06] p-3.5 text-sm text-foreground">
          {actionMsg}
        </div>
      )}
      {verify?.signing?.signing_configured === false && (
        <div className="flex items-start gap-2 rounded-md border border-warning/25 bg-warning/[0.06] p-3.5 text-sm text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            Ed25519 signing is not configured, so audit entries and checkpoints are stored{" "}
            <strong>unsigned</strong>. Set{" "}
            <code className="font-mono">AUDIT_SIGNING_KEY_PATH</code> (or{" "}
            <code className="font-mono">AUDIT_SIGNING_PRIVATE_KEY_PEM</code>) to sign new records; see
            the README for key generation. Existing unsigned checkpoints stay verifiable but carry no
            cryptographic signature.
          </span>
        </div>
      )}

      <StatGrid>
        <StatCard
          title="Verification"
          value={verifyQuery.isLoading ? "..." : status.label}
          icon={status.tone === "ok" ? ShieldCheck : ShieldAlert}
          loading={verifyQuery.isLoading}
          description={verify?.reason || "Chain integrity checked exactly as reported by the backend."}
        />
        <StatCard
          title="Chained events"
          value={typeof verify?.events === "number" ? verify.events : "not reported"}
          icon={Link2}
          loading={verifyQuery.isLoading}
          description="Hash-chained events in this tenant scope."
        />
        <StatCard
          title="Ed25519 signed"
          value={typeof verify?.signed_events === "number" ? verify.signed_events : "not reported"}
          icon={ShieldX}
          loading={verifyQuery.isLoading}
          description="Chain entries carrying an Ed25519 signature."
        />
        <StatCard
          title="Anchored checkpoints"
          value={
            typeof verify?.checkpoints_verified === "number"
              ? verify.checkpoints_verified
              : checkpointsQuery.data?.items?.length ?? "not reported"
          }
          icon={RefreshCw}
          loading={verifyQuery.isLoading || checkpointsQuery.isLoading}
          description="External checkpoint proofs recorded outside mutable tables."
        />
      </StatGrid>

      {verify?.broken_at !== undefined && verify?.broken_at !== null && (
        <div className="rounded-md border border-danger/25 bg-danger/[0.06] p-3.5 text-sm text-foreground">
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

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <div className="flex flex-col gap-3 border-b border-border px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h2 className="text-[15px] font-semibold text-foreground">Recent tenant audit events</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {eventsQuery.data?.total ?? 0} total recorded events. Select a row to inspect details.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Filter by outcome"
              value={outcomeFilter}
              onChange={(event) => setOutcomeFilter(event.target.value)}
              containerClassName="w-36 shrink-0"
              className="h-9 w-full text-xs"
            >
              <option value="ALL">All outcomes</option>
              <option value="SUCCESS">Success</option>
              <option value="FAILED">Failed</option>
              <option value="DENIED">Denied</option>
            </Select>
            <SearchBar
              placeholder="Search action, actor, entity"
              aria-label="Search audit events"
              value={search}
              onValueChange={setSearch}
              containerClassName="w-full sm:w-64"
            />
          </div>
        </div>
        <DataTable
          className="rounded-none border-0 shadow-none"
          columns={columns}
          rows={filteredEvents}
          onRowClick={(event) => setSelectedEvent(event)}
          rowKey={(event) => event.id}
          loading={eventsQuery.isLoading}
          empty={{
            icon: ShieldAlert,
            title: "No audit events",
            description:
              search.trim() || outcomeFilter !== "ALL"
                ? "No recorded audit events match the current search or outcome filter."
                : "The tenant chain is empty. Nothing has been recorded yet.",
            actionLabel: search.trim() || outcomeFilter !== "ALL" ? "Reset filters" : undefined,
            onAction: () => {
              setSearch("");
              setOutcomeFilter("ALL");
            },
          }}
        />
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-border/60 bg-muted/20 p-3.5 text-2xs text-muted-foreground">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <p>
          <strong className="text-foreground">Offline verification.</strong> Export the manifest as an
          administrator and verify it with your independent verifier of record. This console does not
          re-verify signatures in the browser, and an export is not a filed regulatory submission.
        </p>
      </div>

      <Dialog
        open={Boolean(selectedEvent)}
        onClose={() => setSelectedEvent(null)}
        title="Audit event details"
        description={selectedEvent ? `Sequence #${selectedEvent.seq} ? ${selectedEvent.action}` : undefined}
        footer={
          <Button variant="ghost" size="sm" onClick={() => setSelectedEvent(null)}>
            Close
          </Button>
        }
      >
        {selectedEvent && (
          <div className="space-y-4 text-sm">
            <dl className="divide-y divide-border rounded-xl border border-border">
              {[
                ["Action", selectedEvent.action],
                ["Entity", `${selectedEvent.entity_type}${selectedEvent.entity_id ? ` / ${selectedEvent.entity_id}` : ""}`],
                ["Actor", selectedEvent.actor_email || "system"],
                ["Outcome", selectedEvent.outcome || "Not reported"],
                ["Recorded", formatDateTime(selectedEvent.created_at)],
              ].map(([label, value]) => (
                <div key={label} className="flex items-start justify-between gap-4 px-4 py-3">
                  <dt className="text-xs text-muted-foreground">{label}</dt>
                  <dd className="break-all text-right text-[13px] text-foreground">{value}</dd>
                </div>
              ))}
            </dl>
            <TechnicalDetails summary="Hash chain metadata" defaultOpen>
              <div className="space-y-1">
                <p>seq: <span className="text-foreground">{selectedEvent.seq}</span></p>
                <p>entry_hash: <span className="text-foreground">{selectedEvent.entry_hash}</span></p>
                <p>key_id: <span className="text-foreground">{selectedEvent.key_id ?? "unsigned"}</span></p>
              </div>
            </TechnicalDetails>
          </div>
        )}
      </Dialog>

      <Dialog
        open={confirmSeal}
        onClose={() => setConfirmSeal(false)}
        title={signingConfigured ? "Seal a signed checkpoint?" : "Seal an unsigned checkpoint?"}
        description={
          signingConfigured
            ? "This records a signed checkpoint over the current verified chain tail. It is an audited, admin-only action."
            : "Ed25519 signing is not configured, so this checkpoint will be anchored but stored unsigned. It is still an audited, admin-only action."
        }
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
