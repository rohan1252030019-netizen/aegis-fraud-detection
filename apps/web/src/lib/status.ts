import type { DriftSummary } from "@/types/api";

const OK_STATES = ["OPERATIONAL", "HEALTHY", "CONNECTED", "VERIFIED", "SUCCESS", "OK", "READY"];
const WARN_STATES = ["DEGRADED", "PARTIAL", "UNKNOWN", "NOT_CONFIGURED", "SHADOW", "STALE"];
const BAD_STATES = ["UNHEALTHY", "FAILED", "ERROR", "DISCONNECTED", "UNAVAILABLE", "DOWN"];

export type StatusTone = "ok" | "warn" | "bad" | "unknown";

/**
 * Normalise a backend service status string for display.
 * An absent status is "not reported" — never "healthy".
 */
export function serviceStatus(value: string | null | undefined): {
  label: string;
  tone: StatusTone;
} {
  if (!value) return { label: "not reported", tone: "unknown" };
  const norm = value.trim().toUpperCase();
  if (OK_STATES.includes(norm)) return { label: norm, tone: "ok" };
  if (WARN_STATES.includes(norm)) return { label: norm, tone: "warn" };
  if (BAD_STATES.includes(norm)) return { label: norm, tone: "bad" };
  return { label: norm, tone: "warn" };
}

/** Render the drift summary without inventing a healthy state. */
export function formatDriftStatus(drift: DriftSummary | null | undefined): string {
  if (!drift) return "not reported";
  const status = drift.status?.trim().toUpperCase();
  if (!status || status === "NOT_REPORTED") return "not reported";
  if (typeof drift.max_psi === "number") {
    return `${status} · max PSI ${drift.max_psi.toFixed(3)}`;
  }
  return status;
}

/**
 * Audit chain verification has four outcomes. EMPTY means the chain has no
 * entries yet — that is not a successful verification of anything.
 */
export function auditChainStatus(value: string | null | undefined): {
  label: string;
  tone: StatusTone;
} {
  const norm = (value ?? "").trim().toUpperCase();
  if (norm === "VERIFIED" || norm === "VALID") return { label: "VERIFIED", tone: "ok" };
  if (norm === "BROKEN") return { label: "BROKEN", tone: "bad" };
  if (norm === "EMPTY") return { label: "EMPTY", tone: "warn" };
  if (!norm) return { label: "not reported", tone: "unknown" };
  return { label: norm, tone: "warn" };
}
