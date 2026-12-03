"use client";

import React, { useCallback, useEffect, useState } from "react";
import { ShieldCheck, ShieldAlert, RefreshCw, Download, Link2, KeyRound } from "lucide-react";
import { api, getErrorMessage } from "@/lib/api";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

interface AuditEventItem {
  id: string;
  seq: number;
  schema_version: number;
  action: string;
  entity_type: string;
  entity_id?: string | null;
  actor_email?: string | null;
  outcome: string;
  key_id?: string | null;
  signature?: string | null;
  entry_hash: string;
  created_at?: string | null;
}

export default function AuditPage() {
  const [events, setEvents] = useState<AuditEventItem[]>([]);
  const [verify, setVerify] = useState<any>(null);
  const [checkpoints, setCheckpoints] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [actionMsg, setActionMsg] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [evRes, verRes, cpRes] = await Promise.all([
        api.get("/audit/events?page=1&page_size=50"),
        api.get("/audit/verify"),
        api.get("/audit/checkpoints?limit=20"),
      ]);
      setEvents(evRes.data?.items || []);
      setVerify(verRes.data);
      setCheckpoints(cpRes.data?.items || []);
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function handleAnchorCheckpoint() {
    setError("");
    setActionMsg("");
    try {
      const res = await api.post("/audit/checkpoints");
      setActionMsg(`Anchored signed checkpoint through seq #${res.data.to_seq}.`);
      await load();
    } catch (err) {
      setError(getErrorMessage(err));
    }
  }

  async function handleExportManifest() {
    setError("");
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
    }
  }

  const verStatus = verify?.status || "UNKNOWN";

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cryptographic Audit Trail"
        description="Tenant-isolated SHA-256 hash chains, optional Ed25519 digital signatures, and external checkpoint proofs."
        badge={
          <Badge variant={verStatus === "VERIFIED" ? "success" : verStatus === "BROKEN" ? "destructive" : "warning"}>
            {verStatus}
          </Badge>
        }
      >
        <Button variant="outline" size="sm" onClick={load} loading={loading}>
          <RefreshCw className="w-4 h-4 mr-2" />
          Re-Verify Chain
        </Button>
        <Button variant="outline" size="sm" onClick={handleAnchorCheckpoint}>
          <Link2 className="w-4 h-4 mr-2" />
          Seal Checkpoint
        </Button>
        <Button size="sm" onClick={handleExportManifest}>
          <Download className="w-4 h-4 mr-2" />
          Export Manifest
        </Button>
      </PageHeader>

      {error && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive">
          {error}
        </div>
      )}
      {actionMsg && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-4 text-sm text-emerald-300">
          {actionMsg}
        </div>
      )}

      {verify && (
        <div className="grid gap-4 md:grid-cols-4">
          <Card>
            <CardContent className="p-4">
              <p className="text-xs text-muted-foreground">Verification Status</p>
              <div className="flex items-center gap-2 mt-1">
                {verStatus === "VERIFIED" ? (
                  <ShieldCheck className="w-4 h-4 text-emerald-400" />
                ) : (
                  <ShieldAlert className="w-4 h-4 text-amber-400" />
                )}
                <span className="text-lg font-semibold">{verStatus}</span>
              </div>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <p className="text-xs text-muted-foreground">Chained Events</p>
              <p className="text-lg font-semibold mt-1">{verify.events ?? 0}</p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <p className="text-xs text-muted-foreground">Ed25519 Signed</p>
              <p className="text-lg font-semibold mt-1 flex items-center gap-1.5">
                <KeyRound className="w-4 h-4 text-cyan-400" />
                {verify.signed_events ?? 0}
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <p className="text-xs text-muted-foreground">Anchored Checkpoints</p>
              <p className="text-lg font-semibold mt-1">{verify.checkpoints_verified ?? checkpoints.length}</p>
            </CardContent>
          </Card>
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Anchored External Checkpoints</CardTitle>
          <CardDescription>Periodic chain seals recorded outside primary mutable tables</CardDescription>
        </CardHeader>
        <CardContent className="text-xs space-y-2">
          {checkpoints.length === 0 ? (
            <p className="text-muted-foreground">No checkpoints sealed yet. Administrators can anchor a checkpoint above.</p>
          ) : (
            checkpoints.map((cp) => (
              <div key={cp.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-border/50 p-2.5">
                <div className="font-mono">
                  seq {cp.from_seq}..{cp.to_seq} · head {String(cp.head_hash).slice(0, 14)}…
                </div>
                <div className="text-muted-foreground">
                  {cp.anchor_backend} {cp.key_id ? `· key ${cp.key_id}` : "· unsigned"}
                </div>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Recent Tenant Audit Events (Newest First)</CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-border/50 text-left text-muted-foreground">
                <th className="py-2 pr-3">Seq</th>
                <th className="py-2 pr-3">Action</th>
                <th className="py-2 pr-3">Actor</th>
                <th className="py-2 pr-3">Outcome</th>
                <th className="py-2 pr-3">Hash / Key</th>
                <th className="py-2">Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id} className="border-b border-border/30">
                  <td className="py-2 pr-3 font-mono">#{ev.seq}</td>
                  <td className="py-2 pr-3 font-mono font-medium">{ev.action}</td>
                  <td className="py-2 pr-3">{ev.actor_email || "system"}</td>
                  <td className="py-2 pr-3">
                    <Badge variant={ev.outcome === "SUCCESS" ? "success" : "destructive"}>{ev.outcome}</Badge>
                  </td>
                  <td className="py-2 pr-3 font-mono text-muted-foreground">
                    {ev.entry_hash.slice(0, 12)}… {ev.key_id ? `(${ev.key_id})` : ""}
                  </td>
                  <td className="py-2 text-muted-foreground">{ev.created_at || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}
