/**
 * AEGIS — single source of truth for risk tiers, alert severities and
 * evidence-fusion states.
 *
 * Backend contract (read from apps/api/app/models/enums.py + pipeline_orchestrator):
 *  - RiskLevel:      LOW | MODERATE | ELEVATED | HIGH | CRITICAL
 *  - AlertSeverity:  LOW | MEDIUM | HIGH | CRITICAL
 *  - FusionV2:       ABSTAIN_HUMAN_REVIEW · AUTOMATED_DECISION
 *  - EvidenceState:  MISSING | UNAVAILABLE | NEUTRAL | NEGATIVE | POSITIVE |
 *                    LOW_CONFIDENCE
 *
 * IMPORTANT: the backend never emits "MEDIUM" as a *risk level*. It is an alert
 * severity. `normalizeRiskTier` maps it to MODERATE so legacy/demo payloads still
 * render, but callers must not introduce MEDIUM risk tiers of their own.
 */
import {
  AlertOctagon,
  AlertTriangle,
  CircleHelp,
  Eye,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  UserRoundCheck,
  type LucideIcon,
} from "lucide-react";

export type RiskTier =
  | "CRITICAL"
  | "HIGH"
  | "ELEVATED"
  | "MODERATE"
  | "LOW"
  | "ABSTAIN_HUMAN_REVIEW"
  | "UNKNOWN";

export type RiskBadgeVariant =
  | "default"
  | "secondary"
  | "destructive"
  | "outline"
  | "success"
  | "warning"
  | "cyan"
  | "danger";

export interface RiskTierMeta {
  tier: RiskTier;
  /** Full label used in tables, filters and exports. */
  label: string;
  /** Very short label for dense badges. */
  short: string;
  /** Plain-language meaning shown in tooltips. */
  description: string;
  /** Tailwind classes (token-backed). */
  bg: string;
  text: string;
  border: string;
  dot: string;
  /** Hex fallback for SVG/D3 consumers. */
  color: string;
  icon: LucideIcon;
  /** Ascending sort: LOW is 0, CRITICAL is 4. */
  sortOrder: number;
  /** True when the tier must never be read as "cleared" / low risk. */
  requiresHumanReview: boolean;
}

export const RISK_TIERS: Record<RiskTier, RiskTierMeta> = {
  CRITICAL: {
    tier: "CRITICAL",
    label: "Critical",
    short: "CRIT",
    description: "Composite risk in the critical band. Escalate to a human investigator.",
    bg: "bg-risk-critical/10",
    text: "text-risk-critical",
    border: "border-risk-critical/30",
    dot: "bg-risk-critical",
    color: "hsl(0 72% 51%)",
    icon: AlertOctagon,
    sortOrder: 4,
    requiresHumanReview: false,
  },
  HIGH: {
    tier: "HIGH",
    label: "High",
    short: "HIGH",
    description: "Composite risk in the high band.",
    bg: "bg-risk-high/10",
    text: "text-risk-high",
    border: "border-risk-high/30",
    dot: "bg-risk-high",
    color: "hsl(24 95% 53%)",
    icon: ShieldAlert,
    sortOrder: 3,
    requiresHumanReview: false,
  },
  ELEVATED: {
    tier: "ELEVATED",
    label: "Elevated",
    short: "ELEV",
    description: "Composite risk is elevated above the population baseline.",
    bg: "bg-risk-elevated/10",
    text: "text-risk-elevated",
    border: "border-risk-elevated/30",
    dot: "bg-risk-elevated",
    color: "hsl(38 92% 50%)",
    icon: AlertTriangle,
    sortOrder: 2,
    requiresHumanReview: false,
  },
  MODERATE: {
    tier: "MODERATE",
    label: "Moderate",
    short: "MOD",
    description: "Composite risk is moderately above baseline.",
    bg: "bg-risk-moderate/10",
    text: "text-risk-moderate",
    border: "border-risk-moderate/30",
    dot: "bg-risk-moderate",
    color: "hsl(84 81% 44%)",
    icon: ShieldQuestion,
    sortOrder: 1,
    requiresHumanReview: false,
  },
  LOW: {
    tier: "LOW",
    label: "Low",
    short: "LOW",
    description: "Composite risk is in the low band. Not a clearance on its own.",
    bg: "bg-risk-low/10",
    text: "text-risk-low",
    border: "border-risk-low/30",
    dot: "bg-risk-low",
    color: "hsl(160 84% 39%)",
    icon: ShieldCheck,
    sortOrder: 0,
    requiresHumanReview: false,
  },
  ABSTAIN_HUMAN_REVIEW: {
    tier: "ABSTAIN_HUMAN_REVIEW",
    label: "Abstain — human review",
    short: "ABSTAIN",
    description:
      "The fusion layer abstained. This is NOT a low-risk result; a human decision is required.",
    bg: "bg-risk-abstain/10",
    text: "text-risk-abstain",
    border: "border-risk-abstain/40",
    dot: "bg-risk-abstain",
    color: "hsl(271 91% 65%)",
    icon: UserRoundCheck,
    sortOrder: 5,
    requiresHumanReview: true,
  },
  UNKNOWN: {
    tier: "UNKNOWN",
    label: "Unknown / missing",
    short: "N/A",
    description: "No tier was reported. Render as unknown, never as low risk.",
    bg: "bg-risk-unknown/10",
    text: "text-risk-unknown",
    border: "border-risk-unknown/30",
    dot: "bg-risk-unknown",
    color: "hsl(240 5% 65%)",
    icon: CircleHelp,
    sortOrder: -1,
    requiresHumanReview: false,
  },
};

/** Tiers that a risk-level filter should offer, in display order. */
export const RISK_FILTER_TIERS: RiskTier[] = [
  "CRITICAL",
  "HIGH",
  "ELEVATED",
  "MODERATE",
  "LOW",
];

export const ALERT_SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const;
export type AlertSeverity = (typeof ALERT_SEVERITIES)[number];

export function normalizeRiskTier(
  value: string | null | undefined
): RiskTier {
  if (!value) return "UNKNOWN";
  const norm = value.trim().toUpperCase().replace(/[\s-]+/g, "_");

  if (norm in RISK_TIERS) return norm as RiskTier;

  // Alert severity MEDIUM shares the "moderate" visual band.
  if (norm === "MEDIUM" || norm === "MED") return "MODERATE";
  // Fusion abstention aliases.
  if (norm === "ABSTAIN" || norm === "HUMAN_REVIEW" || norm === "ABSTAIN_HUMAN_REVIEW") {
    return "ABSTAIN_HUMAN_REVIEW";
  }
  if (norm === "MISSING" || norm === "UNAVAILABLE" || norm === "NOT_REPORTED") {
    return "UNKNOWN";
  }
  return "UNKNOWN";
}

export function riskMeta(value: string | null | undefined): RiskTierMeta {
  return RISK_TIERS[normalizeRiskTier(value)];
}

export function riskLevelToColor(value: string | null | undefined): string {
  return riskMeta(value).color;
}

export function riskSortOrder(value: string | null | undefined): number {
  return riskMeta(value).sortOrder;
}

/** True when the value is an abstention or otherwise not a routine clearance. */
export function requiresHumanReview(value: string | null | undefined): boolean {
  return riskMeta(value).requiresHumanReview;
}

export function isAbstain(value: string | null | undefined): boolean {
  return normalizeRiskTier(value) === "ABSTAIN_HUMAN_REVIEW";
}

/* ------------------------------------------------------------------ */
/* Evidence fusion states                                             */
/* ------------------------------------------------------------------ */

export type EvidenceState =
  | "MISSING"
  | "UNAVAILABLE"
  | "NEUTRAL"
  | "NEGATIVE"
  | "POSITIVE"
  | "LOW_CONFIDENCE";

export interface EvidenceStateMeta {
  label: string;
  description: string;
  text: string;
  bg: string;
  border: string;
  isMissing: boolean;
}

export const EVIDENCE_STATES: Record<EvidenceState, EvidenceStateMeta> = {
  MISSING: {
    label: "Signal missing",
    description:
      "This layer produced no usable evidence for this account. It is excluded, not scored as zero.",
    text: "text-risk-unknown",
    bg: "bg-risk-unknown/10",
    border: "border-risk-unknown/30",
    isMissing: true,
  },
  UNAVAILABLE: {
    label: "Signal unavailable",
    description: "The layer is degraded or not wired. It is not counted as safe.",
    text: "text-risk-unknown",
    bg: "bg-risk-unknown/10",
    border: "border-risk-unknown/30",
    isMissing: true,
  },
  LOW_CONFIDENCE: {
    label: "Low confidence",
    description: "Evidence exists but confidence is below the usable threshold.",
    text: "text-risk-elevated",
    bg: "bg-risk-elevated/10",
    border: "border-risk-elevated/30",
    isMissing: false,
  },
  POSITIVE: {
    label: "Supports risk",
    description: "The layer contributes risk-increasing evidence.",
    text: "text-risk-critical",
    bg: "bg-risk-critical/10",
    border: "border-risk-critical/30",
    isMissing: false,
  },
  NEGATIVE: {
    label: "Mitigating",
    description: "The layer contributes risk-lowering evidence.",
    text: "text-risk-low",
    bg: "bg-risk-low/10",
    border: "border-risk-low/30",
    isMissing: false,
  },
  NEUTRAL: {
    label: "Neutral",
    description: "The layer is available but neither raises nor lowers risk.",
    text: "text-muted-foreground",
    bg: "bg-muted/40",
    border: "border-border/50",
    isMissing: false,
  },
};

export function evidenceState(value: string | null | undefined): EvidenceStateMeta {
  if (!value) return EVIDENCE_STATES.MISSING;
  const norm = value.trim().toUpperCase() as EvidenceState;
  return EVIDENCE_STATES[norm] ?? EVIDENCE_STATES.MISSING;
}

/** Human-readable layer name used by EvidenceFusion panels. */
export const LAYER_LABELS: Record<string, string> = {
  champion_supervised_v2: "Champion supervised V2",
  graph_intelligence_v2: "Graph Intelligence V2",
  temporal_rules: "Temporal rules",
  behavioral_iforest: "Behavioral Isolation Forest",
  threat_memory: "Threat memory",
  contextual: "Contextual signals",
  temporal_transformer: "Temporal transformer",
};

export function layerLabel(key: string): string {
  return LAYER_LABELS[key] ?? key.replace(/_/g, " ");
}

/* ------------------------------------------------------------------ */
/* Alert severities — a *different* vocabulary from RiskLevel          */
/* ------------------------------------------------------------------ */

export interface SeverityMeta {
  severity: AlertSeverity | "UNKNOWN";
  label: string;
  description: string;
  text: string;
  bg: string;
  border: string;
  dot: string;
  icon: LucideIcon;
  sortOrder: number;
}

export const SEVERITY_META: Record<AlertSeverity | "UNKNOWN", SeverityMeta> = {
  CRITICAL: {
    severity: "CRITICAL",
    label: "Critical",
    description: "Alert severity critical.",
    text: "text-risk-critical",
    bg: "bg-risk-critical/10",
    border: "border-risk-critical/30",
    dot: "bg-risk-critical",
    icon: AlertOctagon,
    sortOrder: 3,
  },
  HIGH: {
    severity: "HIGH",
    label: "High",
    description: "Alert severity high.",
    text: "text-risk-high",
    bg: "bg-risk-high/10",
    border: "border-risk-high/30",
    dot: "bg-risk-high",
    icon: ShieldAlert,
    sortOrder: 2,
  },
  MEDIUM: {
    severity: "MEDIUM",
    label: "Medium",
    description: "Alert severity medium.",
    text: "text-risk-moderate",
    bg: "bg-risk-moderate/10",
    border: "border-risk-moderate/30",
    dot: "bg-risk-moderate",
    icon: AlertTriangle,
    sortOrder: 1,
  },
  LOW: {
    severity: "LOW",
    label: "Low",
    description: "Alert severity low.",
    text: "text-muted-foreground",
    bg: "bg-muted/40",
    border: "border-border/50",
    dot: "bg-risk-unknown",
    icon: Eye,
    sortOrder: 0,
  },
  UNKNOWN: {
    severity: "UNKNOWN",
    label: "Not reported",
    description: "The backend did not report a severity. This is not a low severity.",
    text: "text-risk-unknown",
    bg: "bg-risk-unknown/10",
    border: "border-risk-unknown/30",
    dot: "bg-risk-unknown",
    icon: CircleHelp,
    sortOrder: -1,
  },
};

export function severityMeta(value: string | null | undefined): SeverityMeta {
  if (!value) return SEVERITY_META.UNKNOWN;
  const norm = value.trim().toUpperCase();
  return (SEVERITY_META as Record<string, SeverityMeta>)[norm] ?? SEVERITY_META.UNKNOWN;
}

