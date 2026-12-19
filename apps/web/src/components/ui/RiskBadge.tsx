import React from "react";
import { riskMeta, type RiskTier } from "@/lib/risk";
import { cn } from "@/lib/utils";

interface RiskBadgeProps {
  level: string | null | undefined;
  className?: string;
  showDot?: boolean;
  qualifier?: string;
}

/**
 * Risk badge backed by `lib/risk.ts`.
 * Status is never conveyed by colour alone: icon/dot, text label and title are always present.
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
        "inline-flex h-6 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium leading-none select-none",
        meta.bg,
        meta.text,
        meta.border,
        className
      )}
    >
      {showDot ? (
        <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", meta.dot)} aria-hidden="true" />
      ) : (
        <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      )}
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
        "inline-flex h-6 items-center rounded-full border px-2 text-xs font-medium leading-none",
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
