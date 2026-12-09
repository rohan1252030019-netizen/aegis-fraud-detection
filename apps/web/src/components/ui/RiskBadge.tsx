import React from "react";
import { riskMeta, type RiskTier } from "@/lib/risk";
import { cn } from "@/lib/utils";

interface RiskBadgeProps {
  level: string | null | undefined;
  className?: string;
  /** Kept for backwards compatibility; an icon is always rendered for a11y. */
  showDot?: boolean;
  /** Optional qualifier, e.g. "index" or "alert". */
  qualifier?: string;
}

/**
 * Risk badge backed by `lib/risk.ts`.
 *
 * Status is never conveyed by colour alone: the tier icon, label and an
 * accessible title are always present.
 */
export function RiskBadge({ level, className, showDot = true, qualifier }: RiskBadgeProps) {
  const meta = riskMeta(level);
  const Icon = meta.icon;
  const title = `${meta.label}${qualifier ? ` (${qualifier})` : ""}. ${meta.description}`;

  return (
    <span
      role="status"
      title={title}
      aria-label={title}
      data-risk-tier={meta.tier as RiskTier}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium tracking-tight select-none transition-colors",
        meta.bg,
        meta.text,
        meta.border,
        className
      )}
    >
      {showDot && (
        <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", meta.dot)} aria-hidden="true" />
      )}
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}

/** Compact variant for dense tables. */
export function RiskBadgeCompact({ level, className }: { level: string | null | undefined; className?: string }) {
  const meta = riskMeta(level);
  return (
    <span
      title={`${meta.label}. ${meta.description}`}
      aria-label={`${meta.label} risk`}
      className={cn(
        "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold",
        meta.bg,
        meta.text,
        meta.border,
        className
      )}
    >
      {meta.short}
    </span>
  );
}
