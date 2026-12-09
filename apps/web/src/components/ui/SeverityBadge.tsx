import React from "react";
import { severityMeta } from "@/lib/risk";
import { cn } from "@/lib/utils";

/**
 * Alert severity badge. Severity is conveyed by icon + text, not colour alone.
 * Severity is NOT a risk tier: MEDIUM is valid here, ELEVATED is not.
 */
export function SeverityBadge({
  severity,
  className,
}: {
  severity: string | null | undefined;
  className?: string;
}) {
  const meta = severityMeta(severity);
  const Icon = meta.icon;
  return (
    <span
      role="status"
      title={`${meta.label} severity. ${meta.description}`}
      aria-label={`${meta.label} alert severity`}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium",
        meta.bg,
        meta.text,
        meta.border,
        className
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}
