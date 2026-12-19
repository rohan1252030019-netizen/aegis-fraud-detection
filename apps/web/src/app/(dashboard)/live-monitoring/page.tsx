"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Info,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";
import { useLiveEntityTimeline, useLiveMonitoringSnapshot } from "@/hooks/api";
import { useLiveMonitoringStream } from "@/hooks/useLiveMonitoringStream";
import { formatApiDetail, getErrorMessage, isDemoMode } from "@/lib/api";
import { formatDateTime, formatRelativeTime, formatStatusLabel } from "@/lib/format";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBadge } from "@/components/ui/status-badge";
import { TechnicalDetails } from "@/components/ui/technical-details";
import type {
  LiveEntityTimelineResponse,
  LiveEventSummary,
  LiveEvidenceItem,
  LiveMonitoringSnapshot,
} from "@/types/api";

function apiErrorText(error: unknown): string {
  const detail = (
    error as { response?: { data?: { detail?: unknown } } } | null
  )?.response?.data?.detail;
  const formatted = formatApiDetail(detail);
  if (formatted) return formatted;
  return getErrorMessage(error);
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "not reported";
  return formatDateTime(value);
}

const EVENT_LABELS: Record<string, string> = {
  "transaction.ingested": "Transaction ingested",
  "alert.raised": "Alert raised",
  "alert.acknowledged": "Alert acknowledged",
  "alert.resolved": "Alert resolved",
  "alert.dismissed": "Alert dismissed",
  "audit.event.appended": "Audit event recorded",
  "ingestion.batch.persisted": "Ingestion batch saved",
  "ingestion.job.completed": "Data import completed",
  "case.opened": "Case opened",
  "case.status_changed": "Case status changed",
  "investigation.requested": "Investigation requested",
  "investigation.completed": "Investigation completed",
};

const SUMMARY_LABELS: Record<string, string> = {
  transaction_id: "Transaction",
  sender_account_id: "From account",
  receiver_account_id: "To account",
  amount: "Amount",
  currency: "Currency",
  source: "Source",
  alert_id: "Alert",
  entity_id: "Account",
  risk_score: "Risk score",
  status: "Status",
  transaction_type: "Type",
  channel: "Channel",
  country: "Country",
};

function eventTitle(eventType: string): string {
  return EVENT_LABELS[eventType] ?? formatStatusLabel(eventType.replace(/\./g, " "));
}

function summaryPairs(summary: Record<string, string | number | boolean> | undefined) {
  return Object.entries(summary ?? {}).slice(0, 8);
}

function summaryLine(summary: Record<string, string | number | boolean> | undefined): string {
  const entries = summaryPairs(summary);
  if (entries.length === 0) return "No summary fields reported.";
  return entries
    .map(([key, value]) => `${SUMMARY_LABELS[key] ?? key.replace(/_/g, " ")}: ${String(value)}`)
    .join(" · ");
}

function EventList({ events }: { events: LiveEventSummary[] }) {
  if (events.length === 0) {
    return (
      <EmptyState
        icon={Activity}
        title="No events recorded for this tenant yet"
        description="Incoming transactions and audit events will appear here as they are processed."
        className="py-8"
      />
    );
  }
  return (
    <ol className="divide-y divide-border">
      {events.map((event) => {
        const pairs = summaryPairs(event.summary);
        return (
          <li key={event.event_id} className="py-4 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-[13px] font-medium text-foreground">{eventTitle(event.event_type)}</p>
                <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                  <span className="font-mono">{event.event_type}</span>
                  <span aria-hidden="true">·</span>
                  <span title={event.occurred_at ?? undefined}>{formatRelativeTime(event.occurred_at)}</span>
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <span className="font-mono text-xs text-muted-foreground">{event.aggregate_id}</span>
                <StatusBadge status={event.status} showIcon={false} />
              </div>
            </div>

            {pairs.length > 0 ? (
              <dl className="mt-3 grid gap-x-4 gap-y-2 rounded-lg border border-border bg-muted/30 px-3.5 py-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                {pairs.map(([key, value]) => (
                  <div key={key} className="min-w-0">
                    <dt className="text-muted-foreground">{SUMMARY_LABELS[key] ?? key.replace(/_/g, " ")}</dt>
                    <dd className="mt-0.5 break-all font-medium text-foreground">{String(value)}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="mt-2 text-xs text-muted-foreground">No summary fields reported.</p>
            )}

            <TechnicalDetails summary="Technical event details" className="mt-3">
              <div className="space-y-1">
                <p>event_id: <span className="text-foreground">{event.event_id}</span></p>
                <p>aggregate: <span className="text-foreground">{event.aggregate_type}/{event.aggregate_id}</span></p>
                <p>producer: <span className="text-foreground">{event.producer}</span></p>
                <p>occurred_at: <span className="text-foreground">{event.occurred_at ?? "not reported"}</span></p>
                <p>attempts: <span className="text-foreground">{event.attempts}</span></p>
              </div>
            </TechnicalDetails>
          </li>
        );
      })}
    </ol>
  );
}

function EvidenceList({ evidence }: { evidence: LiveEvidenceItem[] }) {
  if (evidence.length === 0) {
    return (
      <EmptyState
        icon={ShieldCheck}
        title="No monitoring evidence recorded yet"
        description="Analyst-review evidence rows will appear here once monitoring is active."
        className="py-8"
      />
    );
  }
  return (
    <ul className="space-y-3">
      {evidence.map((item) => (
        <li
          key={item.id ?? `${item.entity_id}-${item.event_id}-${item.evidence_type}`}
          className="rounded-lg border border-border bg-muted/20 p-3.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-medium text-foreground">
              {formatStatusLabel(item.evidence_type)}
            </span>
            <span className="font-mono text-xs text-muted-foreground">
              {item.entity_type} / {item.entity_id}
            </span>
          </div>
          <p className="mt-1.5 text-[13px] leading-5 text-muted-foreground">
            {item.summary || "No summary reported."}
          </p>
          <p className="mt-1.5 text-xs text-muted-foreground">
            {item.source} · {formatDateTime(item.occurred_at)}
          </p>
        </li>
      ))}
    </ul>
  );
}

function TimelineResult({
  timeline,
  errorText,
}: {
  timeline: LiveEntityTimelineResponse | undefined;
  errorText: string | null;
}) {
  if (errorText) {
    return (
      <div className="flex items-start gap-2 rounded-xl border border-danger/25 bg-danger/10 p-3.5 text-sm">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
        <span>{errorText}</span>
      </div>
    );
  }
  if (!timeline) return null;
  if (timeline.empty) {
    return (
      <p className="rounded-xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
        No events or evidence for this entity.
      </p>
    );
  }
  return (
    <div className="space-y-5">
      <div>
        <p className="mb-3 text-[13px] font-semibold text-foreground">
          Events ({timeline.events.length})
        </p>
        <EventList events={timeline.events} />
      </div>
      <div>
        <p className="mb-3 text-[13px] font-semibold text-foreground">
          Evidence ({timeline.evidence.length})
        </p>
        <EvidenceList evidence={timeline.evidence} />
      </div>
    </div>
  );
}

const STREAM_LABEL: Record<string, string> = {
  idle: "Polling only",
  connecting: "Connecting to stream",
  streaming: "SSE connected",
  reconnecting: "Reconnecting (polling fallback active)",
  disconnected: "Disconnected",
};

export default function LiveMonitoringPage() {
  const demoMode = isDemoMode();
  const query = useLiveMonitoringSnapshot(!demoMode);
  const [streamSnapshot, setStreamSnapshot] = useState<LiveMonitoringSnapshot | null>(null);
  const [entityInput, setEntityInput] = useState("");
  const [entityId, setEntityId] = useState("");
  const [nowMs, setNowMs] = useState(0);
  const [eventTypeFilter, setEventTypeFilter] = useState("ALL");

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const snapshot = useMemo(() => {
    const polled = query.data;
    if (!streamSnapshot) return polled ?? null;
    if (!polled) return streamSnapshot;
    const streamTime = Date.parse(streamSnapshot.generated_at);
    const pollTime = Date.parse(polled.generated_at);
    if (Number.isFinite(pollTime) && Number.isFinite(streamTime) && pollTime > streamTime) {
      return polled;
    }
    return streamSnapshot;
  }, [query.data, streamSnapshot]);

  const streamEnabled = Boolean(snapshot?.enabled) && !demoMode;
  const stream = useLiveMonitoringStream(streamEnabled, setStreamSnapshot);
  const timeline = useLiveEntityTimeline(
    entityId,
    !demoMode && Boolean(snapshot?.enabled) && entityId.length > 0
  );

  const generatedMs = snapshot ? Date.parse(snapshot.generated_at) : NaN;
  const staleAfterMs = snapshot ? Math.max(0, Number(snapshot.stale_after_seconds || 0)) * 1000 : 0;
  const stale =
    Boolean(snapshot?.enabled) &&
    Number.isFinite(generatedMs) &&
    nowMs > 0 &&
    nowMs - generatedMs > staleAfterMs;

  const overallLabel =
    query.isLoading && !snapshot
      ? "CHECKING"
      : demoMode
        ? "DEMO MODE"
        : snapshot?.status ?? (query.isError ? "UNAVAILABLE" : "WAITING");

  const timelineError = timeline.isError ? apiErrorText(timeline.error) : null;

  const eventTypes = useMemo(() => {
    const unique = new Set<string>();
    (snapshot?.events ?? []).forEach((event) => unique.add(event.event_type));
    return Array.from(unique).sort();
  }, [snapshot?.events]);

  const filteredEvents = useMemo(() => {
    const events = snapshot?.events ?? [];
    if (eventTypeFilter === "ALL") return events;
    return events.filter((event) => event.event_type === eventTypeFilter);
  }, [snapshot?.events, eventTypeFilter]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Live Monitoring"
        description="Follow transaction events and monitoring evidence for your organization as they are processed."
        badge={
          <span className="inline-flex h-6 items-center rounded-full border border-border bg-muted px-2.5 font-mono text-xs font-medium text-muted-foreground">
            {overallLabel}
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
          disabled={demoMode || query.isFetching}
          className="gap-2"
        >
          <RefreshCw className={`h-4 w-4 ${query.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh snapshot
        </Button>
      </PageHeader>

      {demoMode && (
        <div className="flex items-start gap-2.5 rounded-xl border border-warning/25 bg-warning/10 p-4 text-sm">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
          <span>
            Demo mode is enabled. Live monitoring requires a backend connection; no synthetic live telemetry is shown here.
          </span>
        </div>
      )}

      {query.isError && !demoMode && (
        <div className="flex items-start gap-2.5 rounded-xl border border-danger/25 bg-danger/10 p-4 text-sm">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <span>{apiErrorText(query.error)}</span>
        </div>
      )}

      {query.isLoading && !snapshot && (
        <div className="grid gap-4 md:grid-cols-2">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      )}

      {snapshot && snapshot.status === "DISABLED" && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Activity className="h-4 w-4" aria-hidden="true" />
              Live monitoring is disabled
            </CardTitle>
            <CardDescription>
              {snapshot.reason || "LIVE_MONITORING_ENABLED=false"} — no live events are shown until the backend flag is enabled.
            </CardDescription>
          </CardHeader>
        </Card>
      )}

      {snapshot && snapshot.enabled && (
        <>
          {stale && (
            <div className="flex items-start gap-2.5 rounded-xl border border-warning/25 bg-warning/10 p-4 text-sm">
              <Clock className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
              <span>
                Snapshot is stale: generated at {formatTime(snapshot.generated_at)} and older than {snapshot.stale_after_seconds}s. Values below may not reflect current ingestion.
              </span>
            </div>
          )}

          <section className="rounded-xl border border-border bg-card p-5 shadow-xs" aria-label="Stream and processing health">
            <div className="flex flex-col gap-3 border-b border-border pb-4 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="flex items-center gap-2 text-[15px] font-semibold text-foreground">
                  <Radio className="h-4 w-4 text-primary" aria-hidden="true" />
                  Stream &amp; processing health
                </h2>
                <p className="mt-1 flex flex-wrap items-center gap-x-2 text-[13px] text-muted-foreground">
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className={`h-2 w-2 rounded-full ${stream.state === "streaming" ? "bg-success" : stream.state === "reconnecting" ? "bg-warning" : "bg-muted-foreground/50"}`}
                      aria-hidden="true"
                    />
                    {STREAM_LABEL[stream.state] ?? stream.state}
                  </span>
                  {stream.error ? <span>· {stream.error}</span> : null}
                  <span className="hidden sm:inline">·</span>
                  <span>Updated {formatRelativeTime(snapshot.generated_at)}</span>
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={snapshot.outbox?.status ?? snapshot.status} />
                <StatusBadge
                  status={snapshot.monitoring?.status ?? "UNKNOWN"}
                  label={`Monitoring ${formatStatusLabel(snapshot.monitoring?.status ?? "not reported")}`}
                />
              </div>
            </div>

            <dl className="grid grid-cols-2 gap-x-4 gap-y-5 pt-4 sm:grid-cols-3 lg:grid-cols-4">
              <div>
                <dt className="text-xs text-muted-foreground">Outbox status</dt>
                <dd className="mt-1 text-[13px] font-medium text-foreground">
                  {snapshot.outbox?.status ?? "Not reported"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Processing delay</dt>
                <dd className="tabular mt-1 text-[13px] font-medium text-foreground">
                  {Number.isFinite(Number(snapshot.consumer_lag_seconds))
                    ? `${Number(snapshot.consumer_lag_seconds).toFixed(1)}s`
                    : "Not reported"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Pending / processing</dt>
                <dd className="tabular mt-1 text-[13px] font-medium text-foreground">
                  {snapshot.outbox?.pending ?? "Not reported"} / {snapshot.outbox?.processing ?? "Not reported"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Dead letters / failed</dt>
                <dd className="tabular mt-1 text-[13px] font-medium text-foreground">
                  {snapshot.outbox?.dead_letter ?? "Not reported"} / {snapshot.outbox?.failed ?? "Not reported"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Last event</dt>
                <dd className="mt-1 text-[13px] font-medium text-foreground" title={snapshot.last_event_at ?? undefined}>
                  {formatRelativeTime(snapshot.last_event_at)}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Monitoring state</dt>
                <dd className="mt-1 text-[13px] font-medium text-foreground">
                  {formatStatusLabel(snapshot.monitoring?.status)}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Active leases</dt>
                <dd className="tabular mt-1 text-[13px] font-medium text-foreground">
                  {snapshot.monitoring?.active_leases ?? "Not reported"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Stale after</dt>
                <dd className="tabular mt-1 text-[13px] font-medium text-foreground">{snapshot.stale_after_seconds}s</dd>
              </div>
            </dl>
            <TechnicalDetails summary="Technical diagnostics" className="mt-4">
              <div className="space-y-1">
                <p>snapshot_generated_at: <span className="text-foreground">{snapshot.generated_at}</span></p>
                <p>org_id: <span className="text-foreground">{snapshot.org_id}</span></p>
                <p>stream_state: <span className="text-foreground">{stream.state}</span></p>
                <p>monitoring_status: <span className="text-foreground">{snapshot.monitoring?.status}</span></p>
                <p>stale_after_seconds: <span className="text-foreground">{snapshot.stale_after_seconds}</span></p>
              </div>
            </TechnicalDetails>
          </section>

          <div className="grid gap-6 lg:grid-cols-5">
            <Card className="lg:col-span-3">
              <CardHeader className="flex flex-col gap-3 pb-3 sm:flex-row sm:items-start sm:justify-between">
                <div>
                  <CardTitle>Recent tenant events ({filteredEvents.length})</CardTitle>
                  <CardDescription>
                    Latest activity across your organization. Expand any event for raw diagnostics.
                  </CardDescription>
                </div>
                <Select
                  aria-label="Filter events by type"
                  value={eventTypeFilter}
                  onChange={(event) => setEventTypeFilter(event.target.value)}
                  containerClassName="w-full sm:w-48"
                  className="h-9 w-full text-xs"
                >
                  <option value="ALL">All event types</option>
                  {eventTypes.map((type) => (
                    <option key={type} value={type}>
                      {eventTitle(type)}
                    </option>
                  ))}
                </Select>
              </CardHeader>
              <CardContent>
                {filteredEvents.length === 0 && snapshot.events.length > 0 ? (
                  <EmptyState
                    icon={Activity}
                    title="No events match this filter"
                    description="Choose another event type to see recent activity."
                    actionLabel="Show all events"
                    onAction={() => setEventTypeFilter("ALL")}
                    className="py-8"
                  />
                ) : (
                  <EventList events={filteredEvents} />
                )}
              </CardContent>
            </Card>

            <Card className="lg:col-span-2">
              <CardHeader className="pb-3">
                <CardTitle>Monitoring evidence ({snapshot.evidence.length})</CardTitle>
                <CardDescription>Analyst-review evidence recorded for this organization.</CardDescription>
              </CardHeader>
              <CardContent>
                <EvidenceList evidence={snapshot.evidence} />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-4">
              <CardTitle>Account risk timeline</CardTitle>
              <CardDescription>
                Enter an account, device, counterparty or case reference to load its recorded events and evidence.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              <form
                className="flex flex-col gap-2.5 sm:flex-row"
                onSubmit={(event) => {
                  event.preventDefault();
                  setEntityId(entityInput.trim());
                }}
              >
                <label htmlFor="live-entity-id" className="sr-only">
                  Entity ID
                </label>
                <Input
                  id="live-entity-id"
                  aria-label="Entity ID"
                  placeholder="Account, device, counterparty or case ID"
                  value={entityInput}
                  onChange={(event) => setEntityInput(event.target.value)}
                  className="sm:max-w-md"
                />
                <Button type="submit" disabled={!entityInput.trim()} className="gap-2 sm:w-auto">
                  <Search className="h-4 w-4" aria-hidden="true" />
                  Load timeline
                </Button>
              </form>

              {timeline.isLoading && <Skeleton className="h-24 w-full" />}
              {!timeline.isLoading && entityId.length > 0 && (
                <TimelineResult timeline={timeline.data} errorText={timelineError} />
              )}
              {entityId.length === 0 && (
                <p className="text-[13px] text-muted-foreground">
                  Enter an account or reference above to load its timeline.
                </p>
              )}
            </CardContent>
          </Card>

          <p className="text-xs text-muted-foreground">
            Counts are read from your organization&apos;s database at request time. Model and monitoring outputs are analyst-review indicators, never automated actions.
          </p>
        </>
      )}
    </div>
  );
}
